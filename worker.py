"""
worker.py — the 24/7 engine. Run this on Render, NOT app.py.

  python worker.py

This is the fix for the v1 bug: in v1 the scheduler only started
inside app.py AFTER the Streamlit login, so if you did not open the
app, nothing ran at 09:30. Here there is no login and no browser.
The worker starts the scheduler itself, serves a tiny HTTP server
so Render / Cloudflare can ping it, and stays alive as long as
Render keeps the service up.

Endpoints (all GET, no login — do NOT put this URL in public):
  /health   — is the worker alive? open trades? strategies ON?
  /         — same as /health, simple text
  /monitor  — run one 1-minute monitor cycle now, return its summary
  /entry    — TEST ONLY: run today's entry now (skips coins already entered).
  This is NOT the daily entry — the daily entry is the scheduler
  at exactly 09:30 IST only. Do not use /entry after 09:30 for a
  real daily trade, or it would be a late entry.
  /report   — today's trades + premium PnL + pnl_usd, as JSON

Keep-alive: Render free sleeps after 15 min with no inbound traffic.
Ping /health every minute (Cloudflare Worker in cloudflare-worker/,
or cron-job.org every 10 min) and it stays awake. One Render free
service running 24/7 uses ~744 of the 750 free hours a month.

Env vars (set in Render → Environment):
  PORT                     Render sets this automatically
  TURSO_DATABASE_URL       libsql://...
  TURSO_AUTH_TOKEN         turso db tokens create delta-algo
  STRATEGIES_ON=true       on first startup, turn all 3 strategies ON
                           (fixes the v1 shipped DB where all 3 were OFF)
  ENTRY_HOUR=9  ENTRY_MINUTE=30
  MONITOR_INTERVAL_SECONDS=60
  WORKER_SECRET            optional: if set, /monitor and /entry need
                           ?secret=WORKER_SECRET — set it, and use the
                           same value in your Cloudflare worker.
"""
import json
import os
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
import pytz

from database import init_db, get_setting, set_setting
from algo_engine import (
    start_background_engine,
    execute_930_entry,
    execute_weekly_entry,
    monitor_open_positions,
    daily_summary,
)

IST = pytz.timezone("Asia/Kolkata")
WORKER_SECRET = os.environ.get("WORKER_SECRET", "").strip()


def _strategies_status():
    return {
        code: get_setting(f"strat_on_{code}", "true")
        for code in ("MAIN_TSL20", "SUB1_TSL10", "SUB2_WEEKLY")
    }


def _health():
    try:
        summary = daily_summary()
        strats = _strategies_status()
    except Exception as e:
        return {
            "ok": False,
            "error": str(e),
            "service": "delta-algo-worker",
            "time_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        }
    return {
        "ok": True,
        "service": "delta-algo-worker",
        "time_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
        "entry_time": summary["entry_time"],
        "monitor_interval_seconds": summary["monitor_interval_seconds"],
        "strategies": strats,
        "today_open": summary["open"],
        "today_closed": summary["closed"],
        "today_premium_pnl": summary["total_premium_pnl"],
        "today_pnl_usd": summary["total_pnl_usd"],
    }


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        # Keep Render logs readable: one line per request is enough.
        print(f"[HTTP] {self.command} {self.path}")

    def _send(self, code, obj):
        body = json.dumps(obj, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _check_secret(self, qs):
        if not WORKER_SECRET:
            return True
        return qs.get("secret", [""])[0] == WORKER_SECRET

    def do_GET(self):
        try:
            self._handle()
        except Exception as e:
            import traceback
            traceback.print_exc()
            try:
                self._send(500, {"ok": False, "error": str(e)})
            except Exception:
                pass

    def _handle(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        path = parsed.path.rstrip("/") or "/"

        # Fast ping — no DB call, responds instantly for Render health checks
        if path == "/ping":
            self._send(200, {"ok": True, "ping": "pong"})
            return

        if path in ("/", "/health"):
            self._send(200, _health())
            return

        if path == "/monitor":
            if not self._check_secret(qs):
                self._send(403, {"ok": False, "error": "bad secret"})
                return
            self._send(200, {"ok": True, **monitor_open_positions()})
            return

        if path == "/entry":
            if not self._check_secret(qs):
                self._send(403, {"ok": False, "error": "bad secret"})
                return
            inserted = execute_930_entry(force_now=False)
            self._send(200, {"ok": True, "inserted": inserted, **daily_summary()})
            return

        if path == "/report":
            self._send(200, {"ok": True, **daily_summary()})
            return

        self._send(404, {"ok": False, "error": "unknown path"})


def main():
    # Startup diagnostics — printed before anything else so errors are visible in Render logs
    import sys
    print(f"[Worker] Python {sys.version}")
    print(f"[Worker] TURSO_DATABASE_URL set: {bool(os.environ.get('TURSO_DATABASE_URL'))}")
    print(f"[Worker] TURSO_AUTH_TOKEN set: {bool(os.environ.get('TURSO_AUTH_TOKEN'))}")
    print(f"[Worker] WORKER_SECRET set: {bool(os.environ.get('WORKER_SECRET'))}")
    print(f"[Worker] STRATEGIES_ON: {os.environ.get('STRATEGIES_ON', 'not set')}")

    init_db()

    # One-time fix for the v1 shipped DB (all 3 strategies OFF).
    # Only runs when you explicitly set STRATEGIES_ON=true in Render.
    if os.environ.get("STRATEGIES_ON", "").lower() == "true":
        for code in ("MAIN_TSL20", "SUB1_TSL10", "SUB2_WEEKLY"):
            set_setting(f"strat_on_{code}", "true")
        print("[Worker] STRATEGIES_ON=true — all 3 strategies turned ON")

    start_background_engine()

    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    print(f"[Worker] Listening on 0.0.0.0:{port} — /health /monitor /entry /report")
    print("[Worker] Paper trading only. No real orders are placed by this code.")
    server.serve_forever()


if __name__ == "__main__":
    main()
