import json
import threading
import webbrowser
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd
import uvicorn
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import APP_TITLE, APP_VERSION, ALERT_DEFINITIONS, BASE_DIR
from database import init_db, db_cursor, get_settings, set_setting
from engine.universe import seed_starter_universe, sync_nse_equity_list
from engine.data_fetcher import UPDATE_STATUS, update_market_data_live, seed_demo_market_data
from engine.vcp_scanner import run_full_scan
from engine.backtester import run_vcp_backtest
from engine.forward_tester import enroll_forward_trade, sync_forward_tests
from engine.alerts_engine import evaluate_watchlist_alerts, send_telegram_message
from engine.trade_journal import import_tradebook_csv, get_journal_analytics

scheduler = BackgroundScheduler(timezone="Asia/Kolkata")


def _scheduled_daily_update():
    settings = get_settings()
    if settings.get("auto_update_enabled", "true").lower() == "true":
        update_market_data_live()


def _scheduled_intraday_alerts():
    settings = get_settings()
    if settings.get("alerts_paused", "false").lower() == "true":
        return
    if settings.get("data_mode") == "live":
        evaluate_watchlist_alerts(use_live_quotes=True)


def _configure_scheduler():
    settings = get_settings()
    hh_mm = settings.get("auto_update_time", "16:05")
    try:
        hh, mm = [int(x) for x in hh_mm.split(":")]
    except Exception:
        hh, mm = 16, 5

    scheduler.add_job(
        _scheduled_daily_update,
        CronTrigger(day_of_week="mon-fri", hour=hh, minute=mm, timezone="Asia/Kolkata"),
        id="daily_eod_update",
        replace_existing=True,
    )
    scheduler.add_job(
        _scheduled_intraday_alerts,
        CronTrigger(day_of_week="mon-fri", hour="9-15", minute="*/5", timezone="Asia/Kolkata"),
        id="intraday_alerts",
        replace_existing=True,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed_starter_universe()
    # If DB has zero price rows, seed instant demo dataset so dashboard works out of the box
    with db_cursor() as cur:
        cnt = cur.execute("SELECT COUNT(*) FROM prices").fetchone()[0]
    if cnt == 0:
        seed_demo_market_data(days=420)
    _configure_scheduler()
    if not scheduler.running:
        scheduler.start()
    yield
    if scheduler.running:
        scheduler.shutdown(wait=False)


app = FastAPI(title=APP_TITLE, version=APP_VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


@app.get("/")
def serve_index():
    return FileResponse(str(BASE_DIR / "static" / "index.html"))


# ---------------- BOOTSTRAP & SCANNER ----------------
@app.get("/api/bootstrap")
def api_bootstrap():
    settings = get_settings()
    with db_cursor() as cur:
        rows = [dict(r) for r in cur.execute("""
            SELECT sr.*, st.name, st.sector, st.industry, st.segment
            FROM scan_results sr
            JOIN stocks st ON sr.symbol = st.symbol
        """).fetchall()]
        wl = {r["symbol"] for r in cur.execute("SELECT symbol FROM watchlist").fetchall()}

    total = len(rows)
    adv = sum(1 for r in rows if (r["change_pct"] or 0) > 0)
    dec = sum(1 for r in rows if (r["change_pct"] or 0) < 0)
    above_ema21 = round(sum(1 for r in rows if r["close"] > (r["ema21"] or 0)) / total * 100, 1) if total else 0
    above_sma50 = round(sum(1 for r in rows if r["close"] > (r["sma50"] or 0)) / total * 100, 1) if total else 0
    new_52w = sum(1 for r in rows if (r["pct_from_52w_high"] or -99) >= -0.5)
    within_5pct_52w = sum(1 for r in rows if (r["pct_from_52w_high"] or -99) >= -5.0)
    as_of = rows[0]["as_of_date"] if rows else ""

    screen_counts = {}
    stage_counts = {"1": 0, "2": 0, "3": 0, "4": 0}
    vcp_pipeline = {"Breakout": 0, "Pivot Ready": 0, "Forming": 0, "Climbing": 0}
    daily_changes = {"new_breakouts": [], "new_pivot_ready": []}

    for r in rows:
        st_k = str(r.get("stage") or 1)
        if st_k in stage_counts:
            stage_counts[st_k] += 1
        vs = r.get("vcp_stage") or "None"
        if vs in vcp_pipeline:
            vcp_pipeline[vs] += 1
        if vs == "Breakout" and r.get("prev_vcp_stage") != "Breakout":
            daily_changes["new_breakouts"].append({"symbol": r["symbol"], "close": r["close"], "rs": r["rs_rating"], "vcp_score": r["vcp_score"]})
        elif vs == "Pivot Ready" and r.get("prev_vcp_stage") != "Pivot Ready":
            daily_changes["new_pivot_ready"].append({"symbol": r["symbol"], "close": r["close"], "pct_to_pivot": r["vcp_pct_to_pivot"], "rs": r["rs_rating"]})

        for sc in json.loads(r.get("screens_json") or "[]"):
            screen_counts[sc] = screen_counts.get(sc, 0) + 1

    return {
        "as_of_date": as_of,
        "data_mode": settings.get("data_mode", "demo"),
        "last_update_at": settings.get("last_update_at", ""),
        "update_status": UPDATE_STATUS,
        "scheduler": {
            "enabled": settings.get("auto_update_enabled", "true") == "true",
            "time": settings.get("auto_update_time", "16:05"),
        },
        "breadth": {
            "total": total,
            "advancing": adv,
            "declining": dec,
            "pct_above_21ema": above_ema21,
            "pct_above_50sma": above_sma50,
            "new_52w_high": new_52w,
            "within_5pct_52w": within_5pct_52w,
        },
        "screen_counts": screen_counts,
        "stage_counts": stage_counts,
        "vcp_pipeline": vcp_pipeline,
        "daily_changes": daily_changes,
        "watchlist": sorted(list(wl)),
    }


@app.get("/api/scanner/stocks")
def api_scanner_stocks(
    screen: str = "all",
    segment: str = "Both",
    min_turnover: float = 0.0,
    min_rs: int = 0,
    min_price: float = 0.0,
    stage: str = "all",
    vcp_stage: str = "all",
    sector: str = "all",
    q: str = "",
    sort_by: str = "vcp_score",
):
    with db_cursor() as cur:
        rows = [dict(r) for r in cur.execute("""
            SELECT sr.*, st.name, st.sector, st.industry, st.segment
            FROM scan_results sr
            JOIN stocks st ON sr.symbol = st.symbol
        """).fetchall()]
        wl = {r["symbol"] for r in cur.execute("SELECT symbol FROM watchlist").fetchall()}

    out = []
    q_low = q.strip().lower()
    for r in rows:
        screens = json.loads(r.get("screens_json") or "[]")
        if screen != "all" and screen not in screens:
            continue
        if segment != "Both" and r.get("segment") != segment:
            continue
        if (r.get("turnover_cr") or 0) < min_turnover:
            continue
        if (r.get("rs_rating") or 0) < min_rs:
            continue
        if (r.get("close") or 0) < min_price:
            continue
        if stage != "all" and str(r.get("stage")) != str(stage):
            continue
        if vcp_stage != "all" and r.get("vcp_stage") != vcp_stage:
            continue
        if sector != "all" and r.get("sector") != sector:
            continue
        if q_low and (q_low not in r["symbol"].lower() and q_low not in (r["name"] or "").lower() and q_low not in (r["sector"] or "").lower()):
            continue

        r["screens"] = screens
        r["vcp_depths"] = json.loads(r.get("vcp_depths_json") or "[]")
        r["stage2_details"] = json.loads(r.get("stage2_details_json") or "{}")
        r["in_watchlist"] = r["symbol"] in wl
        out.append(r)

    sort_key_map = {
        "vcp_score": lambda x: (x.get("vcp_score") or 0, x.get("rs_rating") or 0),
        "rs_rating": lambda x: (x.get("rs_rating") or 0, x.get("ret_3m") or 0),
        "change_pct": lambda x: x.get("change_pct") or -999,
        "vol_ratio": lambda x: x.get("vol_ratio") or 0,
        "turnover_cr": lambda x: x.get("turnover_cr") or 0,
        "pct_to_pivot": lambda x: -abs(x.get("vcp_pct_to_pivot") if x.get("vcp_pct_to_pivot") is not None else 999),
    }
    key_fn = sort_key_map.get(sort_by, sort_key_map["vcp_score"])
    out.sort(key=key_fn, reverse=True)
    return {"count": len(out), "stocks": out}


@app.get("/api/scanner/sectors")
def api_scanner_sectors():
    with db_cursor() as cur:
        rows = [dict(r) for r in cur.execute("""
            SELECT sr.*, st.name, st.sector, st.industry
            FROM scan_results sr
            JOIN stocks st ON sr.symbol = st.symbol
        """).fetchall()]

    if not rows:
        return {"sectors": [], "industries": []}

    df = pd.DataFrame(rows)

    def _agg_group(col):
        res = []
        for grp_name, g in df.groupby(col):
            if len(g) < 1:
                continue
            med_rs = int(round(g["rs_rating"].median()))
            pct_50 = round((g["close"] > g["sma50"]).mean() * 100.0, 1)
            r1w = round(float(g["ret_1w"].mean()), 2)
            r1m = round(float(g["ret_1m"].mean()), 2)
            r3m = round(float(g["ret_3m"].mean()), 2)
            vcp_cnt = int(g["vcp_detected"].sum())
            s2_cnt = int((g["stage"] == 2).sum())
            strength = int(round(0.6 * med_rs + 0.4 * pct_50))
            leaders = g.sort_values("rs_rating", ascending=False).head(5)[["symbol", "rs_rating"]].to_dict("records")
            res.append({
                "name": grp_name,
                "stocks": int(len(g)),
                "strength": strength,
                "median_rs": med_rs,
                "pct_above_50sma": pct_50,
                "ret_1w": r1w,
                "ret_1m": r1m,
                "ret_3m": r3m,
                "vcp_count": vcp_cnt,
                "stage2_count": s2_cnt,
                "leaders": leaders,
            })
        res.sort(key=lambda x: (x["strength"], x["median_rs"]), reverse=True)
        return res

    return {"sectors": _agg_group("sector"), "industries": _agg_group("industry")}


@app.get("/api/stock/{symbol}")
def api_stock_detail(symbol: str, bars: int = 240):
    sym = symbol.upper().strip()
    with db_cursor() as cur:
        meta = cur.execute("SELECT * FROM stocks WHERE symbol=?", (sym,)).fetchone()
        scan = cur.execute("SELECT * FROM scan_results WHERE symbol=?", (sym,)).fetchone()
        p_rows = cur.execute(
            "SELECT date, open, high, low, close, volume FROM prices WHERE symbol=? ORDER BY date",
            (sym,),
        ).fetchall()
        in_wl = cur.execute("SELECT 1 FROM watchlist WHERE symbol=?", (sym,)).fetchone() is not None
        peers = []
        if meta:
            peers = [
                dict(r) for r in cur.execute("""
                    SELECT sr.symbol, st.name, sr.close, sr.change_pct, sr.rs_rating, sr.vcp_stage, sr.stage
                    FROM scan_results sr JOIN stocks st ON sr.symbol = st.symbol
                    WHERE st.sector = ? AND sr.symbol != ?
                    ORDER BY sr.rs_rating DESC LIMIT 6
                """, (meta["sector"], sym)).fetchall()
            ]

    if not p_rows:
        raise HTTPException(status_code=404, detail=f"No price data found for {sym}")

    df = pd.DataFrame(p_rows, columns=["date", "open", "high", "low", "close", "volume"])
    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean().round(2)
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean().round(2)
    df["sma50"] = df["close"].rolling(50, min_periods=10).mean().round(2)
    df["sma200"] = df["close"].rolling(200, min_periods=40).mean().round(2)

    tail = df.iloc[-bars:].replace({np.nan: None})
    candles = tail.to_dict("records")

    scan_dict = dict(scan) if scan else {}
    if scan_dict:
        scan_dict["vcp_depths"] = json.loads(scan_dict.get("vcp_depths_json") or "[]")
        scan_dict["stage2_details"] = json.loads(scan_dict.get("stage2_details_json") or "{}")
        scan_dict["screens"] = json.loads(scan_dict.get("screens_json") or "[]")

    return {
        "symbol": sym,
        "meta": dict(meta) if meta else {"symbol": sym, "name": sym, "sector": "Other", "industry": "Other"},
        "scan": scan_dict,
        "in_watchlist": in_wl,
        "peers": peers,
        "candles": candles,
    }


class AddStockReq(BaseModel):
    symbol: str
    name: Optional[str] = ""
    sector: Optional[str] = "Custom"
    industry: Optional[str] = "General"
    segment: Optional[str] = "Mainboard"


@app.post("/api/stocks/add")
def api_add_stock(req: AddStockReq):
    sym = req.symbol.upper().strip().replace(".NS", "").replace("-EQ", "")
    if not sym:
        raise HTTPException(status_code=400, detail="Symbol is required")
    with db_cursor() as cur:
        cur.execute(
            """
            INSERT OR REPLACE INTO stocks (symbol, name, sector, industry, segment, is_active)
            VALUES (?, ?, ?, ?, ?, 1)
            """,
            (sym, req.name or sym, req.sector or "Custom", req.industry or "General", req.segment or "Mainboard"),
        )
    res = update_market_data_live(symbols=[sym])
    return {"status": "ok", "symbol": sym, "update": res}


@app.post("/api/universe/sync-nse")
def api_sync_nse(max_stocks: int = 400):
    try:
        res = sync_nse_equity_list(max_stocks=max_stocks)
        return {"status": "ok", **res}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"NSE sync failed: {exc}")


# ---------------- DATA UPDATES & SCHEDULER ----------------
@app.post("/api/update/live")
def api_update_live():
    if UPDATE_STATUS["running"]:
        return {"status": "already_running", "update_status": UPDATE_STATUS}
    t = threading.Thread(target=update_market_data_live, daemon=True)
    t.start()
    return {"status": "started"}


@app.post("/api/update/demo")
def api_update_demo():
    if UPDATE_STATUS["running"]:
        return {"status": "already_running"}
    res = seed_demo_market_data(days=450)
    return res


@app.get("/api/update/status")
def api_update_status():
    return UPDATE_STATUS


class SchedulerReq(BaseModel):
    enabled: bool
    time: str = "16:05"


@app.post("/api/settings/scheduler")
def api_save_scheduler(req: SchedulerReq):
    set_setting("auto_update_enabled", "true" if req.enabled else "false")
    set_setting("auto_update_time", req.time)
    _configure_scheduler()
    return {"status": "ok", "enabled": req.enabled, "time": req.time}


# ---------------- BACKTESTER ----------------
class BacktestReq(BaseModel):
    screen: str = "vcp_breakout"
    start_date: str = ""
    end_date: str = ""
    entry_mode: str = "at_pivot"
    stop_pct: float = 7.0
    stop_ref: str = "entry"
    trailing_ma: str = "EMA21"
    exit_timing: str = "next_open"
    cost_pct: float = 0.15
    initial_capital: float = 500000.0
    max_positions: int = 8
    sizing_mode: str = "by_risk"
    risk_per_trade_pct: float = 1.5
    max_pos_cap_pct: float = 25.0
    max_turnover_pct: float = 10.0
    min_rs: int = 70
    min_vol_mult: float = 1.4


@app.post("/api/backtest/run")
def api_run_backtest(req: BacktestReq):
    return run_vcp_backtest(req.model_dump())


# ---------------- FORWARD TESTER ----------------
@app.get("/api/forward-tests")
def api_get_forward_tests():
    settings = get_settings()
    with db_cursor() as cur:
        rows = [dict(r) for r in cur.execute("SELECT * FROM forward_tests ORDER BY status DESC, id DESC").fetchall()]

    open_tr = [r for r in rows if r["status"] == "OPEN"]
    closed_tr = [r for r in rows if r["status"] == "CLOSED"]
    wins = [r for r in closed_tr if (r["pnl_inr"] or 0) > 0]
    total_pnl = sum(r["pnl_inr"] or 0 for r in rows)
    open_pnl = sum(r["pnl_inr"] or 0 for r in open_tr)
    closed_pnl = sum(r["pnl_inr"] or 0 for r in closed_tr)
    avg_r = round(float(np.mean([r["r_multiple"] or 0 for r in rows])), 2) if rows else 0.0

    return {
        "trades": rows,
        "summary": {
            "total": len(rows),
            "open_count": len(open_tr),
            "closed_count": len(closed_tr),
            "win_rate_pct": round(len(wins) / len(closed_tr) * 100.0, 1) if closed_tr else 0.0,
            "total_pnl_inr": round(total_pnl, 2),
            "open_pnl_inr": round(open_pnl, 2),
            "closed_pnl_inr": round(closed_pnl, 2),
            "avg_r": avg_r,
        },
        "config": {
            "auto_enroll": settings.get("auto_enroll_forward_test", "true") == "true",
            "capital_per_trade": float(settings.get("forward_test_capital_per_trade", "100000")),
            "stop_pct": float(settings.get("forward_test_stop_pct", "7.0")),
            "trailing_ma": settings.get("forward_test_trailing_ma", "EMA21"),
        },
    }


class EnrollForwardReq(BaseModel):
    symbol: str
    strategy: str = "VCP Breakout"
    entry_price: Optional[float] = None
    stop_loss: Optional[float] = None
    trailing_ma: str = "EMA21"
    capital: float = 100000.0
    notes: str = ""


@app.post("/api/forward-tests/enroll")
def api_enroll_forward(req: EnrollForwardReq):
    return enroll_forward_trade(
        symbol=req.symbol.upper().strip(),
        strategy=req.strategy,
        entry_price=req.entry_price,
        stop_loss=req.stop_loss,
        trailing_ma=req.trailing_ma,
        capital=req.capital,
        notes=req.notes,
    )


class ForwardConfigReq(BaseModel):
    auto_enroll: bool = True
    capital_per_trade: float = 100000.0
    stop_pct: float = 7.0
    trailing_ma: str = "EMA21"


@app.post("/api/forward-tests/config")
def api_forward_config(req: ForwardConfigReq):
    set_setting("auto_enroll_forward_test", "true" if req.auto_enroll else "false")
    set_setting("forward_test_capital_per_trade", str(req.capital_per_trade))
    set_setting("forward_test_stop_pct", str(req.stop_pct))
    set_setting("forward_test_trailing_ma", req.trailing_ma)
    return {"status": "ok"}


@app.post("/api/forward-tests/sync")
def api_sync_forward():
    return sync_forward_tests()


@app.post("/api/forward-tests/close/{trade_id}")
def api_close_forward(trade_id: int):
    with db_cursor() as cur:
        tr = cur.execute("SELECT * FROM forward_tests WHERE id=?", (trade_id,)).fetchone()
        if not tr:
            raise HTTPException(status_code=404, detail="Forward test not found")
        cur_px = float(tr["current_price"] or tr["entry_price"])
        ep = float(tr["entry_price"])
        sl = float(tr["stop_loss"])
        qty = int(tr["qty"])
        pnl_inr = round((cur_px - ep) * qty, 2)
        pnl_pct = round(((cur_px - ep) / ep) * 100.0, 2)
        r_mult = round((cur_px - ep) / max(0.01, ep - sl), 2)
        cur.execute(
            """
            UPDATE forward_tests SET status='CLOSED', exit_date=?, exit_price=?, exit_reason='Manual Close',
            pnl_inr=?, pnl_pct=?, r_multiple=? WHERE id=?
            """,
            (datetime.now().strftime("%Y-%m-%d"), cur_px, pnl_inr, pnl_pct, r_mult, trade_id),
        )
    return {"status": "ok"}


@app.delete("/api/forward-tests/{trade_id}")
def api_delete_forward(trade_id: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM forward_tests WHERE id=?", (trade_id,))
    return {"status": "ok"}


# ---------------- TRADE JOURNAL ----------------
@app.get("/api/journal")
def api_get_journal():
    return get_journal_analytics()


class AddJournalReq(BaseModel):
    symbol: str
    side: str = "LONG"
    entry_date: str
    exit_date: Optional[str] = None
    entry_price: float
    exit_price: Optional[float] = None
    qty: int
    fees: float = 0.0
    setup: str = "VCP"
    emotion: str = "Calm"
    mistake: str = "None"
    notes: str = ""


@app.post("/api/journal/add")
def api_add_journal(req: AddJournalReq):
    status = "CLOSED" if req.exit_price is not None and req.exit_price > 0 else "OPEN"
    pnl_inr = 0.0
    pnl_pct = 0.0
    if status == "CLOSED":
        mult = 1.0 if req.side.upper() == "LONG" else -1.0
        pnl_inr = round(mult * (req.exit_price - req.entry_price) * req.qty - req.fees, 2)
        cost = req.entry_price * req.qty
        pnl_pct = round((pnl_inr / cost) * 100.0, 2) if cost > 0 else 0.0

    with db_cursor() as cur:
        cur.execute(
            """
            INSERT INTO trade_journal (
                symbol, side, entry_date, exit_date, entry_price, exit_price,
                qty, fees, pnl_inr, pnl_pct, setup, emotion, mistake, notes, status, source
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'Manual')
            """,
            (
                req.symbol.upper().strip(), req.side.upper(), req.entry_date, req.exit_date,
                req.entry_price, req.exit_price, req.qty, req.fees, pnl_inr, pnl_pct,
                req.setup, req.emotion, req.mistake, req.notes, status,
            ),
        )
    return {"status": "ok"}


@app.post("/api/journal/upload-csv")
async def api_upload_tradebook(file: UploadFile = File(...)):
    content = await file.read()
    return import_tradebook_csv(content)


@app.delete("/api/journal/{trade_id}")
def api_delete_journal(trade_id: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM trade_journal WHERE id=?", (trade_id,))
    return {"status": "ok"}


# ---------------- ALERTS & WATCHLIST ----------------
@app.get("/api/alerts/config")
def api_alerts_config():
    settings = get_settings()
    with db_cursor() as cur:
        wl = [dict(r) for r in cur.execute("""
            SELECT w.symbol, w.added_at, st.name, sr.close, sr.change_pct, sr.rs_rating, sr.vcp_stage
            FROM watchlist w
            LEFT JOIN stocks st ON w.symbol = st.symbol
            LEFT JOIN scan_results sr ON w.symbol = sr.symbol
            ORDER BY w.added_at DESC
        """).fetchall()]
        logs = [dict(r) for r in cur.execute("SELECT * FROM alert_log ORDER BY id DESC LIMIT 50").fetchall()]

    return {
        "definitions": ALERT_DEFINITIONS,
        "selected_alerts": json.loads(settings.get("selected_alerts", "[]")),
        "telegram_bot_token": settings.get("telegram_bot_token", ""),
        "telegram_chat_id": settings.get("telegram_chat_id", ""),
        "fyers_client_id": settings.get("fyers_client_id", ""),
        "fyers_access_token": settings.get("fyers_access_token", ""),
        "alerts_paused": settings.get("alerts_paused", "false") == "true",
        "watchlist": wl,
        "logs": logs,
    }


class SaveAlertsReq(BaseModel):
    selected_alerts: list[str]
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    fyers_client_id: str = ""
    fyers_access_token: str = ""
    alerts_paused: bool = False


@app.post("/api/alerts/save")
def api_save_alerts(req: SaveAlertsReq):
    set_setting("selected_alerts", json.dumps(req.selected_alerts))
    set_setting("telegram_bot_token", req.telegram_bot_token.strip())
    set_setting("telegram_chat_id", req.telegram_chat_id.strip())
    set_setting("fyers_client_id", req.fyers_client_id.strip())
    set_setting("fyers_access_token", req.fyers_access_token.strip())
    set_setting("alerts_paused", "true" if req.alerts_paused else "false")
    return {"status": "ok"}


@app.post("/api/alerts/test-telegram")
def api_test_telegram():
    return send_telegram_message("✅ <b>VCP Edge Local Dashboard</b> connected! Real-time alerts are active.")


@app.post("/api/alerts/check-now")
def api_check_alerts_now():
    return evaluate_watchlist_alerts(use_live_quotes=True)


class WatchlistToggleReq(BaseModel):
    symbol: str


@app.post("/api/watchlist/toggle")
def api_watchlist_toggle(req: WatchlistToggleReq):
    sym = req.symbol.upper().strip()
    with db_cursor() as cur:
        ex = cur.execute("SELECT 1 FROM watchlist WHERE symbol=?", (sym,)).fetchone()
        if ex:
            cur.execute("DELETE FROM watchlist WHERE symbol=?", (sym,))
            return {"status": "removed", "symbol": sym}
        cur.execute(
            "INSERT OR REPLACE INTO watchlist (symbol, added_at) VALUES (?, ?)",
            (sym, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
    return {"status": "added", "symbol": sym}


# ---------------- IPOS, LOCK-INS, ESM RADAR ----------------
@app.get("/api/ipos")
def api_get_ipos():
    with db_cursor() as cur:
        return {"ipos": [dict(r) for r in cur.execute("SELECT * FROM ipos ORDER BY id DESC").fetchall()]}


class IPOReq(BaseModel):
    company: str
    symbol: str = ""
    board: str = "Mainboard"
    status: str = "Open"
    open_date: str = ""
    close_date: str = ""
    price_band: str = ""
    issue_size_cr: float = 0.0
    subscription_x: float = 0.0
    drhp_date: str = ""
    notes: str = ""


@app.post("/api/ipos")
def api_add_ipo(req: IPOReq):
    with db_cursor() as cur:
        cur.execute(
            """INSERT INTO ipos (company, symbol, board, status, open_date, close_date, price_band, issue_size_cr, subscription_x, drhp_date, notes)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (req.company, req.symbol.upper(), req.board, req.status, req.open_date, req.close_date,
             req.price_band, req.issue_size_cr, req.subscription_x, req.drhp_date, req.notes),
        )
    return {"status": "ok"}


@app.delete("/api/ipos/{item_id}")
def api_del_ipo(item_id: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM ipos WHERE id=?", (item_id,))
    return {"status": "ok"}


@app.get("/api/lockins")
def api_get_lockins():
    with db_cursor() as cur:
        return {"lockins": [dict(r) for r in cur.execute("SELECT * FROM lockins ORDER BY unlock_date ASC").fetchall()]}


class LockinReq(BaseModel):
    company: str
    symbol: str = ""
    board: str = "Mainboard"
    unlock_date: str
    lockin_type: str = "Anchor - 30 days"
    is_promoter: int = 0
    shares_unlocked: float = 0.0
    pct_company: float = 0.0
    value_cr: float = 0.0
    days_of_volume: float = 0.0
    vs_issue_pct: float = 0.0


@app.post("/api/lockins")
def api_add_lockin(req: LockinReq):
    with db_cursor() as cur:
        cur.execute(
            """INSERT INTO lockins (company, symbol, board, unlock_date, lockin_type, is_promoter, shares_unlocked, pct_company, value_cr, days_of_volume, vs_issue_pct)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (req.company, req.symbol.upper(), req.board, req.unlock_date, req.lockin_type,
             req.is_promoter, req.shares_unlocked, req.pct_company, req.value_cr, req.days_of_volume, req.vs_issue_pct),
        )
    return {"status": "ok"}


@app.delete("/api/lockins/{item_id}")
def api_del_lockin(item_id: int):
    with db_cursor() as cur:
        cur.execute("DELETE FROM lockins WHERE id=?", (item_id,))
    return {"status": "ok"}


@app.get("/api/esm")
def api_get_esm():
    with db_cursor() as cur:
        return {"esm": [dict(r) for r in cur.execute("SELECT * FROM esm_stocks ORDER BY expected_review_date ASC").fetchall()]}


class ESMReq(BaseModel):
    symbol: str
    company: str
    exchange: str = "NSE"
    esm_stage: str = "Stage I"
    radar_call: str = "Exit candidate"
    entry_date: str = ""
    expected_review_date: str = ""
    notes: str = ""


@app.post("/api/esm")
def api_add_esm(req: ESMReq):
    with db_cursor() as cur:
        cur.execute(
            """INSERT OR REPLACE INTO esm_stocks (symbol, company, exchange, esm_stage, radar_call, entry_date, expected_review_date, notes)
               VALUES (?,?,?,?,?,?,?,?)""",
            (req.symbol.upper().strip(), req.company, req.exchange, req.esm_stage, req.radar_call,
             req.entry_date, req.expected_review_date, req.notes),
        )
    return {"status": "ok"}


@app.delete("/api/esm/{symbol}")
def api_del_esm(symbol: str):
    with db_cursor() as cur:
        cur.execute("DELETE FROM esm_stocks WHERE symbol=?", (symbol.upper(),))
    return {"status": "ok"}


if __name__ == "__main__":
    host = "127.0.0.1"
    port = 8000
    print(f"\n🚀 Starting {APP_TITLE} at http://{host}:{port}")
    print("   Press Ctrl+C to stop.\n")
    threading.Timer(1.4, lambda: webbrowser.open(f"http://{host}:{port}")).start()
    uvicorn.run("app:app", host=host, port=port, reload=False)
