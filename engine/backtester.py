import math
import numpy as np
import pandas as pd
from database import db_cursor


def _compute_ma(series: pd.Series, ma_type: str) -> pd.Series:
    if ma_type == "STOP_ONLY" or not ma_type:
        return pd.Series(np.nan, index=series.index)
    is_ema = ma_type.upper().startswith("EMA")
    period = int("".join(ch for ch in ma_type if ch.isdigit()) or 21)
    if is_ema:
        return series.ewm(span=period, adjust=False).mean()
    return series.rolling(period, min_periods=max(5, period // 2)).mean()


def run_vcp_backtest(params: dict) -> dict:
    """
    BananaPatterns-inspired realistic portfolio backtester for VCP & Breakout screens.
    Strictly avoids look-ahead bias: breakout pivots and RS rankings are computed only
    from data known up to the previous day's close.
    """
    screen = params.get("screen", "vcp_breakout")
    start_date = params.get("start_date", "")
    end_date = params.get("end_date", "")
    entry_mode = params.get("entry_mode", "at_pivot")          # at_pivot | next_open
    stop_pct = float(params.get("stop_pct", 7.0))              # % below stop reference
    stop_ref = params.get("stop_ref", "entry")                 # entry | pivot | breakout_close
    trailing_ma = params.get("trailing_ma", "EMA21")           # STOP_ONLY | EMA9 | EMA10 | EMA20 | EMA21 | EMA50 | SMA50 | SMA150 | SMA200
    exit_timing = params.get("exit_timing", "next_open")       # next_open | same_close
    cost_pct = float(params.get("cost_pct", 0.15))             # brokerage + STT + slippage per order (%)
    initial_capital = float(params.get("initial_capital", 500000.0))
    max_positions = max(1, min(20, int(params.get("max_positions", 8))))
    sizing_mode = params.get("sizing_mode", "by_risk")         # by_risk | equal_money
    risk_per_trade_pct = float(params.get("risk_per_trade_pct", 1.5))
    max_pos_cap_pct = float(params.get("max_pos_cap_pct", 25.0))
    max_turnover_pct = float(params.get("max_turnover_pct", 10.0))
    min_rs = int(params.get("min_rs", 70))
    min_vol_mult = float(params.get("min_vol_mult", 1.4))

    with db_cursor() as cur:
        rows = cur.execute(
            "SELECT symbol, date, open, high, low, close, volume FROM prices ORDER BY symbol, date"
        ).fetchall()

    if not rows:
        return {"error": "No price data in database. Click 'Update Data Now' or load demo data first."}

    full_df = pd.DataFrame(rows, columns=["symbol", "date", "open", "high", "low", "close", "volume"])

    # Separate Nifty benchmark if present
    nifty_df = full_df[full_df["symbol"] == "^NSEI"].copy()
    eq_df = full_df[full_df["symbol"] != "^NSEI"].copy()

    if eq_df.empty:
        return {"error": "No stock price rows available."}

    all_dates = sorted(eq_df["date"].unique())
    if start_date:
        sim_dates = [d for d in all_dates if d >= start_date]
    else:
        # Leave ~120 warm-up bars so SMAs, RS, and VCP bases are valid
        sim_dates = all_dates[min(120, max(0, len(all_dates) - 60)):]
    if end_date:
        sim_dates = [d for d in sim_dates if d <= end_date]

    if len(sim_dates) < 20:
        return {"error": "Not enough historical bars in selected period (need at least 20 trading days)."}

    sim_start = sim_dates[0]
    sim_end = sim_dates[-1]

    # Precompute per-stock indicators & causal signals (strictly using t-1 for base/pivot, t for breakout)
    stock_data = {}
    ret_63_by_date = {}

    for sym, grp in eq_df.groupby("symbol", sort=False):
        if len(grp) < 90:
            continue
        grp = grp.sort_values("date").reset_index(drop=True)
        close = grp["close"]
        high = grp["high"]
        low = grp["low"]
        vol = grp["volume"]

        grp["sma50"] = close.rolling(50, min_periods=25).mean()
        grp["sma150"] = close.rolling(150, min_periods=50).mean()
        grp["sma200"] = close.rolling(200, min_periods=60).mean()
        grp["ema9"] = close.ewm(span=9, adjust=False).mean()
        grp["ema21"] = close.ewm(span=21, adjust=False).mean()
        grp["trail_ma"] = _compute_ma(close, trailing_ma)
        grp["avg_vol50"] = vol.rolling(50, min_periods=20).mean()
        grp["med_turnover"] = (close * vol).rolling(20, min_periods=10).median()

        # Prior-day rolling high/low windows (strictly shifted by 1 so zero look-ahead!)
        grp["prev_pivot_45"] = high.shift(1).rolling(45, min_periods=20).max()
        grp["prev_high_252"] = high.shift(1).rolling(252, min_periods=120).max()
        # Contraction proxies strictly up to t-1:
        # Early base range (t-45..t-16) vs tight right-edge range (t-10..t-1)
        early_hi = high.shift(15).rolling(30, min_periods=15).max()
        early_lo = low.shift(15).rolling(30, min_periods=15).min()
        early_depth = (early_hi - early_lo) / early_hi.replace(0, np.nan)

        tight_hi = high.shift(1).rolling(10, min_periods=8).max()
        tight_lo = low.shift(1).rolling(10, min_periods=8).min()
        tight_depth = (tight_hi - tight_lo) / tight_hi.replace(0, np.nan)

        prev_vol5 = vol.shift(1).rolling(5, min_periods=3).mean()
        vol_dryup = prev_vol5 / grp["avg_vol50"].shift(1).replace(0, np.nan)

        # Weighted RS proxy known at t-1
        r3 = close.shift(1) / close.shift(64) - 1.0
        r6 = close.shift(1) / close.shift(127).fillna(close.iloc[0]) - 1.0
        grp["raw_rs"] = (0.6 * r3 + 0.4 * r6).fillna(0.0)

        # Stage 2 proxy known at t-1
        stage2_prev = (
            (close.shift(1) > grp["sma50"].shift(1))
            & (grp["sma50"].shift(1) > grp["sma150"].shift(1))
            & (grp["sma150"].shift(1) >= grp["sma200"].shift(1) * 0.98)
        )

        # Signal detection on day t
        if screen == "vcp_breakout":
            pivot_col = grp["prev_pivot_45"]
            base_ok = (
                stage2_prev
                & (early_depth >= 0.08)
                & (early_depth <= 0.45)
                & (tight_depth <= 0.11)
                & (tight_depth < early_depth * 0.72)
                & (vol_dryup <= 1.05)
            )
            cross_pivot = (
                (high > pivot_col)
                & (close > pivot_col * 0.995)
                & (close.shift(1) <= pivot_col * 1.002)
                & (vol >= grp["avg_vol50"] * min_vol_mult)
            )
            grp["signal"] = base_ok & cross_pivot
            grp["sig_pivot"] = pivot_col

        elif screen == "high_52w_breakout":
            pivot_col = grp["prev_high_252"]
            grp["signal"] = (
                stage2_prev
                & (close > pivot_col)
                & (close.shift(1) <= pivot_col)
                & (vol >= grp["avg_vol50"] * min_vol_mult)
            )
            grp["sig_pivot"] = pivot_col

        elif screen == "ema21_pullback":
            above3 = (
                (close.shift(2) > grp["ema21"].shift(2))
                & (close.shift(3) > grp["ema21"].shift(3))
                & (close.shift(4) > grp["ema21"].shift(4))
            )
            rising_21 = grp["ema21"].shift(1) > grp["ema21"].shift(6)
            touched = (low <= grp["ema21"] * 1.01) & (close > grp["ema21"]) & (close > grp["open"])
            grp["signal"] = stage2_prev & above3 & rising_21 & touched
            grp["sig_pivot"] = close

        else:  # stage2_breakout (default multi-month pivot)
            pivot_col = grp["prev_pivot_45"]
            grp["signal"] = (
                stage2_prev
                & (close > pivot_col)
                & (close.shift(1) <= pivot_col)
                & (vol >= grp["avg_vol50"] * min_vol_mult)
            )
            grp["sig_pivot"] = pivot_col

        # Index by date for O(1) lookup
        grp_idx = grp.set_index("date")
        stock_data[sym] = grp_idx
        for dt_s, rs_val in zip(grp["date"], grp["raw_rs"]):
            if dt_s >= sim_start and dt_s <= sim_end:
                ret_63_by_date.setdefault(dt_s, []).append((sym, float(rs_val)))

    # Convert daily raw_rs lists into 1-99 percentile RS rank per date (strictly causal)
    rs_rank_map = {}
    for dt_s, pairs in ret_63_by_date.items():
        if not pairs:
            continue
        pairs_sorted = sorted(pairs, key=lambda x: x[1])
        n = len(pairs_sorted)
        rs_rank_map[dt_s] = {
            sym: max(1, min(99, int(round((i / max(1, n - 1)) * 98) + 1)))
            for i, (sym, _) in enumerate(pairs_sorted)
        }

    # Day-by-day realistic portfolio simulation
    cash = initial_capital
    open_positions = {}      # sym -> dict
    pending_entries = []     # entries queued for next_open mode
    pending_exits = {}       # sym -> exit_reason queued for next_open mode
    closed_trades = []
    equity_curve = []
    cost_mult_buy = 1.0 + cost_pct / 100.0
    cost_mult_sell = 1.0 - cost_pct / 100.0

    for day_i, dt_s in enumerate(sim_dates):
        # 1. Execute pending next-morning exits at today's open
        for sym in list(pending_exits.keys()):
            if sym not in open_positions or sym not in stock_data or dt_s not in stock_data[sym].index:
                continue
            bar = stock_data[sym].loc[dt_s]
            pos = open_positions.pop(sym)
            reason = pending_exits.pop(sym)
            exit_px = float(bar["open"])
            gross_proceeds = pos["qty"] * exit_px
            net_proceeds = gross_proceeds * cost_mult_sell
            cash += net_proceeds
            pnl = net_proceeds - pos["cost_basis"]
            pnl_pct = (pnl / pos["cost_basis"]) * 100.0 if pos["cost_basis"] > 0 else 0.0
            r_mult = pnl / pos["risk_inr"] if pos["risk_inr"] > 0 else 0.0
            closed_trades.append({
                "symbol": sym,
                "entry_date": pos["entry_date"],
                "exit_date": dt_s,
                "entry_price": round(pos["entry_price"], 2),
                "exit_price": round(exit_px, 2),
                "stop_loss": round(pos["stop_loss"], 2),
                "qty": pos["qty"],
                "pnl_inr": round(pnl, 2),
                "pnl_pct": round(pnl_pct, 2),
                "r_multiple": round(r_mult, 2),
                "hold_days": pos["days_held"],
                "exit_reason": reason,
                "rs_at_entry": pos["rs_at_entry"],
            })

        # 2. Execute pending next-morning entries (from yesterday's breakout if entry_mode == 'next_open')
        if pending_entries:
            # Sort by RS descending
            pending_entries.sort(key=lambda x: x["rs"], reverse=True)
            for cand in pending_entries:
                sym = cand["symbol"]
                if len(open_positions) >= max_positions or sym in open_positions:
                    continue
                if sym not in stock_data or dt_s not in stock_data[sym].index:
                    continue
                bar = stock_data[sym].loc[dt_s]
                entry_px = float(bar["open"])
                if entry_px <= 0:
                    continue
                ref_px = entry_px if stop_ref == "entry" else (cand["pivot"] if stop_ref == "pivot" else cand["bo_close"])
                stop_px = ref_px * (1.0 - stop_pct / 100.0)
                if stop_px >= entry_px:
                    continue
                _try_open_position(
                    sym, dt_s, entry_px, stop_px, cand["pivot"], cand["rs"],
                    float(bar["med_turnover"]) if not pd.isna(bar["med_turnover"]) else 1e8,
                    open_positions, stock_data, cash_ref=[cash],
                    sizing_mode=sizing_mode, risk_per_trade_pct=risk_per_trade_pct,
                    max_positions=max_positions, max_pos_cap_pct=max_pos_cap_pct,
                    max_turnover_pct=max_turnover_pct, cost_mult_buy=cost_mult_buy,
                )
                # Update local cash
                if sym in open_positions and open_positions[sym]["entry_date"] == dt_s:
                    cash -= open_positions[sym]["cost_basis"]
            pending_entries = []

        # 3. Check intraday stops & trailing MA exits on open positions
        for sym in list(open_positions.keys()):
            if sym not in stock_data or dt_s not in stock_data[sym].index:
                continue
            bar = stock_data[sym].loc[dt_s]
            pos = open_positions[sym]
            pos["days_held"] += 1
            o, h, l, c = float(bar["open"]), float(bar["high"]), float(bar["low"]), float(bar["close"])

            # Track whether price has closed above trailing MA at least once (BananaPatterns rule)
            tma = float(bar["trail_ma"]) if not pd.isna(bar["trail_ma"]) else None
            if tma and c > tma:
                pos["closed_above_tma"] = True

            # Hard stop check (handles gap-downs realistically at open!)
            if l <= pos["stop_loss"]:
                exit_px = min(o, pos["stop_loss"])
                net_proceeds = pos["qty"] * exit_px * cost_mult_sell
                cash += net_proceeds
                pnl = net_proceeds - pos["cost_basis"]
                pnl_pct = (pnl / pos["cost_basis"]) * 100.0 if pos["cost_basis"] > 0 else 0.0
                r_mult = pnl / pos["risk_inr"] if pos["risk_inr"] > 0 else 0.0
                closed_trades.append({
                    "symbol": sym,
                    "entry_date": pos["entry_date"],
                    "exit_date": dt_s,
                    "entry_price": round(pos["entry_price"], 2),
                    "exit_price": round(exit_px, 2),
                    "stop_loss": round(pos["stop_loss"], 2),
                    "qty": pos["qty"],
                    "pnl_inr": round(pnl, 2),
                    "pnl_pct": round(pnl_pct, 2),
                    "r_multiple": round(r_mult, 2),
                    "hold_days": pos["days_held"],
                    "exit_reason": "Stop Loss",
                    "rs_at_entry": pos["rs_at_entry"],
                })
                open_positions.pop(sym)
                pending_exits.pop(sym, None)
                continue

            # Trailing MA exit check
            if trailing_ma != "STOP_ONLY" and tma and pos.get("closed_above_tma") and c < tma:
                if exit_timing == "same_close":
                    exit_px = c
                    net_proceeds = pos["qty"] * exit_px * cost_mult_sell
                    cash += net_proceeds
                    pnl = net_proceeds - pos["cost_basis"]
                    pnl_pct = (pnl / pos["cost_basis"]) * 100.0 if pos["cost_basis"] > 0 else 0.0
                    r_mult = pnl / pos["risk_inr"] if pos["risk_inr"] > 0 else 0.0
                    closed_trades.append({
                        "symbol": sym,
                        "entry_date": pos["entry_date"],
                        "exit_date": dt_s,
                        "entry_price": round(pos["entry_price"], 2),
                        "exit_price": round(exit_px, 2),
                        "stop_loss": round(pos["stop_loss"], 2),
                        "qty": pos["qty"],
                        "pnl_inr": round(pnl, 2),
                        "pnl_pct": round(pnl_pct, 2),
                        "r_multiple": round(r_mult, 2),
                        "hold_days": pos["days_held"],
                        "exit_reason": f"Close < {trailing_ma}",
                        "rs_at_entry": pos["rs_at_entry"],
                    })
                    open_positions.pop(sym)
                else:
                    pending_exits[sym] = f"Close < {trailing_ma}"

        # 4. Scan today's signals & enter (if at_pivot) or queue (if next_open)
        today_rs = rs_rank_map.get(dt_s, {})
        candidates = []
        for sym, df_s in stock_data.items():
            if sym in open_positions or dt_s not in df_s.index:
                continue
            bar = df_s.loc[dt_s]
            if not bool(bar["signal"]):
                continue
            rs = today_rs.get(sym, 50)
            if rs < min_rs:
                continue
            pivot = float(bar["sig_pivot"]) if not pd.isna(bar["sig_pivot"]) else float(bar["close"])
            candidates.append({
                "symbol": sym,
                "rs": rs,
                "pivot": pivot,
                "open": float(bar["open"]),
                "close": float(bar["close"]),
                "med_turnover": float(bar["med_turnover"]) if not pd.isna(bar["med_turnover"]) else 1e8,
            })

        candidates.sort(key=lambda x: x["rs"], reverse=True)

        if entry_mode == "next_open":
            for cand in candidates:
                pending_entries.append({
                    "symbol": cand["symbol"],
                    "rs": cand["rs"],
                    "pivot": cand["pivot"],
                    "bo_close": cand["close"],
                })
        else:
            for cand in candidates:
                if len(open_positions) >= max_positions:
                    break
                sym = cand["symbol"]
                entry_px = max(cand["pivot"], cand["open"])  # Realistic fill at pivot or gap open
                ref_px = entry_px if stop_ref == "entry" else (cand["pivot"] if stop_ref == "pivot" else cand["close"])
                stop_px = ref_px * (1.0 - stop_pct / 100.0)
                if stop_px >= entry_px or entry_px <= 0:
                    continue
                # Compute current total equity for sizing
                equity_now = cash + sum(
                    p["qty"] * float(stock_data[s].loc[dt_s]["close"])
                    if dt_s in stock_data[s].index else p["qty"] * p["entry_price"]
                    for s, p in open_positions.items()
                )
                pos_obj = _size_position(
                    sym, dt_s, entry_px, stop_px, cand["pivot"], cand["rs"],
                    cand["med_turnover"], equity_now, cash,
                    sizing_mode, risk_per_trade_pct, max_positions,
                    max_pos_cap_pct, max_turnover_pct, cost_mult_buy
                )
                if pos_obj:
                    open_positions[sym] = pos_obj
                    cash -= pos_obj["cost_basis"]

        # 5. Mark-to-market daily equity
        holdings_val = 0.0
        for s, p in open_positions.items():
            if dt_s in stock_data[s].index:
                px = float(stock_data[s].loc[dt_s]["close"])
                p["last_price"] = px
            else:
                px = p.get("last_price", p["entry_price"])
            holdings_val += p["qty"] * px
        total_eq = cash + holdings_val
        equity_curve.append({"date": dt_s, "equity": round(total_eq, 2), "open_positions": len(open_positions)})

    # Value remaining open positions at final close (BananaPatterns convention)
    final_date = sim_dates[-1]
    for sym, pos in open_positions.items():
        exit_px = pos.get("last_price", pos["entry_price"])
        net_proceeds = pos["qty"] * exit_px * cost_mult_sell
        pnl = net_proceeds - pos["cost_basis"]
        pnl_pct = (pnl / pos["cost_basis"]) * 100.0 if pos["cost_basis"] > 0 else 0.0
        r_mult = pnl / pos["risk_inr"] if pos["risk_inr"] > 0 else 0.0
        closed_trades.append({
            "symbol": sym,
            "entry_date": pos["entry_date"],
            "exit_date": final_date,
            "entry_price": round(pos["entry_price"], 2),
            "exit_price": round(exit_px, 2),
            "stop_loss": round(pos["stop_loss"], 2),
            "qty": pos["qty"],
            "pnl_inr": round(pnl, 2),
            "pnl_pct": round(pnl_pct, 2),
            "r_multiple": round(r_mult, 2),
            "hold_days": pos["days_held"],
            "exit_reason": "Open (MTM)",
            "rs_at_entry": pos["rs_at_entry"],
        })

    # Attach normalized Nifty benchmark to equity curve
    nifty_map = {}
    if not nifty_df.empty:
        nifty_df = nifty_df.sort_values("date")
        n_sub = nifty_df[(nifty_df["date"] >= sim_start) & (nifty_df["date"] <= sim_end)]
        if not n_sub.empty:
            n0 = float(n_sub["close"].iloc[0])
            for _, nr in n_sub.iterrows():
                nifty_map[nr["date"]] = round(initial_capital * (float(nr["close"]) / n0), 2)

    peak = initial_capital
    max_dd = 0.0
    last_nifty = initial_capital
    for pt in equity_curve:
        eq = pt["equity"]
        peak = max(peak, eq)
        dd = ((eq - peak) / peak) * 100.0 if peak > 0 else 0.0
        pt["drawdown_pct"] = round(dd, 2)
        max_dd = min(max_dd, dd)
        if pt["date"] in nifty_map:
            last_nifty = nifty_map[pt["date"]]
        pt["benchmark"] = last_nifty

    final_eq = equity_curve[-1]["equity"] if equity_curve else initial_capital
    total_ret_pct = ((final_eq - initial_capital) / initial_capital) * 100.0
    years = max(0.08, len(sim_dates) / 252.0)
    cagr = (((final_eq / initial_capital) ** (1.0 / years)) - 1.0) * 100.0 if final_eq > 0 else -100.0

    wins = [t for t in closed_trades if t["pnl_inr"] > 0]
    losses = [t for t in closed_trades if t["pnl_inr"] <= 0]
    win_rate = (len(wins) / len(closed_trades)) * 100.0 if closed_trades else 0.0
    gross_win = sum(t["pnl_inr"] for t in wins)
    gross_loss = abs(sum(t["pnl_inr"] for t in losses))
    profit_factor = (gross_win / gross_loss) if gross_loss > 0 else (99.0 if gross_win > 0 else 0.0)
    avg_win_pct = float(np.mean([t["pnl_pct"] for t in wins])) if wins else 0.0
    avg_loss_pct = float(np.mean([t["pnl_pct"] for t in losses])) if losses else 0.0
    expectancy_r = float(np.mean([t["r_multiple"] for t in closed_trades])) if closed_trades else 0.0
    avg_hold = float(np.mean([t["hold_days"] for t in closed_trades])) if closed_trades else 0.0

    return {
        "period": {"start": sim_start, "end": sim_end, "trading_days": len(sim_dates)},
        "summary": {
            "initial_capital": round(initial_capital, 2),
            "final_equity": round(final_eq, 2),
            "net_profit": round(final_eq - initial_capital, 2),
            "total_return_pct": round(total_ret_pct, 2),
            "cagr_pct": round(cagr, 2),
            "max_drawdown_pct": round(max_dd, 2),
            "total_trades": len(closed_trades),
            "win_rate_pct": round(win_rate, 1),
            "profit_factor": round(profit_factor, 2),
            "expectancy_r": round(expectancy_r, 2),
            "avg_win_pct": round(avg_win_pct, 2),
            "avg_loss_pct": round(avg_loss_pct, 2),
            "avg_hold_days": round(avg_hold, 1),
        },
        "equity_curve": equity_curve,
        "trades": sorted(closed_trades, key=lambda x: x["entry_date"], reverse=True),
    }


def _size_position(sym, dt_s, entry_px, stop_px, pivot, rs, med_turnover,
                   equity_now, cash, sizing_mode, risk_per_trade_pct,
                   max_positions, max_pos_cap_pct, max_turnover_pct, cost_mult_buy):
    risk_per_share = entry_px - stop_px
    if risk_per_share <= 0:
        return None
    if sizing_mode == "by_risk":
        risk_budget = equity_now * (risk_per_trade_pct / 100.0)
        target_val = (risk_budget / risk_per_share) * entry_px
    else:
        target_val = equity_now / max_positions

    cap_val = equity_now * (max_pos_cap_pct / 100.0)
    liq_val = med_turnover * (max_turnover_pct / 100.0) if med_turnover > 0 else cap_val
    max_affordable = cash / cost_mult_buy
    alloc = min(target_val, cap_val, liq_val, max_affordable)
    qty = int(math.floor(alloc / entry_px))
    if qty <= 0:
        return None
    cost_basis = qty * entry_px * cost_mult_buy
    return {
        "symbol": sym,
        "entry_date": dt_s,
        "entry_price": entry_px,
        "stop_loss": stop_px,
        "pivot": pivot,
        "qty": qty,
        "cost_basis": cost_basis,
        "risk_inr": qty * risk_per_share,
        "rs_at_entry": rs,
        "days_held": 0,
        "closed_above_tma": False,
        "last_price": entry_px,
    }


def _try_open_position(sym, dt_s, entry_px, stop_px, pivot, rs, med_turnover,
                       open_positions, stock_data, cash_ref, **kwargs):
    cash = cash_ref[0]
    equity_now = cash + sum(
        p["qty"] * float(stock_data[s].loc[dt_s]["close"])
        if dt_s in stock_data[s].index else p["qty"] * p["entry_price"]
        for s, p in open_positions.items()
    )
    pos = _size_position(
        sym, dt_s, entry_px, stop_px, pivot, rs, med_turnover,
        equity_now, cash,
        kwargs["sizing_mode"], kwargs["risk_per_trade_pct"],
        kwargs["max_positions"], kwargs["max_pos_cap_pct"],
        kwargs["max_turnover_pct"], kwargs["cost_mult_buy"],
    )
    if pos:
        open_positions[sym] = pos
