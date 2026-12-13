import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "vcp_edge.db"
APP_TITLE = "VCP Edge — Local Stock Scanner & Backtest Dashboard"
APP_VERSION = "1.0.0"

# Default auto-update schedule (IST: 16:05 Mon-Fri after NSE Bhavcopy/close settles)
DEFAULT_AUTO_UPDATE_HOUR = 16
DEFAULT_AUTO_UPDATE_MINUTE = 5

ALERT_DEFINITIONS = [
    {
        "id": "upper_circuit",
        "name": "Upper circuit",
        "icon": "🟢",
        "desc": "The price hits its upper circuit limit (excludes 2% band micro-caps by default).",
    },
    {
        "id": "lower_circuit",
        "name": "Lower circuit",
        "icon": "🔴",
        "desc": "The price hits its lower circuit limit.",
    },
    {
        "id": "lc_queue_shrink",
        "name": "Lower circuit sell queue shrinking",
        "icon": "📉",
        "desc": "Sell orders stuck at lower circuit drop 80%+ from day's peak (requires broker live depth).",
    },
    {
        "id": "price_surge",
        "name": "Price surge",
        "icon": "🚀",
        "desc": "Up 11% or more on the day in a stock with a 20% price band.",
    },
    {
        "id": "price_crash",
        "name": "Price crash",
        "icon": "⚠️",
        "desc": "Down 7% or more on the day.",
    },
    {
        "id": "gap_up",
        "name": "Gap-up open",
        "icon": "🌅",
        "desc": "Opens 6% or more above the previous close (checked 09:15–09:20 IST).",
    },
    {
        "id": "block_trade",
        "name": "Block trade",
        "icon": "🧱",
        "desc": "Single candle/trade bigger than 15% of 10-day average volume, worth at least ₹30 lakh.",
    },
    {
        "id": "post_listing_high",
        "name": "Above post-listing high",
        "icon": "🆕",
        "desc": "Recently listed stock crosses its post-listing high on ≥1.5× 10-day avg volume & ≥₹50 lakh value.",
    },
    {
        "id": "ema9_retest",
        "name": "9 EMA retest",
        "icon": "〰️",
        "desc": "After 3 consecutive closes above a rising 9-day EMA, price comes back to touch it.",
    },
    {
        "id": "ema21_retest",
        "name": "21 EMA retest",
        "icon": "〰️",
        "desc": "After 3 consecutive closes above a rising 21-day EMA, price comes back to touch it.",
    },
    {
        "id": "high_52w",
        "name": "52-week high",
        "icon": "📈",
        "desc": "Price crosses its highest level of the last 52 weeks.",
    },
    {
        "id": "all_time_high",
        "name": "All-time high",
        "icon": "🏔️",
        "desc": "Price crosses its highest level in available historical data since listing.",
    },
]
