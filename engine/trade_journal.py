import io
from collections import defaultdict, deque
import pandas as pd
import numpy as np
from database import db_cursor


def import_tradebook_csv(csv_bytes: bytes) -> dict:
    """
    Auto-detects and imports Zerodha Kite, Fyers, Upstox, Groww, or generic CSV tradebooks.
    Matches BUY and SELL fills via FIFO into completed round-trip trades and open positions.
    """
    df = pd.read_csv(io.BytesIO(csv_bytes))
    if df.empty:
        return {"status": "error", "error": "CSV file is empty."}

    # Normalize column names
    cols = {c.strip().lower().replace(" ", "_"): c for c in df.columns}

    def _find(*names):
        for n in names:
            if n in cols:
                return cols[n]
        return None

    sym_col = _find("symbol", "tradingsymbol", "scrip", "stock", "instrument", "ticker")
    type_col = _find("trade_type", "type", "side", "buy/sell", "transaction_type", "order_type")
    qty_col = _find("quantity", "qty", "filled_qty", "trade_qty")
    price_col = _find("price", "trade_price", "avg_price", "rate", "execution_price")
    date_col = _find("trade_date", "date", "order_execution_time", "execution_date", "time")

    if not all([sym_col, type_col, qty_col, price_col]):
        return {
            "status": "error",
            "error": f"Could not detect required columns (symbol, trade_type, quantity, price). Found: {list(df.columns)}",
        }

    # Clean & sort chronologically
    df["_sym"] = df[sym_col].astype(str).str.strip().str.replace("-EQ", "", regex=False).str.replace(".NS", "", regex=False).str.upper()
    df["_side"] = df[type_col].astype(str).str.strip().str.upper()
    df["_qty"] = pd.to_numeric(df[qty_col], errors="coerce").fillna(0).astype(int)
    df["_price"] = pd.to_numeric(df[price_col], errors="coerce").fillna(0.0)
    if date_col:
        df["_date"] = pd.to_datetime(df[date_col], errors="coerce").dt.strftime("%Y-%m-%d").fillna("2026-01-01")
    else:
        df["_date"] = "2026-01-01"

    df = df[(df["_qty"] > 0) & (df["_price"] > 0)].sort_values("_date")

    # FIFO matching per symbol
    open_lots = defaultdict(deque)
    imported_trades = []

    for _, row in df.iterrows():
        sym = row["_sym"]
        side = row["_side"]
        qty = int(row["_qty"])
        px = float(row["_price"])
        dt = str(row["_date"])

        if side.startswith("B"):
            open_lots[sym].append({"qty": qty, "price": px, "date": dt})
        elif side.startswith("S"):
            rem = qty
            while rem > 0 and open_lots[sym]:
                lot = open_lots[sym][0]
                matched = min(rem, lot["qty"])
                pnl_inr = round((px - lot["price"]) * matched, 2)
                pnl_pct = round(((px - lot["price"]) / lot["price"]) * 100.0, 2) if lot["price"] > 0 else 0.0
                imported_trades.append((
                    sym, "LONG", lot["date"], dt, round(lot["price"], 2), round(px, 2),
                    matched, 0.0, pnl_inr, pnl_pct, None, "Imported", "Calm", "None",
                    "Auto-matched from CSV tradebook", "CLOSED", "CSV Import"
                ))
                lot["qty"] -= matched
                rem -= matched
                if lot["qty"] == 0:
                    open_lots[sym].popleft()

    # Also log remaining open lots as OPEN trades
    for sym, lots in open_lots.items():
        for lot in lots:
            if lot["qty"] > 0:
                imported_trades.append((
                    sym, "LONG", lot["date"], None, round(lot["price"], 2), None,
                    lot["qty"], 0.0, 0.0, 0.0, None, "Imported", "Calm", "None",
                    "Open lot from CSV tradebook", "OPEN", "CSV Import"
                ))

    with db_cursor() as cur:
        cur.executemany(
            """
            INSERT INTO trade_journal (
                symbol, side, entry_date, exit_date, entry_price, exit_price,
                qty, fees, pnl_inr, pnl_pct, r_multiple, setup, emotion, mistake,
                notes, status, source
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            imported_trades,
        )

    return {"status": "ok", "imported_count": len(imported_trades)}


def get_journal_analytics() -> dict:
    with db_cursor() as cur:
        rows = [dict(r) for r in cur.execute("SELECT * FROM trade_journal ORDER BY entry_date DESC, id DESC").fetchall()]

    closed = [r for r in rows if r["status"] == "CLOSED"]
    wins = [r for r in closed if (r["pnl_inr"] or 0) > 0]
    losses = [r for r in closed if (r["pnl_inr"] or 0) <= 0]

    total_pnl = sum(r["pnl_inr"] or 0 for r in closed)
    gross_win = sum(r["pnl_inr"] or 0 for r in wins)
    gross_loss = abs(sum(r["pnl_inr"] or 0 for r in losses))
    win_rate = (len(wins) / len(closed) * 100.0) if closed else 0.0
    pf = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)

    # Setup breakdown
    by_setup = defaultdict(lambda: {"trades": 0, "wins": 0, "pnl": 0.0})
    for r in closed:
        s = r.get("setup") or "Other"
        by_setup[s]["trades"] += 1
        if (r["pnl_inr"] or 0) > 0:
            by_setup[s]["wins"] += 1
        by_setup[s]["pnl"] += float(r["pnl_inr"] or 0)

    setup_stats = [
        {
            "setup": k,
            "trades": v["trades"],
            "win_rate": round(v["wins"] / v["trades"] * 100.0, 1) if v["trades"] else 0.0,
            "pnl_inr": round(v["pnl"], 2),
        }
        for k, v in by_setup.items()
    ]

    # Cumulative equity curve
    cum = 0.0
    curve = []
    for r in sorted(closed, key=lambda x: x.get("exit_date") or x["entry_date"]):
        cum += float(r["pnl_inr"] or 0)
        curve.append({"date": r.get("exit_date") or r["entry_date"], "cum_pnl": round(cum, 2)})

    return {
        "trades": rows,
        "summary": {
            "total_trades": len(rows),
            "closed_trades": len(closed),
            "open_trades": len(rows) - len(closed),
            "total_pnl_inr": round(total_pnl, 2),
            "win_rate_pct": round(win_rate, 1),
            "profit_factor": round(pf, 2),
            "avg_win_inr": round(gross_win / len(wins), 2) if wins else 0.0,
            "avg_loss_inr": round(-gross_loss / len(losses), 2) if losses else 0.0,
        },
        "setup_breakdown": setup_stats,
        "equity_curve": curve,
    }
