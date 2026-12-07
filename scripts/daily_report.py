"""Print today's trades + premium PnL from the Turso / local DB.

Run on your laptop (same folder as database.py, with the same
TURSO_DATABASE_URL / TURSO_AUTH_TOKEN env vars if you use Turso):
    python scripts/daily_report.py
    python scripts/daily_report.py 2026-12-07
"""
import sys
from datetime import datetime
import pytz

sys.path.insert(0, ".")
from database import fetch_all

IST = pytz.timezone("Asia/Kolkata")


def main():
    date = sys.argv[1] if len(sys.argv) > 1 else datetime.now(IST).strftime("%Y-%m-%d")
    rows = fetch_all("SELECT * FROM trades WHERE trade_date = ? ORDER BY id", (date,))
    if not rows:
        print(f"No trades on {date} yet.")
        print("Check: was the worker running at 09:30 IST? Were all 3 strategies ON?")
        return
    print(f"=== {date} — {len(rows)} trades ===")
    for r in rows:
        print(
            f"{r['strategy']:12} {r['underlying']:4} strike {r['strike']:<8} "
            f"{r['status']:6} entry {r['combined_entry']:.2f} -> last {r['combined_last']:.2f} "
            f"SL {r['current_sl']:.2f} premium_pnl {float(r.get('premium_pnl') or 0):+.2f} "
            f"pnl_usd {float(r.get('pnl_usd') or 0):+.6f} | {r.get('exit_reason') or ''}"
        )
    print(f"Total premium PnL: {sum(float(r.get('premium_pnl') or 0) for r in rows):+.2f} $ premium")
    print(f"Total PnL USD:     {sum(float(r.get('pnl_usd') or 0) for r in rows):+.6f} USD")
    print()
    print("Premium PnL = entry premium - live/exit premium (short straddle).")
    print("Positive = premium decayed in your favour. pnl_usd = premium PnL x contract_value x lots.")


if __name__ == "__main__":
    main()
