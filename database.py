import sqlite3
import json
from contextlib import contextmanager
from config import DB_PATH


def get_connection():
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_cursor():
    conn = get_connection()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with db_cursor() as cur:
        cur.executescript("""
        CREATE TABLE IF NOT EXISTS stocks (
            symbol TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            sector TEXT DEFAULT 'Other',
            industry TEXT DEFAULT 'Other',
            segment TEXT DEFAULT 'Mainboard',
            price_band REAL DEFAULT 20.0,
            listing_date TEXT,
            is_active INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS prices (
            symbol TEXT NOT NULL,
            date TEXT NOT NULL,
            open REAL,
            high REAL,
            low REAL,
            close REAL,
            volume REAL,
            PRIMARY KEY (symbol, date)
        );
        CREATE INDEX IF NOT EXISTS idx_prices_date ON prices(date);
        CREATE INDEX IF NOT EXISTS idx_prices_symbol_date ON prices(symbol, date);

        CREATE TABLE IF NOT EXISTS scan_results (
            symbol TEXT PRIMARY KEY,
            as_of_date TEXT,
            close REAL,
            prev_close REAL,
            change_pct REAL,
            volume REAL,
            avg_vol_50 REAL,
            vol_ratio REAL,
            turnover_cr REAL,
            rs_rating INTEGER,
            ret_1w REAL,
            ret_1m REAL,
            ret_3m REAL,
            ret_6m REAL,
            ret_12m REAL,
            ema9 REAL,
            ema21 REAL,
            sma50 REAL,
            sma150 REAL,
            sma200 REAL,
            high_52w REAL,
            low_52w REAL,
            pct_from_52w_high REAL,
            stage INTEGER,
            stage_label TEXT,
            stage2_checks INTEGER,
            stage2_details_json TEXT,
            vcp_detected INTEGER DEFAULT 0,
            vcp_stage TEXT DEFAULT 'None',
            vcp_score INTEGER DEFAULT 0,
            vcp_contractions INTEGER DEFAULT 0,
            vcp_depths_json TEXT,
            vcp_pivot REAL,
            vcp_pct_to_pivot REAL,
            vcp_atr_ratio REAL,
            vcp_vol_dryup REAL,
            vcp_base_days INTEGER DEFAULT 0,
            screens_json TEXT,
            prev_vcp_stage TEXT DEFAULT 'None'
        );

        CREATE TABLE IF NOT EXISTS forward_tests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            strategy TEXT DEFAULT 'VCP Breakout',
            entry_date TEXT NOT NULL,
            entry_price REAL NOT NULL,
            pivot_price REAL,
            stop_loss REAL NOT NULL,
            trailing_ma TEXT DEFAULT 'EMA21',
            qty INTEGER DEFAULT 100,
            capital_allocated REAL,
            status TEXT DEFAULT 'OPEN',
            exit_date TEXT,
            exit_price REAL,
            exit_reason TEXT,
            current_price REAL,
            pnl_inr REAL DEFAULT 0.0,
            pnl_pct REAL DEFAULT 0.0,
            r_multiple REAL DEFAULT 0.0,
            mfe_pct REAL DEFAULT 0.0,
            mae_pct REAL DEFAULT 0.0,
            days_held INTEGER DEFAULT 0,
            notes TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS trade_journal (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL,
            side TEXT DEFAULT 'LONG',
            entry_date TEXT NOT NULL,
            exit_date TEXT,
            entry_price REAL NOT NULL,
            exit_price REAL,
            qty INTEGER NOT NULL,
            fees REAL DEFAULT 0.0,
            pnl_inr REAL DEFAULT 0.0,
            pnl_pct REAL DEFAULT 0.0,
            r_multiple REAL,
            setup TEXT DEFAULT 'VCP',
            emotion TEXT DEFAULT 'Calm',
            mistake TEXT DEFAULT 'None',
            notes TEXT DEFAULT '',
            status TEXT DEFAULT 'CLOSED',
            source TEXT DEFAULT 'Manual'
        );

        CREATE TABLE IF NOT EXISTS watchlist (
            symbol TEXT PRIMARY KEY,
            added_at TEXT,
            notes TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS alert_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT NOT NULL,
            symbol TEXT NOT NULL,
            alert_type TEXT NOT NULL,
            message TEXT NOT NULL,
            sent_telegram INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS ipos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL,
            symbol TEXT,
            board TEXT DEFAULT 'Mainboard',
            status TEXT DEFAULT 'Open',
            open_date TEXT,
            close_date TEXT,
            price_band TEXT,
            issue_size_cr REAL,
            subscription_x REAL,
            drhp_date TEXT,
            notes TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS lockins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL,
            symbol TEXT,
            board TEXT DEFAULT 'Mainboard',
            unlock_date TEXT NOT NULL,
            lockin_type TEXT DEFAULT 'Anchor - 30 days',
            is_promoter INTEGER DEFAULT 0,
            shares_unlocked REAL,
            pct_company REAL,
            value_cr REAL,
            days_of_volume REAL,
            vs_issue_pct REAL
        );

        CREATE TABLE IF NOT EXISTS esm_stocks (
            symbol TEXT PRIMARY KEY,
            company TEXT NOT NULL,
            exchange TEXT DEFAULT 'NSE',
            esm_stage TEXT DEFAULT 'Stage I',
            radar_call TEXT DEFAULT 'Active ESM',
            entry_date TEXT,
            expected_review_date TEXT,
            notes TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """)

        defaults = {
            "telegram_bot_token": "",
            "telegram_chat_id": "",
            "alerts_paused": "false",
            "selected_alerts": json.dumps([
                "upper_circuit", "lower_circuit", "price_surge",
                "ema9_retest", "ema21_retest", "high_52w"
            ]),
            "auto_update_enabled": "true",
            "auto_update_time": "16:05",
            "auto_enroll_forward_test": "true",
            "forward_test_capital_per_trade": "100000",
            "forward_test_stop_pct": "7.0",
            "forward_test_trailing_ma": "EMA21",
            "last_update_at": "",
            "data_mode": "not_initialized",
            "fyers_client_id": "",
            "fyers_access_token": "",
        }
        for k, v in defaults.items():
            cur.execute(
                "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                (k, v),
            )


def get_settings() -> dict:
    with db_cursor() as cur:
        rows = cur.execute("SELECT key, value FROM app_settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


def set_setting(key: str, value: str):
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )
