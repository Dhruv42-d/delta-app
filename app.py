import os
import json
import time
import hashlib
from datetime import datetime
import pytz
import pandas as pd
import plotly.graph_objects as go
import plotly.express as px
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
    page_title="Delta Algo",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ══════════════════════════════════════════════════════════════════════════════
# GLOBAL CSS
# ══════════════════════════════════════════════════════════════════════════════
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap');

* { box-sizing: border-box; }
html, body, [class*="css"] {
    font-family: 'Inter', -apple-system, sans-serif !important;
    background: #0a0e1a;
}
.block-container { padding: 1rem 1.5rem 2rem !important; max-width: 1400px; }

/* ── metric card ── */
.mc {
    background: linear-gradient(135deg, #0f1623 0%, #141c2e 100%);
    border: 1px solid #1e2d4a;
    border-radius: 16px;
    padding: 18px 20px;
    margin-bottom: 12px;
    position: relative;
    overflow: hidden;
    transition: all .25s ease;
}
.mc:hover { border-color: #2d4a7a; box-shadow: 0 6px 30px #1a3a6a33; transform: translateY(-1px); }
.mc::before {
    content: '';
    position: absolute; top: 0; left: 0; right: 0; height: 2px;
    background: var(--accent, #3b82f6);
    border-radius: 16px 16px 0 0;
}
.mc-label { font-size: .7rem; color: #4a6080; font-weight: 600; letter-spacing: .08em;
            text-transform: uppercase; margin-bottom: 6px; }
.mc-value { font-size: 1.6rem; font-weight: 800; line-height: 1.1; }
.mc-sub   { font-size: .72rem; color: #4a6080; margin-top: 4px; }

/* colours */
.c-blue   { color: #3b82f6; }
.c-green  { color: #22c55e; }
.c-red    { color: #ef4444; }
.c-yellow { color: #eab308; }
.c-purple { color: #a855f7; }
.c-white  { color: #e2e8f0; }
.c-gray   { color: #64748b; }

/* ── badge ── */
.b { display:inline-block; padding:2px 10px; border-radius:20px; font-size:.7rem; font-weight:700; }
.b-live   { background:#1e3a5f; color:#3b82f6; border:1px solid #2d5a9e; }
.b-on     { background:#14532d; color:#22c55e; border:1px solid #16a34a; }
.b-off    { background:#450a0a; color:#ef4444; border:1px solid #991b1b; }
.b-open   { background:#1e3a5f; color:#60a5fa; border:1px solid #1d4ed8; }
.b-closed { background:#14532d; color:#4ade80; border:1px solid #15803d; }

/* ── strategy card ── */
.sc {
    background: linear-gradient(135deg, #0f1623, #141c2e);
    border: 1px solid #1e2d4a;
    border-left: 4px solid var(--sc-color, #3b82f6);
    border-radius: 12px;
    padding: 14px 18px;
    margin-bottom: 10px;
}
.sc-title { font-size: 1rem; font-weight: 700; color: #e2e8f0; }
.sc-sub   { font-size: .75rem; color: #4a6080; margin-top: 2px; }

/* ── header ── */
.page-header {
    background: linear-gradient(135deg, #0f1b2d 0%, #111827 50%, #0a1628 100%);
    border: 1px solid #1e3a5f;
    border-radius: 20px;
    padding: 20px 28px;
    margin-bottom: 20px;
    display: flex; align-items: center; justify-content: space-between;
}
.page-title { font-size: 1.5rem; font-weight: 800; color: #e2e8f0; letter-spacing: -.02em; }
.page-title span { color: #3b82f6; }

/* ── number font ── */
.mono { font-family: 'JetBrains Mono', monospace; }

/* ── table tweaks ── */
.stDataFrame { border-radius: 12px; overflow: hidden; }

/* ── login ── */
.login-wrap {
    max-width: 420px; margin: 10vh auto;
    background: linear-gradient(135deg, #0f1623, #141c2e);
    border: 1px solid #1e2d4a; border-radius: 24px;
    padding: 3rem; box-shadow: 0 20px 60px #000a;
}
.login-title { font-size: 2rem; font-weight: 800; color: #e2e8f0;
               text-align: center; margin-bottom: .5rem; }
.login-sub   { text-align: center; color: #4a6080; margin-bottom: 2rem; font-size: .9rem; }

/* ── tab style ── */
button[data-baseweb="tab"] { font-weight: 600 !important; }

/* ── pulse ── */
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.4} }
.pulse { animation: pulse 2s infinite; display:inline-block; }

/* glow on positive */
.glow-green { text-shadow: 0 0 12px #22c55e88; }
.glow-red   { text-shadow: 0 0 12px #ef444488; }
</style>
""", unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════════════════
# AUTH — persistent login via URL token
# ══════════════════════════════════════════════════════════════════════════════
APP_PASSWORD = os.environ.get("APP_PASSWORD", "delta123")
_TOK = hashlib.sha256(APP_PASSWORD.encode()).hexdigest()[:16]

if "auth" not in st.session_state:
    st.session_state.auth = st.query_params.get("tok","") == _TOK

if not st.session_state.auth:
    st.markdown("<div class='login-wrap'>", unsafe_allow_html=True)
    st.markdown("<div class='login-title'>⚡ Delta Algo</div>", unsafe_allow_html=True)
    st.markdown("<div class='login-sub'>Paper Trading Dashboard</div>", unsafe_allow_html=True)
    pwd = st.text_input("", type="password", placeholder="🔒  Enter password", label_visibility="collapsed")
    if st.button("Sign In →", type="primary", use_container_width=True):
        if pwd == APP_PASSWORD:
            st.session_state.auth = True
            st.query_params["tok"] = _TOK
            st.rerun()
        else:
            st.error("Incorrect password.")
    st.markdown("</div>", unsafe_allow_html=True)
    st.stop()

init_db()

now_ist   = datetime.now(IST)
today_str = now_ist.strftime("%Y-%m-%d")

# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════
def _fmt_dur(entry_str, exit_dt=None):
    try:
        ed = datetime.strptime(str(entry_str).replace(" IST",""), "%Y-%m-%d %H:%M:%S")
        ed = IST.localize(ed)
        diff = max(int(((exit_dt or now_ist) - ed).total_seconds()), 0)
        h,r = divmod(diff,3600); m,s = divmod(r,60)
        return f"{h}h {m}m" if h>0 else (f"{m}m {s}s" if m>0 else f"{s}s")
    except: return "-"

def _fv(v, dec=2):
    try: return f"{float(v):.{dec}f}"
    except: return "-"

def _pct_color(v):
    try:
        f = float(v)
        cls = "c-green glow-green" if f>0 else ("c-red glow-red" if f<0 else "c-gray")
        sign = "+" if f>0 else ""
        return f"<span class='{cls} mono'>{sign}{f:.2f}%</span>"
    except: return "-"

@st.cache_data(ttl=90)
def load_all_futures():
    """Load all 252 perpetual futures from Delta Exchange."""
    client = DeltaExchangeClient(get_setting("api_key",""), get_setting("api_secret",""))
    tickers = client.get_all_spot_tickers()
    rows = []
    for t in tickers:
        if t.get("contract_type") != "perpetual_futures": continue
        price = float(t.get("mark_price") or 0)
        if price <= 0: continue
        open_p = float(t.get("open") or 0)
        high_p = float(t.get("high") or t.get("mark_high_24h") or 0)
        low_p  = float(t.get("low")  or t.get("mark_low_24h")  or 0)
        chg24  = float(t.get("mark_change_24h") or t.get("ltp_change_24h") or 0)
        vol    = float(t.get("turnover_usd") or 0)
        oi_usd = float(t.get("oi_value_usd") or 0)
        fund   = float(t.get("funding_rate") or 0) * 100
        rows.append({
            "Symbol":      t.get("symbol",""),
            "Description": t.get("description","") or t.get("symbol",""),
            "Price ($)":   round(price,4),
            "24h %":       round(chg24,2),
            "High 24h":    round(high_p,4),
            "Low 24h":     round(low_p,4),
            "Volume USD":  round(vol,0),
            "OI USD":      round(oi_usd,0),
            "Funding %":   round(fund,6),
            "Tags":        ",".join(t.get("tags") or []),
        })
    return pd.DataFrame(rows)

@st.cache_data(ttl=60)
def load_catalog():
    client = DeltaExchangeClient(get_setting("api_key",""), get_setting("api_secret",""))
    return client.get_option_underlyings_and_expiries()

STRAT_META = {
    "MAIN_TSL20": {
        "title":   "Strategy 1 — 20% Fixed SL",
        "sub":     "ATM · Nearest Expiry · Exit at Combined +20%",
        "icon":    "🎯", "color":"#3b82f6", "sl":20,
    },
    "SUB1_TSL10": {
        "title":   "Strategy 2 — 10% Fixed SL",
        "sub":     "ATM · Nearest Expiry · Exit at Combined +10%",
        "icon":    "⚡", "color":"#22c55e", "sl":10,
    },
    "SUB2_WEEKLY300": {
        "title":   "Strategy 3 — Weekly ~300 Premium",
        "sub":     "Strike nearest ₹300 · Weekly Expiry · Exit at Combined +30%",
        "icon":    "📅", "color":"#eab308", "sl":30,
    },
}

# ══════════════════════════════════════════════════════════════════════════════
# PAGE HEADER
# ══════════════════════════════════════════════════════════════════════════════
st.markdown(f"""
<div class='page-header'>
  <div>
    <div class='page-title'>⚡ <span>Delta</span> Options Algo</div>
    <div style='color:#4a6080;font-size:.8rem;margin-top:2px;'>
      Paper Trading · BTC &amp; ETH · Short Straddle · 09:30 IST Daily
    </div>
  </div>
  <div style='text-align:right;'>
    <span class='b b-live pulse'>● LIVE ON RENDER</span><br>
    <span style='color:#4a6080;font-size:.75rem;'>{now_ist.strftime('%d %b %Y  %I:%M:%S %p IST')}</span>
  </div>
</div>
""", unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════════════════
# TABS
# ══════════════════════════════════════════════════════════════════════════════
tab_dash, tab_hist, tab_charts, tab_chain, tab_scanner, tab_cfg = st.tabs([
    "📊  Dashboard", "📜  History", "📈  Charts",
    "⛓️  Option Chain", "🔭  Futures Scanner", "⚙️  Settings",
])


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 1 — DASHBOARD
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_dash:
    b1,b2,b3 = st.columns([2,2,1])
    with b1:
        if st.button("🔄  Refresh Live Prices", use_container_width=True):
            monitor_open_positions(); st.rerun()
    with b2:
        if st.button("⚡  Force Entry Now (Test)", use_container_width=True):
            n = execute_930_entry(force_now=True)
            st.success(f"Entry executed — {n} trades inserted"); st.rerun()
    with b3:
        st.caption(f"Next real entry: **09:30 IST**")

    df_today = pd.DataFrame(fetch_all(
        "SELECT * FROM trades WHERE trade_date=? ORDER BY id DESC", (today_str,)
    ))

    open_c   = int((df_today["status"]=="OPEN").sum())   if not df_today.empty else 0
    closed_c = int((df_today["status"]=="CLOSED").sum()) if not df_today.empty else 0
    total_pnl = df_today["premium_pnl"].astype(float).sum() if not df_today.empty else 0.0
    pnl_color = "c-green" if total_pnl>=0 else "c-red"
    pnl_sign  = "+" if total_pnl>=0 else ""

    m1,m2,m3,m4 = st.columns(4)
    m1.markdown(f"<div class='mc' style='--accent:#3b82f6'><div class='mc-label'>Open Positions</div><div class='mc-value c-blue mono'>{open_c}</div><div class='mc-sub'>Today</div></div>",unsafe_allow_html=True)
    m2.markdown(f"<div class='mc' style='--accent:#22c55e'><div class='mc-label'>Closed Today</div><div class='mc-value c-white mono'>{closed_c}</div></div>",unsafe_allow_html=True)
    m3.markdown(f"<div class='mc' style='--accent:{'#22c55e' if total_pnl>=0 else '#ef4444'}'><div class='mc-label'>Premium P&L</div><div class='mc-value {pnl_color} mono'>{pnl_sign}{total_pnl:.2f}</div><div class='mc-sub'>$ combined premium</div></div>",unsafe_allow_html=True)
    m4.markdown(f"<div class='mc' style='--accent:#eab308'><div class='mc-label'>Entry Time</div><div class='mc-value c-yellow mono'>09:30 IST</div><div class='mc-sub'>No late entry · No catch-up</div></div>",unsafe_allow_html=True)

    st.markdown("<br>", unsafe_allow_html=True)

    for s_key, meta in STRAT_META.items():
        is_on = get_setting(f"strat_on_{s_key}","true") == "true"
        badge = f"<span class='b b-on'>● ON</span>" if is_on else f"<span class='b b-off'>● OFF</span>"

        hc1, hc2 = st.columns([6,1])
        with hc1:
            st.markdown(f"""
            <div class='sc' style='--sc-color:{meta["color"]}'>
              <div class='sc-title'>{meta["icon"]} {meta["title"]} &nbsp;{badge}</div>
              <div class='sc-sub'>{meta["sub"]}</div>
            </div>""", unsafe_allow_html=True)
        with hc2:
            lbl = "Turn OFF" if is_on else "Turn ON"
            if st.button(lbl, key=f"tog_{s_key}", use_container_width=True):
                set_setting(f"strat_on_{s_key}", "false" if is_on else "true"); st.rerun()

        if df_today.empty:
            st.info("No trades today yet. Next entry at 09:30 IST.")
        else:
            sub = df_today[df_today["strategy"]==s_key].copy()
            if sub.empty:
                st.caption("  No entry for this strategy today.")
            else:
                now_ts = int(time.time())

                def _exp(v):
                    try:
                        r = int(float(v)) - now_ts
                        if r<=0: return "⌛ Expired"
                        h,rm = divmod(r,3600); m,_ = divmod(rm,60)
                        return f"{h}h {m}m"
                    except: return "-"

                sub["Expiry Left"] = sub["expiry_ts"].apply(_exp)
                sub["Duration"]    = sub.apply(lambda r: r["duration_str"] if r["status"]=="CLOSED" and r.get("duration_str") else _fmt_dur(r["entry_time"]), axis=1)
                sub["Status"]      = sub["status"].apply(lambda s: "🟢 OPEN" if s=="OPEN" else "🔴 CLOSED")

                for col in ["combined_entry","combined_last","ce_entry_price","pe_entry_price",
                            "ce_last_price","pe_last_price","current_sl","min_combined","premium_pnl"]:
                    if col in sub.columns:
                        sub[col] = sub[col].apply(lambda v: round(float(v),2) if v not in (None,"") else 0.0)

                disp = {
                    "underlying":"Coin","strike":"Strike","Status":"Status",
                    "Duration":"Duration","Expiry Left":"Expiry Left",
                    "ce_entry_price":"CE Entry","pe_entry_price":"PE Entry",
                    "combined_entry":"Combined Entry",
                    "ce_last_price":"CE Now","pe_last_price":"PE Now",
                    "combined_last":"Combined Now",
                    "min_combined":"Min (Best)","current_sl":"SL Level",
                    "premium_pnl":"P&L ($)","exit_reason":"Exit Reason",
                }
                cols_show = [c for c in disp if c in sub.columns]
                st.dataframe(
                    sub[cols_show].rename(columns=disp),
                    use_container_width=True, hide_index=True,
                    column_config={"P&L ($)": st.column_config.NumberColumn(format="%.2f")}
                )
        st.markdown("---")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 2 — HISTORY
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_hist:
    st.markdown("### 📜 Trade History")
    df_all = pd.DataFrame(fetch_all("SELECT * FROM trades ORDER BY id DESC"))

    if df_all.empty:
        st.info("No historical trades yet.")
    else:
        SDISPLAY = {
            "ALL":"All Strategies",
            "MAIN_TSL20":"Strategy 1 — 20% SL",
            "SUB1_TSL10":"Strategy 2 — 10% SL",
            "SUB2_WEEKLY300":"Strategy 3 — Weekly 300",
        }
        f1,f2,f3 = st.columns(3)
        with f1: sf  = st.selectbox("Strategy", list(SDISPLAY.keys()), format_func=lambda k:SDISPLAY[k])
        with f2:
            dates = ["All Dates"]+sorted(df_all["trade_date"].unique().tolist(),reverse=True)
            df_f  = st.selectbox("Date", dates)
        with f3: sf2 = st.selectbox("Status",["All","OPEN","CLOSED"])

        view = df_all.copy()
        if sf  != "ALL":         view = view[view["strategy"]==sf]
        if df_f != "All Dates":  view = view[view["trade_date"]==df_f]
        if sf2  != "All":        view = view[view["status"]==sf2]

        total_p = view["premium_pnl"].astype(float).sum() if not view.empty else 0.0
        pc = "#22c55e" if total_p>=0 else "#ef4444"
        c1,c2,c3,c4 = st.columns(4)
        c1.markdown(f"<div class='mc' style='--accent:#3b82f6'><div class='mc-label'>Total Trades</div><div class='mc-value c-white mono'>{len(view)}</div></div>",unsafe_allow_html=True)
        c2.markdown(f"<div class='mc' style='--accent:#3b82f6'><div class='mc-label'>Open</div><div class='mc-value c-blue mono'>{(view['status']=='OPEN').sum()}</div></div>",unsafe_allow_html=True)
        c3.markdown(f"<div class='mc' style='--accent:#22c55e'><div class='mc-label'>Closed</div><div class='mc-value c-green mono'>{(view['status']=='CLOSED').sum()}</div></div>",unsafe_allow_html=True)
        c4.markdown(f"<div class='mc' style='--accent:{pc}'><div class='mc-label'>Total P&L ($)</div><div class='mc-value mono' style='color:{pc}'>{'+' if total_p>=0 else ''}{total_p:.2f}</div></div>",unsafe_allow_html=True)

        st.divider()

        ledger_cols = [
            "trade_date","strategy","underlying","strike","status",
            "entry_time","exit_time","duration_str",
            "ce_entry_price","pe_entry_price","combined_entry",
            "ce_last_price","pe_last_price","combined_last",
            "min_combined","max_combined","current_sl","sl_hit_premium",
            "premium_pnl","pnl_usd","exit_reason",
        ]
        rename_map = {
            "trade_date":"Date","strategy":"Strategy","underlying":"Coin",
            "strike":"Strike","status":"Status",
            "entry_time":"Entry Time","exit_time":"Exit Time","duration_str":"Duration",
            "ce_entry_price":"CE Entry ($)","pe_entry_price":"PE Entry ($)","combined_entry":"Combined Entry ($)",
            "ce_last_price":"CE Exit ($)","pe_last_price":"PE Exit ($)","combined_last":"Combined Exit ($)",
            "min_combined":"Min Premium ($)","max_combined":"Max Premium ($)",
            "current_sl":"SL Level ($)","sl_hit_premium":"SL Hit At ($)",
            "premium_pnl":"Premium P&L ($)","pnl_usd":"P&L USD","exit_reason":"Exit Reason",
        }
        existing = [c for c in ledger_cols if c in view.columns]
        st.dataframe(view[existing].rename(columns=rename_map),
                     use_container_width=True, hide_index=True, height=440)

        csv = view[existing].rename(columns=rename_map).to_csv(index=False).encode()
        st.download_button("⬇️  Download CSV", csv,
                           f"delta_{sf}_{now_ist.strftime('%Y%m%d')}.csv","text/csv")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 3 — CHARTS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_charts:
    st.markdown("### 📈 Straddle Premium Charts")

    df_ticks = pd.DataFrame(fetch_all("SELECT * FROM straddle_ticks ORDER BY id ASC"))

    if df_ticks.empty:
        st.info("Chart data populates once the monitor has run at least twice (every 60 seconds after entry).")
    else:
        for col in ["combined_price","ce_price","pe_price","main_sl_level"]:
            if col in df_ticks.columns:
                df_ticks[col] = df_ticks[col].astype(float)

        df_ticks["label"] = (df_ticks["trade_date"] + "  |  " +
                             df_ticks["underlying"] + "  Strike " +
                             df_ticks["strike"].astype(str))

        sel = st.selectbox("Position", df_ticks["label"].unique()[::-1], key="chart_sel")
        s   = df_ticks[df_ticks["label"]==sel].copy()
        s["ts"] = pd.to_datetime(s["timestamp_ist"].str.replace(" IST",""),
                                  format="%Y-%m-%d %H:%M:%S", errors="coerce")
        s = s.dropna(subset=["ts"]).sort_values("ts")

        if len(s) < 2:
            st.info("Need at least 2 ticks — check back in ~60 seconds.")
        else:
            # Main combined chart
            fig = go.Figure()
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["combined_price"], mode="lines",
                name="Combined Premium",
                line=dict(color="#3b82f6", width=3),
                fill="tozeroy", fillcolor="rgba(59,130,246,0.07)"
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["main_sl_level"], mode="lines",
                name="SL Level", line=dict(color="#ef4444", width=2, dash="dash")
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["ce_price"], mode="lines",
                name="CE Premium", line=dict(color="#22c55e", width=1.5)
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["pe_price"], mode="lines",
                name="PE Premium", line=dict(color="#eab308", width=1.5)
            ))

            entry_val = s["combined_price"].iloc[0]
            fig.add_hline(y=entry_val, line_dash="dot", line_color="rgba(255,255,255,.25)",
                          annotation_text=f"  Entry {entry_val:.2f}",
                          annotation_font_color="#94a3b8")

            fig.update_layout(
                title=dict(text=f"<b>{sel}</b>", font=dict(size=14, color="#e2e8f0"), x=0),
                xaxis=dict(title="Time (IST)", gridcolor="#1e2d4a", rangeslider=dict(visible=True, thickness=0.05)),
                yaxis=dict(title="Premium ($)", gridcolor="#1e2d4a"),
                template="plotly_dark",
                plot_bgcolor="#0a0e1a", paper_bgcolor="#0a0e1a",
                height=460, hovermode="x unified",
                legend=dict(orientation="h", yanchor="bottom", y=1.01, xanchor="right", x=1),
                font=dict(family="Inter"),
                margin=dict(l=0,r=0,t=40,b=0),
            )
            st.plotly_chart(fig, use_container_width=True)

            # CE vs PE split
            fig2 = go.Figure()
            fig2.add_trace(go.Scatter(x=s["ts"], y=s["ce_price"], mode="lines+markers",
                name="CE", line=dict(color="#22c55e",width=2), marker=dict(size=4)))
            fig2.add_trace(go.Scatter(x=s["ts"], y=s["pe_price"], mode="lines+markers",
                name="PE", line=dict(color="#eab308",width=2), marker=dict(size=4)))
            fig2.update_layout(
                title="CE vs PE Premium",
                template="plotly_dark", plot_bgcolor="#0a0e1a", paper_bgcolor="#0a0e1a",
                height=300, hovermode="x unified",
                xaxis=dict(gridcolor="#1e2d4a"), yaxis=dict(gridcolor="#1e2d4a"),
                legend=dict(orientation="h", yanchor="bottom", y=1.01),
                margin=dict(l=0,r=0,t=40,b=0),
            )
            st.plotly_chart(fig2, use_container_width=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 4 — OPTION CHAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_chain:
    st.markdown("### ⛓️ Live Option Chain")

    try:
        catalog = load_catalog()
        oc1,oc2,oc3 = st.columns([1,2,1])
        with oc1: oc_coin = st.selectbox("Coin", list(catalog.keys()), key="oc_coin")
        exp_list = catalog[oc_coin]["expiries"]
        with oc2: oc_exp_lbl = st.selectbox("Expiry", [e["label"] for e in exp_list], key="oc_exp")
        with oc3:
            if st.button("🔄 Refresh", use_container_width=True, key="oc_ref"):
                st.cache_data.clear(); st.rerun()

        sel_exp  = next(e for e in exp_list if e["label"]==oc_exp_lbl)
        dt_utc   = datetime.fromisoformat(sel_exp["iso"].replace("Z","+00:00"))
        ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

        client  = DeltaExchangeClient(get_setting("api_key",""), get_setting("api_secret",""))
        tickers = client.get_tickers_by_underlying(oc_coin, expiry_date_ddmmyyyy=ddmmyyyy)

        if not tickers:
            st.warning("No live tickers for this expiry.")
        else:
            spot = float(tickers[0].get("spot_price") or 0)
            contract_val = catalog[oc_coin]["contract_value"]

            sc1,sc2,sc3 = st.columns(3)
            sc1.markdown(f"<div class='mc' style='--accent:#3b82f6'><div class='mc-label'>Spot Price</div><div class='mc-value c-blue mono'>${spot:,.2f}</div></div>",unsafe_allow_html=True)
            sc2.markdown(f"<div class='mc' style='--accent:#22c55e'><div class='mc-label'>Contract Value</div><div class='mc-value c-green mono'>{contract_val} {oc_coin}</div></div>",unsafe_allow_html=True)
            sc3.markdown(f"<div class='mc' style='--accent:#eab308'><div class='mc-label'>Expiry</div><div class='mc-value c-yellow mono' style='font-size:1rem'>{oc_exp_lbl}</div></div>",unsafe_allow_html=True)

            # Build chain
            rows_map = {}
            for t in tickers:
                s2 = float(t.get("strike_price") or 0)
                ct = t.get("contract_type","")
                if s2 <= 0: continue
                rows_map.setdefault(s2,{})[ct] = t

            chain_rows = []
            atm_strike = min(rows_map.keys(), key=lambda s2: abs(s2-spot)) if rows_map else 0
            for s2 in sorted(rows_map.keys()):
                ce = rows_map[s2].get("call_options",{})
                pe = rows_map[s2].get("put_options",{})
                ce_p = round(float(ce.get("mark_price") or 0),2)
                pe_p = round(float(pe.get("mark_price") or 0),2)
                cg   = ce.get("greeks") or {}
                pg   = pe.get("greeks") or {}
                is_atm = "◀ ATM" if s2==atm_strike else ""
                chain_rows.append({
                    "CE OI":    round(float(ce.get("oi") or 0),0),
                    "CE IV %":  round(float(ce.get("mark_iv") or 0)*100,1),
                    "CE Δ":     round(float(cg.get("delta") or 0),3),
                    "CE ($)":   ce_p,
                    "STRIKE":   s2,
                    "ATM":      is_atm,
                    "Combined": round(ce_p+pe_p,2),
                    "PE ($)":   pe_p,
                    "PE Δ":     round(float(pg.get("delta") or 0),3),
                    "PE IV %":  round(float(pe.get("mark_iv") or 0)*100,1),
                    "PE OI":    round(float(pe.get("oi") or 0),0),
                })

            df_chain = pd.DataFrame(chain_rows)
            st.dataframe(df_chain, use_container_width=True, height=500, hide_index=True,
                         column_config={
                             "STRIKE":   st.column_config.NumberColumn(format="%.0f"),
                             "Combined": st.column_config.NumberColumn(format="%.2f"),
                             "CE ($)":   st.column_config.NumberColumn(format="%.2f"),
                             "PE ($)":   st.column_config.NumberColumn(format="%.2f"),
                         })

            # IV skew chart
            skew_data = [(r["STRIKE"], r["CE IV %"], r["PE IV %"])
                         for r in chain_rows if r["CE IV %"]>0 or r["PE IV %"]>0]
            if len(skew_data) >= 3:
                st.markdown("#### IV Skew")
                sk_df = pd.DataFrame(skew_data, columns=["Strike","CE IV%","PE IV%"])
                fig_sk = go.Figure()
                fig_sk.add_trace(go.Scatter(x=sk_df["Strike"], y=sk_df["CE IV%"],
                    mode="lines+markers", name="CE IV", line=dict(color="#22c55e",width=2)))
                fig_sk.add_trace(go.Scatter(x=sk_df["Strike"], y=sk_df["PE IV%"],
                    mode="lines+markers", name="PE IV", line=dict(color="#eab308",width=2)))
                fig_sk.add_vline(x=spot, line_dash="dot", line_color="#94a3b8",
                                 annotation_text="Spot")
                fig_sk.update_layout(
                    template="plotly_dark", height=320,
                    plot_bgcolor="#0a0e1a", paper_bgcolor="#0a0e1a",
                    xaxis=dict(title="Strike", gridcolor="#1e2d4a"),
                    yaxis=dict(title="IV %", gridcolor="#1e2d4a"),
                    legend=dict(orientation="h"),
                    margin=dict(l=0,r=0,t=20,b=0),
                )
                st.plotly_chart(fig_sk, use_container_width=True)

    except Exception as e:
        st.error(f"Option Chain error: {e}")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 5 — FUTURES SCANNER (all 252 coins)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_scanner:
    st.markdown("### 🔭 Futures Scanner — All Delta Exchange Coins")
    st.caption("252 perpetual futures · Live prices · 24h change · Volume · OI · Funding rate")

    sc_ref,sc_info = st.columns([1,4])
    with sc_ref:
        if st.button("🔄 Refresh", use_container_width=True, key="sc_ref"):
            st.cache_data.clear(); st.rerun()
    with sc_info:
        st.caption("Auto-refreshes every 90 seconds.")

    with st.spinner("Loading all futures..."):
        df_scan = load_all_futures()

    if df_scan.empty:
        st.error("No data from Delta Exchange API.")
    else:
        # Top stats
        gainers = int((df_scan["24h %"]>0).sum())
        losers  = int((df_scan["24h %"]<0).sum())
        top_g   = df_scan.nlargest(1,"24h %").iloc[0]
        top_l   = df_scan.nsmallest(1,"24h %").iloc[0]

        ts1,ts2,ts3,ts4,ts5 = st.columns(5)
        ts1.markdown(f"<div class='mc' style='--accent:#3b82f6'><div class='mc-label'>Total Futures</div><div class='mc-value c-blue mono'>{len(df_scan)}</div></div>",unsafe_allow_html=True)
        ts2.markdown(f"<div class='mc' style='--accent:#22c55e'><div class='mc-label'>Gainers</div><div class='mc-value c-green mono'>{gainers}</div></div>",unsafe_allow_html=True)
        ts3.markdown(f"<div class='mc' style='--accent:#ef4444'><div class='mc-label'>Losers</div><div class='mc-value c-red mono'>{losers}</div></div>",unsafe_allow_html=True)
        ts4.markdown(f"<div class='mc' style='--accent:#22c55e'><div class='mc-label'>Top Gainer</div><div class='mc-value c-green mono' style='font-size:1rem'>{top_g['Symbol']}<br><span style='font-size:.85rem'>+{top_g['24h %']:.2f}%</span></div></div>",unsafe_allow_html=True)
        ts5.markdown(f"<div class='mc' style='--accent:#ef4444'><div class='mc-label'>Top Loser</div><div class='mc-value c-red mono' style='font-size:1rem'>{top_l['Symbol']}<br><span style='font-size:.85rem'>{top_l['24h %']:.2f}%</span></div></div>",unsafe_allow_html=True)

        st.divider()

        # Filters
        fc1,fc2,fc3,fc4,fc5 = st.columns(5)
        with fc1: search = st.text_input("🔍 Search", placeholder="BTC, ETH...", key="sc_s")
        with fc2: dir24  = st.selectbox("24h Direction",["All","🟢 Gainers","🔴 Losers"], key="sc_d")
        with fc3: min24  = st.number_input("Min |24h %|", value=0.0, step=0.5, key="sc_m")
        with fc4: sort_by= st.selectbox("Sort By",
            ["24h % High→Low","24h % Low→High","Volume High→Low",
             "OI High→Low","Price High→Low","Price Low→High"], key="sc_sort")
        with fc5: max_rows = st.selectbox("Show",["50","100","200","All"], index=1, key="sc_rows")

        view = df_scan.copy()
        if search.strip():
            view = view[view["Symbol"].str.contains(search.strip().upper(), na=False)]
        if dir24=="🟢 Gainers":  view = view[view["24h %"]>0]
        elif dir24=="🔴 Losers": view = view[view["24h %"]<0]
        if min24>0: view = view[view["24h %"].abs()>=min24]

        sort_map = {
            "24h % High→Low":  ("24h %",True,False),
            "24h % Low→High":  ("24h %",True,True),
            "Volume High→Low": ("Volume USD",True,False),
            "OI High→Low":     ("OI USD",True,False),
            "Price High→Low":  ("Price ($)",True,False),
            "Price Low→High":  ("Price ($)",True,True),
        }
        sc,_,asc = sort_map[sort_by]
        view = view.sort_values(sc, ascending=asc, na_position="last")

        if max_rows != "All":
            view = view.head(int(max_rows))

        st.caption(f"Showing **{len(view)}** of **{len(df_scan)}** futures")

        # Format for display
        disp = view.copy()
        disp["Volume USD"] = disp["Volume USD"].apply(
            lambda v: f"${v/1e9:.2f}B" if v>=1e9 else (f"${v/1e6:.1f}M" if v>=1e6 else f"${v/1e3:.0f}K"))
        disp["OI USD"] = disp["OI USD"].apply(
            lambda v: f"${v/1e9:.2f}B" if v>=1e9 else (f"${v/1e6:.1f}M" if v>=1e6 else f"${v/1e3:.0f}K"))

        st.dataframe(
            disp[["Symbol","Description","Price ($)","24h %","High 24h","Low 24h","Volume USD","OI USD","Funding %"]],
            use_container_width=True, hide_index=True, height=600,
            column_config={
                "24h %": st.column_config.NumberColumn(format="%.2f%%"),
                "Funding %": st.column_config.NumberColumn(format="%.4f%%"),
                "Price ($)": st.column_config.NumberColumn(format="%.4f"),
            }
        )

        # 24h change bar chart for top 20
        st.markdown("#### Top 20 Movers — 24h Change")
        top20 = df_scan.reindex(df_scan["24h %"].abs().nlargest(20).index)
        colors = ["#22c55e" if v>=0 else "#ef4444" for v in top20["24h %"]]
        fig_bar = go.Figure(go.Bar(
            x=top20["Symbol"], y=top20["24h %"],
            marker_color=colors,
            text=[f"{v:+.1f}%" for v in top20["24h %"]],
            textposition="outside",
        ))
        fig_bar.update_layout(
            template="plotly_dark", height=380,
            plot_bgcolor="#0a0e1a", paper_bgcolor="#0a0e1a",
            xaxis=dict(tickangle=-45, gridcolor="#1e2d4a"),
            yaxis=dict(title="24h %", gridcolor="#1e2d4a", zeroline=True, zerolinecolor="#334155"),
            margin=dict(l=0,r=0,t=20,b=60),
        )
        st.plotly_chart(fig_bar, use_container_width=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 6 — SETTINGS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_cfg:
    st.markdown("### ⚙️ Settings")

    try:
        catalog    = load_catalog()
        saved_coins = json.loads(get_setting("selected_coins",'["BTC","ETH"]'))

        st.markdown("**Active Coins for Trading**")
        coin_cols = st.columns(5)
        new_sel   = []
        for i, coin in enumerate(catalog.keys()):
            with coin_cols[i%5]:
                if st.checkbox(f"**{coin}**", value=(coin in saved_coins), key=f"cfg_{coin}"):
                    new_sel.append(coin)

        st.divider()
        col1,col2 = st.columns(2)
        with col1:
            lots_in = st.number_input("Lots per Leg (CE & PE)", min_value=1, max_value=1000,
                                       value=int(get_setting("lots_per_leg","1")))
        with col2:
            st.metric("Entry Time", "09:30 IST")
            st.caption("Change via ENTRY_HOUR / ENTRY_MINUTE in Render env vars.")

        if st.button("💾 Save Settings", type="primary"):
            set_setting("selected_coins", json.dumps(new_sel))
            set_setting("lots_per_leg",   str(lots_in))
            st.cache_data.clear()
            st.success(f"Saved! Active coins: {', '.join(new_sel) if new_sel else 'None'}")

    except Exception as e:
        st.error(f"Settings error: {e}")
