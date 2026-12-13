"""
algo_engine.py — v3

3 strategies, all paper short straddles, BTC + ETH, 09:30 IST daily.

MAIN_TSL20  — nearest expiry, ATM strike, exit when combined premium
              rises 20% above entry. Entry=400 → exit at 480.

SUB1_TSL10  — nearest expiry, ATM strike, exit when combined premium
              rises 10% above entry. Entry=400 → exit at 440.

SUB2_WEEKLY300 — weekly expiry (7+ days out), scan all strikes, pick
              the strike where combined CE+PE premium is closest to 300,
              exit when combined rises 30% above entry.
              Entry=290 → exit at 377. Entry=310 → exit at 403.

No trailing SL. No gap exit. Fixed % above entry only.
09:30 IST entry, misfire_grace_time=60s, no late entry.
Monitor every 60 seconds.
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

ENTRY_HOUR   = int(os.environ.get("ENTRY_HOUR",   "9"))
ENTRY_MINUTE = int(os.environ.get("ENTRY_MINUTE", "30"))
MONITOR_INTERVAL_SECONDS = int(os.environ.get("MONITOR_INTERVAL_SECONDS", "60"))

STRATEGIES = {
    "MAIN_TSL20":      {"sl_pct": 0.20, "expiry": "nearest", "target_premium": None},
    "SUB1_TSL10":      {"sl_pct": 0.10, "expiry": "nearest", "target_premium": None},
    "SUB2_WEEKLY300":  {"sl_pct": 0.30, "expiry": "weekly",  "target_premium": "balanced_atm"},
}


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
    pnl_usd     = premium_pnl * float(contract_value or 0) * int(lots or 1)
    return premium_pnl, pnl_usd


def _pick_weekly_expiry(expiries):
    """Return the first expiry that is 7+ days away (weekly chain)."""
    now_ts = int(time.time())
    seven_days = 7 * 86400
    for exp in expiries:
        if exp["ts"] - now_ts >= seven_days:
            return exp
    # Fallback: last available expiry
    return expiries[-1] if expiries else None


def execute_930_entry(force_now: bool = False):
    """09:30 IST daily entry. Returns number of trades inserted."""
    with _lock:
        if get_setting("broker_connected", "true") != "true":
            print("[AlgoEntry] broker_connected is not true — entry skipped")
            return 0

        now_ist   = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        inserted  = 0

        conn = get_conn()
        cur  = conn.cursor()

        if not force_now:
            cur.execute(
                "SELECT DISTINCT underlying, strategy FROM trades WHERE trade_date = ?",
                (today_str,),
            )
            already = {(r["underlying"], r["strategy"]) for r in cur.fetchall()}
        else:
            already = set()

        selected_coins = json.loads(get_setting("selected_coins", '["BTC", "ETH"]'))
        lots   = int(get_setting("lots_per_leg", "1"))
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
            code for code in STRATEGIES
            if get_setting(f"strat_on_{code}", "true") == "true"
        ]
        if not strategies_on:
            print("[AlgoEntry] *** ALL STRATEGIES ARE OFF — no entry. ***")
            conn.close()
            return 0

        entry_time_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")

        for coin in selected_coins:
            if coin not in catalog or not catalog[coin]["expiries"]:
                continue

            contract_value = catalog[coin]["contract_value"]
            expiries       = catalog[coin]["expiries"]

            for strat_code in strategies_on:
                if (coin, strat_code) in already:
                    continue

                cfg = STRATEGIES[strat_code]

                # Pick expiry
                if cfg["expiry"] == "weekly":
                    exp = _pick_weekly_expiry(expiries)
                else:
                    exp = expiries[0]

                if exp is None:
                    continue

                exp_iso = exp["iso"]
                exp_ts  = exp["ts"]

                dt_utc   = datetime.fromisoformat(exp_iso.replace("Z", "+00:00"))
                ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

                try:
                    tickers = client.get_tickers_by_underlying(coin, expiry_date_ddmmyyyy=ddmmyyyy)
                except Exception as e:
                    print(f"[AlgoEntry] Ticker error {coin} {strat_code}: {e}")
                    continue
                if not tickers:
                    continue

                spot_price  = float(tickers[0].get("spot_price") or 0)
                strikes_map = {}
                for t in tickers:
                    strike = float(t.get("strike_price") or 0)
                    ctype  = t.get("contract_type")
                    if strike <= 0 or ctype not in ("call_options", "put_options"):
                        continue
                    if spot_price <= 0 and t.get("spot_price"):
                        spot_price = float(t["spot_price"])
                    strikes_map.setdefault(strike, {})[ctype] = t

                valid_strikes = [
                    s for s, legs in strikes_map.items()
                    if "call_options" in legs and "put_options" in legs
                ]
                if not valid_strikes or spot_price <= 0:
                    continue

                # Strike selection
                if cfg["target_premium"] == "balanced_atm":
                    # Weekly strategy: pick the ATM strike that has the most
                    # balanced CE/PE premiums (gap <= 20% of combined).
                    # Sort valid strikes by distance from spot, then filter
                    # by balance. Take the best balanced one; if none passes
                    # 20%, take the least-unbalanced near-ATM strike.
                    atm_ordered = sorted(valid_strikes, key=lambda s: abs(s - spot_price))
                    best_strike = None
                    best_gap    = float("inf")
                    for s in atm_ordered[:10]:   # check 10 nearest-ATM strikes
                        ce_p = _extract_price(strikes_map[s]["call_options"])
                        pe_p = _extract_price(strikes_map[s]["put_options"])
                        if ce_p <= 0 or pe_p <= 0:
                            continue
                        comb = ce_p + pe_p
                        gap  = abs(ce_p - pe_p) / comb * 100
                        if gap < best_gap:
                            best_gap    = gap
                            best_strike = s
                        if gap <= 20:            # first balanced near-ATM wins
                            break
                    if best_strike is None:
                        continue
                    atm_strike = best_strike
                    print(f"[AlgoEntry] {strat_code} {coin} weekly strike={atm_strike} "
                          f"gap={best_gap:.1f}% (<=20% = balanced)")
                elif cfg["target_premium"] is not None:
                    # Legacy numeric target — nearest combined to target value
                    target     = cfg["target_premium"]
                    best_strike = None
                    best_diff   = float("inf")
                    for s in valid_strikes:
                        ce_p = _extract_price(strikes_map[s]["call_options"])
                        pe_p = _extract_price(strikes_map[s]["put_options"])
                        if ce_p <= 0 or pe_p <= 0:
                            continue
                        diff = abs((ce_p + pe_p) - target)
                        if diff < best_diff:
                            best_diff   = diff
                            best_strike = s
                    if best_strike is None:
                        continue
                    atm_strike = best_strike
                else:
                    # Nearest to spot (ATM)
                    atm_strike = min(valid_strikes, key=lambda s: abs(s - spot_price))

                ce_ticker = strikes_map[atm_strike]["call_options"]
                pe_ticker = strikes_map[atm_strike]["put_options"]
                ce_price  = _extract_price(ce_ticker)
                pe_price  = _extract_price(pe_ticker)
                if ce_price <= 0 or pe_price <= 0:
                    continue

                combined_entry = ce_price + pe_price
                # Fixed SL = entry + sl_pct * entry
                sl_level = combined_entry * (1.0 + cfg["sl_pct"])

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
                        sl_level, ce_price, pe_price, combined_entry,
                        0.0, 0.0, 0.0,
                    ),
                )
                inserted += 1
                print(f"[AlgoEntry] {today_str} {strat_code} {coin} strike={atm_strike} "
                      f"CE={ce_price:.2f} PE={pe_price:.2f} combined={combined_entry:.2f} "
                      f"SL={sl_level:.2f} expiry={ddmmyyyy}")

        conn.commit()
        conn.close()
        print(f"[AlgoEntry] Done — {inserted} trade(s) inserted for {today_str}")
        return inserted


def _calc_duration_str(entry_time_str: str, exit_dt: datetime) -> str:
    try:
        entry_dt = datetime.strptime(entry_time_str.replace(" IST", ""), "%Y-%m-%d %H:%M:%S")
        entry_dt = IST.localize(entry_dt)
        diff     = max(int((exit_dt - entry_dt).total_seconds()), 0)
        hrs, rem  = divmod(diff, 3600)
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
    """One monitor cycle — check prices, apply fixed-% SL, close if hit."""
    with _lock:
        conn = get_conn()
        cur  = conn.cursor()
        cur.execute("SELECT * FROM trades WHERE status = 'OPEN'")
        open_trades = cur.fetchall()

        if not open_trades:
            conn.close()
            return {"open": 0, "closed_this_cycle": 0,
                    "checked_at": datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")}

        client = DeltaExchangeClient(
            get_setting("api_key", ""),
            get_setting("api_secret", ""),
        )

        now_ts      = int(time.time())
        now_ist     = datetime.now(IST)
        now_ist_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
        today_str   = now_ist.strftime("%Y-%m-%d")

        # Fetch all prices in one pass
        price_cache   = {}
        symbols_needed = set()
        for t in open_trades:
            symbols_needed.add(t["ce_symbol"])
            symbols_needed.add(t["pe_symbol"])
        for sym in symbols_needed:
            try:
                tk = client.get_ticker_by_symbol(sym)
                p  = _extract_price(tk)
                if p > 0:
                    price_cache[sym] = p
            except Exception as e:
                print(f"[Monitor] Price fetch error {sym}: {e}")

        updates          = []
        closed_this_cycle = 0

        for t in open_trades:
            ce_price = float(price_cache.get(t["ce_symbol"], t["ce_last_price"]))
            pe_price = float(price_cache.get(t["pe_symbol"], t["pe_last_price"]))

            combined_now   = ce_price + pe_price
            min_combined   = min(float(t["min_combined"]), combined_now)
            max_combined   = max(float(t.get("max_combined") or t["combined_entry"]), combined_now)
            combined_entry = float(t["combined_entry"])
            current_sl     = float(t["current_sl"])   # fixed at entry, never changes

            premium_pnl, pnl_usd = _pnl(combined_entry, combined_now,
                                          t["contract_value"], t["lots"])

            status      = "OPEN"
            exit_time   = None
            exit_reason = None
            duration_str = None
            sl_hit_prem  = None

            if now_ts >= int(t["expiry_ts"]):
                status       = "CLOSED"
                exit_time    = now_ist_str
                exit_reason  = "Expired & Settled"
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem  = round(combined_now, 4)

            elif combined_now >= current_sl:
                cfg     = STRATEGIES.get(t["strategy"], {})
                sl_pct  = int(cfg.get("sl_pct", 0) * 100)
                status       = "CLOSED"
                exit_time    = now_ist_str
                exit_reason  = (f"{sl_pct}% SL Hit — Entry: {combined_entry:.2f} "
                                f"SL: {current_sl:.2f} Exit: {combined_now:.2f}")
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem  = round(combined_now, 4)

            if status == "CLOSED":
                closed_this_cycle += 1
                print(f"[Monitor] CLOSED {t['strategy']} {t['underlying']} "
                      f"— {exit_reason} pnl={premium_pnl:.2f}")

            updates.append({
                "id": t["id"],
                "trade_date": t["trade_date"],
                "underlying": t["underlying"],
                "strike": t["strike"],
                "expiry_iso": t["expiry_iso"],
                "entry_time": t["entry_time"],
                "ce_price": ce_price,
                "pe_price": pe_price,
                "combined_now": combined_now,
                "min_combined": min_combined,
                "max_combined": max_combined,
                "premium_pnl": premium_pnl,
                "pnl_usd": pnl_usd,
                "status": status,
                "exit_time": exit_time,
                "exit_reason": exit_reason,
                "duration_str": duration_str,
                "sl_hit_prem": sl_hit_prem,
            })

        recorded_ticks = set()
        for u in updates:
            cur.execute(
                """
                UPDATE trades SET
                    min_combined=?, max_combined=?, current_sl=?, ce_last_price=?, pe_last_price=?,
                    combined_last=?, leg_gap_pct=0, premium_pnl=?, pnl_usd=?,
                    status=?, exit_time=?, exit_reason=?,
                    duration_str=COALESCE(duration_str, ?),
                    sl_hit_premium=COALESCE(sl_hit_premium, ?)
                WHERE id=?
                """,
                (
                    u["min_combined"], u["max_combined"], u["current_sl"], u["ce_price"], u["pe_price"],
                    u["combined_now"], u["premium_pnl"], u["pnl_usd"],
                    u["status"], u["exit_time"], u["exit_reason"],
                    u["duration_str"], u["sl_hit_prem"],
                    u["id"],
                ),
            )

            # Record one tick per coin per cycle for the chart
            pair_key = (u["trade_date"], u["underlying"], u["strike"], u["expiry_iso"])
            if pair_key not in recorded_ticks:
                recorded_ticks.add(pair_key)
                cur.execute(
                    """
                    INSERT INTO straddle_ticks (
                        trade_date, underlying, strike, expiry_iso, timestamp_ist,
                        ce_price, pe_price, combined_price, main_sl_level, leg_gap_pct
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        today_str, u["underlying"], u["strike"], u["expiry_iso"],
                        u["exit_time"] or datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST"),
                        u["ce_price"], u["pe_price"], u["combined_now"], u["current_sl"],
                    ),
                )

        conn.commit()
        conn.close()
        return {
            "open": len([u for u in updates if u["status"] == "OPEN"]),
            "closed_this_cycle": closed_this_cycle,
            "checked_at": now_ist_str,
        }


def monitor_once():
    return monitor_open_positions()


def daily_summary():
    from database import fetch_all
    today_str    = datetime.now(IST).strftime("%Y-%m-%d")
    rows         = fetch_all("SELECT * FROM trades WHERE trade_date=? ORDER BY id DESC", (today_str,))
    total_premium = sum(float(r.get("premium_pnl") or 0) for r in rows)
    total_usd     = sum(float(r.get("pnl_usd")     or 0) for r in rows)
    return {
        "date":                     today_str,
        "entry_time":               f"{ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST",
        "monitor_interval_seconds": MONITOR_INTERVAL_SECONDS,
        "open":                     sum(1 for r in rows if r.get("status") == "OPEN"),
        "closed":                   sum(1 for r in rows if r.get("status") == "CLOSED"),
        "total_premium_pnl":        round(total_premium, 4),
        "total_pnl_usd":            round(total_usd, 6),
        "trades":                   rows,
    }


def _no_late_entry_check():
    now_ist     = datetime.now(IST)
    entry_today = now_ist.replace(hour=ENTRY_HOUR, minute=ENTRY_MINUTE, second=0, microsecond=0)
    if now_ist > entry_today:
        from database import fetch_all
        today_str = now_ist.strftime("%Y-%m-%d")
        existing  = fetch_all("SELECT COUNT(*) AS n FROM trades WHERE trade_date=?", (today_str,))
        if existing and existing[0].get("n", 0) == 0:
            print(f"[Exact0930] Started after {ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST "
                  f"with no entry today — NO late entry. Waiting for tomorrow.")


def start_background_engine():
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    init_db()
    _scheduler = BackgroundScheduler(timezone=IST)

    _scheduler.add_job(
        execute_930_entry,
        trigger="cron",
        hour=ENTRY_HOUR, minute=ENTRY_MINUTE, second=0,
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
