# Setup — Render + Turso, 1-minute version

No credit card needed for any step below. Total time: about 30 minutes
the first time. Paper trading only.

## 0. What you need

- Your GitHub account (you already have `Dhruv42-d/delta-app`, public)
- A Render account (free, email only, no card)
- A Turso account (free, sign in with GitHub, no card)
- A Cloudflare account (free, email only, no card) — for the 1-minute pinger
- Node.js on your laptop, only for the Cloudflare deploy step

## 1. Turso — the database (10 min)

On your laptop, in a terminal:

```
# Install the Turso CLI once (Windows PowerShell, or use the Turso website)
# https://turso.tech — sign in with GitHub
turso auth signup
turso db create delta-algo
turso db show delta-algo --url
turso db tokens create delta-algo
```

Copy these two values somewhere safe (NOT in chat, NOT in GitHub):
- `TURSO_DATABASE_URL` — looks like `libsql://delta-algo-xxxx.turso.io`
- `TURSO_AUTH_TOKEN` — a long token starting with `eyJ...`

Notes:
- Turso free: 100 databases, 5 GB, no card. A database is archived
  after 10 days of no activity — your worker writes every minute, so
  that will not happen while it is running.
- Your old trades are NOT in Turso yet. That is fine — v2 starts
  fresh, and the old DB is only 12 manual test trades. If you want
  the old history, tell me and I will add a one-time import step.

## 2. Push this code to GitHub (5 min)

```
# In this folder (delta_algo_render_turso_v1)
git init
git add .
git commit -m "v2: Render + Turso worker, 1-minute monitor, PnL fix"
git branch -M main
git remote add origin https://github.com/Dhruv42-d/delta-app.git
git push -u origin main --force
```

Careful: `--force` replaces the old v1 code in that repo with v2.
That is what you want — v1 is the broken version. Keep a copy of
the old zip (`delta_algo_app.zip`) on your laptop first.

## 3. Render — the worker (10 min)

1. Go to render.com → New → Web Service → connect your GitHub repo
   `Dhruv42-d/delta-app`.
2. Or use the Blueprint: New → Blueprint → connect the repo, it will
   read `render.yaml` and create `delta-algo-worker` (free plan).
3. Build: `pip install -r requirements.txt` — Start: `python worker.py`
4. Environment variables (Render dashboard → Environment):
   ```
   TURSO_DATABASE_URL = libsql://delta-algo-xxxx.turso.io
   TURSO_AUTH_TOKEN   = eyJ...
   WORKER_SECRET      = pick a long random password, e.g. delta-worker-9f3k2
   STRATEGIES_ON      = true
   ENTRY_HOUR         = 9
   ENTRY_MINUTE       = 30
   MONITOR_INTERVAL_SECONDS = 60
   ```
   `APP_PASSWORD` is NOT needed on Render — the worker has no login page.
5. Deploy. Wait until the logs say:
   ```
   [DB] Using Turso (libsql replica)
   [Engine] Started — entry 09:30 IST daily, monitor every 60s
   [Worker] Listening on 0.0.0.0:10000 — /health /monitor /entry /report
   ```
   If it says “falling back to local SQLite”, your Turso URL/token
   are wrong or missing — fix the env vars and redeploy.
6. Copy the Render URL, e.g. `https://delta-algo-worker-xxxx.onrender.com`
7. Open `https://<your-url>/health` in a browser. You should see
   `ok: true`, `today_open`, `today_closed`, `strategies` all `true`.
   If strategies show `false`, the `STRATEGIES_ON=true` env var did
   not run — check the logs, or run `scripts/turn_strategies_on.py`
   on your laptop with the same Turso env vars.

## 4. Cloudflare — 1-minute keep-alive (5 min)

Render free sleeps after 15 minutes with no inbound traffic. This
pings `/health` every minute so it never sleeps.

```
cd cloudflare-worker
npx wrangler login
npx wrangler secret put RENDER_URL
# paste: https://delta-algo-worker-xxxx.onrender.com
npx wrangler secret put WORKER_SECRET
# paste the same WORKER_SECRET as in Render (or skip if you did not set one)
npx wrangler deploy
```

Check: after 20 minutes, open the Render URL `/health` again — it
should answer in 1–2 seconds, not take 30–60 seconds to wake up.
If it is slow, the pinger is not running — check
`npx wrangler tail` for the cron logs.

Simpler fallback (no code): cron-job.org, free account, create a job
for `https://<your-url>/health` every 10 minutes. That is enough to
stay under the 15-minute sleep limit, but Cloudflare every minute
is better.

## 5. Test it today — do NOT wait for tomorrow

1. TEST ONLY — open `https://<your-url>/entry?secret=<WORKER_SECRET>` once.
   It runs today's entry now (same ATM straddle logic).
   It will skip coins already entered today. This is only for
   testing the entry works — the real daily entry is at exactly
   09:30 IST, and a test entry after 09:30 is NOT a daily trade.
2. Wait 2 minutes, open `https://<your-url>/report`.
   You should see 6 trades (2 coins × 3 strategies), OPEN, with
   `combined_entry` and `premium_pnl` starting at 0.
3. Wait another few minutes, open `/report` again — `combined_last`
   and `premium_pnl` should have moved. That is the 1-minute monitor
   working.
4. On your laptop, to see the chart:
   ```
   set TURSO_DATABASE_URL=libsql://...
   set TURSO_AUTH_TOKEN=eyJ...
   set APP_PASSWORD=your-new-password
   streamlit run app.py
   ```
   (PowerShell: `$env:TURSO_DATABASE_URL="libsql://..."` etc.)
   The Dashboard now shows Premium P&L and P&L (USD), and the Charts
   tab shows the premium decay + trailing SL line, one point per minute.

## 6. Daily check (your motive)

Every evening, run on your laptop:
```
python scripts/daily_report.py
```
It prints, for each trade: entry premium, live/exit premium, SL level,
premium PnL, PnL USD, and exit reason. Or open `/report` on Render.

Watch for at least a few full days before you even think about real
money. The v1 strategy has only 2 manual test days in its history —
that proves nothing about profit. If premium decays steadily and SL
hits are rare, it is promising. If SL hits often on big moves, the
10% trailing SL is too tight for BTC/ETH options.

## If something goes wrong

- `/health` is slow / 404: Render service is asleep or crashed.
  Check Render → Logs. Check the Cloudflare pinger is running.
- `strategies: false` in /health: set `STRATEGIES_ON=true` in Render
  and redeploy, or run `scripts/turn_strategies_on.py`.
- `Using Turso` not in logs: TURSO_DATABASE_URL / TURSO_AUTH_TOKEN
  wrong. The worker still runs on local SQLite, but a Render restart
  will wipe the trades — fix Turso before relying on it.
- No entry at 09:30: check Render logs at 09:30 IST for
  `[AlgoEntry]`. Check `broker_connected` is `true` and coins are
  BTC/ETH. If the worker was down at 09:30, that day is skipped by
  design — there is NO late entry, per the exact 09:30 rule. It will
  enter tomorrow at 09:30. Do NOT use `/entry` after 09:30 to make
  up for a missed day, unless you are only testing.
- Render free hours: 1 service × 24h × 30 days ≈ 720–744 hours,
  inside the 750 free hours. Do NOT add a second Render service
  (e.g. the Streamlit UI) on the same free account — that would
  double the hours and stop both services.

## 7. See it daily on your phone

The trading worker is on Render, the data is in Turso — so your
phone does NOT need your laptop to be on. Three ways:

**A. Quickest, no extra setup — Render /report on your phone**
Open in your phone browser:
`https://<your-render-url>/report`
That shows today's trades (entry premium, live premium, premium
PnL, SL level, exit reason) as text/JSON, and `/health` shows
`ok:true`. It is plain, not the pretty dashboard, but it works
anywhere, laptop off.

**B. Laptop only, same Wi-Fi — Streamlit on your laptop**
```
streamlit run app.py --server.address 0.0.0.0 --server.port 8501
```
On your phone (same Wi-Fi only) open `http://<laptop-IP>:8501`.
Laptop must stay on and awake. Away from home it stops working.
Use this only for a quick look at home.

**C. Best for daily phone use — Streamlit Community Cloud (free, no card)**
1. Push the same repo to GitHub (step 2 above).
2. Go to share.streamlit.io → New app → pick repo `Dhruv42-d/delta-app`,
   branch `main`, main file `app.py` → Deploy.
3. In the app's Settings → Secrets, paste:
   ```
   TURSO_DATABASE_URL = "libsql://delta-algo-xxxx.turso.io"
   TURSO_AUTH_TOKEN = "eyJ..."
   APP_PASSWORD = "your-new-password"
   ```
   (app.py v2.1+ bridges these secrets into env vars — older v2 did not.)
4. You get a permanent link like `https://delta-app-xxxx.streamlit.app`
   — open it on your phone anywhere, laptop off, login with
   APP_PASSWORD. It is view-only for the daily trades.
   Do NOT deploy this UI as a second Render service — that would
   double Render hours to ~1,488/month over the 750 free hours.
   Streamlit Cloud is a separate free service, so it does not
   count against Render.
