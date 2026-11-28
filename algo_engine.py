import json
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


def _extract_price(ticker: dict) -> float:
    """Extract live tradable mark/close price from Delta ticker."""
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


def execute_930_entry(force_now: bool = False):
    """
    Executes at 09:30:00 AM IST daily for all tick-marked coins.
    Finds nearest API expiry & ATM strike, sells ATM CE + PE across all 3 strategies.
    Runs every day — if today's entry already exists for a coin+strategy, that coin is skipped.
    """
    with _lock:
        if get_setting("broker_connected", "true") != "true":
            return

        now_ist = datetime.now(IST)
        today_str = now_ist.strftime("%Y-%m-%d")

        conn = get_conn()
        cur = conn.cursor()

        # For non-forced runs: skip coins that already have an entry today
        # (allows re-entry for new coins added during the day without blocking whole run)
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
            return

        for coin in selected_coins:
            if coin not in catalog or not catalog[coin]["expiries"]:
                continue

            # Skip this coin if it was already entered today (non-forced run)
            if coin in already_entered_coins:
                continue

            # Nearest active expiry strictly from Delta API metadata
            nearest_exp = catalog[coin]["expiries"][0]
            exp_iso = nearest_exp["iso"]
            exp_ts = nearest_exp["ts"]
            contract_value = catalog[coin]["contract_value"]

            # Format expiry date DD-MM-YYYY for ticker query
            dt_utc = datetime.fromisoformat(exp_iso.replace("Z", "+00:00"))
            ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

            try:
                tickers = client.get_tickers_by_underlying(coin, expiry_date_ddmmyyyy=ddmmyyyy)
            except Exception as e:
                print(f"[AlgoEntry] Ticker error for {coin}: {e}")
                continue

            if not tickers:
                continue

            # Group tickers by strike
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

            # Filter strikes that have both live Call & Put
            valid_strikes = [
                s for s, legs in strikes_map.items()
                if "call_options" in legs and "put_options" in legs
            ]
            if not valid_strikes or spot_price <= 0:
                continue

            # Find exact At-The-Money (ATM) strike closest to live spot price
            atm_strike = min(valid_strikes, key=lambda s: abs(s - spot_price))
            ce_ticker = strikes_map[atm_strike]["call_options"]
            pe_ticker = strikes_map[atm_strike]["put_options"]

            ce_price = _extract_price(ce_ticker)
            pe_price = _extract_price(pe_ticker)
            if ce_price <= 0 or pe_price <= 0:
                continue

            combined_entry = ce_price + pe_price
            initial_sl = combined_entry * 1.10  # 10% Trailing SL for Main Strategy
            gap_pct = (abs(ce_price - pe_price) / max(ce_price, pe_price)) * 100.0
            entry_time_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")

            all_strategies = [
                ("MAIN_TSL10", initial_sl),   # Main Strategy: 10% Trailing SL on combined premium
                ("SUB1_NOTSL", 0.0),          # Sub-Strategy 1: No SL, hold till exact API expiry
                ("SUB2_GAP20", 0.0),          # Sub-Strategy 2: Exit if CE vs PE gap >= 20%
            ]

            # Only enter strategies that are toggled ON
            strategies = [
                (code, sl) for code, sl in all_strategies
                if get_setting(f"strat_on_{code}", "true") == "true"
            ]

            for strat_code, sl_val in strategies:
                cur.execute(
                    """
                    INSERT INTO trades (
                        trade_date, strategy, underlying, expiry_iso, expiry_ts, strike,
                        ce_symbol, pe_symbol, contract_value, lots, entry_time,
                        ce_entry_price, pe_entry_price, combined_entry, min_combined,
                        current_sl, ce_last_price, pe_last_price, combined_last,
                        leg_gap_pct, pnl_usd, status, exit_time, exit_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', NULL, NULL)
                    """,
                    (
                        today_str, strat_code, coin, exp_iso, exp_ts, atm_strike,
                        ce_ticker["symbol"], pe_ticker["symbol"], contract_value, lots, entry_time_str,
                        ce_price, pe_price, combined_entry, combined_entry,
                        sl_val, ce_price, pe_price, combined_entry,
                        gap_pct, 0.0,
                    ),
                )

        conn.commit()
        conn.close()


def _calc_duration_str(entry_time_str: str, exit_dt: datetime) -> str:
    """Returns human-readable duration like '2h 15m 40s' between entry and exit."""
    try:
        # entry_time_str format: "2026-11-28 09:30:00 IST"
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
    """
    Runs continuously every 10 seconds in background (even if browser is closed).
    - Fetches live CE & PE prices from Delta API
    - Checks API Expiry Settlement
    - Checks Main Strategy 10% Trailing SL
    - Checks Sub-Strategy 2 20% Leg Gap Exit (and optional Global Circuit Breaker)
    - On close: records duration (how long strategy ran) and sl_hit_premium (combined premium at SL)
    - Saves straddle tick snapshots for live charting
    """
    with _lock:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT * FROM trades WHERE status = 'OPEN'")
        open_trades = cur.fetchall()

        if not open_trades:
            conn.close()
            return

        client = DeltaExchangeClient(
            get_setting("api_key", ""),
            get_setting("api_secret", ""),
        )
        global_gap_exit = get_setting("global_gap_exit", "true") == "true"

        now_ts = int(time.time())
        now_ist = datetime.now(IST)
        now_ist_str = now_ist.strftime("%Y-%m-%d %H:%M:%S IST")
        today_str = now_ist.strftime("%Y-%m-%d")

        # Cache live prices per symbol within this cycle to minimise API calls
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

        # Track straddles that trigger the 20% gap rule in this cycle
        gap_triggered_pairs = set()

        # Pass 1: Evaluate live prices, Trailing SL, Expiry, and 20% Gap
        updates = []
        for t in open_trades:
            ce_sym  = t["ce_symbol"]
            pe_sym  = t["pe_symbol"]
            ce_price = price_cache.get(ce_sym, t["ce_last_price"])
            pe_price = price_cache.get(pe_sym, t["pe_last_price"])

            combined_now  = ce_price + pe_price
            min_combined  = min(t["min_combined"], combined_now)

            # Percentage gap between CE and PE live premiums
            max_leg     = max(ce_price, pe_price, 1e-9)
            leg_gap_pct = (abs(ce_price - pe_price) / max_leg) * 100.0

            # Trailing SL — trails down as combined premium decays (MAIN_TSL10 only)
            current_sl = t["current_sl"]
            if t["strategy"] == "MAIN_TSL10":
                current_sl = min_combined * 1.10

            status       = "OPEN"
            exit_time    = None
            exit_reason  = None
            duration_str = None
            sl_hit_prem  = None   # combined premium exactly when SL fired

            # 1. Exact Delta Exchange API contract expiry
            if now_ts >= t["expiry_ts"]:
                status       = "CLOSED"
                exit_time    = now_ist_str
                exit_reason  = "Expired & Settled (API Expiry)"
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                # At expiry combined premium is whatever it settled at
                sl_hit_prem  = round(combined_now, 6)

            # 2. Main Strategy 10% Trailing SL breach
            elif t["strategy"] == "MAIN_TSL10" and combined_now >= current_sl:
                status       = "CLOSED"
                exit_time    = now_ist_str
                exit_reason  = f"10% Trailing SL Hit @ Combined {combined_now:.4f} (SL Level: {current_sl:.4f})"
                duration_str = _calc_duration_str(t["entry_time"], now_ist)
                sl_hit_prem  = round(combined_now, 6)   # premium at which SL triggered

            # 3. Sub-Strategy 2 — 20% premium gap between CE and PE legs
            elif leg_gap_pct >= 20.0:
                gap_triggered_pairs.add((t["trade_date"], t["underlying"], t["strike"], t["expiry_iso"]))
                if t["strategy"] == "SUB2_GAP20":
                    status       = "CLOSED"
                    exit_time    = now_ist_str
                    exit_reason  = f"20% Leg Gap Exit — CE: {ce_price:.4f} | PE: {pe_price:.4f} | Gap: {leg_gap_pct:.1f}%"
                    duration_str = _calc_duration_str(t["entry_time"], now_ist)
                    sl_hit_prem  = round(combined_now, 6)

            updates.append({
                "id":           t["id"],
                "trade_date":   t["trade_date"],
                "strategy":     t["strategy"],
                "underlying":   t["underlying"],
                "strike":       t["strike"],
                "expiry_iso":   t["expiry_iso"],
                "entry_time":   t["entry_time"],
                "ce_price":     ce_price,
                "pe_price":     pe_price,
                "combined_now": combined_now,
                "min_combined": min_combined,
                "current_sl":   current_sl,
                "leg_gap_pct":  leg_gap_pct,
                "status":       status,
                "exit_time":    exit_time,
                "exit_reason":  exit_reason,
                "duration_str": duration_str,
                "sl_hit_prem":  sl_hit_prem,
            })

        # Pass 2: Global 20% Gap Exit — close all 3 strategies for that coin/strike
        recorded_ticks = set()
        for u in updates:
            pair_key = (u["trade_date"], u["underlying"], u["strike"], u["expiry_iso"])
            if global_gap_exit and pair_key in gap_triggered_pairs and u["status"] == "OPEN":
                u["status"]       = "CLOSED"
                u["exit_time"]    = now_ist_str
                u["exit_reason"]  = f"All-Strategy Exit: 20% Leg Gap ({u['leg_gap_pct']:.1f}%)"
                u["duration_str"] = _calc_duration_str(u["entry_time"], now_ist)
                u["sl_hit_prem"]  = round(u["combined_now"], 6)

            cur.execute(
                """
                UPDATE trades SET
                    min_combined = ?, current_sl = ?, ce_last_price = ?, pe_last_price = ?,
                    combined_last = ?, leg_gap_pct = ?, status = ?,
                    exit_time = ?, exit_reason = ?,
                    duration_str = COALESCE(duration_str, ?),
                    sl_hit_premium = COALESCE(sl_hit_premium, ?)
                WHERE id = ?
                """,
                (
                    u["min_combined"], u["current_sl"], u["ce_price"], u["pe_price"],
                    u["combined_now"], u["leg_gap_pct"], u["status"],
                    u["exit_time"], u["exit_reason"],
                    u["duration_str"], u["sl_hit_prem"],
                    u["id"],
                ),
            )

            # Save live straddle tick once per unique (coin, strike, expiry) per cycle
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


def start_background_engine():
    """Starts the persistent 24/7 background scheduler once per server process."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler

    init_db()
    _scheduler = BackgroundScheduler(timezone=IST)

    # Trigger 09:30:00 AM IST daily entry
    _scheduler.add_job(
        execute_930_entry,
        trigger="cron",
        hour=9,
        minute=30,
        second=0,
        id="daily_930_entry",
        replace_existing=True,
    )

    # Monitor live prices, trailing SL, 20% gap & expiry every 10 seconds
    _scheduler.add_job(
        monitor_open_positions,
        trigger="interval",
        seconds=10,
        id="live_position_monitor",
        replace_existing=True,
    )

    _scheduler.start()
    return _scheduler