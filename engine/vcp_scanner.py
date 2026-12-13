import json
import numpy as np
import pandas as pd
from database import db_cursor


def detect_vcp_pattern(df: pd.DataFrame) -> dict:
    """
    Quantitative Volatility Contraction Pattern (VCP) detector inspired by
    Mark Minervini & BananaPatterns.

    Looks over the recent 15..85 trading days for a base with:
    1. Clear resistance ceiling (pivot)
    2. 2 to 4 progressive contractions (each pullback shallower than the previous)
    3. Volatility compression (ATR5% / ATR50% < 0.85)
    4. Volume dry-up near the right edge of the base
    5. Classifies VCP stage: Breakout, Pivot Ready, Forming, Climbing, or None
    """
    empty = {
        "vcp_detected": 0,
        "vcp_stage": "None",
        "vcp_score": 0,
        "vcp_contractions": 0,
        "vcp_depths": [],
        "vcp_pivot": None,
        "vcp_pct_to_pivot": None,
        "vcp_atr_ratio": 1.0,
        "vcp_vol_dryup": 1.0,
        "vcp_base_days": 0,
    }
    if len(df) < 80:
        return empty

    close = df["close"].values
    high = df["high"].values
    low = df["low"].values
    vol = df["volume"].values

    # ATR% compression ratio (BananaPatterns Idea 03: ATR% 5d / ATR% 50d)
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum(high - low, np.maximum(np.abs(high - prev_close), np.abs(low - prev_close)))
    atr_pct = tr / np.where(close > 0, close, 1.0)
    atr5 = float(np.mean(atr_pct[-5:]))
    atr50 = float(np.mean(atr_pct[-50:])) if len(atr_pct) >= 50 else atr5
    atr_ratio = round(atr5 / atr50, 2) if atr50 > 0 else 1.0

    # Volume dry-up ratio (last 5 days excl breakout day vs 50d avg)
    avg_vol_50 = float(np.mean(vol[-50:])) if len(vol) >= 50 else float(np.mean(vol))
    avg_vol_5_pre = float(np.mean(vol[-6:-1])) if len(vol) >= 6 else float(np.mean(vol[-5:]))
    vol_dryup = round(avg_vol_5_pre / avg_vol_50, 2) if avg_vol_50 > 0 else 1.0

    # Examine base window (excluding today's potential breakout bar when locating the base ceiling)
    win = df.iloc[-75:-1].copy() if len(df) >= 76 else df.iloc[:-1].copy()
    if len(win) < 20:
        return empty

    w_high = win["high"].values
    w_low = win["low"].values
    w_close = win["close"].values

    # Find base start at the highest peak in the first 75% of the window
    peak_idx = int(np.argmax(w_high[:-8])) if len(w_high) > 15 else int(np.argmax(w_high))
    base_len = len(w_high) - peak_idx
    if base_len < 15:
        # Try looking back 60 bars explicitly
        peak_idx = max(0, len(w_high) - 50)
        base_len = len(w_high) - peak_idx

    sub_h = w_high[peak_idx:]
    sub_l = w_low[peak_idx:]
    sub_c = w_close[peak_idx:]
    pivot = float(np.max(sub_h))
    if pivot <= 0:
        return empty

    # Partition the base into 3 progressive thirds (or swing troughs) to measure depth contraction
    n = len(sub_h)
    if n < 15:
        return empty

    # Measure contraction depths across progressive segments (T1, T2, T3)
    s1_end = max(5, int(n * 0.42))
    s2_end = max(s1_end + 4, int(n * 0.74))
    segs = [
        (sub_h[:s1_end], sub_l[:s1_end]),
        (sub_h[s1_end:s2_end], sub_l[s1_end:s2_end]),
        (sub_h[s2_end:], sub_l[s2_end:]),
    ]
    depths = []
    for sh, sl in segs:
        if len(sh) == 0:
            continue
        seg_hi = float(np.max(sh))
        seg_lo = float(np.min(sl))
        # Depth relative to pivot/segment high
        ref_hi = max(seg_hi, pivot * 0.95)
        d = round(((ref_hi - seg_lo) / ref_hi) * 100.0, 1)
        depths.append(max(0.5, d))

    if len(depths) < 2:
        return empty

    # Validate progressive contraction: T1 > T2 (and ideally T2 > T3), T1 not a deep crash (>45%), final contraction tight (<13%)
    d1 = depths[0]
    d_last = depths[-1]
    contracting_2 = (len(depths) >= 2 and d1 > depths[1] * 1.12)
    contracting_3 = (len(depths) == 3 and depths[1] > depths[2] * 1.10)

    is_progressive = False
    contraction_count = 0
    if len(depths) == 3 and contracting_2 and contracting_3:
        is_progressive = True
        contraction_count = 3
    elif len(depths) >= 2 and d1 > d_last * 1.25 and d_last <= 11.0:
        is_progressive = True
        contraction_count = 2

    if not is_progressive or d1 > 45.0 or d1 < 7.0 or d_last > 12.5:
        return empty

    curr_close = float(close[-1])
    curr_vol = float(vol[-1])
    vol_ratio_today = curr_vol / avg_vol_50 if avg_vol_50 > 0 else 1.0
    pct_to_pivot = round(((curr_close - pivot) / pivot) * 100.0, 2)

    # Check if stock already broke out in last 3..12 days and is climbing
    recent_breakout = False
    if len(close) >= 12:
        prev_10_max = float(np.max(close[-12:-2]))
        if curr_close > pivot * 1.03 and prev_10_max > pivot:
            recent_breakout = True

    # Classify VCP Lifecycle Stage (BananaPatterns style)
    if curr_close >= pivot * 0.998 and (vol_ratio_today >= 1.4 or pct_to_pivot >= 1.0) and pct_to_pivot <= 9.0:
        vcp_stage = "Breakout"
    elif recent_breakout and pct_to_pivot > 2.0 and pct_to_pivot <= 18.0:
        vcp_stage = "Climbing"
    elif -3.5 <= pct_to_pivot < 0.0 and d_last <= 9.0:
        vcp_stage = "Pivot Ready"
    elif -11.0 <= pct_to_pivot < -3.5:
        vcp_stage = "Forming"
    else:
        return empty

    # Compute VCP Quality Score (0-100)
    score = 45
    if contraction_count >= 3:
        score += 18
    elif contraction_count == 2:
        score += 10
    if d_last <= 6.0:
        score += 15
    elif d_last <= 9.0:
        score += 8
    if atr_ratio <= 0.70:
        score += 10
    elif atr_ratio <= 0.90:
        score += 5
    if vol_dryup <= 0.65:
        score += 12
    elif vol_dryup <= 0.85:
        score += 6
    if vcp_stage in ("Breakout", "Pivot Ready"):
        score += 5

    return {
        "vcp_detected": 1,
        "vcp_stage": vcp_stage,
        "vcp_score": min(100, int(score)),
        "vcp_contractions": contraction_count,
        "vcp_depths": depths,
        "vcp_pivot": round(pivot, 2),
        "vcp_pct_to_pivot": pct_to_pivot,
        "vcp_atr_ratio": atr_ratio,
        "vcp_vol_dryup": vol_dryup,
        "vcp_base_days": int(base_len),
    }


def classify_stage(close: float, sma50: float, sma150: float, sma200: float,
                   sma200_20d_ago: float, sma150_20d_ago: float,
                   high_52w: float, low_52w: float, rs_rating: int) -> tuple[int, str, int, dict]:
    """
    Minervini 7-Check Trend Template + Weinstein Stage 1 / 2 / 3 / 4 classifier.
    """
    checks = {
        "price_above_150_200": bool(close > sma150 and close > sma200),
        "sma150_above_200": bool(sma150 > sma200),
        "sma200_rising": bool(sma200 > sma200_20d_ago),
        "sma50_above_150_200": bool(sma50 > sma150 and sma50 > sma200),
        "price_above_50": bool(close > sma50),
        "above_52w_low_25pct": bool(low_52w > 0 and close >= low_52w * 1.25),
        "within_52w_high_25pct": bool(high_52w > 0 and close >= high_52w * 0.75),
    }
    passed = sum(1 for v in checks.values() if v)
    checks["rs_above_70"] = bool(rs_rating >= 70)

    if passed >= 6 and close > sma50 and sma50 > sma150 > sma200:
        return 2, "Stage 2 (Uptrend)", passed, checks
    if close < sma50 and sma50 < sma150 and close < sma200 and sma200 <= sma200_20d_ago:
        return 4, "Stage 4 (Downtrend)", passed, checks
    if close > sma150 and sma150 >= sma150_20d_ago * 0.995 and close > sma50:
        return 1, "Stage 1→2 (Early Uptrend)", passed, checks
    if close < sma50 and close > sma200 * 0.95 and sma200 >= sma200_20d_ago * 0.99:
        return 3, "Stage 3 (Distribution)", passed, checks
    if close >= sma200 * 0.92:
        return 1, "Stage 1 (Basing)", passed, checks
    return 4, "Stage 4 (Downtrend)", passed, checks


def run_full_scan() -> dict:
    """
    Computes all technical indicators, IBD RS 1-99 percentile ratings, Weinstein/Minervini Stages,
    VCP patterns, and all NovaWealth + BananaPatterns screens across every stock in SQLite.
    """
    with db_cursor() as cur:
        prev_vcp_map = dict(
            cur.execute("SELECT symbol, vcp_stage FROM scan_results").fetchall()
        )
        stock_rows = cur.execute("SELECT symbol, listing_date FROM stocks WHERE is_active=1").fetchall()
        symbols = [r["symbol"] for r in stock_rows]
        listing_map = {r["symbol"]: r["listing_date"] for r in stock_rows}

    if not symbols:
        return {"scanned": 0, "vcp_count": 0}

    # Load all price data efficiently in one query
    with db_cursor() as cur:
        price_rows = cur.execute(
            "SELECT symbol, date, open, high, low, close, volume FROM prices WHERE symbol != '^NSEI' ORDER BY symbol, date"
        ).fetchall()

    if not price_rows:
        return {"scanned": 0, "vcp_count": 0}

    all_df = pd.DataFrame(price_rows, columns=["symbol", "date", "open", "high", "low", "close", "volume"])

    # Pass 1: Compute raw metrics & weighted RS score per stock
    metrics = []
    for sym, grp in all_df.groupby("symbol", sort=False):
        if len(grp) < 60:
            continue
        grp = grp.reset_index(drop=True)
        close = grp["close"]
        high = grp["high"]
        low = grp["low"]
        vol = grp["volume"]

        c_now = float(close.iloc[-1])
        c_prev = float(close.iloc[-2]) if len(close) >= 2 else c_now
        chg_pct = round(((c_now - c_prev) / c_prev) * 100.0, 2) if c_prev > 0 else 0.0

        def _ret(n):
            if len(close) > n and close.iloc[-1 - n] > 0:
                return ((c_now / float(close.iloc[-1 - n])) - 1.0) * 100.0
            return ((c_now / float(close.iloc[0])) - 1.0) * 100.0

        r1w = round(_ret(5), 2)
        r1m = round(_ret(21), 2)
        r3m = round(_ret(63), 2)
        r6m = round(_ret(126), 2)
        r9m = round(_ret(189), 2)
        r12m = round(_ret(252), 2)
        raw_rs = 0.40 * r3m + 0.20 * r6m + 0.20 * r9m + 0.20 * r12m

        ema9_s = close.ewm(span=9, adjust=False).mean()
        ema10_s = close.ewm(span=10, adjust=False).mean()
        ema20_s = close.ewm(span=20, adjust=False).mean()
        ema21_s = close.ewm(span=21, adjust=False).mean()
        sma50_s = close.rolling(50, min_periods=20).mean()
        sma150_s = close.rolling(150, min_periods=50).mean()
        sma200_s = close.rolling(200, min_periods=50).mean()

        ema9 = float(ema9_s.iloc[-1])
        ema10 = float(ema10_s.iloc[-1])
        ema20 = float(ema20_s.iloc[-1])
        ema21 = float(ema21_s.iloc[-1])
        sma50 = float(sma50_s.iloc[-1])
        sma150 = float(sma150_s.iloc[-1])
        sma200 = float(sma200_s.iloc[-1])

        sma200_20d = float(sma200_s.iloc[-21]) if len(sma200_s) > 21 and not pd.isna(sma200_s.iloc[-21]) else sma200
        sma150_20d = float(sma150_s.iloc[-21]) if len(sma150_s) > 21 and not pd.isna(sma150_s.iloc[-21]) else sma150

        w252 = grp.iloc[-252:]
        high_52w = float(w252["high"].max())
        low_52w = float(w252["low"].min())
        pct_from_52w = round(((c_now - high_52w) / high_52w) * 100.0, 2) if high_52w > 0 else 0.0

        prev_3y_high = float(high.iloc[:-1].max()) if len(high) > 260 else high_52w
        vol_now = float(vol.iloc[-1])
        avg_vol_50 = float(vol.iloc[-50:].mean()) if len(vol) >= 50 else float(vol.mean())
        vol_ratio = round(vol_now / avg_vol_50, 2) if avg_vol_50 > 0 else 1.0

        # Median daily turnover over last 20 sessions (₹ Crores)
        turnover_20 = (close.iloc[-20:] * vol.iloc[-20:]).median()
        turnover_cr = round(float(turnover_20) / 1e7, 2)

        # VCP detection
        vcp = detect_vcp_pattern(grp)

        # Pullback checks: 3 closes above rising EMA then touch
        def _kiss_ema(ema_s):
            if len(grp) < 6:
                return False
            rising = float(ema_s.iloc[-1]) > float(ema_s.iloc[-5])
            above_3 = all(float(close.iloc[-k]) > float(ema_s.iloc[-k]) for k in (2, 3, 4))
            touched = float(low.iloc[-1]) <= float(ema_s.iloc[-1]) * 1.012 and c_now >= float(ema_s.iloc[-1]) * 0.985
            return bool(rising and above_3 and touched)

        kiss_9 = _kiss_ema(ema9_s)
        kiss_21 = _kiss_ema(ema21_s)
        ema10_cross_20 = bool(
            len(ema10_s) >= 3
            and float(ema10_s.iloc[-1]) > float(ema20_s.iloc[-1])
            and float(ema10_s.iloc[-2]) <= float(ema20_s.iloc[-2])
        )
        # Tight base: 10-day high-low range <= 8%
        h10 = float(high.iloc[-10:].max())
        l10 = float(low.iloc[-10:].min())
        tight_base = bool(l10 > 0 and ((h10 - l10) / l10) * 100.0 <= 8.5 and c_now > sma50)

        # PEAD / Episodic Pivot: big gap/move >= 7% in last 5 sessions on >= 2x vol
        pead = False
        if len(grp) >= 6:
            rec = grp.iloc[-5:]
            for idx_r in range(len(rec)):
                pos = len(grp) - 5 + idx_r
                pc = float(close.iloc[pos - 1])
                rc = float(close.iloc[pos])
                rv = float(vol.iloc[pos])
                if pc > 0 and ((rc - pc) / pc) * 100.0 >= 7.0 and rv >= avg_vol_50 * 2.0:
                    pead = True
                    break

        metrics.append({
            "symbol": sym,
            "as_of_date": str(grp["date"].iloc[-1]),
            "close": round(c_now, 2),
            "prev_close": round(c_prev, 2),
            "change_pct": chg_pct,
            "volume": vol_now,
            "avg_vol_50": round(avg_vol_50, 0),
            "vol_ratio": vol_ratio,
            "turnover_cr": turnover_cr,
            "raw_rs": raw_rs,
            "ret_1w": r1w,
            "ret_1m": r1m,
            "ret_3m": r3m,
            "ret_6m": r6m,
            "ret_12m": r12m,
            "ema9": round(ema9, 2),
            "ema21": round(ema21, 2),
            "sma50": round(sma50, 2),
            "sma150": round(sma150, 2),
            "sma200": round(sma200, 2),
            "sma200_20d": sma200_20d,
            "sma150_20d": sma150_20d,
            "high_52w": round(high_52w, 2),
            "low_52w": round(low_52w, 2),
            "pct_from_52w_high": pct_from_52w,
            "prev_3y_high": prev_3y_high,
            "vcp": vcp,
            "kiss_9": kiss_9,
            "kiss_21": kiss_21,
            "ema10_cross_20": ema10_cross_20,
            "tight_base": tight_base,
            "pead": pead,
            "total_bars": len(grp),
        })

    if not metrics:
        return {"scanned": 0, "vcp_count": 0}

    # Pass 2: Percentile RS rating (1-99)
    raw_arr = np.array([m["raw_rs"] for m in metrics])
    ranks = pd.Series(raw_arr).rank(pct=True).values
    vcp_count = 0
    rows_to_save = []

    for m, pct_rank in zip(metrics, ranks):
        rs = max(1, min(99, int(round(pct_rank * 98) + 1)))
        stage, stage_label, s2_checks, s2_details = classify_stage(
            m["close"], m["sma50"], m["sma150"], m["sma200"],
            m["sma200_20d"], m["sma150_20d"], m["high_52w"], m["low_52w"], rs
        )

        vcp = m["vcp"]
        if vcp["vcp_detected"]:
            vcp_count += 1

        # Build screen membership tags (NovaWealth + BananaPatterns)
        screens = []
        # TREND
        if s2_checks >= 6:
            screens.append("stage2_trend")
        if m["close"] > m["ema9"] > m["ema21"] > m["sma50"] > m["sma150"] > m["sma200"]:
            screens.append("emas_stacked")
        if stage == 1 and "Early" in stage_label:
            screens.append("early_uptrend")
        if rs >= 80 and m["close"] > m["sma50"]:
            screens.append("rs_leaders")
        if m["ema10_cross_20"]:
            screens.append("ema10_cross_20")

        # BREAKOUTS
        if m["pct_from_52w_high"] >= -5.0:
            screens.append("near_52w_high")
        if m["pct_from_52w_high"] >= -1.0 and m["vol_ratio"] >= 1.5 and m["change_pct"] > 0:
            screens.append("high_52w_vol")
        if m["close"] >= m["prev_3y_high"] * 0.99 and m["total_bars"] >= 260:
            screens.append("multi_year_breakout")
        if m["vol_ratio"] >= 2.0 and m["change_pct"] >= 2.0:
            screens.append("volume_expansion")
        if vcp["vcp_detected"] and vcp["vcp_pct_to_pivot"] is not None and -4.0 <= vcp["vcp_pct_to_pivot"] <= 3.0:
            screens.append("strong_near_pivot")
        if m["pead"]:
            screens.append("results_drift")

        # BASES
        if vcp["vcp_detected"]:
            screens.append("vcp_all")
            if vcp["vcp_stage"] == "Breakout":
                screens.append("vcp_breakout")
            elif vcp["vcp_stage"] == "Pivot Ready":
                screens.append("vcp_pivot_ready")
            elif vcp["vcp_stage"] == "Forming":
                screens.append("vcp_forming")
            elif vcp["vcp_stage"] == "Climbing":
                screens.append("vcp_climbing")
        if m["tight_base"]:
            screens.append("tight_base")
        if m["total_bars"] < 240 and m["close"] > m["sma50"]:
            screens.append("ipo_base")

        # PULLBACKS
        if m["kiss_9"]:
            screens.append("kiss_9ema")
        if m["kiss_21"]:
            screens.append("kiss_21ema")
        if rs >= 80 and m["close"] > m["sma50"] and m["change_pct"] < 0 and m["vol_ratio"] < 0.85:
            screens.append("leader_dipped")

        prev_vcp_stage = prev_vcp_map.get(m["symbol"], "None")

        rows_to_save.append((
            m["symbol"], m["as_of_date"], m["close"], m["prev_close"], m["change_pct"],
            m["volume"], m["avg_vol_50"], m["vol_ratio"], m["turnover_cr"], rs,
            m["ret_1w"], m["ret_1m"], m["ret_3m"], m["ret_6m"], m["ret_12m"],
            m["ema9"], m["ema21"], m["sma50"], m["sma150"], m["sma200"],
            m["high_52w"], m["low_52w"], m["pct_from_52w_high"],
            stage, stage_label, s2_checks, json.dumps(s2_details),
            vcp["vcp_detected"], vcp["vcp_stage"], vcp["vcp_score"], vcp["vcp_contractions"],
            json.dumps(vcp["vcp_depths"]), vcp["vcp_pivot"], vcp["vcp_pct_to_pivot"],
            vcp["vcp_atr_ratio"], vcp["vcp_vol_dryup"], vcp["vcp_base_days"],
            json.dumps(screens), prev_vcp_stage,
        ))

    with db_cursor() as cur:
        cur.executemany(
            """
            INSERT OR REPLACE INTO scan_results (
                symbol, as_of_date, close, prev_close, change_pct,
                volume, avg_vol_50, vol_ratio, turnover_cr, rs_rating,
                ret_1w, ret_1m, ret_3m, ret_6m, ret_12m,
                ema9, ema21, sma50, sma150, sma200,
                high_52w, low_52w, pct_from_52w_high,
                stage, stage_label, stage2_checks, stage2_details_json,
                vcp_detected, vcp_stage, vcp_score, vcp_contractions,
                vcp_depths_json, vcp_pivot, vcp_pct_to_pivot,
                vcp_atr_ratio, vcp_vol_dryup, vcp_base_days,
                screens_json, prev_vcp_stage
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            rows_to_save,
        )

    return {"scanned": len(rows_to_save), "vcp_count": vcp_count}
