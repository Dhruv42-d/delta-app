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
# GLOBAL CSS — Bloomberg Terminal × Modern SaaS Dark
# ══════════════════════════════════════════════════════════════════════════════
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800;900&family=JetBrains+Mono:wght@400;500;600;700&display=swap');

/* ── reset & base ── */
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

html, body, [class*="css"], .stApp {
    font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif !important;
    background: #060910 !important;
    color: #c8d4e8;
}

/* ── scrollbar ── */
::-webkit-scrollbar { width: 5px; height: 5px; }
::-webkit-scrollbar-track { background: #0a0e1a; }
::-webkit-scrollbar-thumb { background: #1e3a5f; border-radius: 10px; }
::-webkit-scrollbar-thumb:hover { background: #2d5a9e; }

/* ── layout ── */
.block-container {
    padding: 0.5rem 1.5rem 2.5rem !important;
    max-width: 1440px !important;
}

/* ── animated gradient header ── */
@keyframes gradientShift {
    0%   { background-position: 0% 50%; }
    50%  { background-position: 100% 50%; }
    100% { background-position: 0% 50%; }
}

.app-header {
    background: linear-gradient(
        135deg,
        #060d1a 0%, #0a1628 20%, #0d1f3d 40%,
        #0f1b35 60%, #07132a 80%, #060d1a 100%
    );
    background-size: 400% 400%;
    animation: gradientShift 12s ease infinite;
    border: 1px solid rgba(59,130,246,0.2);
    border-radius: 20px;
    padding: 22px 32px;
    margin-bottom: 6px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    position: relative;
    overflow: hidden;
}
.app-header::after {
    content: '';
    position: absolute;
    inset: 0;
    background: radial-gradient(ellipse at 20% 50%, rgba(59,130,246,0.07) 0%, transparent 60%),
                radial-gradient(ellipse at 80% 50%, rgba(168,85,247,0.05) 0%, transparent 60%);
    pointer-events: none;
}
.app-logo { font-size: 1.9rem; font-weight: 900; color: #f0f6ff; letter-spacing: -.03em; line-height: 1; }
.app-logo span { color: #3b82f6; }
.app-sub { font-size: .78rem; color: #4a7090; margin-top: 5px; letter-spacing: .04em; }
.hdr-right { text-align: right; display: flex; flex-direction: column; align-items: flex-end; gap: 8px; }
.hdr-clock { font-family: 'JetBrains Mono', monospace; font-size: .85rem; color: #94a3b8; }

/* ── rainbow progress bar ── */
@keyframes rainbowMove {
    0%   { background-position: 0% 50%; }
    100% { background-position: 200% 50%; }
}
.rainbow-bar {
    height: 3px;
    background: linear-gradient(90deg, #3b82f6, #8b5cf6, #ec4899, #f59e0b, #22c55e, #3b82f6);
    background-size: 200% 100%;
    animation: rainbowMove 3s linear infinite;
    border-radius: 0 0 4px 4px;
    margin-bottom: 18px;
}

/* ── fade-in-up animation ── */
@keyframes fadeInUp {
    from { opacity: 0; transform: translateY(16px); }
    to   { opacity: 1; transform: translateY(0); }
}
.fade-in { animation: fadeInUp .4s ease both; }

/* ── glassmorphism card base ── */
.glass {
    background: rgba(255,255,255,0.03);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 20px;
    transition: box-shadow .25s ease, transform .2s ease, border-color .25s ease;
}
.glass:hover {
    box-shadow: 0 0 30px rgba(59,130,246,0.15);
    border-color: rgba(59,130,246,0.25);
    transform: translateY(-1px);
}

/* ── metric card ── */
.mc {
    background: rgba(255,255,255,0.03);
    backdrop-filter: blur(10px);
    -webkit-backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 20px;
    padding: 20px 22px 18px;
    margin-bottom: 12px;
    position: relative;
    overflow: hidden;
    transition: box-shadow .25s ease, transform .2s ease, border-color .25s ease;
    animation: fadeInUp .4s ease both;
}
.mc:hover {
    box-shadow: 0 0 30px rgba(59,130,246,0.15);
    border-color: rgba(59,130,246,0.3);
    transform: translateY(-2px);
}
.mc::before {
    content: '';
    position: absolute; top: 0; left: 0; right: 0; height: 3px;
    background: var(--accent, #3b82f6);
    border-radius: 20px 20px 0 0;
}
.mc-icon {
    position: absolute; top: 16px; right: 18px;
    font-size: 1.6rem; opacity: .18;
}
.mc-label {
    font-size: .68rem; color: #4a6080; font-weight: 700;
    letter-spacing: .1em; text-transform: uppercase; margin-bottom: 8px;
}
.mc-value {
    font-family: 'JetBrains Mono', monospace;
    font-size: 1.75rem; font-weight: 800; line-height: 1;
    letter-spacing: -.03em;
}
.mc-sub { font-size: .7rem; color: #3a5070; margin-top: 6px; }

/* ── colours ── */
.c-blue   { color: #3b82f6; }
.c-green  { color: #22c55e; }
.c-red    { color: #ef4444; }
.c-yellow { color: #eab308; }
.c-purple { color: #a855f7; }
.c-white  { color: #e2e8f0; }
.c-gray   { color: #64748b; }
.c-cyan   { color: #06b6d4; }

/* ── P&L glow ── */
.glow-green { color: #22c55e; text-shadow: 0 0 14px rgba(34,197,94,.5); }
.glow-red   { color: #ef4444; text-shadow: 0 0 14px rgba(239,68,68,.5); }

/* ── badge / pill ── */
.b {
    display: inline-flex; align-items: center; gap: 4px;
    padding: 3px 11px; border-radius: 20px;
    font-size: .68rem; font-weight: 700; letter-spacing: .04em;
}
.b-live   { background: rgba(59,130,246,.15); color: #60a5fa; border: 1px solid rgba(59,130,246,.35); }
.b-on     { background: rgba(34,197,94,.12);  color: #4ade80; border: 1px solid rgba(34,197,94,.3); }
.b-off    { background: rgba(239,68,68,.12);  color: #f87171; border: 1px solid rgba(239,68,68,.3); }
.b-open   { background: rgba(59,130,246,.12); color: #60a5fa; border: 1px solid rgba(59,130,246,.3); }
.b-closed { background: rgba(34,197,94,.12);  color: #4ade80; border: 1px solid rgba(34,197,94,.3); }

/* ── strategy card ── */
.sc {
    background: rgba(255,255,255,0.03);
    backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.08);
    border-left: 4px solid var(--sc-color, #3b82f6);
    border-radius: 16px;
    padding: 16px 20px;
    margin-bottom: 10px;
    animation: fadeInUp .4s ease both;
}
.sc-title { font-size: 1rem; font-weight: 700; color: #e2e8f0; display: flex; align-items: center; gap: 8px; }
.sc-sub   { font-size: .74rem; color: #3a5070; margin-top: 4px; }

/* ── position card (open trade) ── */
.pos-card {
    background: rgba(255,255,255,0.025);
    border: 1px solid rgba(255,255,255,0.08);
    border-radius: 16px;
    padding: 18px 22px;
    margin: 8px 0 14px;
    animation: fadeInUp .35s ease both;
}
.pos-header {
    display: flex; align-items: center; justify-content: space-between;
    margin-bottom: 14px;
}
.pos-coin { font-size: 1.1rem; font-weight: 800; color: #e2e8f0; }
.pos-strike { font-family: 'JetBrains Mono', monospace; font-size: .85rem; color: #60a5fa; margin-left: 8px; }
.pos-time { font-size: .72rem; color: #3a5070; }

/* ── SL progress bar ── */
.sl-bar-wrap {
    background: rgba(255,255,255,0.05);
    border-radius: 10px;
    height: 8px;
    margin: 10px 0 6px;
    overflow: hidden;
    position: relative;
}
.sl-bar-fill {
    height: 100%;
    border-radius: 10px;
    background: var(--bar-color, #22c55e);
    transition: width .6s ease;
}
.sl-bar-label {
    display: flex; justify-content: space-between;
    font-size: .66rem; color: #3a5070; margin-bottom: 10px;
}

/* ── mini metric inside pos-card ── */
.mini-grid {
    display: grid;
    grid-template-columns: repeat(5, 1fr);
    gap: 8px;
    margin-top: 14px;
}
.pos-footer {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    margin-top: 10px;
    font-size: .72rem;
    color: #3a5070;
}
.mini-mc {
    background: rgba(255,255,255,0.03);
    border: 1px solid rgba(255,255,255,0.07);
    border-radius: 10px;
    padding: 10px 14px;
    text-align: center;
}
.mini-mc-label { font-size: .62rem; color: #3a5070; font-weight: 600;
                 letter-spacing: .07em; text-transform: uppercase; margin-bottom: 4px; }
.mini-mc-value { font-family: 'JetBrains Mono', monospace; font-size: .95rem; font-weight: 700; }

/* ── section heading ── */
.section-title {
    font-size: 1.1rem; font-weight: 800; color: #e2e8f0;
    margin: 18px 0 12px; display: flex; align-items: center; gap: 8px;
}
.section-title::after {
    content: '';
    flex: 1; height: 1px;
    background: linear-gradient(90deg, rgba(59,130,246,.3), transparent);
    margin-left: 10px;
}

/* ── divider ── */
.div-line {
    height: 1px;
    background: linear-gradient(90deg, transparent, rgba(59,130,246,.2), transparent);
    margin: 20px 0;
}

/* ── option chain ATM highlight ── */
.atm-row td { background: rgba(59,130,246,.12) !important; }

/* ── heatmap tile ── */
.hm-grid {
    display: flex; flex-wrap: wrap; gap: 3px;
    padding: 12px; background: rgba(255,255,255,0.02);
    border: 1px solid rgba(255,255,255,0.07);
    border-radius: 16px;
}
.hm-tile {
    width: 32px; height: 32px; border-radius: 6px;
    display: flex; align-items: center; justify-content: center;
    font-size: .44rem; font-weight: 700; color: rgba(255,255,255,.75);
    cursor: default; transition: transform .15s ease;
    overflow: hidden;
    text-overflow: clip;
    white-space: nowrap;
}
.hm-tile:hover { transform: scale(1.25); z-index: 10; }

/* ── number font ── */
.mono { font-family: 'JetBrains Mono', monospace; }

/* ── Streamlit DataFrame border-radius ── */
.stDataFrame { border-radius: 14px !important; overflow: hidden !important; }
[data-testid="stDataFrame"] > div { border-radius: 14px !important; }

/* ── Streamlit button overrides ── */
.stButton > button {
    border-radius: 10px !important;
    font-weight: 600 !important;
    font-size: .82rem !important;
    letter-spacing: .02em !important;
    transition: all .2s ease !important;
    border: 1px solid rgba(255,255,255,0.1) !important;
    background: rgba(255,255,255,0.05) !important;
    color: #c8d4e8 !important;
}
.stButton > button:hover {
    transform: translateY(-1px) !important;
    box-shadow: 0 4px 20px rgba(59,130,246,.2) !important;
    border-color: rgba(59,130,246,.4) !important;
    background: rgba(59,130,246,.1) !important;
}
.stButton > button[kind="primary"] {
    background: linear-gradient(135deg, #1e40af, #2563eb) !important;
    border-color: rgba(59,130,246,.5) !important;
    color: #fff !important;
}
.stButton > button[kind="primary"]:hover {
    background: linear-gradient(135deg, #2563eb, #3b82f6) !important;
    box-shadow: 0 6px 24px rgba(59,130,246,.35) !important;
}

/* ── login ── */
.login-wrap {
    max-width: 420px; margin: 10vh auto;
    background: rgba(255,255,255,0.03);
    backdrop-filter: blur(16px);
    border: 1px solid rgba(255,255,255,0.1);
    border-radius: 28px;
    padding: 3rem;
    box-shadow: 0 30px 80px rgba(0,0,0,.7), 0 0 60px rgba(59,130,246,.08);
}
.login-title { font-size: 2.2rem; font-weight: 900; color: #f0f6ff;
               text-align: center; margin-bottom: .4rem; letter-spacing: -.04em; }
.login-title span { color: #3b82f6; }
.login-sub { text-align: center; color: #4a6080; margin-bottom: 2.2rem; font-size: .88rem; }

/* ── tab style ── */
button[data-baseweb="tab"] {
    font-weight: 600 !important;
    font-size: .84rem !important;
    color: #4a6080 !important;
    padding: 8px 16px !important;
}
button[data-baseweb="tab"][aria-selected="true"] {
    color: #3b82f6 !important;
    border-bottom: 2px solid #3b82f6 !important;
}

/* ── pulse ── */
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.3} }
.pulse { animation: pulse 1.8s ease infinite; }

/* ── shimmer skeleton ── */
@keyframes shimmer {
    0%   { background-position: -800px 0; }
    100% { background-position: 800px 0; }
}
.shimmer {
    background: linear-gradient(90deg, rgba(255,255,255,.03) 25%,
        rgba(255,255,255,.07) 50%, rgba(255,255,255,.03) 75%);
    background-size: 800px 100%;
    animation: shimmer 2s infinite;
    border-radius: 10px; height: 20px;
}

/* ── stat pill strip (header) ── */
.pill-strip { display: flex; gap: 8px; flex-wrap: wrap; }
.strat-pill {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 4px 12px; border-radius: 20px;
    font-size: .68rem; font-weight: 700;
}
.sp-on  { background: rgba(34,197,94,.12);  color: #4ade80; border: 1px solid rgba(34,197,94,.3); }
.sp-off { background: rgba(239,68,68,.12);  color: #f87171; border: 1px solid rgba(239,68,68,.3); }

/* ── chain CE/PE tint ── */
.ce-side { color: #4ade80; }
.pe-side { color: #fbbf24; }

/* suppress Streamlit default header gap */
div[data-testid="stVerticalBlock"] > div:first-child { margin-top: 0 !important; }

/* ── hide Streamlit top toolbar / black bar ── */
header[data-testid="stHeader"] {
    background: transparent !important;
    height: 0 !important;
    min-height: 0 !important;
}
#MainMenu { visibility: hidden !important; }
header { visibility: hidden !important; height: 0 !important; }
footer { visibility: hidden !important; }
[data-testid="stToolbar"] { display: none !important; }
[data-testid="stDecoration"] { display: none !important; }
.stApp > header { display: none !important; }

/* ════════════════════════════════════════════
   MOBILE RESPONSIVE — max-width 768px
   ════════════════════════════════════════════ */
@media (max-width: 768px) {

    /* tighter page padding on mobile */
    .block-container {
        padding: 0.3rem 0.6rem 2rem !important;
    }

    /* header: stack vertically on mobile */
    .app-header {
        flex-direction: column !important;
        align-items: flex-start !important;
        padding: 16px 18px !important;
        gap: 10px !important;
        border-radius: 14px !important;
    }
    .hdr-right {
        align-items: flex-start !important;
        width: 100% !important;
        flex-direction: row !important;
        flex-wrap: wrap !important;
        gap: 6px !important;
    }
    .app-logo { font-size: 1.4rem !important; }
    .app-sub  { font-size: .68rem !important; }
    .hdr-clock { font-size: .72rem !important; }

    /* metric cards: smaller values */
    .mc {
        padding: 14px 14px 12px !important;
        border-radius: 14px !important;
    }
    .mc-value { font-size: 1.3rem !important; }
    .mc-label { font-size: .62rem !important; }
    .mc-icon  { font-size: 1.2rem !important; top: 12px !important; right: 12px !important; }

    /* position card: 2-col mini grid on mobile */
    .pos-card {
        padding: 14px 14px !important;
        border-radius: 12px !important;
    }
    .pos-header { flex-direction: column !important; align-items: flex-start !important; gap: 6px !important; }
    .pos-coin   { font-size: .95rem !important; }

    /* 5-col mini grid → 2 col on mobile */
    .mini-grid {
        grid-template-columns: repeat(2, 1fr) !important;
    }

    /* pos-footer: stack on mobile */
    .pos-footer {
        flex-direction: column !important;
        gap: 4px !important;
    }

    /* strategy card */
    .sc {
        padding: 12px 14px !important;
        border-radius: 12px !important;
    }
    .sc-title { font-size: .9rem !important; }
    .sc-sub   { font-size: .68rem !important; }

    /* pills strip: wrap */
    .pill-strip { gap: 5px !important; }
    .strat-pill { font-size: .62rem !important; padding: 3px 8px !important; }

    /* section title */
    .section-title { font-size: .9rem !important; }

    /* login box */
    .login-wrap {
        margin: 4vh 1rem !important;
        padding: 2rem 1.5rem !important;
        border-radius: 18px !important;
    }
    .login-title { font-size: 1.7rem !important; }

    /* mono numbers: slightly smaller */
    .mono { font-size: .88rem !important; }

    /* mini metric inside position card */
    .mini-mc { padding: 8px 10px !important; }
    .mini-mc-label { font-size: .58rem !important; }
    .mini-mc-value { font-size: .82rem !important; }

    /* SL bar labels: smaller */
    .sl-bar-label { font-size: .6rem !important; }

    /* heatmap tiles: a bit smaller */
    .hm-tile { width: 26px !important; height: 26px !important; font-size: .38rem !important; }

    /* Streamlit column gaps tighter */
    [data-testid="column"] { padding-left: 4px !important; padding-right: 4px !important; }

    /* tab text smaller */
    button[data-baseweb="tab"] {
        font-size: .74rem !important;
        padding: 6px 8px !important;
    }

    /* Streamlit buttons */
    .stButton > button {
        font-size: .78rem !important;
        padding: 6px 10px !important;
    }

    /* DataFrames: allow horizontal scroll */
    .stDataFrame { overflow-x: auto !important; }
    [data-testid="stDataFrame"] { overflow-x: auto !important; }
}

/* ── extra-small screens (phones < 400px) ── */
@media (max-width: 400px) {
    .app-logo { font-size: 1.2rem !important; }
    .mc-value { font-size: 1.1rem !important; }
    .block-container { padding: 0.2rem 0.4rem 2rem !important; }
    button[data-baseweb="tab"] { font-size: .68rem !important; padding: 5px 6px !important; }
}
</style>
""", unsafe_allow_html=True)

# ══════════════════════════════════════════════════════════════════════════════
# AUTH — persistent login via URL token
# ══════════════════════════════════════════════════════════════════════════════
APP_PASSWORD = os.environ.get("APP_PASSWORD", "delta123")
_TOK = hashlib.sha256(APP_PASSWORD.encode()).hexdigest()[:16]

if "auth" not in st.session_state:
    st.session_state.auth = st.query_params.get("tok", "") == _TOK

if not st.session_state.auth:
    st.markdown("<div class='login-wrap'>", unsafe_allow_html=True)
    st.markdown("<div class='login-title'>⚡ <span>Delta</span> Algo</div>", unsafe_allow_html=True)
    st.markdown("<div class='login-sub'>Paper Trading Dashboard · Delta Exchange</div>", unsafe_allow_html=True)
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
        ed = datetime.strptime(str(entry_str).replace(" IST", ""), "%Y-%m-%d %H:%M:%S")
        ed = IST.localize(ed)
        diff = max(int(((exit_dt or now_ist) - ed).total_seconds()), 0)
        h, r = divmod(diff, 3600); m, s = divmod(r, 60)
        return f"{h}h {m}m" if h > 0 else (f"{m}m {s}s" if m > 0 else f"{s}s")
    except:
        return "-"

def _fv(v, dec=2):
    try:
        return f"{float(v):.{dec}f}"
    except:
        return "-"

def _pct_color(v):
    try:
        f = float(v)
        cls = "glow-green" if f > 0 else ("glow-red" if f < 0 else "c-gray")
        sign = "+" if f > 0 else ""
        return f"<span class='{cls} mono'>{sign}{f:.2f}%</span>"
    except:
        return "-"

def _sl_bar_color(pct: float) -> str:
    """Return CSS color for SL progress bar: green→yellow→red."""
    if pct < 0.5:
        # green → yellow
        r = int(34 + (230 - 34) * (pct / 0.5))
        g = int(197 + (179 - 197) * (pct / 0.5))
        b = int(94 + (8 - 94) * (pct / 0.5))
    else:
        # yellow → red
        p2 = (pct - 0.5) / 0.5
        r = int(230 + (239 - 230) * p2)
        g = int(179 + (68 - 179) * p2)
        b = int(8 + (68 - 8) * p2)
    return f"rgb({r},{g},{b})"

@st.cache_data(ttl=90)
def load_all_futures():
    """Load all 252 perpetual futures from Delta Exchange."""
    client = DeltaExchangeClient(get_setting("api_key", ""), get_setting("api_secret", ""))
    tickers = client.get_all_spot_tickers()
    rows = []
    for t in tickers:
        if t.get("contract_type") != "perpetual_futures":
            continue
        price = float(t.get("mark_price") or 0)
        if price <= 0:
            continue
        open_p = float(t.get("open") or 0)
        high_p = float(t.get("high") or t.get("mark_high_24h") or 0)
        low_p  = float(t.get("low")  or t.get("mark_low_24h")  or 0)
        chg24  = float(t.get("mark_change_24h") or t.get("ltp_change_24h") or 0)
        vol    = float(t.get("turnover_usd") or 0)
        oi_usd = float(t.get("oi_value_usd") or 0)
        fund   = float(t.get("funding_rate") or 0) * 100
        rows.append({
            "Symbol":      t.get("symbol", ""),
            "Description": t.get("description", "") or t.get("symbol", ""),
            "Price ($)":   round(price, 4),
            "24h %":       round(chg24, 2),
            "High 24h":    round(high_p, 4),
            "Low 24h":     round(low_p, 4),
            "Volume USD":  round(vol, 0),
            "OI USD":      round(oi_usd, 0),
            "Funding %":   round(fund, 6),
            "Tags":        ",".join(t.get("tags") or []),
        })
    return pd.DataFrame(rows)

@st.cache_data(ttl=60)
def load_catalog():
    client = DeltaExchangeClient(get_setting("api_key", ""), get_setting("api_secret", ""))
    return client.get_option_underlyings_and_expiries()

STRAT_META = {
    "MAIN_TSL20": {
        "title":  "Strategy 1 — 20% Fixed SL",
        "sub":    "ATM · Nearest Expiry · 09:30 IST Daily · Exit at Combined +20%",
        "icon":   "🎯", "color": "#3b82f6", "sl": 20,
    },
    "SUB1_TSL10": {
        "title":  "Strategy 2 — 10% Fixed SL",
        "sub":    "ATM · Nearest Expiry · 09:30 IST Daily · Exit at Combined +10%",
        "icon":   "⚡", "color": "#22c55e", "sl": 10,
    },
    "SUB2_WEEKLY": {
        "title":  "Strategy 3 — Weekly Balanced",
        "sub":    "ATM · Friday Expiry · Monday 11:00 IST · CE/PE gap ≤20% · Exit at Combined +30%",
        "icon":   "📅", "color": "#eab308", "sl": 30,
    },
}

# ══════════════════════════════════════════════════════════════════════════════
# ANIMATED HEADER
# ══════════════════════════════════════════════════════════════════════════════
# Build strategy status pills
_pill_html = ""
for _sk, _sm in STRAT_META.items():
    _is_on = get_setting(f"strat_on_{_sk}", "true") == "true"
    _cls   = "sp-on" if _is_on else "sp-off"
    _dot   = "●" if _is_on else "○"
    _lbl   = _sk.replace("MAIN_", "S1-").replace("SUB1_", "S2-").replace("SUB2_", "S3-")
    _pill_html += f"<span class='strat-pill {_cls}'>{_dot} {_lbl}</span>"

st.markdown(f"""
<div class='app-header'>
  <div style='flex:1;min-width:0;'>
    <div class='app-logo'>⚡ <span>Delta</span> Algo</div>
    <div class='app-sub'>PAPER TRADING · BTC &amp; ETH · SHORT STRADDLE</div>
    <div style='margin-top:10px;' class='pill-strip'>{_pill_html}</div>
  </div>
  <div class='hdr-right'>
    <span class='b b-live'><span class='pulse'>●</span>&nbsp;LIVE</span>
    <span class='hdr-clock'>{now_ist.strftime('%d %b %Y')}<br>{now_ist.strftime('%I:%M %p IST')}</span>
  </div>
</div>
<div class='rainbow-bar'></div>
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
    b1, b2, b3 = st.columns([2, 2, 1])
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

    open_c    = int((df_today["status"] == "OPEN").sum())   if not df_today.empty else 0
    closed_c  = int((df_today["status"] == "CLOSED").sum()) if not df_today.empty else 0
    total_pnl = df_today["premium_pnl"].astype(float).sum() if not df_today.empty else 0.0
    pnl_color = "#22c55e" if total_pnl >= 0 else "#ef4444"
    pnl_sign  = "+" if total_pnl >= 0 else ""

    m1, m2, m3, m4 = st.columns(4)
    m1.markdown(f"""
    <div class='mc' style='--accent:#3b82f6'>
      <div class='mc-icon'>📂</div>
      <div class='mc-label'>Open Positions</div>
      <div class='mc-value c-blue'>{open_c}</div>
      <div class='mc-sub'>Active today</div>
    </div>""", unsafe_allow_html=True)

    m2.markdown(f"""
    <div class='mc' style='--accent:#22c55e'>
      <div class='mc-icon'>✅</div>
      <div class='mc-label'>Closed Today</div>
      <div class='mc-value c-white'>{closed_c}</div>
      <div class='mc-sub'>Exited / SL hit</div>
    </div>""", unsafe_allow_html=True)

    pnl_arrow = "↑" if total_pnl >= 0 else "↓"
    m3.markdown(f"""
    <div class='mc' style='--accent:{pnl_color}'>
      <div class='mc-icon'>💰</div>
      <div class='mc-label'>Premium P&amp;L</div>
      <div class='mc-value' style='color:{pnl_color};text-shadow:0 0 14px {pnl_color}55;'>
        {pnl_arrow} {pnl_sign}{total_pnl:.2f}
      </div>
      <div class='mc-sub'>$ combined premium</div>
    </div>""", unsafe_allow_html=True)

    m4.markdown(f"""
    <div class='mc' style='--accent:#eab308'>
      <div class='mc-icon'>⏰</div>
      <div class='mc-label'>Entry Time</div>
      <div class='mc-value c-yellow'>09:30</div>
      <div class='mc-sub'>IST · No late entry</div>
    </div>""", unsafe_allow_html=True)

    st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

    # ── per-strategy sections ──
    now_ts = int(time.time())
    for s_key, meta in STRAT_META.items():
        is_on = get_setting(f"strat_on_{s_key}", "true") == "true"
        badge = f"<span class='b b-on'>● ON</span>" if is_on else f"<span class='b b-off'>● OFF</span>"

        hc1, hc2 = st.columns([6, 1])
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
            sub = df_today[df_today["strategy"] == s_key].copy()
            if sub.empty:
                st.caption("  No entry for this strategy today.")
            else:
                def _exp(v):
                    try:
                        r = int(float(v)) - now_ts
                        if r <= 0:
                            return "⌛ Expired"
                        h, rm = divmod(r, 3600); m, _ = divmod(rm, 60)
                        return f"{h}h {m}m"
                    except:
                        return "-"

                sub["_exp_left"] = sub["expiry_ts"].apply(_exp)
                sub["_duration"] = sub.apply(
                    lambda r: r["duration_str"] if r["status"] == "CLOSED" and r.get("duration_str")
                    else _fmt_dur(r["entry_time"]), axis=1
                )

                for col in ["combined_entry", "combined_last", "ce_entry_price", "pe_entry_price",
                            "ce_last_price", "pe_last_price", "current_sl", "min_combined", "premium_pnl"]:
                    if col in sub.columns:
                        sub[col] = sub[col].apply(lambda v: round(float(v), 2) if v not in (None, "") else 0.0)

                # ── Position cards for each trade ──
                for _, row in sub.iterrows():
                    status_badge = ("<span class='b b-open'>● OPEN</span>"
                                    if row["status"] == "OPEN"
                                    else "<span class='b b-closed'>✓ CLOSED</span>")
                    coin_icon = "₿" if str(row.get("underlying", "")).upper() == "BTC" else "Ξ"

                    # SL progress
                    c_entry = float(row.get("combined_entry") or 0)
                    c_now   = float(row.get("combined_last")  or c_entry)
                    c_sl    = float(row.get("current_sl")     or c_entry * 1.2)
                    if c_sl > c_entry and c_sl != c_entry:
                        pct_to_sl = max(0.0, min(1.0, (c_now - c_entry) / (c_sl - c_entry)))
                    else:
                        pct_to_sl = 0.0
                    bar_color = _sl_bar_color(pct_to_sl)
                    bar_width = int(pct_to_sl * 100)

                    pnl_v  = float(row.get("premium_pnl") or 0)
                    pnl_cls = "glow-green" if pnl_v >= 0 else "glow-red"
                    pnl_arr = "↑" if pnl_v >= 0 else "↓"
                    pnl_sgn = "+" if pnl_v >= 0 else ""

                    ce_now = float(row.get("ce_last_price")  or row.get("ce_entry_price") or 0)
                    pe_now = float(row.get("pe_last_price")  or row.get("pe_entry_price") or 0)

                    exit_info = ""
                    if row["status"] == "CLOSED" and row.get("exit_reason"):
                        exit_info = f"<div style='font-size:.72rem;color:#ef4444;margin-top:8px;'>Exit: {row['exit_reason']}</div>"

                    st.markdown(f"""
                    <div class='pos-card'>
                      <div class='pos-header'>
                        <div style='min-width:0;'>
                          <span class='pos-coin'>{coin_icon} {row.get('underlying','?')}</span>
                          <span class='pos-strike'> · {row.get('strike','?')}</span>
                          <br><span style='margin-top:4px;display:inline-block;'>{status_badge}</span>
                        </div>
                        <div style='text-align:right;flex-shrink:0;margin-left:12px;'>
                          <div class='{pnl_cls} mono' style='font-size:1.2rem;font-weight:800;white-space:nowrap;'>
                            {pnl_arr} {pnl_sgn}{pnl_v:.2f}
                          </div>
                          <div class='pos-time'>{row.get('_duration','-')}</div>
                        </div>
                      </div>

                      <div class='sl-bar-label'>
                        <span>Entry {c_entry:.2f}</span>
                        <span style='color:#94a3b8;'>{bar_width}% to SL</span>
                        <span>SL {c_sl:.2f}</span>
                      </div>
                      <div class='sl-bar-wrap'>
                        <div class='sl-bar-fill' style='width:{bar_width}%;background:{bar_color};'></div>
                      </div>

                      <div class='mini-grid'>
                        <div class='mini-mc'>
                          <div class='mini-mc-label'>CE Entry</div>
                          <div class='mini-mc-value c-green'>{row.get('ce_entry_price',0):.2f}</div>
                        </div>
                        <div class='mini-mc'>
                          <div class='mini-mc-label'>PE Entry</div>
                          <div class='mini-mc-value c-yellow'>{row.get('pe_entry_price',0):.2f}</div>
                        </div>
                        <div class='mini-mc'>
                          <div class='mini-mc-label'>CE Now</div>
                          <div class='mini-mc-value c-green'>{ce_now:.2f}</div>
                        </div>
                        <div class='mini-mc'>
                          <div class='mini-mc-label'>PE Now</div>
                          <div class='mini-mc-value c-yellow'>{pe_now:.2f}</div>
                        </div>
                        <div class='mini-mc'>
                          <div class='mini-mc-label'>Combined</div>
                          <div class='mini-mc-value c-blue'>{c_now:.2f}</div>
                        </div>
                      </div>
                      <div class='pos-footer'>
                        <span>⏱ {row.get('entry_time','-')}</span>
                        <span>⌛ {row.get('_exp_left','-')}</span>
                        <span>📉 Min: {float(row.get('min_combined') or 0):.2f}</span>
                      </div>
                      {exit_info}
                    </div>""", unsafe_allow_html=True)

                # Also show the compact dataframe below the cards
                disp_map = {
                    "underlying": "Coin", "strike": "Strike", "status": "Status",
                    "_duration": "Duration", "_exp_left": "Expiry Left",
                    "ce_entry_price": "CE Entry", "pe_entry_price": "PE Entry",
                    "combined_entry": "Combined Entry",
                    "ce_last_price": "CE Now", "pe_last_price": "PE Now",
                    "combined_last": "Combined Now",
                    "min_combined": "Min (Best)", "current_sl": "SL Level",
                    "premium_pnl": "P&L ($)", "exit_reason": "Exit Reason",
                }
                cols_show = [c for c in disp_map if c in sub.columns]
                with st.expander("📋 Raw data table", expanded=False):
                    st.dataframe(
                        sub[cols_show].rename(columns=disp_map),
                        use_container_width=True, hide_index=True,
                        column_config={"P&L ($)": st.column_config.NumberColumn(format="%.2f")}
                    )

        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 2 — HISTORY
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_hist:
    st.markdown("<div class='section-title'>📜 Trade History</div>", unsafe_allow_html=True)
    df_all = pd.DataFrame(fetch_all("SELECT * FROM trades ORDER BY id DESC"))

    if df_all.empty:
        st.info("No historical trades yet.")
    else:
        SDISPLAY = {
            "ALL":           "All Strategies",
            "MAIN_TSL20":    "Strategy 1 — 20% SL",
            "SUB1_TSL10":    "Strategy 2 — 10% SL",
            "SUB2_WEEKLY":   "Strategy 3 — Weekly",
        }
        f1, f2, f3, f4 = st.columns(4)
        with f1:
            sf  = st.selectbox("Strategy", list(SDISPLAY.keys()), format_func=lambda k: SDISPLAY[k])
        with f2:
            dates = ["All Dates"] + sorted(df_all["trade_date"].unique().tolist(), reverse=True)
            df_f  = st.selectbox("Date", dates)
        with f3:
            sf2 = st.selectbox("Status", ["All", "OPEN", "CLOSED"])
        with f4:
            period_filter = st.selectbox("Period", ["All Time", "Today", "This Week", "Last 7 Days", "Last 30 Days"])

        view = df_all.copy()
        if sf   != "ALL":          view = view[view["strategy"]   == sf]
        if df_f != "All Dates":    view = view[view["trade_date"] == df_f]
        if sf2  != "All":          view = view[view["status"]     == sf2]

        # Period filter
        if period_filter != "All Time":
            view["_dt"] = pd.to_datetime(view["trade_date"], errors="coerce")
            today_dt = pd.Timestamp(now_ist.date())
            if period_filter == "Today":
                view = view[view["_dt"] == today_dt]
            elif period_filter == "This Week":
                week_start = today_dt - pd.Timedelta(days=today_dt.dayofweek)
                view = view[view["_dt"] >= week_start]
            elif period_filter == "Last 7 Days":
                view = view[view["_dt"] >= today_dt - pd.Timedelta(days=7)]
            elif period_filter == "Last 30 Days":
                view = view[view["_dt"] >= today_dt - pd.Timedelta(days=30)]
            view = view.drop(columns=["_dt"], errors="ignore")

        total_p = view["premium_pnl"].astype(float).sum() if not view.empty else 0.0
        pc = "#22c55e" if total_p >= 0 else "#ef4444"

        c1, c2, c3, c4 = st.columns(4)
        c1.markdown(f"""<div class='mc' style='--accent:#3b82f6'>
          <div class='mc-icon'>📊</div>
          <div class='mc-label'>Total Trades</div>
          <div class='mc-value c-white'>{len(view)}</div>
        </div>""", unsafe_allow_html=True)
        c2.markdown(f"""<div class='mc' style='--accent:#3b82f6'>
          <div class='mc-icon'>📂</div>
          <div class='mc-label'>Open</div>
          <div class='mc-value c-blue'>{(view['status']=='OPEN').sum()}</div>
        </div>""", unsafe_allow_html=True)
        c3.markdown(f"""<div class='mc' style='--accent:#22c55e'>
          <div class='mc-icon'>✅</div>
          <div class='mc-label'>Closed</div>
          <div class='mc-value c-green'>{(view['status']=='CLOSED').sum()}</div>
        </div>""", unsafe_allow_html=True)
        c4.markdown(f"""<div class='mc' style='--accent:{pc}'>
          <div class='mc-icon'>💰</div>
          <div class='mc-label'>Total P&amp;L ($)</div>
          <div class='mc-value mono' style='color:{pc};text-shadow:0 0 14px {pc}44;'>
            {'+' if total_p>=0 else ''}{total_p:.2f}
          </div>
        </div>""", unsafe_allow_html=True)

        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

        # ── P&L over time chart ──
        closed_view = view[view["status"] == "CLOSED"].copy() if not view.empty else pd.DataFrame()
        if not closed_view.empty and "premium_pnl" in closed_view.columns:
            closed_view["premium_pnl"] = closed_view["premium_pnl"].astype(float)
            closed_view["trade_date"]  = pd.to_datetime(closed_view["trade_date"], errors="coerce")
            closed_view = closed_view.dropna(subset=["trade_date"]).sort_values("trade_date")
            closed_view["cumulative_pnl"] = closed_view["premium_pnl"].cumsum()

            st.markdown("<div class='section-title' style='font-size:.9rem;'>📈 Cumulative P&L</div>",
                        unsafe_allow_html=True)
            fig_pnl = go.Figure()
            fig_pnl.add_trace(go.Scatter(
                x=closed_view["trade_date"], y=closed_view["cumulative_pnl"],
                mode="lines+markers", name="Cumulative P&L",
                line=dict(color="#3b82f6", width=2.5),
                fill="tozeroy",
                fillcolor="rgba(59,130,246,0.07)",
                marker=dict(size=6, color=[
                    "#22c55e" if v >= 0 else "#ef4444"
                    for v in closed_view["premium_pnl"]
                ]),
            ))
            fig_pnl.add_hline(y=0, line_dash="dot", line_color="rgba(255,255,255,.15)")
            fig_pnl.update_layout(
                template="plotly_dark", height=260,
                plot_bgcolor="#060910", paper_bgcolor="#060910",
                xaxis=dict(gridcolor="rgba(255,255,255,0.05)", color="#4a6080"),
                yaxis=dict(title="P&L ($)", gridcolor="rgba(255,255,255,0.05)", color="#4a6080"),
                margin=dict(l=0, r=0, t=10, b=0),
                hovermode="x unified",
            )
            st.plotly_chart(fig_pnl, use_container_width=True)

            # Win/loss pie
            wins   = int((closed_view["premium_pnl"] > 0).sum())
            losses = int((closed_view["premium_pnl"] <= 0).sum())
            if wins + losses > 0:
                pw1, pw2 = st.columns([1, 2])
                with pw1:
                    fig_pie = go.Figure(go.Pie(
                        labels=["Win", "Loss"],
                        values=[wins, losses],
                        hole=0.6,
                        marker_colors=["#22c55e", "#ef4444"],
                        textfont=dict(family="JetBrains Mono", size=12),
                        textinfo="percent+label",
                    ))
                    fig_pie.update_layout(
                        template="plotly_dark", height=220,
                        paper_bgcolor="#060910",
                        margin=dict(l=0, r=0, t=10, b=0),
                        showlegend=False,
                        annotations=[dict(text=f"{wins}/{wins+losses}", x=0.5, y=0.5,
                                          font=dict(size=16, color="#e2e8f0", family="JetBrains Mono"),
                                          showarrow=False)],
                    )
                    st.plotly_chart(fig_pie, use_container_width=True)

                with pw2:
                    avg_win  = closed_view.loc[closed_view["premium_pnl"] > 0, "premium_pnl"].mean()
                    avg_loss = closed_view.loc[closed_view["premium_pnl"] <= 0, "premium_pnl"].mean()
                    win_rate = wins / (wins + losses) * 100
                    pw2.markdown(f"""
                    <div style='display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:12px;'>
                      <div class='mc' style='--accent:#22c55e;padding:14px 16px;'>
                        <div class='mc-label'>Win Rate</div>
                        <div class='mc-value c-green' style='font-size:1.4rem;'>{win_rate:.0f}%</div>
                      </div>
                      <div class='mc' style='--accent:#3b82f6;padding:14px 16px;'>
                        <div class='mc-label'>Total Closed</div>
                        <div class='mc-value c-blue' style='font-size:1.4rem;'>{wins+losses}</div>
                      </div>
                      <div class='mc' style='--accent:#22c55e;padding:14px 16px;'>
                        <div class='mc-label'>Avg Win ($)</div>
                        <div class='mc-value c-green' style='font-size:1.4rem;'>{avg_win:.2f}</div>
                      </div>
                      <div class='mc' style='--accent:#ef4444;padding:14px 16px;'>
                        <div class='mc-label'>Avg Loss ($)</div>
                        <div class='mc-value c-red' style='font-size:1.4rem;'>{avg_loss:.2f}</div>
                      </div>
                    </div>""", unsafe_allow_html=True)

        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

        # ── Trade ledger ──
        st.markdown("<div class='section-title' style='font-size:.9rem;'>🧾 Trade Ledger</div>",
                    unsafe_allow_html=True)
        ledger_cols = [
            "trade_date", "strategy", "underlying", "strike", "status",
            "entry_time", "exit_time", "duration_str",
            "ce_entry_price", "pe_entry_price", "combined_entry",
            "ce_last_price", "pe_last_price", "combined_last",
            "min_combined", "max_combined", "current_sl", "sl_hit_premium",
            "premium_pnl", "pnl_usd", "exit_reason",
        ]
        rename_map = {
            "trade_date": "Date", "strategy": "Strategy", "underlying": "Coin",
            "strike": "Strike", "status": "Status",
            "entry_time": "Entry Time", "exit_time": "Exit Time", "duration_str": "Duration",
            "ce_entry_price": "CE Entry ($)", "pe_entry_price": "PE Entry ($)",
            "combined_entry": "Combined Entry ($)",
            "ce_last_price": "CE Exit ($)", "pe_last_price": "PE Exit ($)",
            "combined_last": "Combined Exit ($)",
            "min_combined": "Min Premium ($)", "max_combined": "Max Premium ($)",
            "current_sl": "SL Level ($)", "sl_hit_premium": "SL Hit At ($)",
            "premium_pnl": "Premium P&L ($)", "pnl_usd": "P&L USD",
            "exit_reason": "Exit Reason",
        }
        existing = [c for c in ledger_cols if c in view.columns]
        st.dataframe(
            view[existing].rename(columns=rename_map),
            use_container_width=True, hide_index=True, height=440,
        )

        csv = view[existing].rename(columns=rename_map).to_csv(index=False).encode()
        st.download_button(
            "⬇️  Download CSV", csv,
            f"delta_{sf}_{now_ist.strftime('%Y%m%d')}.csv", "text/csv",
        )


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 3 — CHARTS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_charts:
    st.markdown("<div class='section-title'>📈 Straddle Premium Charts</div>", unsafe_allow_html=True)

    df_ticks = pd.DataFrame(fetch_all("SELECT * FROM straddle_ticks ORDER BY id ASC"))

    if df_ticks.empty:
        st.info("Chart data populates once the monitor has run at least twice (every 60 seconds after entry).")
    else:
        for col in ["combined_price", "ce_price", "pe_price", "main_sl_level"]:
            if col in df_ticks.columns:
                df_ticks[col] = df_ticks[col].astype(float)

        df_ticks["label"] = (df_ticks["trade_date"] + "  |  " +
                             df_ticks["underlying"] + "  Strike " +
                             df_ticks["strike"].astype(str))

        sel = st.selectbox("Position", df_ticks["label"].unique()[::-1], key="chart_sel")
        s   = df_ticks[df_ticks["label"] == sel].copy()
        s["ts"] = pd.to_datetime(
            s["timestamp_ist"].str.replace(" IST", ""),
            format="%Y-%m-%d %H:%M:%S", errors="coerce"
        )
        s = s.dropna(subset=["ts"]).sort_values("ts")

        if len(s) < 2:
            st.info("Need at least 2 ticks — check back in ~60 seconds.")
        else:
            # Derive chart title metadata
            parts   = sel.split("|")
            ch_date = parts[0].strip() if len(parts) > 0 else ""
            ch_rest = parts[1].strip() if len(parts) > 1 else sel

            entry_val = s["combined_price"].iloc[0]
            sl_val    = s["main_sl_level"].iloc[-1]
            min_val   = s["combined_price"].min()

            # Main combined chart
            fig = go.Figure()
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["combined_price"], mode="lines",
                name="Combined Premium",
                line=dict(color="#3b82f6", width=2.5),
                fill="tozeroy", fillcolor="rgba(59,130,246,0.06)",
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["main_sl_level"], mode="lines",
                name="SL Level",
                line=dict(color="#ef4444", width=1.8, dash="dash"),
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["ce_price"], mode="lines",
                name="CE Premium",
                line=dict(color="#22c55e", width=1.5),
            ))
            fig.add_trace(go.Scatter(
                x=s["ts"], y=s["pe_price"], mode="lines",
                name="PE Premium",
                line=dict(color="#eab308", width=1.5),
            ))

            # Annotation: entry
            fig.add_annotation(
                x=s["ts"].iloc[0], y=entry_val,
                text=f"Entry {entry_val:.2f}", showarrow=True, arrowhead=2,
                arrowcolor="#60a5fa", font=dict(color="#60a5fa", size=11),
                bgcolor="rgba(6,9,16,.8)", bordercolor="#1e3a5f",
                ax=40, ay=-30,
            )
            # Annotation: SL line label
            fig.add_annotation(
                x=s["ts"].iloc[-1], y=sl_val,
                text=f"  SL {sl_val:.2f}", showarrow=False,
                font=dict(color="#ef4444", size=10), xanchor="left",
            )
            # Hline entry
            fig.add_hline(
                y=entry_val, line_dash="dot",
                line_color="rgba(255,255,255,.12)",
            )

            fig.update_layout(
                title=dict(
                    text=f"<b>{ch_rest}</b>  <span style='color:#4a6080;font-size:13px;'>{ch_date}</span>",
                    font=dict(size=15, color="#e2e8f0", family="Inter"), x=0,
                ),
                xaxis=dict(
                    title="Time (IST)", gridcolor="rgba(255,255,255,0.05)",
                    showgrid=True, rangeslider=dict(visible=True, thickness=0.04),
                    color="#4a6080",
                ),
                yaxis=dict(
                    title="Premium ($)", gridcolor="rgba(255,255,255,0.05)",
                    showgrid=True, color="#4a6080",
                ),
                template="plotly_dark",
                plot_bgcolor="#060910", paper_bgcolor="#060910",
                height=480, hovermode="x unified",
                legend=dict(
                    orientation="h", yanchor="bottom", y=1.01,
                    xanchor="right", x=1,
                    bgcolor="rgba(6,9,16,.7)", bordercolor="rgba(255,255,255,.08)",
                ),
                font=dict(family="Inter"),
                margin=dict(l=0, r=0, t=50, b=0),
            )
            st.plotly_chart(fig, use_container_width=True)

            # CE vs PE split
            fig2 = go.Figure()
            fig2.add_trace(go.Scatter(
                x=s["ts"], y=s["ce_price"], mode="lines+markers",
                name="CE", line=dict(color="#22c55e", width=2), marker=dict(size=4),
            ))
            fig2.add_trace(go.Scatter(
                x=s["ts"], y=s["pe_price"], mode="lines+markers",
                name="PE", line=dict(color="#eab308", width=2), marker=dict(size=4),
            ))
            fig2.update_layout(
                title=dict(text="CE vs PE Premium Split", font=dict(size=13, color="#e2e8f0"), x=0),
                template="plotly_dark", plot_bgcolor="#060910", paper_bgcolor="#060910",
                height=300, hovermode="x unified",
                xaxis=dict(gridcolor="rgba(255,255,255,0.05)", color="#4a6080"),
                yaxis=dict(gridcolor="rgba(255,255,255,0.05)", color="#4a6080"),
                legend=dict(orientation="h", yanchor="bottom", y=1.01),
                margin=dict(l=0, r=0, t=40, b=0),
            )
            st.plotly_chart(fig2, use_container_width=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 4 — OPTION CHAIN
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_chain:
    st.markdown("<div class='section-title'>⛓️ Live Option Chain</div>", unsafe_allow_html=True)

    try:
        catalog = load_catalog()
        oc1, oc2, oc3 = st.columns([1, 2, 1])
        with oc1:
            oc_coin = st.selectbox("Coin", list(catalog.keys()), key="oc_coin")
        exp_list = catalog[oc_coin]["expiries"]
        with oc2:
            oc_exp_lbl = st.selectbox("Expiry", [e["label"] for e in exp_list], key="oc_exp")
        with oc3:
            if st.button("🔄 Refresh", use_container_width=True, key="oc_ref"):
                st.cache_data.clear(); st.rerun()

        sel_exp  = next(e for e in exp_list if e["label"] == oc_exp_lbl)
        dt_utc   = datetime.fromisoformat(sel_exp["iso"].replace("Z", "+00:00"))
        ddmmyyyy = dt_utc.strftime("%d-%m-%Y")

        client  = DeltaExchangeClient(get_setting("api_key", ""), get_setting("api_secret", ""))
        tickers = client.get_tickers_by_underlying(oc_coin, expiry_date_ddmmyyyy=ddmmyyyy)

        if not tickers:
            st.warning("No live tickers for this expiry.")
        else:
            spot = float(tickers[0].get("spot_price") or 0)
            contract_val = catalog[oc_coin]["contract_value"]

            sc1, sc2, sc3 = st.columns(3)
            sc1.markdown(f"""<div class='mc' style='--accent:#3b82f6'>
              <div class='mc-icon'>💲</div>
              <div class='mc-label'>Spot Price</div>
              <div class='mc-value c-blue'>${spot:,.2f}</div>
            </div>""", unsafe_allow_html=True)
            sc2.markdown(f"""<div class='mc' style='--accent:#22c55e'>
              <div class='mc-icon'>📄</div>
              <div class='mc-label'>Contract Value</div>
              <div class='mc-value c-green'>{contract_val} {oc_coin}</div>
            </div>""", unsafe_allow_html=True)
            sc3.markdown(f"""<div class='mc' style='--accent:#eab308'>
              <div class='mc-icon'>📅</div>
              <div class='mc-label'>Expiry</div>
              <div class='mc-value c-yellow' style='font-size:1rem'>{oc_exp_lbl}</div>
            </div>""", unsafe_allow_html=True)

            # Build chain
            rows_map = {}
            for t in tickers:
                s2 = float(t.get("strike_price") or 0)
                ct = t.get("contract_type", "")
                if s2 <= 0:
                    continue
                rows_map.setdefault(s2, {})[ct] = t

            chain_rows = []
            atm_strike = min(rows_map.keys(), key=lambda s2: abs(s2 - spot)) if rows_map else 0
            for s2 in sorted(rows_map.keys()):
                ce = rows_map[s2].get("call_options", {})
                pe = rows_map[s2].get("put_options", {})
                ce_p = round(float(ce.get("mark_price") or 0), 2)
                pe_p = round(float(pe.get("mark_price") or 0), 2)
                cg   = ce.get("greeks") or {}
                pg   = pe.get("greeks") or {}
                is_atm = "◀ ATM" if s2 == atm_strike else ""
                ce_oi = round(float(ce.get("oi") or 0), 0)
                pe_oi = round(float(pe.get("oi") or 0), 0)
                ce_iv = round(float(ce.get("mark_iv") or 0) * 100, 1)
                pe_iv = round(float(pe.get("mark_iv") or 0) * 100, 1)
                # Straddle signal: low IV + near ATM = good sell candidate
                combined = round(ce_p + pe_p, 2)
                straddle_signal = ""
                if s2 == atm_strike and combined > 0:
                    straddle_signal = "⭐ Sell"
                elif abs(s2 - spot) / max(spot, 1) < 0.02:
                    straddle_signal = "👀 Near ATM"
                chain_rows.append({
                    "CE OI":    ce_oi,
                    "CE IV %":  ce_iv,
                    "CE Δ":     round(float(cg.get("delta") or 0), 3),
                    "CE ($)":   ce_p,
                    "STRIKE":   s2,
                    "ATM":      is_atm,
                    "Combined": combined,
                    "Signal":   straddle_signal,
                    "PE ($)":   pe_p,
                    "PE Δ":     round(float(pg.get("delta") or 0), 3),
                    "PE IV %":  pe_iv,
                    "PE OI":    pe_oi,
                })

            df_chain = pd.DataFrame(chain_rows)

            # Max combined for progress bar scale
            max_combined = df_chain["Combined"].max() if not df_chain.empty else 1

            st.dataframe(
                df_chain, use_container_width=True, height=500, hide_index=True,
                column_config={
                    "STRIKE":   st.column_config.NumberColumn("STRIKE", format="%.0f"),
                    "Combined": st.column_config.ProgressColumn(
                        "Combined ($)", format="%.2f",
                        min_value=0, max_value=float(max_combined)),
                    "CE ($)":   st.column_config.NumberColumn(format="%.2f"),
                    "PE ($)":   st.column_config.NumberColumn(format="%.2f"),
                    "CE IV %":  st.column_config.NumberColumn(format="%.1f%%"),
                    "PE IV %":  st.column_config.NumberColumn(format="%.1f%%"),
                    "Signal":   st.column_config.TextColumn("Straddle Signal"),
                    "ATM":      st.column_config.TextColumn(""),
                },
            )

            # IV skew chart
            skew_data = [(r["STRIKE"], r["CE IV %"], r["PE IV %"])
                         for r in chain_rows if r["CE IV %"] > 0 or r["PE IV %"] > 0]
            if len(skew_data) >= 3:
                st.markdown("<div class='section-title' style='font-size:.9rem;'>IV Skew</div>",
                            unsafe_allow_html=True)
                sk_df = pd.DataFrame(skew_data, columns=["Strike", "CE IV%", "PE IV%"])
                fig_sk = go.Figure()
                fig_sk.add_trace(go.Scatter(
                    x=sk_df["Strike"], y=sk_df["CE IV%"],
                    mode="lines+markers", name="CE IV",
                    line=dict(color="#22c55e", width=2), marker=dict(size=5),
                ))
                fig_sk.add_trace(go.Scatter(
                    x=sk_df["Strike"], y=sk_df["PE IV%"],
                    mode="lines+markers", name="PE IV",
                    line=dict(color="#eab308", width=2), marker=dict(size=5),
                ))
                fig_sk.add_vline(
                    x=spot, line_dash="dot", line_color="#94a3b8",
                    annotation_text="Spot", annotation_font_color="#94a3b8",
                )
                fig_sk.update_layout(
                    template="plotly_dark", height=320,
                    plot_bgcolor="#060910", paper_bgcolor="#060910",
                    xaxis=dict(title="Strike", gridcolor="rgba(255,255,255,0.05)", color="#4a6080"),
                    yaxis=dict(title="IV %", gridcolor="rgba(255,255,255,0.05)", color="#4a6080"),
                    legend=dict(orientation="h"),
                    margin=dict(l=0, r=0, t=20, b=0),
                )
                st.plotly_chart(fig_sk, use_container_width=True)

    except Exception as e:
        st.error(f"Option Chain error: {e}")


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 5 — FUTURES SCANNER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_scanner:
    st.markdown("<div class='section-title'>🔭 Futures Scanner — All Delta Exchange Coins</div>",
                unsafe_allow_html=True)
    st.caption("Perpetual futures · Live prices · 24h change · Volume · OI · Funding rate")

    sc_ref, sc_info = st.columns([1, 4])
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
        gainers = int((df_scan["24h %"] > 0).sum())
        losers  = int((df_scan["24h %"] < 0).sum())
        top_g   = df_scan.nlargest(1, "24h %").iloc[0]
        top_l   = df_scan.nsmallest(1, "24h %").iloc[0]

        ts1, ts2, ts3, ts4, ts5 = st.columns(5)
        ts1.markdown(f"""<div class='mc' style='--accent:#3b82f6'>
          <div class='mc-icon'>🌐</div>
          <div class='mc-label'>Total Futures</div>
          <div class='mc-value c-blue'>{len(df_scan)}</div>
        </div>""", unsafe_allow_html=True)
        ts2.markdown(f"""<div class='mc' style='--accent:#22c55e'>
          <div class='mc-icon'>📈</div>
          <div class='mc-label'>Gainers</div>
          <div class='mc-value c-green'>{gainers}</div>
        </div>""", unsafe_allow_html=True)
        ts3.markdown(f"""<div class='mc' style='--accent:#ef4444'>
          <div class='mc-icon'>📉</div>
          <div class='mc-label'>Losers</div>
          <div class='mc-value c-red'>{losers}</div>
        </div>""", unsafe_allow_html=True)
        ts4.markdown(f"""<div class='mc' style='--accent:#22c55e'>
          <div class='mc-icon'>🏆</div>
          <div class='mc-label'>Top Gainer</div>
          <div class='mc-value c-green' style='font-size:1.1rem;'>
            {top_g['Symbol']}<br>
            <span style='font-size:.85rem;'>+{top_g['24h %']:.2f}%</span>
          </div>
        </div>""", unsafe_allow_html=True)
        ts5.markdown(f"""<div class='mc' style='--accent:#ef4444'>
          <div class='mc-icon'>💀</div>
          <div class='mc-label'>Top Loser</div>
          <div class='mc-value c-red' style='font-size:1.1rem;'>
            {top_l['Symbol']}<br>
            <span style='font-size:.85rem;'>{top_l['24h %']:.2f}%</span>
          </div>
        </div>""", unsafe_allow_html=True)

        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

        # ── Heatmap — Plotly Treemap ──
        st.markdown("<div class='section-title' style='font-size:.9rem;'>📦 Market Heatmap — 24h Change</div>",
                    unsafe_allow_html=True)

        hm_df = df_scan[["Symbol","Description","24h %","Volume USD","Price ($)"]].copy()
        hm_df["abs_vol"] = hm_df["Volume USD"].clip(lower=1)
        hm_df["label"]   = hm_df["Symbol"].str.replace("USD","",regex=False)
        hm_df["text"]    = hm_df.apply(
            lambda r: f"{r['label']}<br>{'+' if r['24h %']>=0 else ''}{r['24h %']:.1f}%", axis=1)

        fig_hm = go.Figure(go.Treemap(
            labels   = hm_df["text"].tolist(),
            parents  = ["Market"] * len(hm_df),
            values   = hm_df["abs_vol"].tolist(),
            customdata = hm_df[["Symbol","24h %","Price ($)","Volume USD"]].values,
            hovertemplate=(
                "<b>%{customdata[0]}</b><br>"
                "24h: %{customdata[1]:.2f}%<br>"
                "Price: $%{customdata[2]:.4f}<br>"
                "Volume: $%{customdata[3]:,.0f}<extra></extra>"
            ),
            textfont = dict(family="JetBrains Mono", size=11, color="#ffffff"),
            marker   = dict(
                colors     = hm_df["24h %"].tolist(),
                colorscale = [
                    [0.0,  "#7f1d1d"],
                    [0.3,  "#991b1b"],
                    [0.45, "#1c1c1c"],
                    [0.5,  "#111827"],
                    [0.55, "#14532d"],
                    [0.7,  "#166534"],
                    [1.0,  "#15803d"],
                ],
                cmid       = 0,
                showscale  = True,
                colorbar   = dict(
                    title      = dict(text="24h %", font=dict(color="#94a3b8", size=11)),
                    thickness  = 12,
                    len        = 0.7,
                    tickfont   = dict(color="#94a3b8", family="JetBrains Mono", size=10),
                ),
                line = dict(width=1, color="rgba(0,0,0,0.5)"),
            ),
            tiling = dict(packing="squarify", pad=2),
        ))
        fig_hm.update_layout(
            margin       = dict(l=0, r=0, t=10, b=0),
            height       = 420,
            paper_bgcolor= "#060910",
            plot_bgcolor = "#060910",
            font         = dict(family="Inter"),
        )
        st.plotly_chart(fig_hm, use_container_width=True)

        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

        # ── Filters ──
        fc1, fc2, fc3, fc4, fc5 = st.columns(5)
        with fc1:
            search = st.text_input("🔍 Search", placeholder="BTC, ETH...", key="sc_s")
        with fc2:
            dir24  = st.selectbox("24h Direction", ["All", "🟢 Gainers", "🔴 Losers"], key="sc_d")
        with fc3:
            min24  = st.number_input("Min |24h %|", value=0.0, step=0.5, key="sc_m")
        with fc4:
            sort_by = st.selectbox("Sort By", [
                "24h % High→Low", "24h % Low→High", "Volume High→Low",
                "OI High→Low", "Price High→Low", "Price Low→High",
            ], key="sc_sort")
        with fc5:
            max_rows = st.selectbox("Show", ["50", "100", "200", "All"], index=1, key="sc_rows")

        view = df_scan.copy()
        if search.strip():
            view = view[view["Symbol"].str.contains(search.strip().upper(), na=False)]
        if dir24 == "🟢 Gainers":
            view = view[view["24h %"] > 0]
        elif dir24 == "🔴 Losers":
            view = view[view["24h %"] < 0]
        if min24 > 0:
            view = view[view["24h %"].abs() >= min24]

        sort_map = {
            "24h % High→Low":  ("24h %", True, False),
            "24h % Low→High":  ("24h %", True, True),
            "Volume High→Low": ("Volume USD", True, False),
            "OI High→Low":     ("OI USD", True, False),
            "Price High→Low":  ("Price ($)", True, False),
            "Price Low→High":  ("Price ($)", True, True),
        }
        sc_col, _, asc = sort_map[sort_by]
        view = view.sort_values(sc_col, ascending=asc, na_position="last")
        if max_rows != "All":
            view = view.head(int(max_rows))

        st.caption(f"Showing **{len(view)}** of **{len(df_scan)}** futures")

        # Format for display + add buy/sell signal
        disp = view.copy()
        disp["Volume USD"] = disp["Volume USD"].apply(
            lambda v: f"${v/1e9:.2f}B" if v >= 1e9 else (f"${v/1e6:.1f}M" if v >= 1e6 else f"${v/1e3:.0f}K")
        )
        disp["OI USD"] = disp["OI USD"].apply(
            lambda v: f"${v/1e9:.2f}B" if v >= 1e9 else (f"${v/1e6:.1f}M" if v >= 1e6 else f"${v/1e3:.0f}K")
        )

        # Signal logic:
        # BUY signal:  24h % > +3% AND funding rate > 0 (longs paying, momentum up)
        # SELL signal: 24h % < -3% AND funding rate < 0 (shorts paying, momentum down)
        # NEUTRAL: everything else
        def _signal(row):
            chg  = float(row["24h %"])
            fund = float(row["Funding %"])
            if chg >  3.0 and fund > 0: return "🟢 BUY"
            if chg < -3.0 and fund < 0: return "🔴 SELL"
            if chg >  5.0:              return "🚀 STRONG BUY"
            if chg < -5.0:              return "💀 STRONG SELL"
            if abs(chg) < 0.5:          return "⚪ FLAT"
            return "🟡 WATCH"

        disp["Signal"] = view.apply(_signal, axis=1)

        # Price vs 24h range position (0=at low, 100=at high)
        def _range_pct(row):
            hi = float(row["High 24h"]); lo = float(row["Low 24h"]); pr = float(row["Price ($)"])
            if hi == lo: return 50
            return round((pr - lo) / (hi - lo) * 100, 0)

        disp["Range%"] = view.apply(_range_pct, axis=1)

        st.dataframe(
            disp[["Symbol", "Description", "Price ($)", "24h %", "Signal",
                  "Range%", "High 24h", "Low 24h", "Volume USD", "OI USD", "Funding %"]],
            use_container_width=True, hide_index=True, height=600,
            column_config={
                "24h %":    st.column_config.NumberColumn(format="%.2f%%"),
                "Funding %": st.column_config.NumberColumn(format="%.4f%%"),
                "Price ($)": st.column_config.NumberColumn(format="%.4f"),
                "Range%":   st.column_config.ProgressColumn(
                    "Range Position", format="%.0f%%", min_value=0, max_value=100),
                "Signal":   st.column_config.TextColumn("Signal"),
            },
        )

        # Top 20 movers bar chart
        st.markdown("<div class='section-title' style='font-size:.9rem;'>Top 20 Movers — 24h Change</div>",
                    unsafe_allow_html=True)
        top20  = df_scan.reindex(df_scan["24h %"].abs().nlargest(20).index)
        colors = ["#22c55e" if v >= 0 else "#ef4444" for v in top20["24h %"]]
        fig_bar = go.Figure(go.Bar(
            x=top20["Symbol"], y=top20["24h %"],
            marker_color=colors,
            marker_line_width=0,
            text=[f"{v:+.1f}%" for v in top20["24h %"]],
            textposition="outside",
            textfont=dict(size=10, family="JetBrains Mono"),
        ))
        fig_bar.update_layout(
            template="plotly_dark", height=380,
            plot_bgcolor="#060910", paper_bgcolor="#060910",
            xaxis=dict(tickangle=-45, gridcolor="rgba(255,255,255,0.04)", color="#4a6080"),
            yaxis=dict(
                title="24h %", gridcolor="rgba(255,255,255,0.04)", color="#4a6080",
                zeroline=True, zerolinecolor="#334155",
            ),
            margin=dict(l=0, r=0, t=24, b=70),
            bargap=0.3,
        )
        st.plotly_chart(fig_bar, use_container_width=True)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# TAB 6 — SETTINGS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
with tab_cfg:
    st.markdown("<div class='section-title'>⚙️ Settings</div>", unsafe_allow_html=True)

    # Strategy info cards
    cfg_c1, cfg_c2, cfg_c3 = st.columns(3)
    for col, (sk, sm) in zip([cfg_c1, cfg_c2, cfg_c3], STRAT_META.items()):
        is_on = get_setting(f"strat_on_{sk}", "true") == "true"
        b_cls = "b-on" if is_on else "b-off"
        b_lbl = "● ON" if is_on else "○ OFF"
        col.markdown(f"""
        <div class='mc' style='--accent:{sm["color"]}'>
          <div class='mc-icon'>{sm["icon"]}</div>
          <div class='mc-label'>{sk}</div>
          <div class='mc-value' style='font-size:1rem;color:{sm["color"]};'>{sm["title"]}</div>
          <div class='mc-sub'>{sm["sub"]}</div>
          <div style='margin-top:10px;'><span class='b {b_cls}'>{b_lbl}</span></div>
        </div>""", unsafe_allow_html=True)

    st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

    try:
        catalog     = load_catalog()
        saved_coins = json.loads(get_setting("selected_coins", '["BTC","ETH"]'))

        st.markdown("""
        <div class='sc' style='--sc-color:#3b82f6;margin-bottom:16px;'>
          <div class='sc-title'>🪙 Active Coins for Trading</div>
          <div class='sc-sub'>Select which underlyings the algo should trade each day at 09:30 IST</div>
        </div>""", unsafe_allow_html=True)

        coin_cols = st.columns(5)
        new_sel   = []
        for i, coin in enumerate(catalog.keys()):
            with coin_cols[i % 5]:
                if st.checkbox(f"**{coin}**", value=(coin in saved_coins), key=f"cfg_{coin}"):
                    new_sel.append(coin)

        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)

        col1, col2 = st.columns(2)
        with col1:
            lots_in = st.number_input(
                "Lots per Leg (CE & PE)", min_value=1, max_value=1000,
                value=int(get_setting("lots_per_leg", "1")),
                help="Number of contracts for each CE and PE leg"
            )
        with col2:
            st.markdown(f"""
            <div class='mc' style='--accent:#eab308;padding:14px 18px;'>
              <div class='mc-icon'>⏰</div>
              <div class='mc-label'>Entry Time</div>
              <div class='mc-value c-yellow'>09:30 IST</div>
              <div class='mc-sub'>Fixed · Change via Render env vars ENTRY_HOUR / ENTRY_MINUTE</div>
            </div>""", unsafe_allow_html=True)

        st.markdown("<br>", unsafe_allow_html=True)
        if st.button("💾 Save Settings", type="primary"):
            set_setting("selected_coins", json.dumps(new_sel))
            set_setting("lots_per_leg",   str(lots_in))
            st.cache_data.clear()
            st.success(f"✅ Saved! Active coins: {', '.join(new_sel) if new_sel else 'None'}")

        # System info card
        st.markdown("<div class='div-line'></div>", unsafe_allow_html=True)
        st.markdown("""
        <div class='sc' style='--sc-color:#a855f7;'>
          <div class='sc-title'>🖥️ System Info</div>
          <div class='sc-sub'>How this algo works</div>
        </div>""", unsafe_allow_html=True)
        si1, si2, si3 = st.columns(3)
        si1.markdown("""<div class='mc' style='--accent:#3b82f6;'>
          <div class='mc-icon'>☁️</div>
          <div class='mc-label'>Worker</div>
          <div class='mc-value c-blue' style='font-size:1rem;'>Render.com</div>
          <div class='mc-sub'>Free · 24/7 · Python 3.12</div>
        </div>""", unsafe_allow_html=True)
        si2.markdown("""<div class='mc' style='--accent:#22c55e;'>
          <div class='mc-icon'>🗄️</div>
          <div class='mc-label'>Database</div>
          <div class='mc-value c-green' style='font-size:1rem;'>Turso</div>
          <div class='mc-sub'>libSQL · Cloud-synced</div>
        </div>""", unsafe_allow_html=True)
        si3.markdown("""<div class='mc' style='--accent:#eab308;'>
          <div class='mc-icon'>☁️</div>
          <div class='mc-label'>Keep-Alive</div>
          <div class='mc-value c-yellow' style='font-size:1rem;'>Cloudflare</div>
          <div class='mc-sub'>Pings /health every minute</div>
        </div>""", unsafe_allow_html=True)

    except Exception as e:
        st.error(f"Settings error: {e}")
