import math
import time
import threading
from datetime import datetime, timedelta
import numpy as np
import pandas as pd
from database import db_cursor, set_setting

UPDATE_STATUS = {
    "running": False,
    "progress": 0,
    "total": 0,
    "message": "Idle",
    "last_error": "",
    "mode": "",
}
_LOCK = threading.Lock()


def _extract_ticker_df(raw: pd.DataFrame, yf_ticker: str, single_mode: bool) -> pd.DataFrame:
    if raw is None or raw.empty:
        return pd.DataFrame()
    df = None
    if isinstance(raw.columns, pd.MultiIndex):
        # yfinance >= 0.2.50 uses either (Price, Ticker) or (Ticker, Price)
        lvl0 = raw.columns.get_level_values(0)
        lvl1 = raw.columns.get_level_values(1)
        if yf_ticker in lvl0:
            df = raw[yf_ticker].copy()
        elif yf_ticker in lvl1:
            df = raw.xs(yf_ticker, axis=1, level=1).copy()
        elif single_mode:
            df = raw.droplevel(1, axis=1).copy()
    else:
        df = raw.copy()

    if df is None or df.empty:
        return pd.DataFrame()
    # Normalize columns
    col_map = {c: str(c).strip().title() for c in df.columns}
    df = df.rename(columns=col_map)
    required = ["Open", "High", "Low", "Close", "Volume"]
    for r in required:
        if r not in df.columns:
            return pd.DataFrame()
    df = df[required].dropna(subset=["Close"])
    df = df[df["Close"] > 0]
    return df


def update_market_data_live(symbols: list[str] | None = None, period_initial: str = "3y", batch_size: int = 30) -> dict:
    """
    Incrementally downloads daily NSE OHLCV from Yahoo Finance (.NS) into SQLite.
    First sync fetches 3 years (for multi-year breakouts & VCP backtests).
    Subsequent daily updates only fetch missing days (~10-15 seconds total).
    """
    with _LOCK:
        if UPDATE_STATUS["running"]:
            return {"status": "already_running"}
        UPDATE_STATUS.update({
            "running": True,
            "progress": 0,
            "total": 0,
            "message": "Preparing NSE ticker list...",
            "last_error": "",
            "mode": "live",
        })

    updated_rows = 0
    updated_symbols = 0
    failed = []
    try:
        with db_cursor() as cur:
            if not symbols:
                rows = cur.execute("SELECT symbol FROM stocks WHERE is_active=1 ORDER BY symbol").fetchall()
                symbols = [r["symbol"] for r in rows]
            last_dates = dict(
                cur.execute("SELECT symbol, MAX(date) FROM prices GROUP BY symbol").fetchall()
            )

        # Split into initial (no data) vs incremental (has data)
        today_str = datetime.now().strftime("%Y-%m-%d")
        initial_syms = [s for s in symbols if s not in last_dates]
        inc_syms = [s for s in symbols if s in last_dates]

        total_syms = len(symbols)
        UPDATE_STATUS["total"] = total_syms
        done = 0

        def _process_group(sym_list, use_period=None, start_date=None):
            nonlocal done, updated_rows, updated_symbols
            for i in range(0, len(sym_list), batch_size):
                chunk = sym_list[i:i + batch_size]
                yf_tickers = [f"{s}.NS" for s in chunk]
                UPDATE_STATUS["message"] = f"Fetching NSE data ({done}/{total_syms}): {chunk[0]}..."
                try:
                    kwargs = {
                        "tickers": yf_tickers if len(yf_tickers) > 1 else yf_tickers[0],
                        "interval": "1d",
                        "auto_adjust": True,
                        "progress": False,
                        "threads": True,
                    }
                    if start_date:
                        kwargs["start"] = start_date
                    else:
                        kwargs["period"] = use_period or period_initial

                    import yfinance as yf
                    raw = yf.download(**kwargs)
                    rows_to_insert = []
                    for sym, yft in zip(chunk, yf_tickers):
                        df = _extract_ticker_df(raw, yft, single_mode=(len(chunk) == 1))
                        if df.empty:
                            failed.append(sym)
                            continue
                        updated_symbols += 1
                        for dt_idx, row in df.iterrows():
                            dt_str = pd.Timestamp(dt_idx).strftime("%Y-%m-%d")
                            rows_to_insert.append((
                                sym,
                                dt_str,
                                round(float(row["Open"]), 2),
                                round(float(row["High"]), 2),
                                round(float(row["Low"]), 2),
                                round(float(row["Close"]), 2),
                                float(row["Volume"] if not math.isnan(row["Volume"]) else 0.0),
                            ))
                    if rows_to_insert:
                        with db_cursor() as cur:
                            cur.executemany(
                                """
                                INSERT OR REPLACE INTO prices (symbol, date, open, high, low, close, volume)
                                VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                rows_to_insert,
                            )
                        updated_rows += len(rows_to_insert)
                except Exception as exc:
                    UPDATE_STATUS["last_error"] = str(exc)
                    failed.extend(chunk)
                done += len(chunk)
                UPDATE_STATUS["progress"] = done
                time.sleep(0.15)

        if initial_syms:
            _process_group(initial_syms, use_period=period_initial)
        if inc_syms:
            # Find earliest max_date among incremental symbols, pull from 7 days before it to safely catch corporate adjustments
            min_last = min(last_dates[s] for s in inc_syms)
            try:
                dt_start = (datetime.strptime(min_last, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
            except Exception:
                dt_start = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
            _process_group(inc_syms, start_date=dt_start)

        # Also fetch Nifty 50 benchmark (^NSEI) for equity curve comparison
        try:
            import yfinance as yf
            nifty_raw = yf.download("^NSEI", period=period_initial, interval="1d", auto_adjust=True, progress=False)
            ndf = _extract_ticker_df(nifty_raw, "^NSEI", single_mode=True)
            if not ndf.empty:
                nrows = [
                    ("^NSEI", pd.Timestamp(idx).strftime("%Y-%m-%d"),
                     round(float(r["Open"]), 2), round(float(r["High"]), 2),
                     round(float(r["Low"]), 2), round(float(r["Close"]), 2), float(r["Volume"]))
                    for idx, r in ndf.iterrows()
                ]
                with db_cursor() as cur:
                    cur.executemany(
                        "INSERT OR REPLACE INTO prices (symbol, date, open, high, low, close, volume) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        nrows,
                    )
        except Exception:
            pass

        UPDATE_STATUS["message"] = "Running VCP, Stage 1-4 & Market Breadth Scanner..."
        from engine.vcp_scanner import run_full_scan
        scan_summary = run_full_scan()

        UPDATE_STATUS["message"] = "Updating Forward Tests (Paper Trades)..."
        from engine.forward_tester import sync_forward_tests
        ft_summary = sync_forward_tests()

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        set_setting("last_update_at", now_str)
        set_setting("data_mode", "live")
        UPDATE_STATUS["message"] = f"Updated {updated_symbols} stocks at {now_str}"
        return {
            "status": "ok",
            "updated_symbols": updated_symbols,
            "updated_rows": updated_rows,
            "failed_count": len(failed),
            "scan": scan_summary,
            "forward_tests": ft_summary,
        }
    except Exception as exc:
        UPDATE_STATUS["last_error"] = str(exc)
        UPDATE_STATUS["message"] = f"Error: {exc}"
        return {"status": "error", "error": str(exc)}
    finally:
        UPDATE_STATUS["running"] = False


def seed_demo_market_data(days: int = 520) -> dict:
    """
    Generates realistic 2-year NSE daily OHLCV demo data (including textbook VCP bases,
    Stage 2 leaders, fresh breakouts, 9/21 EMA pullbacks, and Stage 4 laggards) so users can
    explore the full UI, backtester, and forward tester immediately even offline.
    """
    rng = np.random.default_rng(42)
    with db_cursor() as cur:
        stocks = [r["symbol"] for r in cur.execute("SELECT symbol FROM stocks WHERE is_active=1").fetchall()]

    end_date = datetime.now().date()
    dates = pd.bdate_range(end=end_date, periods=days)
    date_strs = [d.strftime("%Y-%m-%d") for d in dates]

    # Create Nifty 50 benchmark
    nifty_ret = rng.normal(0.00055, 0.0085, size=days)
    nifty_close = 21500.0 * np.exp(np.cumsum(nifty_ret))
    all_rows = []
    for i, ds in enumerate(date_strs):
        c = float(nifty_close[i])
        o = c * (1 + float(rng.normal(0, 0.003)))
        h = max(o, c) * (1 + abs(float(rng.normal(0, 0.004))))
        l = min(o, c) * (1 - abs(float(rng.normal(0, 0.004))))
        all_rows.append(("^NSEI", ds, round(o, 2), round(h, 2), round(l, 2), round(c, 2), 300000000.0))

    # Archetypes so every screen & VCP stage has crisp, realistic examples
    for idx, sym in enumerate(stocks):
        base_price = float(rng.uniform(120, 4200))
        base_vol = float(rng.uniform(300_000, 4_500_000))
        archetype = idx % 8

        # Build log-return curve
        if archetype in (0, 1, 2):  # Strong Stage 2 + textbook VCP at end
            drift = 0.0014
            vol = 0.017
            rets = rng.normal(drift, vol, size=days)
            prices = base_price * np.exp(np.cumsum(rets))
            vols = base_vol * rng.uniform(0.7, 1.5, size=days)

            # Inject an earlier VCP breakout ~160 days ago (so Backtester finds rich historical VCP trades!)
            for hist_start in (150, 290):
                if hist_start + 60 < days - 70:
                    p0 = prices[hist_start]
                    # 3 progressive contractions: -20%, -11%, -5%
                    seg = np.concatenate([
                        np.linspace(p0, p0 * 0.80, 10),
                        np.linspace(p0 * 0.80, p0 * 0.99, 10),
                        np.linspace(p0 * 0.99, p0 * 0.88, 8),
                        np.linspace(p0 * 0.88, p0 * 0.995, 7),
                        np.linspace(p0 * 0.995, p0 * 0.945, 5),
                        np.linspace(p0 * 0.945, p0 * 0.992, 4),
                    ])
                    prices[hist_start:hist_start + len(seg)] = seg
                    vols[hist_start + 30:hist_start + len(seg)] *= 0.45
                    # Breakout + rally
                    bo_idx = hist_start + len(seg)
                    rally_mult = 1.32 if (idx % 3 != 0) else 0.94  # ~66% win / 33% failed breakout for realistic backtest
                    rally = np.linspace(p0 * 1.03, p0 * rally_mult, 35)
                    end_r = min(days - 65, bo_idx + len(rally))
                    prices[bo_idx:end_r] = rally[:end_r - bo_idx]
                    vols[bo_idx] = base_vol * 2.8
                    # Stitch remaining series smoothly
                    if end_r < days:
                        scale = prices[end_r - 1] / prices[end_r]
                        prices[end_r:] *= scale

            # Inject current VCP pattern at the right edge (last 48 days)
            v_start = days - 48
            pivot = float(prices[v_start])
            c1 = np.concatenate([np.linspace(pivot, pivot * 0.80, 10), np.linspace(pivot * 0.80, pivot * 0.985, 10)])
            c2 = np.concatenate([np.linspace(pivot * 0.985, pivot * 0.89, 8), np.linspace(pivot * 0.89, pivot * 0.99, 7)])
            c3 = np.concatenate([np.linspace(pivot * 0.99, pivot * 0.952, 5), np.linspace(pivot * 0.952, pivot * 0.992, 5)])
            if archetype == 0:  # Fresh VCP Breakout today!
                tail = np.array([pivot * 0.99, pivot * 0.994, pivot * 1.045])
            elif archetype == 1:  # VCP Pivot Ready (coiling tight <2% below pivot)
                tail = np.array([pivot * 0.982, pivot * 0.988, pivot * 0.991])
            else:  # VCP Forming / Early breakout
                tail = np.array([pivot * 0.96, pivot * 0.955, pivot * 0.962])
            pattern = np.concatenate([c1, c2, c3, tail])
            prices[v_start:] = pattern[:48]
            vols[v_start + 28:days - 1] = base_vol * rng.uniform(0.32, 0.58, size=19)
            vols[days - 1] = base_vol * (2.9 if archetype == 0 else 0.45)

        elif archetype == 3:  # Stage 2 + 9/21 EMA Pullback (Kiss & Fly)
            rets = rng.normal(0.0012, 0.015, size=days)
            prices = base_price * np.exp(np.cumsum(rets))
            vols = base_vol * rng.uniform(0.7, 1.4, size=days)
            # Small orderly dip last 2 days
            prices[-3] *= 1.01
            prices[-2] *= 0.992
            prices[-1] = prices[-2] * 0.994
            vols[-1] = base_vol * 0.65

        elif archetype == 4:  # Multi-year / 52W High Breakout
            rets = rng.normal(0.0009, 0.016, size=days)
            prices = base_price * np.exp(np.cumsum(rets))
            vols = base_vol * rng.uniform(0.7, 1.3, size=days)
            mx = float(np.max(prices[:-2]))
            prices[-2] = mx * 0.992
            prices[-1] = mx * 1.038
            vols[-1] = base_vol * 2.6

        elif archetype == 5:  # Stage 1 -> Stage 2 Early Uptrend
            first_half = rng.normal(-0.0008, 0.016, size=days // 2)
            base_part = rng.normal(0.0001, 0.010, size=days // 4)
            turn_up = rng.normal(0.0022, 0.014, size=days - len(first_half) - len(base_part))
            prices = base_price * np.exp(np.cumsum(np.concatenate([first_half, base_part, turn_up])))
            vols = base_vol * rng.uniform(0.8, 1.6, size=days)

        elif archetype == 6:  # Stage 3 Choppy Top
            up = rng.normal(0.0014, 0.016, size=days - 70)
            chop = rng.normal(-0.0003, 0.024, size=70)
            prices = base_price * np.exp(np.cumsum(np.concatenate([up, chop])))
            vols = base_vol * rng.uniform(0.9, 1.8, size=days)

        else:  # Stage 4 Downtrend
            rets = rng.normal(-0.0009, 0.018, size=days)
            prices = base_price * np.exp(np.cumsum(rets))
            vols = base_vol * rng.uniform(0.7, 1.4, size=days)

        for i, ds in enumerate(date_strs):
            c = max(5.0, float(prices[i]))
            prev_c = float(prices[i - 1]) if i > 0 else c
            o = prev_c * (1 + float(rng.normal(0, 0.004)))
            spread = 0.006 if (archetype in (0, 1) and i > days - 15) else 0.012
            h = max(o, c) * (1 + abs(float(rng.normal(0, spread))))
            l = min(o, c) * (1 - abs(float(rng.normal(0, spread))))
            v = max(1000.0, float(vols[i]))
            all_rows.append((sym, ds, round(o, 2), round(h, 2), round(l, 2), round(c, 2), round(v, 0)))

    with db_cursor() as cur:
        cur.executemany(
            "INSERT OR REPLACE INTO prices (symbol, date, open, high, low, close, volume) VALUES (?, ?, ?, ?, ?, ?, ?)",
            all_rows,
        )

    from engine.vcp_scanner import run_full_scan
    scan_summary = run_full_scan()

    from engine.forward_tester import sync_forward_tests
    ft_summary = sync_forward_tests()

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    set_setting("last_update_at", f"{now_str} (Demo Seed)")
    set_setting("data_mode", "demo")
    return {"status": "ok", "mode": "demo", "scan": scan_summary, "forward_tests": ft_summary}
