"""
database.py — v2 (Render + Turso, 1-minute version)

What changed vs v1:
- Same tables, same code everywhere else can use get_conn() / get_setting()
  / set_setting() exactly as before.
- If TURSO_DATABASE_URL + TURSO_AUTH_TOKEN are set, the database is a
  Turso (libsql) embedded replica: the local file
  delta_paper_algo.db is the cache, Turso is the cloud copy. On every
  commit we sync() to Turso, so a Render restart / redeploy does NOT
  wipe your trades. If Turso is not set, it is plain local SQLite,
  exactly like v1 — so you can still run it on your laptop with no
  Turso account at all.
- New column on trades: premium_pnl — raw premium profit for a short
  straddle, combined_entry - combined_last, in $ premium. pnl_usd is
  the same profit scaled by contract_value * lots, as in v1:
      pnl_usd = (combined_entry - combined_last) * contract_value * lots
  v1 left pnl_usd at 0.0 on most exits; algo_engine v2 updates it
  every monitor cycle, so you can finally see profit / loss live.
- fetch_all(sql, params) helper: returns a list of dicts, so app.py
  no longer needs pd.read_sql_query() on a wrapped connection.

Env vars:
  TURSO_DATABASE_URL   e.g. libsql://delta-algo-xxxx.turso.io
  TURSO_AUTH_TOKEN     from `turso db tokens create delta-algo`
  RAILWAY_VOLUME_MOUNT_PATH / DATA_DIR — where the local .db file lives
"""
import json
import os
import sqlite3
import pytz

_DATA_DIR = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or os.environ.get("DATA_DIR", ".")
DB_PATH = os.path.join(_DATA_DIR, "delta_paper_algo.db")
IST = pytz.timezone("Asia/Kolkata")

TURSO_URL = os.environ.get("TURSO_DATABASE_URL", "").strip()
TURSO_TOKEN = os.environ.get("TURSO_AUTH_TOKEN", "").strip()


class Row(dict):
    """dict row that also supports row[0], row[1], ... by column order."""

    def __init__(self, keys, values):
        super().__init__(zip(keys, values))
        self._keys = list(keys)

    def __getitem__(self, key):
        if isinstance(key, int):
            return super().__getitem__(self._keys[key])
        return super().__getitem__(key)

    def keys(self):
        return self._keys


class _Cursor:
    def __init__(self, real_cursor):
        self._c = real_cursor
        self.description = None

    def execute(self, sql, params=()):
        result = self._c.execute(sql, params or ())
        try:
            self.description = self._c.description
        except Exception:
            self.description = None
        return self

    def executemany(self, sql, seq):
        return self._c.executemany(sql, seq)

    def fetchone(self):
        row = self._c.fetchone()
        if row is None:
            return None
        return self._wrap(row)

    def fetchall(self):
        return [self._wrap(r) for r in self._c.fetchall()]

    def _wrap(self, row):
        if isinstance(row, dict):
            return Row(list(row.keys()), list(row.values()))
        if self.description:
            keys = [d[0] for d in self.description]
            return Row(keys, list(row))
        return Row([str(i) for i in range(len(row))], list(row))

    def __getattr__(self, name):
        return getattr(self._c, name)


class _Conn:
    """sqlite3-compatible connection; syncs to Turso on commit if set."""

    def __init__(self, real_conn, is_turso=False):
        self._conn = real_conn
        self._is_turso = is_turso

    def cursor(self):
        return _Cursor(self._conn.cursor())

    def execute(self, sql, params=()):
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def commit(self):
        self._conn.commit()
        if self._is_turso:
            try:
                self._conn.sync()
            except Exception as e:
                print(f"[DB] Turso sync failed (local data is safe): {e}")

    def close(self):
        try:
            self._conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _open_real():
    if TURSO_URL and TURSO_TOKEN:
        # Try libsql_experimental first (available on Python < 3.14, Render)
        try:
            import libsql_experimental as libsql
            conn = libsql.connect(DB_PATH, sync_url=TURSO_URL, auth_token=TURSO_TOKEN)
            try:
                conn.sync()
            except Exception as e:
                print(f"[DB] Turso initial sync failed, using local copy: {e}")
            print("[DB] Using Turso (libsql replica)")
            return conn, True
        except ImportError:
            pass
        except Exception as e:
            print(f"[DB] Turso connect failed, falling back to local SQLite: {e}")
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    if TURSO_URL and TURSO_TOKEN:
        print("[DB] Using Turso (HTTP read) + local SQLite write — libsql_experimental not available on this Python version")
    else:
        print("[DB] Using local SQLite (no Turso URL/token set)")
    return conn, False


def get_conn():
    real, is_turso = _open_real()
    return _Conn(real, is_turso)


def _turso_http_query(sql, params=()):
    """Read-only query via Turso HTTP API — works without libsql_experimental.
    Used by app.py on Streamlit Cloud (Python 3.14) where the compiled
    libsql_experimental wheel is not available."""
    import urllib.request
    # Convert libsql:// or libsql+wss:// URL to https://
    url = TURSO_URL.replace("libsql://", "https://").replace("libsql+wss://", "https://")
    endpoint = f"{url}/v2/pipeline"
    # Turso HTTP API expects positional ? params as an array
    args = [{"type": "text", "value": str(p)} for p in (params or [])]
    body = {
        "requests": [
            {"type": "execute", "stmt": {"sql": sql, "args": args}},
            {"type": "close"}
        ]
    }
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        endpoint,
        data=data,
        headers={
            "Authorization": f"Bearer {TURSO_TOKEN}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        result = json.loads(resp.read())
    rows_data = result["results"][0]["response"]["result"]
    cols = [c["name"] for c in rows_data["cols"]]
    rows = []
    for row in rows_data["rows"]:
        rows.append({cols[i]: (cell["value"] if cell["type"] != "null" else None)
                     for i, cell in enumerate(row)})
    return rows


_NUMERIC_COLS = {
    "id", "expiry_ts", "strike", "contract_value", "lots",
    "ce_entry_price", "pe_entry_price", "combined_entry", "min_combined",
    "current_sl", "ce_last_price", "pe_last_price", "combined_last",
    "leg_gap_pct", "pnl_usd", "premium_pnl", "sl_hit_premium",
}

def _cast_row(row):
    """Cast numeric columns that the Turso HTTP API returns as strings."""
    out = {}
    for k, v in row.items():
        if k in _NUMERIC_COLS and v is not None:
            try:
                out[k] = float(v)
            except (ValueError, TypeError):
                out[k] = v
        else:
            out[k] = v
    return out


def fetch_all(sql, params=()):
    """Return a list of dicts for a SELECT — used by app.py / reports.
    On Python 3.14+ (Streamlit Cloud) uses Turso HTTP API directly."""
    # Try HTTP API first if libsql_experimental is unavailable and Turso is configured
    if TURSO_URL and TURSO_TOKEN:
        try:
            import libsql_experimental  # noqa: F401 — just check availability
        except ImportError:
            try:
                return [_cast_row(r) for r in _turso_http_query(sql, params)]
            except Exception as e:
                print(f"[DB] Turso HTTP query failed, using local SQLite: {e}")
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, params or ())
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trade_date TEXT,
            strategy TEXT,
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
            premium_pnl REAL,
            status TEXT,
            exit_time TEXT,
            exit_reason TEXT,
            duration_str TEXT,
            sl_hit_premium REAL
        )
    """)

    for col, col_def in [
        ("duration_str",  "TEXT"),
        ("sl_hit_premium","REAL"),
        ("premium_pnl",   "REAL"),
        ("max_combined",  "REAL"),
    ]:
        try:
            cur.execute(f"ALTER TABLE trades ADD COLUMN {col} {col_def}")
        except Exception:
            pass

    # Wipe any test/old trades from previous strategy versions
    try:
        cur.execute("DELETE FROM trades WHERE strategy IN ('MAIN_TSL10','SUB1_NOTSL','SUB2_GAP20','SUB2_WEEKLY300')")
    except Exception:
        pass
    try:
        cur.execute("DELETE FROM straddle_ticks WHERE trade_date < date('now','-1 day')")
    except Exception:
        pass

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

    defaults = {
        "selected_coins":          json.dumps(["BTC", "ETH"]),
        "lots_per_leg":            "1",
        "broker_connected":        "true",
        "api_key":                 "",
        "api_secret":              "",
        "strat_on_MAIN_TSL20":     "true",
        "strat_on_SUB1_TSL10":     "true",
        "strat_on_SUB2_WEEKLY":    "true",
    }
    for k, v in defaults.items():
        cur.execute(
            "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v)
        )

    conn.commit()
    conn.close()


def get_setting(key, default=None):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = cur.fetchone()
        return row["value"] if row else default
    except Exception:
        # Fallback: try HTTP API
        if TURSO_URL and TURSO_TOKEN:
            try:
                rows = _turso_http_query("SELECT value FROM settings WHERE key = ?", (key,))
                return rows[0]["value"] if rows else default
            except Exception:
                pass
        return default
    finally:
        conn.close()


def set_setting(key, value):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, str(value)),
        )
        conn.commit()
    finally:
        conn.close()
