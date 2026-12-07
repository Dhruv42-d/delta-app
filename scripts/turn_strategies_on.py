"""Turn all 3 strategies ON in the DB (fixes the v1 shipped DB).

Run on your laptop with the same Turso env vars as the worker, or
locally with no Turso set (then it fixes the local .db file):
    python scripts/turn_strategies_on.py
"""
import sys

sys.path.insert(0, ".")
from database import set_setting, get_setting

for code in ("MAIN_TSL10", "SUB1_NOTSL", "SUB2_GAP20"):
    set_setting(f"strat_on_{code}", "true")
    print(code, "=", get_setting(f"strat_on_{code}"))
print("All 3 strategies are now ON.")
