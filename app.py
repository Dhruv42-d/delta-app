import os
import json
import time
import hashlib
from datetime import datetime
import pytz
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# Bridge Streamlit Cloud secrets → env vars BEFORE importing database
try:
    for _k in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "APP_PASSWORD"):
        if _k not in os.environ and _k in st.secrets:
            os.environ[_k] = str(st.secrets[_k])
except Exception:
    pass

from database import init_db, get_setting, set_setting, fetch_all
from delta_client import DeltaExchangeClient
from algo_engine import execute_930_entry, monitor_open_positions

IST = pytz.timezone("Asia/Kolkata")

st.set_page_config(
    page_title="Delta Algo | Paper Trader",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ── GLOBAL STYLES ─────────────────────────────────────────────────────────────
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap');
html, body, [class*="css"] { font-family: 'Inter', sans-serif; }
.block-container { padding-top: 1rem; padding-bottom: 2rem; }

/* Cards */
.kcard {
    background: linear-gradient(135deg, #161b22 0%, #1a2030 100%);
    border: 1px solid #30363d;
    border-radius: 14px;
    padding: 16px 18px;
    margin-bottom: 12px;
    transition: box-shadow .2s;
}
.kcard:hover { box-shadow: 0 4px 24px #58a6ff22; }
.kcard-title { font-size: 0.78rem; color: #8b949e; letter-spacing:.05em; margin-bottom:4px; }
.kcard-val   { font-size: 1.5rem; font-weight: 700; }
.green  { color: #3fb950; }
.red    { color: #f85149; }
.yellow { color: #d29922; }
.blue   { color: #58a6ff; }

/* Badges */
.badge-live { background:#1f6feb22; color:#58a6ff; border:1px solid #58a6ff;
    padding:3px 10px; border-radius:20px; font-size:.75rem; font-weight:600; }
.badge-on  { background:#1a4731; color:#3fb950; border:1px solid #3fb950;
    padding:2px 10px; border-radius:20px; font-size:.75rem; font-weight:700; }
.badge-off { background:#3a1a1a; color:#f85149; border:1px solid #f85149;
    padding:2px 10px; border-radius:20px; font-size:.75rem; font-weight:700; }
.badge-open   { background:#1f6feb33; color:#58a6ff; border:1px solid #58a6ff44;
    padding:2px 8px; border-radius:8px; font-size:.72rem; font-weight:700; }
.badge-closed { background:#3fb95022; color:#3fb950; border:1px solid #3fb95044;
    padding:2px 8px; border-radius:8px; font-size:.72rem; font-weight:700; }

/* Strategy header */
.strat-header {
    background: linear-gradient(90deg,#1f2937,#1a2030);
    border-left: 4px solid #58a6ff;
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 8px;
}

/* Pulse animation for OPEN trades */
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.5} }
.pulse { animation: pulse 2s infinite; }

/* Login box */
.login-box {
    max-width:400px; margin:8vh auto; padding:2.5rem;
    background:linear-gradient(135deg,#161b22,#1a2030);
    border:1px solid #30363d; border-radius:18px;
    box-shadow: 0 8px 40px #00000066;
}
</style>
""", unsafe_allow_html=True)

# ── PASSWORD PROTECTION ───────────────────────────────────────────────────────
APP_PASSWORD = os.environ.get("APP_PASSWORD", "delta123")
_PWD_HASH    = hashlib.sha256(APP_PASSWORD.encode()).hexdigest()[:16]

if "authenticated" not in st.session_state:
    _token = st.query_params.get("tok", "")
    st.session_state.authenticated = (_token == _PWD_HASH)

if not st.session_state.authenticated:
    st.markdown("<div class='login-box'>", unsafe_allow_html=True)
    st.markdown("## ⚡ Delta Algo", unsafe_allow_html=True)
    st.markdown("<p style='color:#8b949e;margin-bottom:1.5rem;'>Paper Trading Dashboard</p>",
                unsafe_allow_html=True)
    pwd = st.text_input("Password", type="password", placeholder="Enter your password")
    if st.button("Login →", type="primary", use_container_width=True):
        if pwd == APP_PASSWORD:
            st.session_state.authenticated = True
            st.query_params["tok"] = _PWD_HASH
            st.rerun()
        else:
            st.error("Wrong password.")
    st.markdown("</div>", unsafe_allow_html=True)
    st.stop()

init_db()

now_ist   = datetime.now(IST)
today_str = now_ist.strftime("%Y-%m-%d")

STRAT_META = {
    "MAIN_TSL20": {
        "title":    "Strategy 1 — Fixed 20% SL",
        "subtitle": "ATM | Nearest Expiry | Exit when combined +20% from entry",
        "icon":     "🎯",
        "color":    "#58a6ff",
        "sl_pct":   20,
    },
    "SUB1_TSL10": {
        "title":    "Strategy 2 — Fixed 10% SL",
        "subtitle": "ATM | Nearest Expiry | Exit when combined +10% from entry",
        "icon":     "⚡",
        "color":    "#3fb950",
        "sl_pct":   10,
    },
    "SUB2_WEEKLY300": {
        "title":    "Strategy 3 — Weekly ~300 Premium",
        "subtitle": "Strike nearest ₹300 combined | Weekly Expiry | Exit when combined +30%",
        "icon":     "📅",
        "color":    "#d29922",
        "sl_pct":   30,
    },
}


def fmt_duration(entry_time_str, exit_dt=None):
    try:
        entry_dt = datetime.strptime(str(entry_time_str).replace(" IST",""), "%Y-%m-%d %H:%M:%S")
        entry_dt = IST.localize(entry_dt)
        ref  = exit_dt or now_ist
        diff = max(int((ref - entry_dt).total_seconds()), 0)
        h, r = divmod(diff, 3600)
        m, s = divmod(r, 60)
        return f"{h}h {m}m {s}s" if h > 0 else (f"{m}m {s}s" if m > 0 else f"{s}s")
    except Exception:
        return "-"


@st.cache_data(ttl=60)
def cached_catalog():
    client = DeltaExchangeClient(get_setting("api_key",""), get_setting("api_secret",""))
    return client.get_option_underlyings_and_expiries()


# ── TOP HEADER ────────────────────────────────────────────────────────────────
h1, h2 = st.columns([3,1])
with h1:
    st.markdown(
        "## ⚡ Delta Exchange — Options Algo <span style='font-size:.9rem;color:#8b949e;font-weight:400;'>Paper Trader</span>",
        unsafe_allow_html=True)
with h2:
    st.markdown(
        f"<div style='text-align:right;padding-top:6px;'>"
        f"<span class='badge-live'>● LIVE ON RENDER</span><br>"
        f"<small style='color:#8b949e;'>{now_ist.strftime('%d %b %Y  %I:%M %p IST')}</small>"
        f"</div>", unsafe_allow_html=True)

st.divider()

# ── TABS ──────────────────────────────────────────────────────────────────────
tab_dash, tab_history, tab_charts, tab_chain, tab_config = st.tabs([
    "📊 Live Dashboard", "📜 History", "📈 Charts", "⛓️ Option Chain", "⚙️ Settings"
])


# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — LIVE DASHBOARD
# ══════════════════════════════════════════════════════════════════════════════
with tab_dash:
    a1, a2 = st.columns(2)
    with a1:
        if st.button("🔄 Refresh Prices", use_container_width=True):
            monitor_open_positions()
            st.rerun()
    with a2:
        if st.button("⚡ Force Entry (Test Only)", use_container_width=True):
            execute_930_entry(force_now=True)
            st.success("Entry executed!")
            st.rerun()

    df_today = pd.DataFrame(fetch_all(
        "SELECT * FROM trades WHERE trade_date=? ORDER BY id DESC", (today_str,)
    ))

    # Summary strip
    open_c   = int((df_today["status"]=="OPEN").sum())   if not df_today.empty else 0
    closed_c = int((df_today["status"]=="CLOSED").sum()) if not df_today.empty else 0
    total_pnl = df_today["premium_pnl"].astype(float).sum() if not df_today.empty else 0.0

    s1, s2, s3, s4 = st.columns(4)
    s1.markdown(f"<div class='kcard'><div class='kcard-title'>TODAY OPEN</div><div class='kcard-val blue'>{open_c}</div></div>", unsafe_allow_html=True)
    s2.markdown(f"<div class='kcard'><div class='kcard-title'>TODAY CLOSED</div><div class='kcard-val'>{closed_c}</div></div>", unsafe_allow_html=True)
    s3.markdown(f"<div class='kcard'><div class='kcard-title'>PREMIUM P&L</div><div class='kcard-val {'green' if total_pnl>=0 else 'red'}'>{total_pnl:+.2f}</div></div>", unsafe_allow_html=True)
    s4.markdown(f"<div class='kcard'><div class='kcard-title'>ENTRY TIME</div><div class='kcard-val yellow'>09:30 IST</div></div>", unsafe_allow_html=True)

    st.markdown("---")

    # Per-strategy sections
    for s_key, meta in STRAT_META.items():
        is_on = get_setting(f"strat_on_{s_key}", "true") == "true"
        badge = "<span class='badge-on'>● ON</span>" if is_on else "<span class='badge-off'>● OFF</span>"

        hc1, hc2 = st.columns([5,1])
        with hc1:
            st.markdown(
                f"<div class='strat-header' style='border-left-color:{meta['color']};'>"
                f"<span style='font-size:1.1rem;font-weight:700;'>{meta['icon']} {meta['title']}</span> &nbsp;{badge}<br>"
                f"<small style='color:#8b949e;'>{meta['subtitle']}</small></div>",
                unsafe_allow_html=True)
        with hc2:
            if st.button("⏹ OFF" if is_on else "▶ ON", key=f"tog_{s_key}",
                         use_container_width=True, type="secondary" if is_on else "primary"):
                set_setting(f"strat_on_{s_key}", "false" if is_on else "true")
                st.rerun()

        if df_today.empty:
            st.info("No trades today yet. Next entry at 09:30 IST.")
        else:
            sub = df_today[df_today["strategy"]==s_key].copy()
            if sub.empty:
                st.caption("No entry for this strategy today.")
            else:
                now_ts = int(time.time())

                def _exp_left(v):
                    try:
                        rem = int(float(v)) - now_ts
                        if rem <= 0: return "Expired"
                        h,r = divmod(rem,3600); m,_ = divmod(r,60)
                        return f"{h}h {m}m"
                    except: return "-"

                sub["Expiry Left"] = sub["expiry_ts"].apply(_exp_left)

                def _dur(row):
                    if row["status"]=="CLOSED" and row.get("duration_str"):
                        return row["duration_str"]
                    return fmt_duration(row["entry_time"])
                sub["Duration"] = sub.apply(_dur, axis=1)

                # Colour-coded status
                def _status_badge(s):
                    if s=="OPEN":   return "🟢 OPEN"
                    if s=="CLOSED": return "🔴 CLOSED"
                    return s
                sub["Status"] = sub["status"].apply(_status_badge)

                # SL info
                sub["SL Level"] = sub["current_sl"].apply(lambda v: f"{float(v):.2f}")
                sub["Entry Combined"] = sub["combined_entry"].apply(lambda v: f"{float(v):.2f}")
                sub["Last Combined"]  = sub["combined_last"].apply(lambda v: f"{float(v):.2f}")
                sub["CE Entry"] = sub["ce_entry_price"].apply(lambda v: f"{float(v):.2f}")
                sub["PE Entry"] = sub["pe_entry_price"].apply(lambda v: f"{float(v):.2f}")
                sub["CE Last"]  = sub["ce_last_price"].apply(lambda v: f"{float(v):.2f}")
                sub["PE Last"]  = sub["pe_last_price"].apply(lambda v: f"{float(v):.2f}")
                sub["P&L ($)"]  = sub["premium_pnl"].apply(lambda v: f"{float(v):+.2f}")
                sub["Max Up"]   = sub["max_combined"].apply(lambda v: f"{float(v):.2f}" if v else "-") if "max_combined" in sub.columns else "-"
                sub["Max Down"] = sub["min_combined"].apply(lambda v: f"{float(v):.2f}" if v else "-")

                show = ["underlying","strike","Status","Duration","Expiry Left",
                        "CE Entry","PE Entry","Entry Combined",
                        "CE Last","PE Last","Last Combined",
                        "Max Down","Max Up","SL Level","P&L ($)","exit_reason"]
                rename = {"underlying":"Coin","strike":"Strike","exit_reason":"Exit Reason"}
                existing = [c for c in show if c in sub.columns]
                st.dataframe(sub[existing].rename(columns=rename),
                             use_container_width=True, hide_index=True)

        st.markdown("<br>", unsafe_allow_html=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — HISTORY
# ══════════════════════════════════════════════════════════════════════════════
with tab_history:
    st.subheader("📜 Trade History")

    df_all = pd.DataFrame(fetch_all("SELECT * FROM trades ORDER BY id DESC"))

    if df_all.empty:
        st.info("No historical trades yet.")
    else:
        STRAT_DISPLAY = {
            "ALL":             "All Strategies",
            "MAIN_TSL20":      "Strategy 1 — 20% Fixed SL",
            "SUB1_TSL10":      "Strategy 2 — 10% Fixed SL",
            "SUB2_WEEKLY300":  "Strategy 3 — Weekly ~300",
        }

        f1, f2, f3 = st.columns(3)
        with f1:
            sf = st.selectbox("Strategy", list(STRAT_DISPLAY.keys()),
                              format_func=lambda k: STRAT_DISPLAY[k])
        with f2:
            dates = ["All Dates"] + sorted(df_all["trade_date"].unique().tolist(), reverse=True)
            df_f  = st.selectbox("Date", dates)
        with f3:
            sf2 = st.selectbox("Status", ["All","OPEN","CLOSED"])

        view = df_all.copy()
        if sf  != "ALL":          view = view[view["strategy"]==sf]
        if df_f != "All Dates":   view = view[view["trade_date"]==df_f]
        if sf2  != "All":         view = view[view["status"]==sf2]

        # Summary cards
        c1,c2,c3,c4 = st.columns(4)
        total_p = view["premium_pnl"].astype(float).sum() if not view.empty else 0
        c1.markdown(f"<div class='kcard'><div class='kcard-title'>TOTAL TRADES</div><div class='kcard-val'>{len(view)}</div></div>",unsafe_allow_html=True)
        c2.markdown(f"<div class='kcard'><div class='kcard-title'>OPEN</div><div class='kcard-val blue'>{(view['status']=='OPEN').sum()}</div></div>",unsafe_allow_html=True)
        c3.markdown(f"<div class='kcard'><div class='kcard-title'>CLOSED</div><div class='kcard-val'>{(view['status']=='CLOSED').sum()}</div></div>",unsafe_allow_html=True)
        c4.markdown(f"<div class='kcard'><div class='kcard-title'>TOTAL PREMIUM P&L</div><div class='kcard-val {'green' if total_p>=0 else 'red'}'>{total_p:+.2f}</div></div>",unsafe_allow_html=True)

        st.divider()

        # Full ledger with all columns you asked for
        ledger_cols = [
            "trade_date","strategy","underlying","strike","status",
            "entry_time","exit_time","duration_str",
            "ce_entry_price","pe_entry_price","combined_entry",
            "ce_last_price","pe_last_price","combined_last",
            "min_combined","max_combined",
            "current_sl","sl_hit_premium",
            "premium_pnl","pnl_usd","exit_reason",
        ]
        rename_map = {
            "trade_date":"Date","strategy":"Strategy","underlying":"Coin",
            "strike":"Strike","status":"Status",
            "entry_time":"Entry Time","exit_time":"Exit Time","duration_str":"Duration",
            "ce_entry_price":"CE Entry ($)","pe_entry_price":"PE Entry ($)",
            "combined_entry":"Combined Entry ($)",
            "ce_last_price":"CE Exit ($)","pe_last_price":"PE Exit ($)",
            "combined_last":"Combined Exit ($)",
            "min_combined":"Min Combined ($)","max_combined":"Max Combined ($)",
            "current_sl":"SL Level ($)","sl_hit_premium":"SL Hit At ($)",
            "premium_pnl":"Premium P&L ($)","pnl_usd":"P&L USD","exit_reason":"Exit Reason",
        }
        existing = [c for c in ledger_cols if c in view.columns]
        st.dataframe(view[existing].rename(columns=rename_map),
                     use_container_width=True, hide_index=True)

        csv = view[existing].rename(columns=rename_map).to_csv(index=False).encode()
        st.download_button("⬇️ Download CSV", csv,
                           f"delta_{sf}_{now_ist.strftime('%Y%m%d')}.csv", "text/csv")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — CHARTS (TradingView-style straddle premium chart)
# ══════════════════════════════════════════════════════════════════════════════
with tab_charts:
    st.subheader("📈 Straddle Premium Chart")

    df_ticks = pd.DataFrame(fetch_all("SELECT * FROM straddle_ticks ORDER BY id ASC"))

    if df_ticks.empty:
        st.info("Chart data populates once an algo trade is active and the monitor has run at least once.")
    else:
        df_ticks["combined_price"] = df_ticks["combined_price"].astype(float)
        df_ticks["ce_price"]       = df_ticks["ce_price"].astype(float)
        df_ticks["pe_price"]       = df_ticks["pe_price"].astype(float)
        df_ticks["main_sl_level"]  = df_ticks["main_sl_level"].astype(float)

        df_ticks["label"] = (
            df_ticks["trade_date"] + " | " +
            df_ticks["underlying"] + " Strike " +
            df_ticks["strike"].astype(str)
        )
        sel = st.selectbox("Select Position", df_ticks["label"].unique()[::-1])
        s   = df_ticks[df_ticks["label"]==sel].copy()
        s["ts"] = pd.to_datetime(s["timestamp_ist"].str.replace(" IST",""),
                                  format="%Y-%m-%d %H:%M:%S", errors="coerce")
        s = s.dropna(subset=["ts"]).sort_values("ts")

        if len(s) < 2:
            st.info("Not enough ticks yet — monitor runs every 60 seconds, check back in a minute.")
        else:
            fig = go.Figure()
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["combined_price"], mode="lines",
                name="Combined Premium", line=dict(color="#58a6ff", width=3),
                fill="tozeroy", fillcolor="rgba(88,166,255,0.06)"
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["main_sl_level"], mode="lines",
                name="SL Level", line=dict(color="#f85149", width=2, dash="dash")
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["ce_price"], mode="lines",
                name="CE Premium", line=dict(color="#3fb950", width=1.5)
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["pe_price"], mode="lines",
                name="PE Premium", line=dict(color="#d29922", width=1.5)
            ))

            # Entry line
            first_combined = s["combined_price"].iloc[0]
            fig.add_hline(y=first_combined, line_dash="dot",
                          line_color="#ffffff44", annotation_text=f"Entry {first_combined:.2f}")

            fig.update_layout(
                title=dict(text=f"Straddle Premium — {sel}", font=dict(size=15)),
                xaxis_title="Time (IST)", yaxis_title="Premium ($)",
                template="plotly_dark", height=500,
                hovermode="x unified",
                xaxis=dict(rangeslider=dict(visible=True, thickness=0.06)),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                plot_bgcolor="#0d1117", paper_bgcolor="#0d1117",
            )
            st.plotly_chart(fig, use_container_width=True)

        # Strike-wise charts
        st.markdown("#### Individual Strike Charts")
        all_trades = pd.DataFrame(fetch_all("SELECT * FROM trades ORDER BY id DESC"))
        if not all_trades.empty:
            all_trades["label2"] = (all_trades["trade_date"] + " | " +
                                    all_trades["strategy"]   + " | " +
                                    all_trades["underlying"] + " " +
                                    all_trades["strike"].astype(str))
            sel2 = st.selectbox("Select Trade", all_trades["label2"].unique())
            row  = all_trades[all_trades["label2"]==sel2].iloc[0]

            ticks2 = df_ticks[
                (df_ticks["trade_date"]==row["trade_date"]) &
                (df_ticks["underlying"]==row["underlying"]) &
                (df_ticks["strike"].astype(float)==float(row["strike"]))
            ].copy()

            if len(ticks2) >= 2:
                ticks2["ts"] = pd.to_datetime(
                    ticks2["timestamp_ist"].str.replace(" IST",""),
                    format="%Y-%m-%d %H:%M:%S", errors="coerce")
                ticks2 = ticks2.dropna(subset=["ts"]).sort_values("ts")

                fig2 = go.Figure()
                fig2.add_trace(go.Scatter(x=ticks2["ts"], y=ticks2["ce_price"].astype(float),
                    mode="lines", name="CE", line=dict(color="#3fb950",width=2)))
                fig2.add_trace(go.Scatter(x=ticks2["ts"], y=ticks2["pe_price"].astype(float),
                    mode="lines", name="PE", line=dict(color="#d29922",width=2)))
                fig2.add_trace(go.Scatter(x=ticks2["ts"], y=ticks2["combined_price"].astype(float),
                    mode="lines", name="Combined", line=dict(color="#58a6ff",width=3)))
                fig2.add_hline(y=float(row["current_sl"]), line_dash="dash",
                               line_color="#f85149", annotation_text="SL")
                fig2.add_hline(y=float(row["combined_entry"]), line_dash="dot",
                               line_color="#ffffff66", annotation_text="Entry")
                fig2.update_layout(template="plotly_dark", height=420,
                                   plot_bgcolor="#0d1117", paper_bgcolor="#0d1117",
                                   hovermode="x unified")
                st.plotly_chart(fig2, use_container_width=True)
            else:
                st.info("Not enough ticks for this trade yet.")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 4 — OPTION CHAIN
# ══════════════════════════════════════════════════════════════════════════════
with tab_chain:
    st.subheader("⛓️ Live Option Chain — Delta Exchange India")
    try:
        catalog = cached_catalog()
        oc1, oc2, oc3 = st.columns([1,2,1])
        with oc1:
            oc_coin = st.selectbox("Coin", list(catalog.keys()), key="oc_coin")
        exp_list   = catalog[oc_coin]["expiries"]
        exp_labels = [e["label"] for e in exp_list]
        with oc2:
            oc_exp_label = st.selectbox("Expiry", exp_labels, key="oc_exp")
        with oc3:
            if st.button("🔄 Refresh", use_container_width=True, key="oc_ref"):
                st.cache_data.clear(); st.rerun()

        sel_exp  = next(e for e in exp_list if e["label"]==oc_exp_label)
        dt_utc   = datetime.fromisoformat(sel_exp["iso"].replace("Z","+00:00"))
        ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

        client  = DeltaExchangeClient(get_setting("api_key",""), get_setting("api_secret",""))
        tickers = client.get_tickers_by_underlying(oc_coin, expiry_date_ddmmyyyy=ddmmyyyy)

        if not tickers:
            st.warning("No live tickers for this expiry.")
        else:
            spot = float(tickers[0].get("spot_price") or 0)
            st.markdown(f"**{oc_coin} Spot:** `${spot:,.2f}`")

            rows_by_strike = {}
            for t in tickers:
                s = float(t.get("strike_price") or 0)
                c = t.get("contract_type")
                if s <= 0: continue
                rows_by_strike.setdefault(s,{})[c] = t

            chain_rows = []
            for s in sorted(rows_by_strike.keys()):
                ce = rows_by_strike[s].get("call_options",{})
                pe = rows_by_strike[s].get("put_options",{})
                ce_p = round(float(ce.get("mark_price") or 0),2)
                pe_p = round(float(pe.get("mark_price") or 0),2)
                chain_rows.append({
                    "CE IV%":   round(float(ce.get("mark_iv") or 0)*100,1),
                    "CE ($)":   ce_p,
                    "STRIKE":   s,
                    "Combined": round(ce_p+pe_p,2),
                    "PE ($)":   pe_p,
                    "PE IV%":   round(float(pe.get("mark_iv") or 0)*100,1),
                    "ATM":      "◀" if abs(s-spot)==min(abs(x-spot) for x in rows_by_strike) else "",
                })
            st.dataframe(pd.DataFrame(chain_rows), use_container_width=True,
                         height=460, hide_index=True)
    except Exception as e:
        st.error(f"Option Chain Error: {e}")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 5 — SETTINGS
# ══════════════════════════════════════════════════════════════════════════════
with tab_config:
    st.subheader("⚙️ Settings")

    try:
        catalog       = cached_catalog()
        available     = list(catalog.keys())
        saved_coins   = json.loads(get_setting("selected_coins", '["BTC","ETH"]'))

        st.markdown("**Active Coins**")
        cols = st.columns(4)
        new_sel = []
        for i, coin in enumerate(available):
            with cols[i%4]:
                if st.checkbox(f"**{coin}**", value=(coin in saved_coins), key=f"cfg_{coin}"):
                    new_sel.append(coin)

        st.divider()
        lots_in = st.number_input("Lots per Leg", min_value=1, max_value=1000,
                                   value=int(get_setting("lots_per_leg","1")))

        if st.button("💾 Save", type="primary"):
            set_setting("selected_coins", json.dumps(new_sel))
            set_setting("lots_per_leg",   str(lots_in))
            st.cache_data.clear()
            st.success(f"Saved! Active: {', '.join(new_sel) if new_sel else 'None'}")
    except Exception as e:
        st.error(f"Could not load coin list: {e}")
