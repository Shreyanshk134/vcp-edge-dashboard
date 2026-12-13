# VCP Edge — Local NSE Stock Scanner, VCP Backtester & Forward-Test Dashboard

![Python](https://img.shields.io/badge/Python-3.11%2B-0f5c41?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Local_Server-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/Database-SQLite_Local-003B57?logo=sqlite&logoColor=white)
![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)

A 100% local, zero-subscription web dashboard running on your PC (`http://127.0.0.1:8000`) for NSE swing & positional traders. It combines a clean **NovaWealth-style screener UI** with **BananaPatterns-inspired VCP detection, Weinstein/Minervini Stage 1–4 analysis, causal portfolio backtesting, automated forward testing, and 12 real-time Telegram alerts**.

---

## Core Modules

| Module | What It Does |
| --- | --- |
| **Stock Scanner & VCP Pipeline** | Scans NSE equities for **VCP contractions** (`T1 > T2 > T3`), pivot ceiling, distance to pivot, **ATR5/ATR50 calmness**, volume dry-up, 0–100 VCP Score, **Stage 1–4** + 7-point Minervini Trend Template, IBD-style **RS 1–99** rank, and 19 ready-made screens across Trend, Breakouts, Bases, and 9/21 EMA Pullbacks. |
| **Interactive Charts & Risk Calc** | TradingView Lightweight Charts (9/21 EMA, 50/200 SMA, volume, dashed VCP Pivot line), 12-chart side-by-side **Chart Grid**, **Sectors & Industries RS**, and a built-in **Position Size & Risk Calculator** (2R/3R targets). |
| **VCP Backtest (Zero Look-Ahead)** | Realistic portfolio replay with configurable entry (*At Pivot* or *Next Open*), initial stop (*Entry / Pivot / Breakout Close*), trailing exit (*9/10/20/21/50/150 EMA/SMA*), brokerage + slippage %, risk-based or equal sizing, position caps, liquidity caps, and Equity Curve vs. Nifty 50. |
| **Automated Forward Test** | Auto-enrolls fresh Stage 2 VCP breakouts on every daily sync (or manually from any chart), tracks live MTM P&L, R-multiple, MFE/MAE, and auto-closes on Stop-Loss or Trailing EMA breach. |
| **Trade Journal** | Drag-and-drop **Zerodha Kite / Fyers / Upstox / Generic CSV** tradebook import with FIFO buy–sell matching, manual logging, and Setup/Emotion/Mistake tagging. |
| **My Alerts (12 Telegram Alerts)** | Upper/Lower Circuit, LC Sell Queue Shrinking, Price Surge (≥11%), Price Crash (≤-7%), Gap-Up (≥6%), Block Trade, Post-Listing High, 9 & 21 EMA Retests, 52W High, and All-Time High — with Telegram Bot push & optional **Fyers API v3** live quotes. |
| **Market Trackers** | Local SQLite trackers for **Upcoming Lock-ins**, **Upcoming IPOs & DRHP Pipeline**, and **ESM Radar**. |

---

## Quick Start

### Windows (One-Click)
1. Clone or download this repository.
2. Double-click **`run_windows.bat`** (or run manually in PowerShell):
   ```powershell
   python -m venv venv
   venv\Scripts\activate
   pip install -r requirements.txt
   python app.py
   ```
3. Your browser opens automatically at **`http://127.0.0.1:8000`**.

### macOS / Linux
```bash
chmod +x run_mac_linux.sh
./run_mac_linux.sh
```

### First Boot & Daily Updates
- On first launch, sample data is seeded so you can explore every screen, chart, and backtest immediately.
- Click **`🔄 Update Data Now`** in the top bar to download **3 years of real NSE daily OHLCV** into `data/vcp_edge.db` (subsequent daily updates fetch only missing days in ~10–15 seconds).
- Click **`⏰ Auto: 16:05 IST`** to customize the weekday automatic EOD sync.
- Click **`🌐 Sync 400+ NSE List`** in the Scanner header to pull NSE's official `EQUITY_L.csv` symbols.

---

## Project Structure

```text
vcp-edge-dashboard/
├── app.py                   # FastAPI server, REST API & APScheduler jobs
├── config.py                # Paths & 12 alert rule definitions
├── database.py              # SQLite WAL schema & settings store
├── requirements.txt         # Python dependencies
├── run_windows.bat          # Windows launcher
├── run_mac_linux.sh         # macOS / Linux launcher
├── upload_to_github.bat     # Helper script to push this folder to GitHub
├── engine/
│   ├── universe.py          # Starter NSE universe + NSE EQUITY_L.csv sync
│   ├── data_fetcher.py      # Incremental yfinance downloader & demo seeder
│   ├── vcp_scanner.py       # VCP detector, Stage 1-4, RS 1-99 & 19 screens
│   ├── backtester.py        # Causal portfolio backtester
│   ├── forward_tester.py    # Automated paper-trade tracker
│   ├── alerts_engine.py     # 12 Telegram alert evaluators + Fyers hook
│   └── trade_journal.py     # FIFO broker CSV importer & analytics
├── static/
│   ├── index.html           # Single-page dashboard UI
│   ├── style.css            # Light & Dark responsive theme
│   ├── app.js               # Frontend state, tables & Lightweight Charts
│   └── manifest.json        # PWA manifest
└── tests/
    └── test_smoke.py        # Offline unit & smoke test suite
```

---

## Security & Privacy

- All data, tradebooks, Telegram Bot Tokens, and Fyers API tokens are stored **only locally** inside `data/vcp_edge.db`.
- `data/`, `*.db`, `.env`, and `*.csv` are listed in `.gitignore` so personal credentials and trade history are never committed to GitHub.

---

## Running Tests

```bash
python -m unittest discover -s tests -v
```

---

## Disclaimer

This software is intended strictly for personal research, technical analysis, and educational backtesting. It is **not** SEBI-registered investment advice. Historical backtest results do not guarantee future performance.
