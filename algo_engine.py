"""
algo_engine.py — v2 (Render + Turso, 1-minute version)

Strategy (unchanged from v1 — only the running / reporting is fixed):
  Daily 09:30 IST, BTC + ETH, 1 lot each, nearest Delta expiry, ATM strike,
  sell CE + PE (short straddle), 3 versions in parallel:
    MAIN_TSL10  — 10% trailing SL on combined premium
    SUB1_NOTSL  — no SL, hold till expiry
    SUB2_GAP20  — exit if CE vs PE gap >= 20%
  Global gap exit ON: a 20% gap closes all 3 for that coin.

What changed in v2:
- Monitor runs every 60 seconds (MONITOR_INTERVAL_SECONDS, default 60),
  not every 10 seconds. That is the 1-minute check dhruv asked for:
  a big move is caught within a minute, premium is saved every minute,
  and Turso / Delta API load stays well inside the free tiers.
  Set MONITOR_INTERVAL_SECONDS=10 in Render if you want the old 10s
  behaviour back — the code supports it.
- PnL FIX (v1 bug): pnl_usd stayed 0.0 on gap / SL exits, so you
  could not tell if the strategy made money. Now every monitor cycle:
      premium_pnl = combined_entry - combined_last   ($ premium, short straddle)
      pnl_usd     = premium_pnl * contract_value * lots
  Both are updated live AND on close. premium_pnl is the number to
  watch: if combined premium falls from entry, premium_pnl is positive.
- Entry time is env-configurable: ENTRY_HOUR=9, ENTRY_MINUTE=30 by
  default. Change to 9:00 with ENTRY_MINUTE=0 if you want 9:00.
- EXACT 09:30 RULE (dhruv, 2026-12-07): entry must happen at 09:30 IST
  only — not before, not after. There is NO catch-up and NO late entry.
  If the worker is down at 09:30, that day is skipped and it waits
  for tomorrow at 09:30. Scheduler misfire_grace_time is only 60
  seconds, so a job missed by more than a minute does not fire late.
- execute_930_entry() returns how many trades it inserted, and logs
  loudly if all 3 strategies are OFF (the v1 bug that made it enter
  nothing even when the scheduler ran).
- daily_summary() returns today's trades / PnL for worker /report.
"""
import json
import os
import time
import threading
from datetime import datetime
import pytz
from apscheduler.schedulers.background import BackgroundScheduler

from database import get_conn, get_setting, init_db
from delta_client import DeltaExchangeClient

IST = pytz.timezone("Asia/Kolkata")
_scheduler = None
_lock = threading.Lock()

ENTRY_HOUR = int(os.environ.get("ENTRY_HOUR", "9"))
ENTRY_MINUTE = int(os.environ.get("ENTRY_MINUTE", "30"))
MONITOR_INTERVAL_SECONDS = int(os.environ.get("MONITOR_INTERVAL_SECONDS", "60"))
# NO catch-up window. See EXACT 09:30 RULE above.
# A late entry is a different strategy, so it is never made.


def _extract_price(ticker: dict) -> float:
    for field in ("mark_price", "close", "spot_price"):
        val = ticker.get(field)
        if val is not None and float(val) > 0:
            return float(val)
    quotes = ticker.get("quotes", {})
    bid = float(quotes.get("best_bid") or 0)
    ask = float(quotes.get("best_ask") or 0)
    if bid > 0 and ask > 0:
        return (bid + ask) / 2.0
    return 0.0


def _pnl(combined_entry, combined_now, contract_value, lots):
    premium_pnl = float(combined_entry) - float(combined_now)
    pnl_usd = premium_pnl * float(contract_value or 0) * int(lots or 1)
    return premium_pnl, pnl_usd


def execute_930_entry(force_now: bool = False):
    """09:30 IST daily entry. Returns number of trades inserted."""
    with _lock:
        if get_setting("broker_connected", "true") != "true":
            print("[AlgoEntry] broker_connected is not true — entry skipped")
            return 0

        now_ist = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        inserted = 0

        conn = get_conn()
        cur = conn.cursor()

        if not force_now:
            cur.execute(
                "SELECT DISTINCT underlying FROM trades WHERE trade_date = ?",
                (today_str,),
            )
            already_entered_coins = {row["underlying"] for row in cur.fetchall()}
        else:
            already_entered_coins = set()

        selected_coins = json.loads(get_setting("selected_coins", '["BTC", "ETH"]'))
        lots = int(get_setting("lots_per_leg", "1"))
        client = DeltaExchangeClient(
            get_setting("api_key", ""),
            get_setting("api_secret", ""),
        )

        try:
            catalog = client.get_option_underlyings_and_expiries()
        except Exception as e:
            print(f"[AlgoEntry] Failed to fetch catalog: {e}")
            conn.close()
            return 0

        strategies_on = [
            code for code in ("MAIN_TSL10", "SUB1_NOTSL", "SUB2_GAP20")
            if get_setting(f"strat_on_{code}", "true") == "true"
        ]
        if not strategies_on:
            print("[AlgoEntry] *** ALL 3 STRATEGIES ARE OFF — no entry will be made. "
                  "Turn them ON in the app, or set STRATEGIES_ON=true on the worker. ***")
            conn.close()
            return 0

        for coin in selected_coins:
            if coin not in catalog or not catalog[coin]["expiries"]:
                continue
            if coin in already_entered_coins:
                continue

            nearest_exp = catalog[coin]["expiries"][0]
            exp_iso = nearest_exp["iso"]
            exp_ts = nearest_exp["ts"]
            contract_value = catalog[coin]["contract_value"]

            dt_utc = datetime.fromisoformat(exp_iso.replace("Z", "+00:00"))
            ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

            try:
                tickers = client.get_tickers_by_underlying(coin, expiry_date_ddmmyyyy=ddmmyyyy)
            except Exception as e:
                print(f"[AlgoEntry] Ticker error for {coin}: {e}")
                continue
            if not tickers:
                continue

            spot_price = float(tickers[0].get("spot_price") or 0)
            strikes_map = {}
            for t in tickers:
                strike = float(t.get("strike_price") or 0)
                ctype = t.get("contract_type")
                if strike <= 0 or ctype not in ("call_options", "put_options"):
                    continue
                if spot_price <= 0 and t.get("spot_price"):
                    spot_price = float(t.get("spot_price"))
                strikes_map.setdefault(strike, {})[ctype] = t

            valid_strikes = [
                s for s, legs in strikes_map.items()
                if "call_options" in legs and "put_options" in legs
            ]
            if not valid_strikes or spot_price <= 0:
                continue

            atm_strike = min(valid_strikes, key=lambda s: abs(s - spot_price))
            ce_ticker = strikes_map[atm_strike]["call_options"]
            pe_ticker = strikes_map[atm_strike]["put_options"]

            ce_price = _extract_price(ce_ticker)
            pe_price = _extract_price(pe_ticker)
            if ce_price <= 0 or pe_price <= 0:
                continue

            combined_entry = ce_price + pe_price
            initial_sl = combined_entry * 1.10
            gap_pct = (abs(ce_price - pe_price) / max(ce_price, pe_price)) * 100.0
            entry_time_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")

            all_strategies = [
                ("MAIN_TSL10", initial_sl),
                ("SUB1_NOTSL", 0.0),
                ("SUB2_GAP20", 0.0),
            ]
            strategies = [
                (code, sl) for code, sl in all_strategies if code in strategies_on
            ]

            for strat_code, sl_val in strategies:
                cur.execute(
                    """
                    INSERT INTO trades (
                        trade_date, strategy, underlying, expiry_iso, expiry_ts, strike,
                        ce_symbol, pe_symbol, contract_value, lots, entry_time,
                        ce_entry_price, pe_entry_price, combined_entry, min_combined,
                        current_sl, ce_last_price, pe_last_price, combined_last,
                        leg_gap_pct, pnl_usd, premium_pnl, status, exit_time, exit_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', NULL, NULL)
                    """,
                    (
                        today_str, strat_code, coin, exp_iso, exp_ts, atm_strike,
                        ce_ticker["symbol"], pe_ticker["symbol"], contract_value, lots, entry_time_str,
                        ce_price, pe_price, combined_entry, combined_entry,
                        sl_val, ce_price, pe_price, combined_entry,
                        gap_pct, 0.0, 0.0,
                    ),
                )
                inserted += 1
                print(f"[AlgoEntry] {today_str} {strat_code} {coin} strike {atm_strike} "
                      f"CE {ce_price:.2f} PE {pe_price:.2f} combined {combined_entry:.2f} "
                      f"SL {sl_val:.2f}")

        conn.commit()
        conn.close()
        print(f"[AlgoEntry] Done — {inserted} trade(s) inserted for {today_str}")
        return inserted


def _calc_duration_str(entry_time_str: str, exit_dt: datetime) -> str:
    try:
        entry_dt = datetime.strptime(entry_time_str.replace(" IST", ""), "%Y-%m-%d %H:%M:%S")
        entry_dt = IST.localize(entry_dt)
        diff = int((exit_dt - entry_dt).total_seconds())
        if diff < 0:
            diff = 0
        hrs, rem = divmod(diff, 3600)
        mins, secs = divmod(rem, 60)
        if hrs > 0:
            return f"{hrs}h {mins}m {secs}s"
        elif mins > 0:
            return f"{mins}m {secs}s"
        else:
            return f"{secs}s"
    except Exception:
        return "-"


def monitor_open_positions():
    """One 1-minute monitor cycle. Returns a summary dict."""
    with _lock:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT * FROM trades WHERE status = 'OPEN'")
        open_trades = cur.fetchall()

        if not open_trades:
            conn.close()
            return {"open": 0, "closed_this_cycle": 0, "checked_at": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")}

        client = DeltaExchangeClient(
            get_setting("api_key", ""),
            get_setting("api_secret", ""),
        )
        global_gap_exit = get_setting("global_gap_exit", "true") == "true"

        now_ts = int(time.time())
        now_ist = datetime.now(IST)
        now_ist_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
        today_str = now_ist.strftime("%Y-%m-%d")

        price_cache = {}
        symbols_needed = set()
        for t in open_trades:
            symbols_needed.add(t["ce_symbol"])
            symbols_needed.add(t["pe_symbol"])

        for sym in symbols_needed:
            try:
                tk = client.get_ticker_by_symbol(sym)
                p = _extract_price(tk)
                if p > 0:
                    price_cache[sym] = p
            except Exception as e:
                print(f"[Monitor] Price fetch error for {sym}: {e}")

        gap_triggered_pairs = set()
        updates = []
        for t in open_trades:
            ce_sym = t["ce_symbol"]
            pe_sym = t["pe_symbol"]
            ce_price = price_cache.get(ce_sym, t["ce_last_price"])
            pe_price = price_cache.get(pe_sym, t["pe_last_price"])

            combined_now = ce_price + pe_price
            min_combined = min(t["min_combined"], combined_now)
            max_leg = max(ce_price, pe_price, 1e-9)
            leg_gap_pct = (abs(ce_price - pe_price) / max_leg) * 100.0

            current_sl = t["current_sl"]
            if t["strategy"] == "MAIN_TSL10":
                current_sl = min_combined * 1.10

            premium_pnl, pnl_usd = _pnl(
                t["combined_entry"], combined_now, t["contract_value"], t["lots"]
            )

            status = "OPEN"
            exit_time = None
            exit_reason = None
            duration_str = None
            sl_hit_prem = None

            if now_ts >= t["expiry_ts"]:
                status = "CLOSED"
                exit_time = now_ist_str
                exit_reason = "Expired & Settled (API Expiry)"
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem = round(combined_now, 6)
            elif t["strategy"] == "MAIN_TSL10" and combined_now >= current_sl:
                status = "CLOSED"
                exit_time = now_ist_str
                exit_reason = f"10% Trailing SL Hit @ Combined {combined_now:.4f} (SL Level: {current_sl:.4f})"
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem = round(combined_now, 6)
            elif leg_gap_pct >= 20.0:
                gap_triggered_pairs.add((t["trade_date"], t["underlying"], t["strike"], t["expiry_iso"]))
                if t["strategy"] == "SUB2_GAP20":
                    status = "CLOSED"
                    exit_time = now_ist_str
                    exit_reason = f"20% Leg Gap Exit — CE: {ce_price:.4f} | PE: {pe_price:.4f} | Gap: {leg_gap_pct:.1f}%"
                    duration_str = _calc_duration_str(t["entry_time"], now_ist)
                    sl_hit_prem = round(combined_now, 6)

            updates.append({
                "id": t["id"], "trade_date": t["trade_date"], "strategy": t["strategy"],
                "underlying": t["underlying"], "strike": t["strike"], "expiry_iso": t["expiry_iso"],
                "entry_time": t["entry_time"], "ce_price": ce_price, "pe_price": pe_price,
                "combined_now": combined_now, "min_combined": min_combined,
                "current_sl": current_sl, "leg_gap_pct": leg_gap_pct,
                "premium_pnl": premium_pnl, "pnl_usd": pnl_usd,
                "status": status, "exit_time": exit_time, "exit_reason": exit_reason,
                "duration_str": duration_str, "sl_hit_prem": sl_hit_prem,
            })

        closed_this_cycle = 0
        recorded_ticks = set()
        for u in updates:
            pair_key = (u["trade_date"], u["underlying"], u["strike"], u["expiry_iso"])
            if global_gap_exit and pair_key in gap_triggered_pairs and u["status"] == "OPEN":
                u["status"] = "CLOSED"
                u["exit_time"] = now_ist_str
                u["exit_reason"] = f"All-Strategy Exit: 20% Leg Gap ({u['leg_gap_pct']:.1f}%)"
                u["duration_str"] = _calc_duration_str(u["entry_time"], now_ist)
                u["sl_hit_prem"] = round(u["combined_now"], 6)
            if u["status"] == "CLOSED":
                closed_this_cycle += 1
                print(f"[Monitor] CLOSED {u['strategy']} {u['underlying']} — {u['exit_reason']} "
                      f"premium_pnl {u['premium_pnl']:.2f} pnl_usd {u['pnl_usd']:.6f}")

            cur.execute(
                """
                UPDATE trades SET
                    min_combined = ?, current_sl = ?, ce_last_price = ?, pe_last_price = ?,
                    combined_last = ?, leg_gap_pct = ?, premium_pnl = ?, pnl_usd = ?, status = ?,
                    exit_time = ?, exit_reason = ?,
                    duration_str = COALESCE(duration_str, ?),
                    sl_hit_premium = COALESCE(sl_hit_premium, ?)
                WHERE id = ?
                """,
                (
                    u["min_combined"], u["current_sl"], u["ce_price"], u["pe_price"],
                    u["combined_now"], u["leg_gap_pct"], u["premium_pnl"], u["pnl_usd"], u["status"],
                    u["exit_time"], u["exit_reason"],
                    u["duration_str"], u["sl_hit_prem"],
                    u["id"],
                ),
            )

            if pair_key not in recorded_ticks:
                recorded_ticks.add(pair_key)
                main_sl = u["current_sl"] if u["strategy"] == "MAIN_TSL10" else (u["min_combined"] * 1.10)
                cur.execute(
                    """
                    INSERT INTO straddle_ticks (
                        trade_date, underlying, strike, expiry_iso, timestamp_ist,
                        ce_price, pe_price, combined_price, main_sl_level, leg_gap_pct
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        today_str, u["underlying"], u["strike"], u["expiry_iso"], now_ist_str,
                        u["ce_price"], u["pe_price"], u["combined_now"], main_sl, u["leg_gap_pct"],
                    ),
                )

        conn.commit()
        conn.close()
        return {
            "open": len([u for u in updates if u["status"] == "OPEN"]),
            "closed_this_cycle": closed_this_cycle,
            "checked_at": now_ist_str,
        }


# Backwards-compatible name used by app.py / worker.py
def monitor_once():
    return monitor_open_positions()


def daily_summary():
    """Today's trades + PnL, for /report and scripts/daily_report.py."""
    from database import fetch_all

    today_str = datetime.now(IST).strftime("%Y-%m-%d")
    rows = fetch_all(
        "SELECT * FROM trades WHERE trade_date = ? ORDER BY id DESC", (today_str,)
    )
    total_premium = sum(float(r.get("premium_pnl") or 0) for r in rows)
    total_usd = sum(float(r.get("pnl_usd") or 0) for r in rows)
    return {
        "date": today_str,
        "entry_time": f"{ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST",
        "monitor_interval_seconds": MONITOR_INTERVAL_SECONDS,
        "open": sum(1 for r in rows if r.get("status") == "OPEN"),
        "closed": sum(1 for r in rows if r.get("status") == "CLOSED"),
        "total_premium_pnl": round(total_premium, 4),
        "total_pnl_usd": round(total_usd, 6),
        "trades": rows,
    }


def _no_late_entry_check():
    """Log only. Never enter late: if today has no entry and it is
    already past 09:30 IST, that day is skipped — wait for tomorrow."""
    now_ist = datetime.now(IST)
    entry_today = now_ist.replace(hour=ENTRY_HOUR, minute=ENTRY_MINUTE, second=0, microsecond=0)
    if now_ist > entry_today:
        from database import fetch_all
        today_str = now_ist.strftime("%Y-%m-%d")
        existing = fetch_all("SELECT COUNT(*) AS n FROM trades WHERE trade_date = ?", (today_str,))
        if existing and existing[0].get("n", 0) == 0:
            print(f"[Exact0930] Worker started after {ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST "
                  f"with no entry today — NO late entry. Waiting for tomorrow at "
                  f"{ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST.")


def start_background_engine():
    """Starts the persistent scheduler once per worker process.

    NOTE: app.py (Streamlit UI) does NOT call this any more. Only
    worker.py calls it, so the engine runs without any login / browser.
    """
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    init_db()
    _scheduler = BackgroundScheduler(timezone=IST)

    _scheduler.add_job(
        execute_930_entry,
        trigger="cron",
        hour=ENTRY_HOUR,
        minute=ENTRY_MINUTE,
        second=0,
        id="daily_930_entry",
        replace_existing=True,
        misfire_grace_time=60,
        coalesce=True,
    )

    _scheduler.add_job(
        monitor_open_positions,
        trigger="interval",
        seconds=MONITOR_INTERVAL_SECONDS,
        id="live_position_monitor",
        replace_existing=True,
        misfire_grace_time=60,
        coalesce=True,
    )

    _scheduler.start()
    print(f"[Engine] Started — entry EXACTLY {ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST daily, "
          f"no late entry, monitor every {MONITOR_INTERVAL_SECONDS}s")
    _no_late_entry_check()
    return _scheduler
