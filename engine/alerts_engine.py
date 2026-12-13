import json
from datetime import datetime
import pandas as pd
from database import db_cursor, get_settings
from config import ALERT_DEFINITIONS


def send_telegram_message(text: str, bot_token: str | None = None, chat_id: str | None = None) -> dict:
    settings = get_settings()
    token = (bot_token or settings.get("telegram_bot_token", "")).strip()
    cid = (chat_id or settings.get("telegram_chat_id", "")).strip()
    if not token or not cid:
        return {"ok": False, "error": "Telegram Bot Token or Chat ID not configured."}
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        import requests
        r = requests.post(url, json={"chat_id": cid, "text": text, "parse_mode": "HTML"}, timeout=10)
        data = r.json()
        return {"ok": bool(data.get("ok")), "response": data}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _fetch_live_quote_optional(symbol: str, settings: dict) -> dict | None:
    """
    Optional live intraday quote hook.
    1. If Fyers credentials are configured, queries Fyers v3 Quotes API.
    2. Otherwise falls back to yfinance fast_info / 1d intraday bar.
    """
    fyers_id = settings.get("fyers_client_id", "").strip()
    fyers_tok = settings.get("fyers_access_token", "").strip()
    if fyers_id and fyers_tok:
        try:
            url = f"https://api-t1.fyers.in/data/quotes?symbols=NSE:{symbol}-EQ"
            hdr = {"Authorization": f"{fyers_id}:{fyers_tok}"}
            import requests
            resp = requests.get(url, headers=hdr, timeout=5).json()
            if resp.get("s") == "ok" and resp.get("d"):
                v = resp["d"][0]["v"]
                return {
                    "open": float(v.get("open_price", 0)),
                    "high": float(v.get("high_price", 0)),
                    "low": float(v.get("low_price", 0)),
                    "close": float(v.get("lp", 0)),
                    "prev_close": float(v.get("prev_close_price", 0)),
                    "volume": float(v.get("volume", 0)),
                    "ask_qty": float(v.get("total_sell_qty", 0)),
                }
        except Exception:
            pass
    return None


def evaluate_watchlist_alerts(use_live_quotes: bool = False) -> dict:
    """
    Evaluates all selected alert rules (up to all 12 NovaWealth alert types)
    against every stock in the user's Watchlist and pushes triggered alerts to Telegram.
    """
    settings = get_settings()
    if settings.get("alerts_paused", "false").lower() == "true":
        return {"status": "paused", "triggered": []}

    selected = set(json.loads(settings.get("selected_alerts", "[]")))
    if not selected:
        return {"status": "no_alerts_selected", "triggered": []}

    with db_cursor() as cur:
        wl_rows = cur.execute("SELECT symbol FROM watchlist ORDER BY symbol").fetchall()
        symbols = [r["symbol"] for r in wl_rows]

    if not symbols:
        return {"status": "empty_watchlist", "triggered": []}

    triggered = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    today_date = datetime.now().strftime("%Y-%m-%d")

    for sym in symbols:
        with db_cursor() as cur:
            s_meta = cur.execute("SELECT price_band, listing_date FROM stocks WHERE symbol=?", (sym,)).fetchone()
            p_rows = cur.execute(
                "SELECT date, open, high, low, close, volume FROM prices WHERE symbol=? ORDER BY date",
                (sym,),
            ).fetchall()

        if len(p_rows) < 25:
            continue

        band = float(s_meta["price_band"]) if s_meta and s_meta["price_band"] else 20.0
        df = pd.DataFrame(p_rows, columns=["date", "open", "high", "low", "close", "volume"])
        live = _fetch_live_quote_optional(sym, settings) if use_live_quotes else None

        if live and live["close"] > 0:
            o, h, l, c = live["open"], live["high"], live["low"], live["close"]
            prev_c = live["prev_close"] or float(df["close"].iloc[-1])
            vol_now = live["volume"]
        else:
            o = float(df["open"].iloc[-1])
            h = float(df["high"].iloc[-1])
            l = float(df["low"].iloc[-1])
            c = float(df["close"].iloc[-1])
            prev_c = float(df["close"].iloc[-2])
            vol_now = float(df["volume"].iloc[-1])

        if prev_c <= 0:
            continue

        chg_pct = ((c - prev_c) / prev_c) * 100.0
        gap_pct = ((o - prev_c) / prev_c) * 100.0
        avg_vol_10 = float(df["volume"].iloc[-11:-1].mean()) if len(df) >= 11 else float(df["volume"].mean())
        ema9 = df["close"].ewm(span=9, adjust=False).mean()
        ema21 = df["close"].ewm(span=21, adjust=False).mean()
        high_52w_prev = float(df["high"].iloc[-253:-1].max()) if len(df) > 2 else h
        ath_prev = float(df["high"].iloc[:-1].max()) if len(df) > 1 else h

        hits = []
        # 1. Upper circuit
        if "upper_circuit" in selected and band > 2.0 and chg_pct >= (band - 0.35):
            hits.append(("upper_circuit", f"🟢 <b>{sym}</b> hit UPPER CIRCUIT (+{chg_pct:.2f}%) at ₹{c:.2f}"))
        # 2. Lower circuit
        if "lower_circuit" in selected and band > 2.0 and chg_pct <= -(band - 0.35):
            hits.append(("lower_circuit", f"🔴 <b>{sym}</b> hit LOWER CIRCUIT ({chg_pct:.2f}%) at ₹{c:.2f}"))
        # 3. Lower circuit sell queue shrinking (needs live depth)
        if "lc_queue_shrink" in selected and live and chg_pct <= -(band - 0.5) and live.get("ask_qty", 0) == 0:
            hits.append(("lc_queue_shrink", f"📉 <b>{sym}</b> Lower circuit sell queue cleared/shrinking at ₹{c:.2f}"))
        # 4. Price surge (>=11% on 20% band)
        if "price_surge" in selected and band >= 19.5 and chg_pct >= 11.0:
            hits.append(("price_surge", f"🚀 <b>{sym}</b> Price Surge +{chg_pct:.2f}% at ₹{c:.2f}"))
        # 5. Price crash (<=-7%)
        if "price_crash" in selected and chg_pct <= -7.0:
            hits.append(("price_crash", f"⚠️ <b>{sym}</b> Price Crash {chg_pct:.2f}% at ₹{c:.2f}"))
        # 6. Gap-up open (>=6%)
        if "gap_up" in selected and gap_pct >= 6.0:
            hits.append(("gap_up", f"🌅 <b>{sym}</b> Gap-Up Open +{gap_pct:.2f}% (Open ₹{o:.2f} vs Prev ₹{prev_c:.2f})"))
        # 7. Block trade (>15% of 10d avg vol & >= ₹30 lakh)
        if "block_trade" in selected and avg_vol_10 > 0 and vol_now >= avg_vol_10 * 0.15 and (vol_now * c) >= 3_000_000 and vol_now >= avg_vol_10 * 2.2:
            val_cr = (vol_now * c) / 1e7
            hits.append(("block_trade", f"🧱 <b>{sym}</b> Heavy Volume / Block Activity: ₹{val_cr:.2f} Cr ({vol_now/avg_vol_10:.1f}× 10D avg)"))
        # 8. Above post-listing high (recently listed < 180 bars)
        if "post_listing_high" in selected and len(df) <= 180 and c > ath_prev and vol_now >= avg_vol_10 * 1.5 and (vol_now * c) >= 5_000_000:
            hits.append(("post_listing_high", f"🆕 <b>{sym}</b> Crossed Post-Listing High ₹{ath_prev:.2f} → ₹{c:.2f}"))
        # 9. 9 EMA retest
        if "ema9_retest" in selected and len(df) >= 6:
            rising9 = float(ema9.iloc[-1]) > float(ema9.iloc[-5])
            above3 = all(float(df["close"].iloc[-k]) > float(ema9.iloc[-k]) for k in (2, 3, 4))
            if rising9 and above3 and l <= float(ema9.iloc[-1]) * 1.008 and c >= float(ema9.iloc[-1]) * 0.99:
                hits.append(("ema9_retest", f"〰️ <b>{sym}</b> 9 EMA Retest at ₹{c:.2f} (9 EMA: ₹{float(ema9.iloc[-1]):.2f})"))
        # 10. 21 EMA retest
        if "ema21_retest" in selected and len(df) >= 6:
            rising21 = float(ema21.iloc[-1]) > float(ema21.iloc[-5])
            above3 = all(float(df["close"].iloc[-k]) > float(ema21.iloc[-k]) for k in (2, 3, 4))
            if rising21 and above3 and l <= float(ema21.iloc[-1]) * 1.008 and c >= float(ema21.iloc[-1]) * 0.99:
                hits.append(("ema21_retest", f"〰️ <b>{sym}</b> 21 EMA Retest at ₹{c:.2f} (21 EMA: ₹{float(ema21.iloc[-1]):.2f})"))
        # 11. 52-week high
        if "high_52w" in selected and h > high_52w_prev and c >= high_52w_prev * 0.995:
            hits.append(("high_52w", f"📈 <b>{sym}</b> New 52-Week High ₹{h:.2f} (Prev: ₹{high_52w_prev:.2f})"))
        # 12. All-time high
        if "all_time_high" in selected and h > ath_prev and c >= ath_prev * 0.995:
            hits.append(("all_time_high", f"🏔️ <b>{sym}</b> New All-Time High ₹{h:.2f} (Prev: ₹{ath_prev:.2f})"))

        for atype, msg in hits:
            # Deduplicate same alert on same day
            with db_cursor() as cur:
                dup = cur.execute(
                    "SELECT id FROM alert_log WHERE symbol=? AND alert_type=? AND timestamp LIKE ?",
                    (sym, atype, f"{today_date}%"),
                ).fetchone()
                if dup:
                    continue
                tg = send_telegram_message(msg)
                cur.execute(
                    "INSERT INTO alert_log (timestamp, symbol, alert_type, message, sent_telegram) VALUES (?, ?, ?, ?, ?)",
                    (now_str, sym, atype, msg, 1 if tg.get("ok") else 0),
                )
            triggered.append({"symbol": sym, "alert_type": atype, "message": msg, "telegram_ok": tg.get("ok", False)})

    return {"status": "ok", "checked": len(symbols), "triggered": triggered}
