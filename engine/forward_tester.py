import math
import pandas as pd
from datetime import datetime
from database import db_cursor, get_settings


def enroll_forward_trade(symbol: str, strategy: str = "VCP Breakout",
                         entry_price: float | None = None,
                         stop_loss: float | None = None,
                         trailing_ma: str = "EMA21",
                         capital: float = 100000.0,
                         notes: str = "") -> dict:
    with db_cursor() as cur:
        # Avoid duplicate open forward test for same symbol
        existing = cur.execute(
            "SELECT id FROM forward_tests WHERE symbol=? AND status='OPEN'",
            (symbol,),
        ).fetchone()
        if existing:
            return {"status": "exists", "id": existing["id"]}

        scan = cur.execute(
            "SELECT * FROM scan_results WHERE symbol=?", (symbol,)
        ).fetchone()
        if not scan:
            return {"status": "error", "error": f"{symbol} not found in scan results"}

        ep = float(entry_price) if entry_price else float(scan["close"])
        pivot = float(scan["vcp_pivot"]) if scan["vcp_pivot"] else ep
        if stop_loss is None:
            settings = get_settings()
            spct = float(settings.get("forward_test_stop_pct", "7.0"))
            sl = round(ep * (1.0 - spct / 100.0), 2)
        else:
            sl = round(float(stop_loss), 2)

        qty = max(1, int(math.floor(capital / ep)))
        alloc = round(qty * ep, 2)
        entry_date = scan["as_of_date"] or datetime.now().strftime("%Y-%m-%d")

        cur.execute(
            """
            INSERT INTO forward_tests (
                symbol, strategy, entry_date, entry_price, pivot_price,
                stop_loss, trailing_ma, qty, capital_allocated, status,
                current_price, pnl_inr, pnl_pct, r_multiple, mfe_pct, mae_pct, days_held, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, 0.0, 0.0, 0.0, 0.0, 0.0, 0, ?)
            """,
            (symbol, strategy, entry_date, ep, pivot, sl, trailing_ma, qty, alloc, ep, notes),
        )
        return {"status": "ok", "id": cur.lastrowid}


def sync_forward_tests() -> dict:
    """
    Called automatically on every daily data update:
    1. Marks every OPEN forward test to market using latest prices in SQLite.
    2. Computes MFE, MAE, R-multiple, and days held.
    3. Auto-closes trades if Stop Loss or Trailing EMA/SMA exit triggered.
    4. Optionally auto-enrolls fresh VCP Breakouts if enabled in settings.
    """
    settings = get_settings()
    auto_enroll = settings.get("auto_enroll_forward_test", "true").lower() == "true"
    default_cap = float(settings.get("forward_test_capital_per_trade", "100000"))
    default_stop_pct = float(settings.get("forward_test_stop_pct", "7.0"))
    default_tma = settings.get("forward_test_trailing_ma", "EMA21")

    updated = 0
    closed = 0
    enrolled = 0

    with db_cursor() as cur:
        open_trades = cur.execute(
            "SELECT * FROM forward_tests WHERE status='OPEN'"
        ).fetchall()

        for tr in open_trades:
            sym = tr["symbol"]
            rows = cur.execute(
                "SELECT date, open, high, low, close FROM prices WHERE symbol=? ORDER BY date",
                (sym,),
            ).fetchall()
            if not rows:
                continue
            df = pd.DataFrame(rows, columns=["date", "open", "high", "low", "close"])
            tma_label = tr["trailing_ma"] or "EMA21"
            if tma_label != "STOP_ONLY":
                period = int("".join(ch for ch in tma_label if ch.isdigit()) or 21)
                if tma_label.upper().startswith("EMA"):
                    df["tma"] = df["close"].ewm(span=period, adjust=False).mean()
                else:
                    df["tma"] = df["close"].rolling(period, min_periods=5).mean()
            else:
                df["tma"] = None

            post = df[df["date"] > tr["entry_date"]]
            entry_px = float(tr["entry_price"])
            stop_px = float(tr["stop_loss"])
            qty = int(tr["qty"])
            risk_per_share = max(0.01, entry_px - stop_px)

            mfe = float(tr["mfe_pct"] or 0.0)
            mae = float(tr["mae_pct"] or 0.0)
            status = "OPEN"
            exit_date = None
            exit_price = None
            exit_reason = None
            last_close = entry_px
            days_held = 0

            for _, bar in post.iterrows():
                days_held += 1
                o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])
                last_close = c
                mfe = max(mfe, ((h - entry_px) / entry_px) * 100.0)
                mae = min(mae, ((l - entry_px) / entry_px) * 100.0)

                if l <= stop_px:
                    status = "CLOSED"
                    exit_date = bar["date"]
                    exit_price = round(min(o, stop_px), 2)
                    exit_reason = "Stop Loss Hit"
                    break

                if tma_label != "STOP_ONLY" and pd.notna(bar["tma"]) and days_held >= 2 and c < float(bar["tma"]):
                    status = "CLOSED"
                    exit_date = bar["date"]
                    exit_price = round(c, 2)
                    exit_reason = f"Close < {tma_label}"
                    break

            ref_px = exit_price if status == "CLOSED" else last_close
            pnl_inr = round((ref_px - entry_px) * qty, 2)
            pnl_pct = round(((ref_px - entry_px) / entry_px) * 100.0, 2)
            r_mult = round((ref_px - entry_px) / risk_per_share, 2)

            cur.execute(
                """
                UPDATE forward_tests
                SET status=?, exit_date=?, exit_price=?, exit_reason=?,
                    current_price=?, pnl_inr=?, pnl_pct=?, r_multiple=?,
                    mfe_pct=?, mae_pct=?, days_held=?
                WHERE id=?
                """,
                (
                    status, exit_date, exit_price, exit_reason,
                    round(ref_px, 2), pnl_inr, pnl_pct, r_mult,
                    round(mfe, 2), round(mae, 2), days_held, tr["id"]
                ),
            )
            updated += 1
            if status == "CLOSED":
                closed += 1

    # Auto-enroll fresh VCP Breakouts
    if auto_enroll:
        with db_cursor() as cur:
            breakouts = cur.execute(
                """
                SELECT symbol, close, vcp_pivot, vcp_score, rs_rating
                FROM scan_results
                WHERE vcp_stage='Breakout' AND stage=2
                ORDER BY vcp_score DESC, rs_rating DESC
                LIMIT 10
                """
            ).fetchall()
        for b in breakouts:
            sl = round(float(b["close"]) * (1.0 - default_stop_pct / 100.0), 2)
            res = enroll_forward_trade(
                symbol=b["symbol"],
                strategy="Auto VCP Breakout",
                entry_price=float(b["close"]),
                stop_loss=sl,
                trailing_ma=default_tma,
                capital=default_cap,
                notes=f"Auto-enrolled (VCP Score {b['vcp_score']}, RS {b['rs_rating']})",
            )
            if res.get("status") == "ok":
                enrolled += 1

    return {"updated": updated, "closed": closed, "auto_enrolled": enrolled}
