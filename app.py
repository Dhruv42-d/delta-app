import os
import json
import time
from datetime import datetime
import pytz
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from database import init_db, get_conn, get_setting, set_setting
from delta_client import DeltaExchangeClient
from algo_engine import start_background_engine, execute_930_entry, monitor_open_positions

IST = pytz.timezone("Asia/Kolkata")
DELTA_LOGO_URL = "https://www.delta.exchange/favicon.ico"

st.set_page_config(
    page_title="Delta Options Algo | Paper Trader",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── PASSWORD PROTECTION ───────────────────────────────────────────────────────
APP_PASSWORD = os.environ.get("APP_PASSWORD", "delta123")

if "authenticated" not in st.session_state:
    st.session_state.authenticated = False

if not st.session_state.authenticated:
    st.markdown(
        """
        <style>
        .login-box {
            max-width: 380px; margin: 10vh auto; padding: 2rem;
            background: #161b22; border: 1px solid #30363d; border-radius: 14px;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    st.markdown("<div class='login-box'>", unsafe_allow_html=True)
    st.markdown("## ⚡ Delta Algo Login")
    pwd = st.text_input("Enter Password", type="password", key="login_pwd")
    if st.button("Login", type="primary", use_container_width=True):
        if pwd == APP_PASSWORD:
            st.session_state.authenticated = True
            st.rerun()
        else:
            st.error("Wrong password. Try again.")
    st.markdown("</div>", unsafe_allow_html=True)
    st.stop()

init_db()
start_background_engine()

st.markdown(
    """
    <style>
    .block-container { padding-top: 1.2rem; padding-bottom: 2rem; }
    .metric-card {
        background: #161b22;
        border: 1px solid #30363d;
        border-radius: 10px;
        padding: 14px 16px;
        margin-bottom: 10px;
    }
    .metric-title { font-size: 0.82rem; color: #8b949e; margin-bottom: 4px; }
    .metric-val   { font-size: 1.45rem; font-weight: 700; }
    .green  { color: #3fb950; }
    .red    { color: #f85149; }
    .badge-live {
        background: #1f6feb22; color: #58a6ff; border: 1px solid #58a6ff;
        padding: 3px 10px; border-radius: 20px; font-size: 0.78rem; font-weight: 600;
    }
    .badge-on {
        background: #1a4731; color: #3fb950; border: 1px solid #3fb950;
        padding: 2px 10px; border-radius: 20px; font-size: 0.78rem; font-weight: 700;
    }
    .badge-off {
        background: #3a1a1a; color: #f85149; border: 1px solid #f85149;
        padding: 2px 10px; border-radius: 20px; font-size: 0.78rem; font-weight: 700;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

now_ist   = datetime.now(IST)
today_str = now_ist.strftime("%Y-%m-%d")

STRAT_META = {
    "MAIN_TSL10": {
        "title":    "Main Strategy",
        "subtitle": "10% Trailing SL on Combined Premium",
        "icon":     "🎯",
    },
    "SUB1_NOTSL": {
        "title":    "Sub-Strategy 1",
        "subtitle": "No SL — Hold Till Expiry",
        "icon":     "⏳",
    },
    "SUB2_GAP20": {
        "title":    "Sub-Strategy 2",
        "subtitle": "Exit if CE vs PE Premium Gap ≥ 20%",
        "icon":     "↔️",
    },
}


@st.cache_data(ttl=60)
def cached_catalog():
    client = DeltaExchangeClient(get_setting("api_key", ""), get_setting("api_secret", ""))
    return client.get_option_underlyings_and_expiries()


def fmt_duration(entry_time_str, exit_dt=None):
    """Return live or stored duration string."""
    try:
        entry_dt = datetime.strptime(
            str(entry_time_str).replace(" IST", ""), "%Y-%m-%d %H:%M:%S"
        )
        entry_dt = IST.localize(entry_dt)
        ref = exit_dt or now_ist
        diff = max(int((ref - entry_dt).total_seconds()), 0)
        hrs, rem  = divmod(diff, 3600)
        mins, sec = divmod(rem, 60)
        if hrs > 0:
            return f"{hrs}h {mins}m {sec}s"
        if mins > 0:
            return f"{mins}m {sec}s"
        return f"{sec}s"
    except Exception:
        return "-"


# ── TOP HEADER ────────────────────────────────────────────────────────────────
col_logo, col_status = st.columns([3, 1])
with col_logo:
    st.markdown(
        f"### <img src='{DELTA_LOGO_URL}' width='26' "
        f"style='vertical-align:middle;margin-right:8px;'>"
        f"Delta Exchange Options Algo — Paper Trader",
        unsafe_allow_html=True,
    )
with col_status:
    st.markdown(
        f"<div style='text-align:right;padding-top:8px;'>"
        f"<span class='badge-live'>● 24/7 ENGINE ACTIVE</span><br>"
        f"<small style='color:#8b949e;'>{now_ist.strftime('%d %b %Y | %I:%M %p IST')}</small>"
        f"</div>",
        unsafe_allow_html=True,
    )

# ── TABS ──────────────────────────────────────────────────────────────────────
tab_dash, tab_config, tab_chain, tab_charts, tab_history = st.tabs([
    "📊 Live Dashboard",
    "⚙️ Settings",
    "⛓️ Option Chain",
    "📈 Charts",
    "📜 History",
])


# ==============================================================================
# TAB 1 — LIVE DASHBOARD
# ==============================================================================
with tab_dash:

    # ── top action bar ────────────────────────────────────────────────────────
    act1, act2 = st.columns(2)
    with act1:
        if st.button("🔄 Refresh Live Prices", use_container_width=True):
            monitor_open_positions()
            st.rerun()
    with act2:
        if st.button("⚡ Force Entry Now (Test)", use_container_width=True):
            execute_930_entry(force_now=True)
            st.success("Entry executed for all ON strategies!")
            st.rerun()

    conn    = get_conn()
    df_today = pd.read_sql_query(
        "SELECT * FROM trades WHERE trade_date = ? ORDER BY id DESC",
        conn, params=(today_str,),
    )
    conn.close()

    open_c   = int((df_today["status"] == "OPEN").sum())   if not df_today.empty else 0
    closed_c = int((df_today["status"] == "CLOSED").sum()) if not df_today.empty else 0
    st.caption(
        f"Today — **{open_c} Open** | **{closed_c} Closed** | "
        f"Entry at 09:30 AM IST daily for ON strategies."
    )

    st.divider()

    # ── per-strategy sections ─────────────────────────────────────────────────
    for s_key, meta in STRAT_META.items():
        is_on = get_setting(f"strat_on_{s_key}", "true") == "true"

        # Header row: icon + name + status badge + toggle button
        h1, h2 = st.columns([5, 1])
        with h1:
            badge = (
                "<span class='badge-on'>● ON</span>"
                if is_on else
                "<span class='badge-off'>● OFF</span>"
            )
            st.markdown(
                f"#### {meta['icon']} {meta['title']} &nbsp; {badge}<br>"
                f"<small style='color:#8b949e;'>{meta['subtitle']}</small>",
                unsafe_allow_html=True,
            )
        with h2:
            btn_label = "⏹ Turn OFF" if is_on else "▶ Turn ON"
            btn_type  = "primary" if not is_on else "secondary"
            if st.button(btn_label, key=f"tog_{s_key}", use_container_width=True, type=btn_type):
                set_setting(f"strat_on_{s_key}", "false" if is_on else "true")
                st.rerun()

        # Positions table for this strategy
        if df_today.empty:
            st.info("No trades today yet.")
        else:
            sub = df_today[df_today["strategy"] == s_key].copy()
            if sub.empty:
                st.caption("No entry for this strategy today.")
            else:
                now_ts = int(time.time())

                def _exp_left(exp_ts):
                    rem = exp_ts - now_ts
                    if rem <= 0:
                        return "Expired"
                    h, r = divmod(rem, 3600)
                    m, _ = divmod(r, 60)
                    return f"{h}h {m}m"

                sub["Expiry Left"] = sub["expiry_ts"].apply(_exp_left)

                def _dur(row):
                    if row["status"] == "CLOSED" and row.get("duration_str"):
                        return row["duration_str"]
                    return fmt_duration(row["entry_time"])

                sub["Duration"] = sub.apply(_dur, axis=1)

                show_cols = [
                    "underlying", "strike", "status", "Duration", "Expiry Left",
                    "ce_entry_price", "pe_entry_price", "combined_entry",
                    "combined_last", "current_sl", "sl_hit_premium", "leg_gap_pct",
                    "exit_reason",
                ]
                col_names = {
                    "underlying":     "Coin",
                    "strike":         "ATM Strike",
                    "status":         "Status",
                    "ce_entry_price": "CE Entry ($)",
                    "pe_entry_price": "PE Entry ($)",
                    "combined_entry": "Combined Entry ($)",
                    "combined_last":  "Combined Live ($)",
                    "current_sl":     "Trailing SL ($)",
                    "sl_hit_premium": "SL Hit At ($)",
                    "leg_gap_pct":    "Leg Gap %",
                    "exit_reason":    "Exit Reason",
                }
                existing = [c for c in show_cols if c in sub.columns]
                st.dataframe(
                    sub[existing].rename(columns=col_names),
                    use_container_width=True,
                    hide_index=True,
                )

        st.divider()


# ==============================================================================
# TAB 2 — SETTINGS (coins + lots + gap config)
# ==============================================================================
with tab_config:
    st.subheader("⚙️ Coin Selection & Strategy Parameters")

    try:
        catalog       = cached_catalog()
        available     = list(catalog.keys())
        saved_coins   = json.loads(get_setting("selected_coins", '["BTC", "ETH"]'))

        st.markdown("**Select Coins to Trade (tick = active)**")
        cols = st.columns(4)
        new_selected = []
        for i, coin in enumerate(available):
            c_val    = catalog[coin]["contract_value"]
            next_exp = catalog[coin]["expiries"][0]["label"] if catalog[coin]["expiries"] else "N/A"
            with cols[i % 4]:
                if st.checkbox(
                    f"**{coin}**\nLot: {c_val} {coin}\n{next_exp}",
                    value=(coin in saved_coins),
                    key=f"cfg_chk_{coin}",
                ):
                    new_selected.append(coin)

        st.divider()

        p1, p2 = st.columns(2)
        with p1:
            lots_in = st.number_input(
                "Lots per Leg (CE & PE)",
                min_value=1, max_value=10000,
                value=int(get_setting("lots_per_leg", "1")),
            )
        with p2:
            gap_global = st.checkbox(
                "Exit ALL strategies when 20% Premium Gap triggers",
                value=(get_setting("global_gap_exit", "true") == "true"),
            )

        if st.button("💾 Save Configuration", type="primary"):
            set_setting("selected_coins",  json.dumps(new_selected))
            set_setting("lots_per_leg",    str(lots_in))
            set_setting("global_gap_exit", "true" if gap_global else "false")
            st.cache_data.clear()
            st.success(f"Saved! Active coins: {', '.join(new_selected) if new_selected else 'None'}")

    except Exception as e:
        st.error(f"Could not load coin list from Delta Exchange API: {e}")


# ==============================================================================
# TAB 3 — LIVE OPTION CHAIN
# ==============================================================================
with tab_chain:
    st.subheader("Live Option Chain — Delta Exchange India")
    try:
        catalog = cached_catalog()
        oc1, oc2, oc3 = st.columns([1, 2, 1])
        with oc1:
            oc_coin = st.selectbox("Coin", list(catalog.keys()), key="oc_coin")
        exp_list   = catalog[oc_coin]["expiries"]
        exp_labels = [e["label"] for e in exp_list]
        with oc2:
            oc_exp_label = st.selectbox("Expiry", exp_labels, key="oc_exp")
        with oc3:
            if st.button("🔄 Refresh", use_container_width=True, key="oc_refresh"):
                st.cache_data.clear()
                st.rerun()

        sel_exp = next(e for e in exp_list if e["label"] == oc_exp_label)
        dt_utc  = datetime.fromisoformat(sel_exp["iso"].replace("Z", "+00:00"))
        ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

        client  = DeltaExchangeClient(get_setting("api_key", ""), get_setting("api_secret", ""))
        tickers = client.get_tickers_by_underlying(oc_coin, expiry_date_ddmmyyyy=ddmmyyyy)

        if not tickers:
            st.warning("No live tickers for this expiry.")
        else:
            spot = float(tickers[0].get("spot_price") or 0)
            st.markdown(
                f"**{oc_coin} Spot:** `${spot:,.2f}` &nbsp;|&nbsp; "
                f"**Lot:** `{catalog[oc_coin]['contract_value']} {oc_coin}`"
            )

            rows_by_strike = {}
            all_symbols    = []
            for t in tickers:
                strike = float(t.get("strike_price") or 0)
                ctype  = t.get("contract_type")
                if strike <= 0:
                    continue
                all_symbols.append(t["symbol"])
                rows_by_strike.setdefault(strike, {})[ctype] = t

            chain_rows = []
            for strike in sorted(rows_by_strike.keys()):
                ce = rows_by_strike[strike].get("call_options", {})
                pe = rows_by_strike[strike].get("put_options",  {})
                cg = ce.get("greeks") or {}
                pg = pe.get("greeks") or {}
                chain_rows.append({
                    "CE Symbol":   ce.get("symbol", "-"),
                    "CE OI":       float(ce.get("oi") or 0),
                    "CE IV %":     round(float(ce.get("mark_iv") or 0) * 100, 1),
                    "CE Delta":    round(float(cg.get("delta") or 0), 3),
                    "CE Price ($)":round(float(ce.get("mark_price") or 0), 2),
                    "STRIKE":      strike,
                    "PE Price ($)":round(float(pe.get("mark_price") or 0), 2),
                    "PE Delta":    round(float(pg.get("delta") or 0), 3),
                    "PE IV %":     round(float(pe.get("mark_iv") or 0) * 100, 1),
                    "PE OI":       float(pe.get("oi") or 0),
                    "PE Symbol":   pe.get("symbol", "-"),
                })

            st.dataframe(pd.DataFrame(chain_rows), use_container_width=True, height=480, hide_index=True)

            st.markdown("#### 📊 Chart any contract from above chain")
            sc1, sc2 = st.columns([3, 1])
            with sc1:
                chosen_sym = st.selectbox("Symbol", sorted(all_symbols), key="oc_chart_sym")
            with sc2:
                candle_res = st.selectbox("Timeframe", ["1m", "5m", "15m", "1h"], index=1, key="oc_res")

            candles = client.get_candles(chosen_sym, resolution=candle_res, hours_back=24)
            if candles:
                df_c = pd.DataFrame(candles)
                df_c["time_ist"] = pd.to_datetime(df_c["time"], unit="s", utc=True).dt.tz_convert(IST)
                df_c = df_c.sort_values("time_ist")
                fig_opt = go.Figure(data=[go.Candlestick(
                    x=df_c["time_ist"], open=df_c["open"], high=df_c["high"],
                    low=df_c["low"],    close=df_c["close"], name=chosen_sym,
                )])
                fig_opt.update_layout(
                    title=f"{chosen_sym} ({candle_res})",
                    template="plotly_dark", xaxis_rangeslider_visible=False, height=420,
                )
                st.plotly_chart(fig_opt, use_container_width=True)
            else:
                st.info("No recent candles for this contract on Delta Exchange.")

    except Exception as e:
        st.error(f"Option Chain Error: {e}")


# ==============================================================================
# TAB 4 — STRADDLE CHARTS
# ==============================================================================
with tab_charts:
    st.subheader("Live Straddle Premium & Trailing SL Chart")
    conn     = get_conn()
    df_ticks = pd.read_sql_query("SELECT * FROM straddle_ticks ORDER BY id ASC", conn)
    conn.close()

    if df_ticks.empty:
        st.info("Chart data populates once an algo trade is active.")
    else:
        df_ticks["label"] = (
            df_ticks["trade_date"] + " | " +
            df_ticks["underlying"] + " " +
            df_ticks["strike"].astype(str) + " Straddle"
        )
        sel_straddle = st.selectbox("Select Position", df_ticks["label"].unique()[::-1])
        s_data = df_ticks[df_ticks["label"] == sel_straddle]

        fig = go.Figure()
        fig.add_trace(go.Scatter(
            x=s_data["timestamp_ist"], y=s_data["combined_price"],
            mode="lines", name="Combined Premium ($)",
            line=dict(color="#58a6ff", width=3),
        ))
        fig.add_trace(go.Scatter(
            x=s_data["timestamp_ist"], y=s_data["main_sl_level"],
            mode="lines", name="10% Trailing SL ($)",
            line=dict(color="#f85149", width=2, dash="dash"),
        ))
        fig.add_trace(go.Scatter(
            x=s_data["timestamp_ist"], y=s_data["ce_price"],
            mode="lines", name="CE Premium ($)",
            line=dict(color="#3fb950", width=1.5),
        ))
        fig.add_trace(go.Scatter(
            x=s_data["timestamp_ist"], y=s_data["pe_price"],
            mode="lines", name="PE Premium ($)",
            line=dict(color="#d29922", width=1.5),
        ))
        fig.update_layout(
            title=f"Straddle Decay: {sel_straddle}",
            xaxis_title="Time (IST)", yaxis_title="Premium ($)",
            template="plotly_dark", height=480, hovermode="x unified",
        )
        st.plotly_chart(fig, use_container_width=True)


# ==============================================================================
# TAB 5 — HISTORY
# ==============================================================================
with tab_history:
    st.subheader("Trade History & Strategy Report")
    conn   = get_conn()
    df_all = pd.read_sql_query("SELECT * FROM trades ORDER BY id DESC", conn)
    conn.close()

    if df_all.empty:
        st.info("No historical trades recorded yet.")
    else:
        STRAT_DISPLAY = {
            "ALL":        "All Strategies",
            "MAIN_TSL10": "Main Strategy (10% Trailing SL)",
            "SUB1_NOTSL": "Sub-Strategy 1 (No SL / Hold Expiry)",
            "SUB2_GAP20": "Sub-Strategy 2 (20% Leg Gap Exit)",
        }

        hf1, hf2, hf3 = st.columns(3)
        with hf1:
            strat_filter = st.selectbox(
                "Strategy", list(STRAT_DISPLAY.keys()),
                format_func=lambda k: STRAT_DISPLAY[k], key="hist_strat",
            )
        with hf2:
            date_opts  = ["All Dates"] + sorted(df_all["trade_date"].unique().tolist(), reverse=True)
            date_filter = st.selectbox("Date", date_opts, key="hist_date")
        with hf3:
            status_filter = st.selectbox("Status", ["All", "OPEN", "CLOSED"], key="hist_status")

        df_f = df_all.copy()
        if strat_filter != "ALL":
            df_f = df_f[df_f["strategy"] == strat_filter]
        if date_filter != "All Dates":
            df_f = df_f[df_f["trade_date"] == date_filter]
        if status_filter != "All":
            df_f = df_f[df_f["status"] == status_filter]

        st.caption(
            f"**{len(df_f)}** trades"
            + (f" · {STRAT_DISPLAY[strat_filter]}" if strat_filter != "ALL" else "")
            + (f" · {date_filter}"                  if date_filter != "All Dates" else "")
            + (f" · {status_filter}"                if status_filter != "All" else "")
        )

        # Summary cards
        sm1, sm2, sm3 = st.columns(3)
        with sm1:
            st.markdown(
                f"<div class='metric-card'><div class='metric-title'>Total</div>"
                f"<div class='metric-val'>{len(df_f)}</div></div>",
                unsafe_allow_html=True,
            )
        with sm2:
            oc = int((df_f["status"] == "OPEN").sum())
            st.markdown(
                f"<div class='metric-card'><div class='metric-title'>Open</div>"
                f"<div class='metric-val green'>{oc}</div></div>",
                unsafe_allow_html=True,
            )
        with sm3:
            cc = int((df_f["status"] == "CLOSED").sum())
            st.markdown(
                f"<div class='metric-card'><div class='metric-title'>Closed</div>"
                f"<div class='metric-val'>{cc}</div></div>",
                unsafe_allow_html=True,
            )

        st.divider()

        # Day-wise summary
        st.markdown("#### 📅 Day-Wise Summary")
        summary = (
            df_f.groupby(["trade_date", "strategy"])
            .agg(Trades=("id","count"), Open=("status", lambda x:(x=="OPEN").sum()),
                 Closed=("status", lambda x:(x=="CLOSED").sum()))
            .reset_index()
            .rename(columns={"trade_date":"Date","strategy":"Strategy"})
        )
        st.dataframe(summary, use_container_width=True, hide_index=True)

        # Full ledger
        st.markdown("#### 🧾 Trade Ledger")
        ledger_cols = [
            "trade_date","strategy","underlying","strike","status",
            "entry_time","exit_time","duration_str",
            "ce_entry_price","pe_entry_price","combined_entry",
            "combined_last","current_sl","sl_hit_premium",
            "leg_gap_pct","exit_reason",
        ]
        ledger_rename = {
            "trade_date":     "Date",
            "strategy":       "Strategy",
            "underlying":     "Coin",
            "strike":         "Strike",
            "status":         "Status",
            "entry_time":     "Entry Time",
            "exit_time":      "Exit Time",
            "duration_str":   "Duration",
            "ce_entry_price": "CE Entry ($)",
            "pe_entry_price": "PE Entry ($)",
            "combined_entry": "Combined Entry ($)",
            "combined_last":  "Combined Last ($)",
            "current_sl":     "Trailing SL ($)",
            "sl_hit_premium": "SL Hit At ($)",
            "leg_gap_pct":    "Leg Gap %",
            "exit_reason":    "Exit Reason",
        }
        existing = [c for c in ledger_cols if c in df_f.columns]
        st.dataframe(df_f[existing].rename(columns=ledger_rename), use_container_width=True, hide_index=True)

        csv = df_f[existing].rename(columns=ledger_rename).to_csv(index=False).encode("utf-8")
        st.download_button(
            label=f"⬇️ Download CSV — {STRAT_DISPLAY[strat_filter]}",
            data=csv,
            file_name=f"delta_{strat_filter}_{now_ist.strftime('%Y%m%d')}.csv",
            mime="text/csv",
        )
