import sqlite3
import json
import os
from datetime import datetime
import pytz

# Railway persistent volume pe DB store karo, warna local
_DATA_DIR = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", ".")
DB_PATH   = os.path.join(_DATA_DIR, "delta_paper_algo.db")
IST = pytz.timezone("Asia/Kolkata")


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    # App settings & selected coins
    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # Active & historical trades across all 3 strategies
    cur.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date TEXT,
            strategy TEXT,              -- 'MAIN_TSL10', 'SUB1_NOTSL', 'SUB2_GAP20'
            underlying TEXT,
            expiry_iso TEXT,
            expiry_ts INTEGER,
            strike REAL,
            ce_symbol TEXT,
            pe_symbol TEXT,
            contract_value REAL,
            lots INTEGER,
            entry_time TEXT,
            ce_entry_price REAL,
            pe_entry_price REAL,
            combined_entry REAL,
            min_combined REAL,
            current_sl REAL,
            ce_last_price REAL,
            pe_last_price REAL,
            combined_last REAL,
            leg_gap_pct REAL,
            pnl_usd REAL,
            status TEXT,                -- 'OPEN', 'CLOSED'
            exit_time TEXT,
            exit_reason TEXT,
            duration_str TEXT,          -- e.g. "2h 15m 40s" — how long strategy ran
            sl_hit_premium REAL         -- combined premium value at which SL was triggered
        )
    """)

    # Migrate: add new columns if they don't exist yet (for existing DBs)
    for col, col_def in [("duration_str", "TEXT"), ("sl_hit_premium", "REAL")]:
        try:
            cur.execute(f"ALTER TABLE trades ADD COLUMN {col} {col_def}")
        except Exception:
            pass  # Column already exists

    # Tick/minute snapshots for live straddle charting
    cur.execute("""
        CREATE TABLE IF NOT EXISTS straddle_ticks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date TEXT,
            underlying TEXT,
            strike REAL,
            expiry_iso TEXT,
            timestamp_ist TEXT,
            ce_price REAL,
            pe_price REAL,
            combined_price REAL,
            main_sl_level REAL,
            leg_gap_pct REAL
        )
    """)

    # Default config if not exists
    defaults = {
        "selected_coins":    json.dumps(["BTC", "ETH"]),
        "lots_per_leg":      "1",
        "global_gap_exit":   "true",
        "broker_connected":  "true",
        "api_key":           "",
        "api_secret":        "",
        # Per-strategy ON/OFF toggles (all ON by default)
        "strat_on_MAIN_TSL10": "true",
        "strat_on_SUB1_NOTSL": "true",
        "strat_on_SUB2_GAP20": "true",
    }
    for k, v in defaults.items():
        cur.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
        )

    conn.commit()
    conn.close()


def get_setting(key, default=None):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
    row = cur.fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        (key, str(value)),
    )
    conn.commit()
    conn.close()