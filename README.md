# Delta Algo — Render + Turso, 1-minute version (v2.1)

**v2.1 change (2026-12-07, dhruv's rule): entry at exactly 09:30 IST only — not before, not after. No catch-up, no late entry. Misfire grace is 60 seconds.**

Paper trading only. No real orders are placed by this code.

## What was wrong in v1 (checked from your zip, 2026-11-28)

1. **The scheduler only started after you logged into the Streamlit app.**
   `app.py` called `start_background_engine()` after the login screen.
   If you did not open the app, nothing ran at 09:30. If you opened it
   after 09:30, that day was missed — no catch-up.
2. **All 3 strategies were OFF in the shipped database**
   (`strat_on_MAIN_TSL10 / SUB1_NOTSL / SUB2_GAP20 = false`), so even
   when the scheduler ran, it entered nothing.
3. **PnL was broken:** `pnl_usd` stayed `0.0` on gap / SL exits, so you
   could not tell if the strategy made money.
4. **Entry is 09:30 IST, not 09:00** — that is what the code always did.

Proof in your old DB: only 12 trades, on 2 days, both manual
“Force Entry” clicks (23 Nov 17:41, 28 Nov 20:49). No trade ever
entered automatically at 09:30.

## What v2 does

- **worker.py runs the engine, no login, no browser.** It starts the
  09:30 IST entry job and a monitor every **60 seconds**. It serves
  `/health`, `/monitor`, `/entry`, `/report` so Render / Cloudflare
  can ping it.
- **EXACT 09:30 RULE:** entry happens at 09:30 IST only — not before,
  not after. There is NO catch-up and NO late entry. If the worker is
  down at 09:30, that day is skipped. Misfire grace is only 60 seconds.
  `/entry` and the app's Force Entry button are test-only, not the
  daily entry.
- **Scheduler misfire grace:** 3,600 seconds, so a short restart does
  not lose the 09:30 job.
- **PnL fixed:** every minute
  - `premium_pnl = combined_entry - combined_last` ($ premium, short straddle — positive = premium decayed in your favour)
  - `pnl_usd = premium_pnl × contract_value × lots`
  - Both are updated live and on close. Check the 23 Nov BTC trade
    in v1 to verify the formula: (1480.33 − 1479.42) × 0.001 = 0.00091 USD.
- **Turso database:** if `TURSO_DATABASE_URL` + `TURSO_AUTH_TOKEN` are
  set, the DB is a Turso (libsql) replica — a Render restart does not
  wipe your trades. Without them, it is plain local SQLite, like v1.
- **app.py is view-only now.** It shows Premium P&L and P&L (USD),
  but it does NOT start the engine. Run it on your laptop when you
  want to look; the worker does the trading.
- **Password:** `APP_PASSWORD` is now an env var. The old hardcoded
  password was in your *public* GitHub repo — change it in Render
  and locally, do not commit a real password.

## Strategy (unchanged)

Daily 09:30 IST, BTC + ETH, 1 lot each, nearest Delta expiry, ATM
strike, sell CE + PE. Three versions in parallel:
- MAIN_TSL10 — 10% trailing SL on combined premium
- SUB1_NOTSL — no SL, hold till expiry
- SUB2_GAP20 — exit if CE vs PE gap ≥ 20%
- Global gap exit ON: a 20% gap closes all 3 for that coin.

## Files

- `worker.py` — the 24/7 engine (deploy this on Render)
- `app.py` — Streamlit UI, view-only (laptop only)
- `algo_engine.py` — exact 09:30 entry + 60s monitor + PnL (no late entry)
- `database.py` — Turso / SQLite, `premium_pnl` column
- `delta_client.py` — Delta Exchange India API (unchanged)
- `render.yaml` — Render Blueprint, 1 free web service (worker only)
- `cloudflare-worker/` — 1-minute keep-alive pinger for Render
- `scripts/daily_report.py` — today's trades + premium PnL, from Turso
- `scripts/turn_strategies_on.py` — turn all 3 strategies ON in the DB

## Setup — see SETUP_RENDER_TURSO.md

Short version: Turso → Render (worker, env vars) → Cloudflare
keep-alive every minute → check `/health` → wait for 09:30 IST
tomorrow, or use `/entry` once to test. Do NOT go real money yet:
watch at least a few daily paper runs first and read the premium
chart — the strategy is not proven profitable.
