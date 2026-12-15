"""
algo_engine.py — v4

3 strategies, paper short straddles, BTC + ETH.

MAIN_TSL20     — 09:30 IST daily, nearest expiry, ATM,
                 exit when combined rises 20% above entry.

SUB1_TSL10     — 09:30 IST daily, nearest expiry, ATM,
                 exit when combined rises 10% above entry.

SUB2_WEEKLY    — 11:00 IST MONDAY ONLY, Friday expiry (nearest Friday),
                 ATM with CE/PE gap ≤ 20%, exit when combined rises 30%.
                 If today is not Monday, no entry for SUB2_WEEKLY.

All strategies:
  - Fixed SL above entry, no trailing.
  - Exit on SL hit OR on expiry.
  - Monitor every 60 seconds — real live prices fetched each cycle.
  - On exit: ce_exit_price, pe_exit_price, combined_exit saved.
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

# SUB2_WEEKLY enters only on Monday at 11:00 IST
WEEKLY_ENTRY_HOUR   = 11
WEEKLY_ENTRY_MINUTE = 0
WEEKLY_ENTRY_WEEKDAY = 0  # 0 = Monday

STRATEGIES = {
    "MAIN_TSL20":   {"sl_pct": 0.20, "expiry": "nearest", "strike_mode": "atm"},
    "SUB1_TSL10":   {"sl_pct": 0.10, "expiry": "nearest", "strike_mode": "atm"},
    "SUB2_WEEKLY":  {"sl_pct": 0.30, "expiry": "friday",  "strike_mode": "balanced_atm"},
}


def _extract_price(ticker: dict) -> float:
    for field in ("mark_price", "close", "spot_price"):
        val = ticker.get(field)
        if val is not None:
            try:
                f = float(val)
                if f > 0:
                    return f
            except Exception:
                pass
    quotes = ticker.get("quotes", {})
    bid = float(quotes.get("best_bid") or 0)
    ask = float(quotes.get("best_ask") or 0)
    if bid > 0 and ask > 0:
        return (bid + ask) / 2.0
    return 0.0


def _pnl(combined_entry, combined_now, contract_value, lots):
    premium_pnl = float(combined_entry) - float(combined_now)
    pnl_usd     = premium_pnl * float(contract_value or 0) * int(lots or 1)
    return round(premium_pnl, 4), round(pnl_usd, 6)


def _pick_friday_expiry(expiries):
    """Return the nearest expiry whose settlement day is Friday (weekday==4)."""
    now_ts = int(time.time())
    for exp in expiries:
        if exp["ts"] <= now_ts:
            continue
        dt_utc = datetime.fromisoformat(exp["iso"].replace("Z", "+00:00"))
        dt_ist = dt_utc.astimezone(IST)
        if dt_ist.weekday() == 4:          # Friday
            return exp
    # Fallback: any future expiry
    for exp in expiries:
        if exp["ts"] > now_ts:
            return exp
    return expiries[-1] if expiries else None


def _pick_nearest_expiry(expiries):
    now_ts = int(time.time())
    for exp in expiries:
        if exp["ts"] > now_ts:
            return exp
    return expiries[-1] if expiries else None


def _is_weekly_entry_time(now_ist: datetime) -> bool:
    """True only on Monday at or after 11:00 IST."""
    return (now_ist.weekday() == WEEKLY_ENTRY_WEEKDAY and
            now_ist.hour == WEEKLY_ENTRY_HOUR and
            now_ist.minute == WEEKLY_ENTRY_MINUTE)


def execute_930_entry(force_now: bool = False):
    """
    Daily entry at 09:30 IST for MAIN_TSL20 and SUB1_TSL10.
    SUB2_WEEKLY only enters on Monday at 11:00 IST via execute_weekly_entry().
    force_now=True skips the Monday/time check and enters all 3 strategies.
    """
    with _lock:
        if get_setting("broker_connected", "true") != "true":
            print("[AlgoEntry] broker_connected is not true — skipped")
            return 0

        now_ist   = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")
        inserted  = 0

        conn = get_conn()
        cur  = conn.cursor()

        if not force_now:
            cur.execute(
                "SELECT DISTINCT underlying, strategy FROM trades WHERE trade_date=?",
                (today_str,),
            )
            already = {(r["underlying"], r["strategy"]) for r in cur.fetchall()}
        else:
            already = set()

        selected_coins = json.loads(get_setting("selected_coins", '["BTC","ETH"]'))
        lots   = int(get_setting("lots_per_leg", "1"))
        client = DeltaExchangeClient(
            get_setting("api_key", ""),
            get_setting("api_secret", ""),
        )

        try:
            catalog = client.get_option_underlyings_and_expiries()
        except Exception as e:
            print(f"[AlgoEntry] catalog fetch failed: {e}")
            conn.close()
            return 0

        # Which strategies to enter now
        if force_now:
            strategies_to_enter = [
                code for code in STRATEGIES
                if get_setting(f"strat_on_{code}", "true") == "true"
            ]
        else:
            # 09:30 run: only daily strategies
            strategies_to_enter = [
                code for code in ("MAIN_TSL20", "SUB1_TSL10")
                if get_setting(f"strat_on_{code}", "true") == "true"
            ]

        if not strategies_to_enter:
            print("[AlgoEntry] No strategies ON.")
            conn.close()
            return 0

        entry_time_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")

        for coin in selected_coins:
            if coin not in catalog or not catalog[coin]["expiries"]:
                continue

            contract_value = catalog[coin]["contract_value"]
            expiries       = catalog[coin]["expiries"]

            for strat_code in strategies_to_enter:
                if (coin, strat_code) in already:
                    print(f"[AlgoEntry] {strat_code} {coin} already entered today — skip")
                    continue

                cfg = STRATEGIES[strat_code]

                # Pick expiry
                if cfg["expiry"] == "friday":
                    exp = _pick_friday_expiry(expiries)
                else:
                    exp = _pick_nearest_expiry(expiries)

                if exp is None:
                    print(f"[AlgoEntry] No expiry found for {coin} {strat_code}")
                    continue

                exp_iso = exp["iso"]
                exp_ts  = exp["ts"]
                dt_utc  = datetime.fromisoformat(exp_iso.replace("Z", "+00:00"))
                ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

                try:
                    tickers = client.get_tickers_by_underlying(coin, expiry_date_ddmmyyyy=ddmmyyyy)
                except Exception as e:
                    print(f"[AlgoEntry] ticker error {coin} {strat_code}: {e}")
                    continue
                if not tickers:
                    continue

                spot_price  = float(tickers[0].get("spot_price") or 0)
                strikes_map = {}
                for t in tickers:
                    s2    = float(t.get("strike_price") or 0)
                    ctype = t.get("contract_type")
                    if s2 <= 0 or ctype not in ("call_options", "put_options"):
                        continue
                    if spot_price <= 0 and t.get("spot_price"):
                        spot_price = float(t["spot_price"])
                    strikes_map.setdefault(s2, {})[ctype] = t

                valid_strikes = [
                    s for s, legs in strikes_map.items()
                    if "call_options" in legs and "put_options" in legs
                ]
                if not valid_strikes or spot_price <= 0:
                    continue

                # Strike selection
                if cfg["strike_mode"] == "balanced_atm":
                    # Pick the near-ATM strike with the most balanced CE/PE gap (≤20%)
                    atm_ordered = sorted(valid_strikes, key=lambda s: abs(s - spot_price))
                    best_strike = None
                    best_gap    = float("inf")
                    for s in atm_ordered[:15]:
                        ce_p = _extract_price(strikes_map[s]["call_options"])
                        pe_p = _extract_price(strikes_map[s]["put_options"])
                        if ce_p <= 0 or pe_p <= 0:
                            continue
                        gap = abs(ce_p - pe_p) / (ce_p + pe_p) * 100
                        if gap < best_gap:
                            best_gap    = gap
                            best_strike = s
                        if gap <= 20:
                            break
                    if best_strike is None:
                        print(f"[AlgoEntry] No balanced strike for {coin} {strat_code} — skip")
                        continue
                    atm_strike = best_strike
                    print(f"[AlgoEntry] {strat_code} {coin} balanced strike={atm_strike} gap={best_gap:.1f}%")
                else:
                    # ATM — nearest to spot
                    atm_strike = min(valid_strikes, key=lambda s: abs(s - spot_price))

                ce_ticker = strikes_map[atm_strike]["call_options"]
                pe_ticker = strikes_map[atm_strike]["put_options"]
                ce_price  = _extract_price(ce_ticker)
                pe_price  = _extract_price(pe_ticker)
                if ce_price <= 0 or pe_price <= 0:
                    continue

                combined_entry = ce_price + pe_price
                sl_level       = combined_entry * (1.0 + cfg["sl_pct"])
                leg_gap_pct    = abs(ce_price - pe_price) / combined_entry * 100

                cur.execute(
                    """
                    INSERT INTO trades (
                        trade_date, strategy, underlying, expiry_iso, expiry_ts, strike,
                        ce_symbol, pe_symbol, contract_value, lots, entry_time,
                        ce_entry_price, pe_entry_price, combined_entry, min_combined,
                        current_sl, ce_last_price, pe_last_price, combined_last,
                        leg_gap_pct, pnl_usd, premium_pnl, status, exit_time, exit_reason
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'OPEN',NULL,NULL)
                    """,
                    (
                        today_str, strat_code, coin, exp_iso, exp_ts, atm_strike,
                        ce_ticker["symbol"], pe_ticker["symbol"],
                        contract_value, lots, entry_time_str,
                        ce_price, pe_price, combined_entry, combined_entry,
                        sl_level, ce_price, pe_price, combined_entry,
                        round(leg_gap_pct, 2), 0.0, 0.0,
                    ),
                )
                inserted += 1
                print(f"[AlgoEntry] ENTERED {today_str} {strat_code} {coin} "
                      f"strike={atm_strike} CE={ce_price:.2f} PE={pe_price:.2f} "
                      f"combined={combined_entry:.2f} SL={sl_level:.2f} expiry={ddmmyyyy} "
                      f"gap={leg_gap_pct:.1f}%")

        conn.commit()
        conn.close()
        print(f"[AlgoEntry] Done — {inserted} trade(s) inserted")
        return inserted


def execute_weekly_entry():
    """11:00 IST Monday entry for SUB2_WEEKLY only."""
    now_ist = datetime.now(IST)
    if now_ist.weekday() != WEEKLY_ENTRY_WEEKDAY:
        return 0  # not Monday, skip silently
    if get_setting(f"strat_on_SUB2_WEEKLY", "true") != "true":
        return 0

    print(f"[WeeklyEntry] Monday 11:00 IST — entering SUB2_WEEKLY")

    with _lock:
        today_str = now_ist.strftime("%Y-%m-%d")
        conn = get_conn()
        cur  = conn.cursor()
        cur.execute(
            "SELECT COUNT(*) AS n FROM trades WHERE trade_date=? AND strategy='SUB2_WEEKLY'",
            (today_str,),
        )
        row = cur.fetchone()
        conn.close()
        if row and int(row.get("n", 0) or 0) > 0:
            print("[WeeklyEntry] SUB2_WEEKLY already entered today — skip")
            return 0

    # Temporarily allow force entry for SUB2_WEEKLY only by patching already set
    # We reuse execute_930_entry logic but inject SUB2_WEEKLY
    with _lock:
        conn = get_conn()
        cur  = conn.cursor()

        selected_coins = json.loads(get_setting("selected_coins", '["BTC","ETH"]'))
        lots   = int(get_setting("lots_per_leg", "1"))
        client = DeltaExchangeClient(
            get_setting("api_key", ""),
            get_setting("api_secret", ""),
        )
        try:
            catalog = client.get_option_underlyings_and_expiries()
        except Exception as e:
            print(f"[WeeklyEntry] catalog error: {e}")
            conn.close()
            return 0

        cfg = STRATEGIES["SUB2_WEEKLY"]
        entry_time_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
        today_str      = now_ist.strftime("%Y-%m-%d")
        inserted       = 0

        for coin in selected_coins:
            if coin not in catalog or not catalog[coin]["expiries"]:
                continue
            contract_value = catalog[coin]["contract_value"]
            expiries       = catalog[coin]["expiries"]
            exp = _pick_friday_expiry(expiries)
            if exp is None:
                continue

            exp_iso  = exp["iso"]
            exp_ts   = exp["ts"]
            dt_utc   = datetime.fromisoformat(exp_iso.replace("Z", "+00:00"))
            ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

            try:
                tickers = client.get_tickers_by_underlying(coin, expiry_date_ddmmyyyy=ddmmyyyy)
            except Exception as e:
                print(f"[WeeklyEntry] ticker error {coin}: {e}")
                continue
            if not tickers:
                continue

            spot_price  = float(tickers[0].get("spot_price") or 0)
            strikes_map = {}
            for t in tickers:
                s2    = float(t.get("strike_price") or 0)
                ctype = t.get("contract_type")
                if s2 <= 0 or ctype not in ("call_options", "put_options"):
                    continue
                strikes_map.setdefault(s2, {})[ctype] = t

            valid_strikes = [
                s for s, legs in strikes_map.items()
                if "call_options" in legs and "put_options" in legs
            ]
            if not valid_strikes or spot_price <= 0:
                continue

            atm_ordered = sorted(valid_strikes, key=lambda s: abs(s - spot_price))
            best_strike = None
            best_gap    = float("inf")
            for s in atm_ordered[:15]:
                ce_p = _extract_price(strikes_map[s]["call_options"])
                pe_p = _extract_price(strikes_map[s]["put_options"])
                if ce_p <= 0 or pe_p <= 0:
                    continue
                gap = abs(ce_p - pe_p) / (ce_p + pe_p) * 100
                if gap < best_gap:
                    best_gap    = gap
                    best_strike = s
                if gap <= 20:
                    break
            if best_strike is None:
                continue

            ce_ticker = strikes_map[best_strike]["call_options"]
            pe_ticker = strikes_map[best_strike]["put_options"]
            ce_price  = _extract_price(ce_ticker)
            pe_price  = _extract_price(pe_ticker)
            if ce_price <= 0 or pe_price <= 0:
                continue

            combined_entry = ce_price + pe_price
            sl_level       = combined_entry * (1.0 + cfg["sl_pct"])
            leg_gap_pct    = abs(ce_price - pe_price) / combined_entry * 100

            cur.execute(
                """
                INSERT INTO trades (
                    trade_date, strategy, underlying, expiry_iso, expiry_ts, strike,
                    ce_symbol, pe_symbol, contract_value, lots, entry_time,
                    ce_entry_price, pe_entry_price, combined_entry, min_combined,
                    current_sl, ce_last_price, pe_last_price, combined_last,
                    leg_gap_pct, pnl_usd, premium_pnl, status, exit_time, exit_reason
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'OPEN',NULL,NULL)
                """,
                (
                    today_str, "SUB2_WEEKLY", coin, exp_iso, exp_ts, best_strike,
                    ce_ticker["symbol"], pe_ticker["symbol"],
                    contract_value, lots, entry_time_str,
                    ce_price, pe_price, combined_entry, combined_entry,
                    sl_level, ce_price, pe_price, combined_entry,
                    round(leg_gap_pct, 2), 0.0, 0.0,
                ),
            )
            inserted += 1
            print(f"[WeeklyEntry] SUB2_WEEKLY {coin} strike={best_strike} "
                  f"CE={ce_price:.2f} PE={pe_price:.2f} combined={combined_entry:.2f} "
                  f"SL={sl_level:.2f} expiry={ddmmyyyy} gap={leg_gap_pct:.1f}%")

        conn.commit()
        conn.close()
        return inserted


def _calc_duration_str(entry_time_str: str, exit_dt: datetime) -> str:
    try:
        entry_dt = datetime.strptime(entry_time_str.replace(" IST", ""), "%Y-%m-%d %H:%M:%S")
        entry_dt = IST.localize(entry_dt)
        diff     = max(int((exit_dt - entry_dt).total_seconds()), 0)
        h, rem   = divmod(diff, 3600)
        m, s     = divmod(rem, 60)
        if h > 0:
            return f"{h}h {m}m {s}s"
        elif m > 0:
            return f"{m}m {s}s"
        else:
            return f"{s}s"
    except Exception:
        return "-"


def monitor_open_positions():
    """
    Runs every 60 seconds.
    - Fetches live CE and PE prices for every open trade.
    - Updates ce_last_price, pe_last_price, combined_last every cycle.
    - Closes trade if combined >= SL level OR expiry passed.
    - On close: saves ce_exit_price, pe_exit_price, combined_exit,
      exit_time, exit_reason, duration_str, premium_pnl, pnl_usd.
    - Records one tick per coin per cycle for the chart.
    """
    with _lock:
        conn = get_conn()
        cur  = conn.cursor()
        cur.execute("SELECT * FROM trades WHERE status='OPEN'")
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

        # Fetch all live prices in one pass (deduplicated by symbol)
        price_cache    = {}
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
                    print(f"[Monitor] {sym} = {p:.4f}")
            except Exception as e:
                print(f"[Monitor] price error {sym}: {e}")

        updates           = []
        closed_this_cycle = 0

        for t in open_trades:
            # Use fresh price if fetched, else keep last known
            ce_price = float(price_cache.get(t["ce_symbol"]) or t["ce_last_price"] or t["ce_entry_price"])
            pe_price = float(price_cache.get(t["pe_symbol"]) or t["pe_last_price"] or t["pe_entry_price"])

            combined_now   = round(ce_price + pe_price, 4)
            combined_entry = float(t["combined_entry"])
            current_sl     = float(t["current_sl"])

            prev_min = float(t["min_combined"] or combined_entry)
            prev_max = float(t.get("max_combined") or combined_entry)
            min_combined = min(prev_min, combined_now)
            max_combined = max(prev_max, combined_now)

            premium_pnl, pnl_usd = _pnl(combined_entry, combined_now,
                                          t["contract_value"], t["lots"])

            status       = "OPEN"
            exit_time    = None
            exit_reason  = None
            duration_str = None
            sl_hit_prem  = None
            ce_exit      = None
            pe_exit      = None

            # ── Expiry check ──
            try:
                exp_ts_int = int(float(t["expiry_ts"]))
            except Exception:
                exp_ts_int = 0

            if exp_ts_int > 0 and now_ts >= exp_ts_int:
                status       = "CLOSED"
                exit_time    = now_ist_str
                exit_reason  = (f"Expired & Settled — "
                                f"CE exit: {ce_price:.4f} | PE exit: {pe_price:.4f} | "
                                f"Combined exit: {combined_now:.4f}")
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem  = round(combined_now, 4)
                ce_exit      = round(ce_price, 4)
                pe_exit      = round(pe_price, 4)

            # ── SL check ──
            elif combined_now >= current_sl:
                cfg     = STRATEGIES.get(t["strategy"], {})
                sl_pct  = int(cfg.get("sl_pct", 0) * 100)
                status       = "CLOSED"
                exit_time    = now_ist_str
                exit_reason  = (f"{sl_pct}% SL Hit — "
                                f"Entry: {combined_entry:.4f} | "
                                f"SL Level: {current_sl:.4f} | "
                                f"CE exit: {ce_price:.4f} | PE exit: {pe_price:.4f} | "
                                f"Combined exit: {combined_now:.4f}")
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem  = round(combined_now, 4)
                ce_exit      = round(ce_price, 4)
                pe_exit      = round(pe_price, 4)

            if status == "CLOSED":
                closed_this_cycle += 1
                print(f"[Monitor] CLOSED {t['strategy']} {t['underlying']} "
                      f"| {exit_reason} | premium_pnl={premium_pnl:.4f}")

            updates.append({
                "id":           t["id"],
                "trade_date":   t["trade_date"],
                "underlying":   t["underlying"],
                "strike":       t["strike"],
                "expiry_iso":   t["expiry_iso"],
                "entry_time":   t["entry_time"],
                "ce_price":     ce_price,
                "pe_price":     pe_price,
                "combined_now": combined_now,
                "min_combined": min_combined,
                "max_combined": max_combined,
                "current_sl":   current_sl,
                "premium_pnl":  premium_pnl,
                "pnl_usd":      pnl_usd,
                "status":       status,
                "exit_time":    exit_time,
                "exit_reason":  exit_reason,
                "duration_str": duration_str,
                "sl_hit_prem":  sl_hit_prem,
                "ce_exit":      ce_exit,
                "pe_exit":      pe_exit,
            })

        recorded_ticks = set()
        tick_time = now_ist_str   # always use current time for ticks

        for u in updates:
            # Always update live prices (even for open trades)
            cur.execute(
                """
                UPDATE trades SET
                    min_combined=?,
                    max_combined=?,
                    ce_last_price=?,
                    pe_last_price=?,
                    combined_last=?,
                    premium_pnl=?,
                    pnl_usd=?,
                    status=?,
                    exit_time=CASE WHEN ? IS NOT NULL THEN ? ELSE exit_time END,
                    exit_reason=CASE WHEN ? IS NOT NULL THEN ? ELSE exit_reason END,
                    duration_str=CASE WHEN ? IS NOT NULL THEN ? ELSE duration_str END,
                    sl_hit_premium=CASE WHEN ? IS NOT NULL THEN ? ELSE sl_hit_premium END
                WHERE id=?
                """,
                (
                    u["min_combined"], u["max_combined"],
                    u["ce_price"], u["pe_price"], u["combined_now"],
                    u["premium_pnl"], u["pnl_usd"],
                    u["status"],
                    u["exit_time"],    u["exit_time"],
                    u["exit_reason"],  u["exit_reason"],
                    u["duration_str"], u["duration_str"],
                    u["sl_hit_prem"],  u["sl_hit_prem"],
                    u["id"],
                ),
            )

            # One tick per unique coin/strike/expiry per cycle
            pair_key = (u["trade_date"], u["underlying"], u["strike"], u["expiry_iso"])
            if pair_key not in recorded_ticks:
                recorded_ticks.add(pair_key)
                cur.execute(
                    """
                    INSERT INTO straddle_ticks (
                        trade_date, underlying, strike, expiry_iso, timestamp_ist,
                        ce_price, pe_price, combined_price, main_sl_level, leg_gap_pct
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        today_str, u["underlying"], u["strike"], u["expiry_iso"],
                        tick_time,
                        u["ce_price"], u["pe_price"], u["combined_now"], u["current_sl"],
                        round(abs(u["ce_price"] - u["pe_price"]) / max(u["combined_now"], 0.0001) * 100, 2),
                    ),
                )

        conn.commit()
        conn.close()
        return {
            "open":              len([u for u in updates if u["status"] == "OPEN"]),
            "closed_this_cycle": closed_this_cycle,
            "checked_at":        tick_time,
        }


def monitor_once():
    return monitor_open_positions()


def daily_summary():
    from database import fetch_all
    today_str     = datetime.now(IST).strftime("%Y-%m-%d")
    rows          = fetch_all("SELECT * FROM trades WHERE trade_date=? ORDER BY id DESC", (today_str,))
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
        rows      = fetch_all(
            "SELECT COUNT(*) AS n FROM trades WHERE trade_date=? AND strategy IN ('MAIN_TSL20','SUB1_TSL10')",
            (today_str,)
        )
        if rows and int(rows[0].get("n", 0) or 0) == 0:
            print(f"[Exact0930] Started after {ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST "
                  f"with no daily entry today — NO late entry. Waiting for tomorrow.")


def start_background_engine():
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    init_db()
    _scheduler = BackgroundScheduler(timezone=IST)

    # Daily 09:30 entry — MAIN_TSL20 + SUB1_TSL10
    _scheduler.add_job(
        execute_930_entry,
        trigger="cron",
        hour=ENTRY_HOUR, minute=ENTRY_MINUTE, second=0,
        id="daily_930_entry",
        replace_existing=True,
        misfire_grace_time=60,
        coalesce=True,
    )

    # Monday 11:00 entry — SUB2_WEEKLY
    _scheduler.add_job(
        execute_weekly_entry,
        trigger="cron",
        day_of_week="mon",
        hour=WEEKLY_ENTRY_HOUR, minute=WEEKLY_ENTRY_MINUTE, second=0,
        id="weekly_1100_entry",
        replace_existing=True,
        misfire_grace_time=60,
        coalesce=True,
    )

    # Monitor every 60 seconds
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
    print(f"[Engine] Started — daily entry {ENTRY_HOUR:02d}:{ENTRY_MINUTE:02d} IST | "
          f"weekly Monday {WEEKLY_ENTRY_HOUR:02d}:{WEEKLY_ENTRY_MINUTE:02d} IST | "
          f"monitor every {MONITOR_INTERVAL_SECONDS}s")
    _no_late_entry_check()
    return _scheduler
