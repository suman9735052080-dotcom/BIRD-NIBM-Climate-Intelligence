"""
═══════════════════════════════════════════════════════════════════════
BIRD-NIBM Climate Data Intelligence Dashboard v2.0 — BLOCK LEVEL
═══════════════════════════════════════════════════════════════════════
Fetches REAL 30-year historical climate data from Open-Meteo API
(ERA5 reanalysis) for 98 BLOCKS across 12 districts.

Run: streamlit run app.py
═══════════════════════════════════════════════════════════════════════
"""

import streamlit as st
import pandas as pd
import numpy as np
import requests
import json
import os
import time
from datetime import datetime
from scipy import stats as scipy_stats
import plotly.graph_objects as go
import plotly.express as px
from plotly.subplots import make_subplots
from block_master import BLOCKS, DISTRICT_LIST, STATE_LIST, get_blocks_for_district, get_districts_for_state, get_block_info, TOTAL_BLOCKS

# ═══════════════════════════════════════════════════════════════
# PAGE CONFIG
# ═══════════════════════════════════════════════════════════════
st.set_page_config(
    page_title="BIRD-NIBM Block-Level Climate Intelligence",
    page_icon="🌦️",
    layout="wide",
    initial_sidebar_state="expanded"
)

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
os.makedirs(DATA_DIR, exist_ok=True)

# ═══════════════════════════════════════════════════════════════
# API FETCHING FUNCTIONS
# ═══════════════════════════════════════════════════════════════

def _fetch_chunk(lat, lon, start_date, end_date, max_retries=5):
    """Fetch one chunk of data with retry + exponential backoff"""
    url = "https://archive-api.open-meteo.com/v1/archive"
    params = {
        "latitude": lat, "longitude": lon,
        "start_date": start_date, "end_date": end_date,
        "daily": "precipitation_sum,temperature_2m_max,temperature_2m_min",
        "timezone": "Asia/Kolkata"
    }
    for attempt in range(max_retries):
        try:
            resp = requests.get(url, params=params, timeout=90)
            if resp.status_code == 429:
                wait = min(2 ** attempt * 5, 60)  # 5s, 10s, 20s, 40s, 60s
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.HTTPError as e:
            if "429" in str(e):
                time.sleep(min(2 ** attempt * 5, 60))
                continue
            raise
        except Exception:
            if attempt < max_retries - 1:
                time.sleep(3)
                continue
            raise
    return None


@st.cache_data(ttl=3600*24, show_spinner=False)
def fetch_historical_data(district_name, lat, lon, start_year=1995, end_year=2024):
    """Fetch 30-year daily data from Open-Meteo Archive API (ERA5)
       Splits into 10-year chunks to avoid rate limits and large responses."""
    all_frames = []
    chunks = [
        (start_year, min(start_year + 9, end_year)),
        (start_year + 10, min(start_year + 19, end_year)),
        (start_year + 20, end_year),
    ]
    for i, (sy, ey) in enumerate(chunks):
        if sy > end_year:
            break
        try:
            data = _fetch_chunk(lat, lon, f"{sy}-01-01", f"{ey}-12-31")
            if data and "daily" in data:
                daily = data["daily"]
                df = pd.DataFrame({
                    "date": pd.to_datetime(daily["time"]),
                    "precipitation": daily["precipitation_sum"],
                    "tmax": daily["temperature_2m_max"],
                    "tmin": daily["temperature_2m_min"],
                })
                df["year"] = df["date"].dt.year
                df["month"] = df["date"].dt.month
                all_frames.append(df)
            # Pause between chunks to respect rate limits
            if i < len(chunks) - 1:
                time.sleep(2)
        except Exception as e:
            st.warning(f"⚠️ Chunk {sy}-{ey} failed for {district_name}: {e}")
            continue
    
    if all_frames:
        return pd.concat(all_frames, ignore_index=True)
    else:
        st.error(f"❌ Failed to fetch any data for {district_name} after retries.")
        return None


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_current_weather(lat, lon):
    """Fetch current weather + 7-day forecast from Open-Meteo"""
    url = "https://api.open-meteo.com/v1/forecast"
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max",
        "timezone": "Asia/Kolkata",
        "forecast_days": 7
    }
    for attempt in range(3):
        try:
            resp = requests.get(url, params=params, timeout=30)
            if resp.status_code == 429:
                time.sleep(5 * (attempt + 1))
                continue
            resp.raise_for_status()
            return resp.json()
        except:
            if attempt < 2:
                time.sleep(3)
            continue
    return None


# ═══════════════════════════════════════════════════════════════
# DATA PROCESSING FUNCTIONS
# ═══════════════════════════════════════════════════════════════

def compute_yearly_aggregates(df):
    """Compute JJAS rainfall, annual rainfall, Rabi Tmax from daily data"""
    if df is None:
        return None
    
    years = sorted(df["year"].unique())
    records = []
    
    for y in years:
        yr_data = df[df["year"] == y]
        
        # JJAS rainfall (June-September = Kharif monsoon)
        jjas = yr_data[(yr_data["month"] >= 6) & (yr_data["month"] <= 9)]
        jjas_rain = jjas["precipitation"].sum()
        
        # Annual rainfall
        annual_rain = yr_data["precipitation"].sum()
        
        # Rabi season max temp (Oct-Dec of this year + Jan-Mar of next year)
        rabi_oct_dec = yr_data[(yr_data["month"] >= 10) & (yr_data["month"] <= 12)]
        next_yr = df[(df["year"] == y + 1) & (df["month"] >= 1) & (df["month"] <= 3)]
        rabi_data = pd.concat([rabi_oct_dec, next_yr])
        rabi_tmax = rabi_data["tmax"].mean() if len(rabi_data) > 0 else None
        
        # Monthly breakdown
        monthly_rain = {}
        for m in range(1, 13):
            m_data = yr_data[yr_data["month"] == m]
            monthly_rain[f"month_{m:02d}"] = m_data["precipitation"].sum()
        
        records.append({
            "year": y,
            "jjas_rainfall": round(jjas_rain, 1),
            "annual_rainfall": round(annual_rain, 1),
            "rabi_tmax": round(rabi_tmax, 1) if rabi_tmax else None,
            **monthly_rain
        })
    
    return pd.DataFrame(records)


def compute_spi(rainfall_array):
    """Compute SPI using gamma distribution fitting"""
    data = np.array(rainfall_array, dtype=float)
    positive = data[data > 0]
    
    if len(positive) < 3:
        return np.zeros(len(data))
    
    # Fit gamma distribution
    try:
        alpha, loc, beta = scipy_stats.gamma.fit(positive, floc=0)
    except:
        return np.zeros(len(data))
    
    # Proportion of zeros
    q = np.sum(data == 0) / len(data)
    
    spi = np.zeros(len(data))
    for i, val in enumerate(data):
        if val <= 0:
            prob = q * 0.5
        else:
            prob = q + (1 - q) * scipy_stats.gamma.cdf(val, alpha, loc=0, scale=beta)
        prob = np.clip(prob, 0.001, 0.999)
        spi[i] = scipy_stats.norm.ppf(prob)
    
    return np.round(spi, 2)


def mann_kendall_test(data):
    """Mann-Kendall trend test with Sen's slope"""
    data = np.array(data, dtype=float)
    data = data[~np.isnan(data)]
    n = len(data)
    if n < 4:
        return {"S": 0, "Z": 0, "p_value": 1, "significant": False, "sen_slope": 0, "trend": "Insufficient data"}
    
    S = 0
    for k in range(n - 1):
        for j in range(k + 1, n):
            S += np.sign(data[j] - data[k])
    
    var_S = n * (n - 1) * (2 * n + 5) / 18
    
    if S > 0:
        Z = (S - 1) / np.sqrt(var_S)
    elif S < 0:
        Z = (S + 1) / np.sqrt(var_S)
    else:
        Z = 0
    
    p_value = 2 * (1 - scipy_stats.norm.cdf(abs(Z)))
    significant = p_value < 0.05
    
    # Sen's slope
    slopes = []
    for i in range(n):
        for j in range(i + 1, n):
            slopes.append((data[j] - data[i]) / (j - i))
    slopes.sort()
    sen_slope = slopes[len(slopes) // 2] if slopes else 0
    
    if Z > 0.1:
        trend = "Increasing"
    elif Z < -0.1:
        trend = "Decreasing"
    else:
        trend = "No Trend"
    
    return {
        "S": int(S), "Z": round(Z, 3), "p_value": round(p_value, 4),
        "significant": significant, "sen_slope": round(sen_slope, 4), "trend": trend
    }


def compute_return_periods(data):
    """Weibull plotting position for return period analysis"""
    n = len(data)
    sorted_data = sorted(enumerate(data), key=lambda x: x[1])
    results = []
    for rank, (idx, val) in enumerate(sorted_data, 1):
        rp = (n + 1) / rank
        results.append({"rank": rank, "value": val, "return_period": round(rp, 1), "probability": round(rank / (n + 1), 3)})
    return results


def get_spi_category(spi):
    if spi <= -2: return "Extreme Drought", "#7f1d1d"
    elif spi <= -1.5: return "Severe Drought", "#dc2626"
    elif spi <= -1: return "Moderate Drought", "#f97316"
    elif spi <= 1: return "Near Normal", "#16a34a"
    elif spi <= 1.5: return "Moderately Wet", "#38bdf8"
    elif spi <= 2: return "Severely Wet", "#3b82f6"
    else: return "Extremely Wet", "#1e3a8a"


def get_weather_description(code):
    mapping = {0:"Clear sky",1:"Mainly clear",2:"Partly cloudy",3:"Overcast",45:"Foggy",48:"Rime fog",
               51:"Light drizzle",53:"Moderate drizzle",55:"Dense drizzle",61:"Slight rain",63:"Moderate rain",
               65:"Heavy rain",71:"Slight snow",73:"Moderate snow",80:"Slight showers",81:"Moderate showers",
               82:"Violent showers",95:"Thunderstorm",96:"Thunderstorm+hail",99:"Severe thunderstorm"}
    return mapping.get(code, f"Code {code}")


# ═══════════════════════════════════════════════════════════════
# CUSTOM CSS
# ═══════════════════════════════════════════════════════════════
st.markdown("""
<style>
    .main-header { font-size: 32px; font-weight: 900; background: linear-gradient(135deg, #00d4ff 0%, #818cf8 50%, #c084fc 100%); -webkit-background-clip: text; -webkit-text-fill-color: transparent; margin-bottom: 0; letter-spacing: -0.5px; }
    .sub-header { font-size: 11px; color: #6366f1; letter-spacing: 3px; text-transform: uppercase; font-weight: 600; }
    .spi-badge { padding: 3px 10px; border-radius: 6px; color: white; font-size: 11px; font-weight: 600; display: inline-block; }
    div[data-testid="stMetric"] { background: linear-gradient(135deg, #0d1525 0%, #111d35 100%); border: 1px solid #1e3a5f; border-radius: 12px; padding: 14px 16px; box-shadow: 0 4px 15px rgba(0,0,0,0.3); }
    div[data-testid="stMetric"] label { color: #8b9dc3 !important; font-size: 11px !important; text-transform: uppercase; letter-spacing: 0.5px; }
    div[data-testid="stMetric"] [data-testid="stMetricValue"] { font-size: 26px !important; font-weight: 800 !important; }
    .stTabs [data-baseweb="tab-list"] { gap: 2px; background: #0a0f1e; border-radius: 10px; padding: 4px; }
    .stTabs [data-baseweb="tab"] { padding: 10px 18px; border-radius: 8px; font-weight: 600; font-size: 13px; }
    .stTabs [aria-selected="true"] { background: linear-gradient(135deg, #1e3a5f, #2d4a7c) !important; }
    div[data-testid="stDataFrame"] { border: 1px solid #1e3a5f; border-radius: 10px; overflow: hidden; }
    .stProgress > div > div { background: linear-gradient(90deg, #00d4ff, #818cf8) !important; }
    section[data-testid="stSidebar"] { background: linear-gradient(180deg, #0a0f1e 0%, #0d1525 100%); }
    .block-metric { background: linear-gradient(135deg, #0f1a2e, #162040); border: 1px solid #1e3a5f; border-radius: 12px; padding: 18px; margin: 6px 0; }
    .risk-drought { border-left: 4px solid #ef4444; }
    .risk-flood { border-left: 4px solid #3b82f6; }
    .risk-mixed { border-left: 4px solid #f59e0b; }
    .risk-heat { border-left: 4px solid #f97316; }
</style>
""", unsafe_allow_html=True)


# ═══════════════════════════════════════════════════════════════
# SIDEBAR
# ═══════════════════════════════════════════════════════════════
with st.sidebar:
    st.markdown("### 🌦️ BIRD-NIBM v2.0")
    st.markdown(f"**Block-Level Climate Intelligence**")
    st.markdown(f"*{TOTAL_BLOCKS} Blocks across 6 Districts*")
    st.markdown("---")
    
    # Cascading: State → District → Block
    sel_state = st.radio("State", STATE_LIST, horizontal=True)
    districts_in_state = get_districts_for_state(sel_state)
    sel_district = st.selectbox("District", districts_in_state, index=0)
    blocks_in_district = get_blocks_for_district(sel_district)
    block_names = [b["block"] for b in blocks_in_district]
    sel_block_name = st.selectbox("Block / Tehsil", block_names, index=0)
    selected = get_block_info(sel_block_name, sel_district)
    
    st.markdown("---")
    st.markdown(f"""
    **{selected['block']}** Block, {selected['district']} Dist.  
    📍 Region: {selected['region']}  
    ⚠️ Risk: **{selected['risk']}**  
    🏦 Bank: {selected['bank']}  
    🌾 Crops: {selected['crops']}  
    🌐 Lat: {selected['lat']}° | Lon: {selected['lon']}°
    """)
    
    st.markdown("---")
    st.markdown("**Data Source:** Open-Meteo ERA5")
    st.markdown("**Period:** 1995-2024 (30 years)")
    st.markdown(f"**Blocks in {sel_district}:** {len(blocks_in_district)}")
    
    fetch_all = st.button(f"🔄 Fetch All {len(blocks_in_district)} Blocks in {sel_district}", use_container_width=True)
    export_excel = st.button("📊 Export to Excel", use_container_width=True)


# ═══════════════════════════════════════════════════════════════
# HEADER
# ═══════════════════════════════════════════════════════════════
st.markdown('<p class="sub-header">BIRD-NIBM Climate Risk Assessment v2.0 — BLOCK LEVEL Real Data Engine</p>', unsafe_allow_html=True)
st.markdown('<p class="main-header">Climate Data Intelligence Dashboard — Block Level</p>', unsafe_allow_html=True)
st.markdown(f"*81 Blocks | 6 Districts | 30-Year ERA5 Data | SPI | Mann-Kendall | Scenario Calibration | Live Weather*")
st.markdown("---")


# ═══════════════════════════════════════════════════════════════
# FETCH DATA FOR SELECTED DISTRICT
# ═══════════════════════════════════════════════════════════════
with st.spinner(f"🌐 Fetching 30-year data for **{selected['block']}** block ({selected['district']} district) from Open-Meteo API..."):
    raw_df = fetch_historical_data(selected["block"], selected["lat"], selected["lon"])
    yearly_df = compute_yearly_aggregates(raw_df) if raw_df is not None else None

if yearly_df is None:
    st.error("❌ Failed to fetch data. Check your internet connection and try again.")
    st.stop()

# Compute analytics
jjas_vals = yearly_df["jjas_rainfall"].values
annual_vals = yearly_df["annual_rainfall"].values
rabi_tmax = yearly_df["rabi_tmax"].dropna().values
years = yearly_df["year"].values

spi_values = compute_spi(jjas_vals)
yearly_df["spi"] = spi_values
yearly_df["spi_category"] = [get_spi_category(s)[0] for s in spi_values]
yearly_df["spi_color"] = [get_spi_category(s)[1] for s in spi_values]

mk_rainfall = mann_kendall_test(jjas_vals)
mk_temperature = mann_kendall_test(rabi_tmax)
return_periods = compute_return_periods(jjas_vals)

# Stats
mean_jjas = round(np.mean(jjas_vals))
sd_jjas = round(np.std(jjas_vals))
cv_jjas = round(sd_jjas / mean_jjas, 3) if mean_jjas > 0 else 0
drought_years = int(np.sum(spi_values < -1))
severe_drought = int(np.sum(spi_values < -1.5))
wet_years = int(np.sum(spi_values > 1))
mean_rabi_tmax = round(np.mean(rabi_tmax), 1) if len(rabi_tmax) > 0 else None

# Split-sample
half = len(years) // 2
split = {
    "p1": f"{years[0]}-{years[half-1]}", "p2": f"{years[half]}-{years[-1]}",
    "m1": round(np.mean(jjas_vals[:half])), "m2": round(np.mean(jjas_vals[half:])),
    "d1": int(np.sum(spi_values[:half] < -1)), "d2": int(np.sum(spi_values[half:] < -1))
}

# Scenarios
sorted_jjas = sorted(jjas_vals)
n = len(sorted_jjas)
scenarios = pd.DataFrame([
    {"Scenario": "Tier 1: Moderate (1-in-5yr)", "Return Period": "5 yr", "JJAS Rainfall (mm)": sorted_jjas[int(n * 0.2)], "Policy": "Banks absorb without strain"},
    {"Scenario": "Tier 2: Severe (1-in-15yr)", "Return Period": "15 yr", "JJAS Rainfall (mm)": sorted_jjas[1], "Policy": "Well-managed banks survive"},
    {"Scenario": "Tier 3: Extreme (1-in-30yr)", "Return Period": "30 yr", "JJAS Rainfall (mm)": sorted_jjas[0], "Policy": "Worst in living memory"},
    {"Scenario": "Tier 4: Climate-Amplified", "Return Period": ">30 yr", "JJAS Rainfall (mm)": round(sorted_jjas[0] * 0.8), "Policy": "IPCC SSP2-4.5 amplified"},
])
scenarios["Deviation (%)"] = round((scenarios["JJAS Rainfall (mm)"] - mean_jjas) / mean_jjas * 100, 1)


# ═══════════════════════════════════════════════════════════════
# TABS
# ═══════════════════════════════════════════════════════════════
tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab8, tab9 = st.tabs([
    "📊 Overview", "🌧️ 30-Yr Rainfall", "📈 SPI Analysis", "🌡️ Temperature",
    "⚡ Scenarios", "📉 Trend Tests", f"🗺️ All Blocks ({sel_district})", "🌤️ Live Weather", "📍 Block Map"
])


# ── TAB 1: OVERVIEW ──
with tab1:
    st.subheader(f"📊 Climate Overview — {selected['block']} Block, {selected['district']} District")
    
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("30-Yr Mean JJAS", f"{mean_jjas} mm")
    c2.metric("Std Deviation", f"{sd_jjas} mm")
    c3.metric("CV (Variability)", f"{cv_jjas}", delta="HIGH" if cv_jjas > 0.25 else "Moderate")
    c4.metric("Drought Years", f"{drought_years} / {len(years)}", delta=f"{severe_drought} severe")
    c5.metric("Wet Years", f"{wet_years} / {len(years)}")
    c6.metric("Mean Rabi Tmax", f"{mean_rabi_tmax}°C" if mean_rabi_tmax else "N/A")
    
    st.markdown("### Split-Sample Analysis")
    s1, s2, s3 = st.columns(3)
    s1.metric(f"Period 1 ({split['p1']})", f"{split['m1']} mm", delta=f"{split['d1']} drought years")
    s2.metric(f"Period 2 ({split['p2']})", f"{split['m2']} mm", delta=f"{split['d2']} drought years")
    s3.metric("Rainfall Trend", mk_rainfall["trend"], delta=f"p={mk_rainfall['p_value']}")
    
    # SPI Bar Chart
    fig = go.Figure()
    colors = [get_spi_category(s)[1] for s in spi_values]
    fig.add_trace(go.Bar(x=years, y=spi_values, marker_color=colors, name="SPI"))
    fig.add_hline(y=0, line_dash="solid", line_color="gray", line_width=1.5)
    fig.add_hline(y=-1, line_dash="dash", line_color="orange", annotation_text="Moderate drought")
    fig.add_hline(y=-1.5, line_dash="dash", line_color="red", annotation_text="Severe drought")
    fig.update_layout(title=f"SPI Timeline — {selected['block']} (1995-2024)", xaxis_title="Year", yaxis_title="SPI",
                      template="plotly_dark", height=400, yaxis_range=[-3.5, 3.5],
                      paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
    st.plotly_chart(fig, use_container_width=True)


# ── TAB 2: RAINFALL ──
with tab2:
    st.subheader(f"🌧️ JJAS Kharif Monsoon Rainfall — 30-Year Record")
    
    bar_colors = ["#ef4444" if v < mean_jjas - sd_jjas else "#f59e0b" if v < mean_jjas else "#00d4ff" for v in jjas_vals]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=years, y=jjas_vals, marker_color=bar_colors, name="JJAS Rainfall"))
    fig.add_hline(y=mean_jjas, line_dash="dash", line_color="#00d4ff", annotation_text=f"Mean: {mean_jjas}mm")
    fig.add_hline(y=mean_jjas - sd_jjas, line_dash="dot", line_color="orange", annotation_text=f"-1 SD: {mean_jjas - sd_jjas}mm")
    fig.update_layout(title="JJAS Rainfall (Jun-Sep)", xaxis_title="Year", yaxis_title="Rainfall (mm)",
                      template="plotly_dark", height=400, paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
    st.plotly_chart(fig, use_container_width=True)
    
    # Annual rainfall
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=years, y=annual_vals, fill="tozeroy", fillcolor="rgba(59,130,246,0.1)",
                              line=dict(color="#3b82f6", width=2), name="Annual Rainfall"))
    fig2.update_layout(title="Annual Total Rainfall", xaxis_title="Year", yaxis_title="mm",
                       template="plotly_dark", height=300, paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
    st.plotly_chart(fig2, use_container_width=True)
    
    # Data table
    st.subheader("📋 Complete Data Table")
    display_df = yearly_df[["year", "jjas_rainfall", "annual_rainfall", "spi", "spi_category", "rabi_tmax"]].copy()
    display_df.columns = ["Year", "JJAS (mm)", "Annual (mm)", "SPI", "Category", "Rabi Tmax (°C)"]
    st.dataframe(display_df, use_container_width=True, height=400)


# ── TAB 3: SPI ──
with tab3:
    st.subheader("📈 Standardized Precipitation Index — Gamma-fitted from 30-yr JJAS")
    
    # Legend
    legend_cols = st.columns(7)
    for i, (label, color) in enumerate([("Extreme Drought","#7f1d1d"),("Severe Drought","#dc2626"),("Moderate Drought","#f97316"),
                                         ("Near Normal","#16a34a"),("Moderately Wet","#38bdf8"),("Severely Wet","#3b82f6"),("Extremely Wet","#1e3a8a")]):
        legend_cols[i].markdown(f'<span class="spi-badge" style="background:{color}">{label}</span>', unsafe_allow_html=True)
    
    fig = go.Figure()
    colors = [get_spi_category(s)[1] for s in spi_values]
    fig.add_trace(go.Bar(x=years, y=spi_values, marker_color=colors, name="SPI"))
    for y_val, color, label in [(-1, "orange", "Moderate"), (-1.5, "red", "Severe"), (-2, "#7f1d1d", "Extreme"),
                                 (1, "#38bdf8", "Wet"), (1.5, "#3b82f6", "Very Wet")]:
        fig.add_hline(y=y_val, line_dash="dash", line_color=color, opacity=0.5)
    fig.add_hline(y=0, line_color="gray", line_width=2)
    fig.update_layout(title="SPI Time Series", xaxis_title="Year", yaxis_title="SPI", yaxis_range=[-3.5, 3.5],
                      template="plotly_dark", height=400, paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
    st.plotly_chart(fig, use_container_width=True)
    
    # Drought episodes
    drought_df = yearly_df[yearly_df["spi"] < -1].sort_values("spi")
    if len(drought_df) > 0:
        st.subheader("🏜️ Drought Episodes (SPI < -1.0)")
        cols = st.columns(min(len(drought_df), 6))
        for i, (_, row) in enumerate(drought_df.head(6).iterrows()):
            cat, color = get_spi_category(row["spi"])
            cols[i % 6].markdown(f"""
            <div style="background:{color};color:white;padding:10px;border-radius:8px;text-align:center;margin-bottom:8px">
                <div style="font-size:20px;font-weight:800">{int(row['year'])}</div>
                <div>SPI: {row['spi']}</div>
                <div style="font-size:10px;opacity:0.8">{row['jjas_rainfall']} mm</div>
            </div>""", unsafe_allow_html=True)
        
        worst = drought_df.iloc[0]
        st.error(f"**Worst Drought: {int(worst['year'])}** — SPI = {worst['spi']} | JJAS = {worst['jjas_rainfall']} mm | {get_spi_category(worst['spi'])[0]}")


# ── TAB 4: TEMPERATURE ──
with tab4:
    st.subheader("🌡️ Rabi Season Maximum Temperature (Oct-Mar) — 30-Year Record")
    
    c1, c2 = st.columns(2)
    c1.metric("Mean Rabi Tmax", f"{mean_rabi_tmax}°C")
    c2.metric("Temperature Trend", mk_temperature["trend"],
              delta=f"Sen: {mk_temperature['sen_slope']}°C/yr | p={mk_temperature['p_value']}")
    
    valid_temp_df = yearly_df.dropna(subset=["rabi_tmax"])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=valid_temp_df["year"], y=valid_temp_df["rabi_tmax"],
                             fill="tozeroy", fillcolor="rgba(249,115,22,0.1)",
                             line=dict(color="#f97316", width=2), name="Rabi Tmax"))
    if mean_rabi_tmax:
        fig.add_hline(y=mean_rabi_tmax, line_dash="dash", line_color="#f97316",
                      annotation_text=f"Mean: {mean_rabi_tmax}°C")
    # Trend line
    if len(valid_temp_df) > 2:
        z = np.polyfit(range(len(valid_temp_df)), valid_temp_df["rabi_tmax"].values, 1)
        trend_line = np.polyval(z, range(len(valid_temp_df)))
        fig.add_trace(go.Scatter(x=valid_temp_df["year"], y=trend_line, mode="lines",
                                 line=dict(color="#fbbf24", dash="dash", width=1), name="Trend"))
    
    fig.update_layout(title="Rabi Max Temperature", xaxis_title="Year", yaxis_title="°C",
                      template="plotly_dark", height=400, paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
    st.plotly_chart(fig, use_container_width=True)
    
    if mk_temperature["significant"]:
        st.success(f"✅ **Significant {mk_temperature['trend'].lower()} trend** (Z={mk_temperature['Z']}, p={mk_temperature['p_value']}). "
                   f"Rabi Tmax changing by ~{mk_temperature['sen_slope']}°C/year ({round(mk_temperature['sen_slope']*10,2)}°C/decade). "
                   f"Validates Tier 4 climate-amplified scenario.")
    else:
        st.info(f"ℹ️ No significant trend at 95% (Z={mk_temperature['Z']}, p={mk_temperature['p_value']}). Use Tier 4 amplification with caveat.")


# ── TAB 5: SCENARIOS ──
with tab5:
    st.subheader("⚡ Stress Test Scenario Calibration — From 30-Year Return Period Analysis")
    st.dataframe(scenarios, use_container_width=True, hide_index=True)
    
    # Return period curve
    rp_df = pd.DataFrame(return_periods)
    fig = go.Figure()
    colors = ["#ef4444" if r["return_period"] >= 15 else "#f59e0b" if r["return_period"] >= 5 else "#00d4ff" for r in return_periods]
    fig.add_trace(go.Scatter(x=rp_df["return_period"], y=rp_df["value"], mode="markers",
                             marker=dict(color=colors, size=10), name="Observations"))
    fig.update_layout(title="Empirical Return Period Curve (Weibull)", xaxis_title="Return Period (years)",
                      yaxis_title="JJAS Rainfall (mm)", template="plotly_dark", height=400,
                      paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
    st.plotly_chart(fig, use_container_width=True)


# ── TAB 6: TRENDS ──
with tab6:
    st.subheader("📉 Mann-Kendall Trend Tests & Sen's Slope Estimator")
    st.markdown("*WMO-recommended non-parametric test for 30-year climate series*")
    
    for title, result in [("JJAS Rainfall Trend", mk_rainfall), ("Rabi Max Temperature Trend", mk_temperature)]:
        st.markdown(f"### {title}")
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("Mann-Kendall S", result["S"])
        c2.metric("Z-statistic", result["Z"])
        c3.metric("p-value", result["p_value"])
        c4.metric("Sen's Slope", f"{result['sen_slope']}/yr")
        c5.metric("Trend", result["trend"])
        c6.metric("Significant (95%)?", "✅ YES" if result["significant"] else "❌ NO")
        st.markdown("---")
    
    st.markdown("### Split-Sample Comparison")
    c1, c2 = st.columns(2)
    c1.metric(f"First Half ({split['p1']})", f"{split['m1']} mm", delta=f"{split['d1']} drought years")
    c2.metric(f"Second Half ({split['p2']})", f"{split['m2']} mm", delta=f"{split['d2']} drought years")
    
    if split["d2"] > split["d1"]:
        st.warning(f"⚠️ Recent half shows MORE drought years ({split['d2']} vs {split['d1']}), suggesting climate risk may be intensifying.")
    elif split["d2"] < split["d1"]:
        st.info(f"ℹ️ Recent half shows fewer drought years. Variability may be increasing even if frequency isn't.")


# ── TAB 7: ALL DISTRICTS ──
with tab7:
    st.subheader(f"🗺️ Block-Level Comparison — All {len(blocks_in_district)} Blocks in {sel_district} District")
    
    if fetch_all or f"all_blocks_{sel_district}" in st.session_state:
        if fetch_all or f"all_blocks_{sel_district}" not in st.session_state:
            progress = st.progress(0, text=f"Fetching data for all {len(blocks_in_district)} blocks in {sel_district} (with rate-limit pauses)...")
            all_results = []
            
            for i, blk in enumerate(blocks_in_district):
                progress.progress((i + 1) / len(blocks_in_district), text=f"Fetching {blk['block']}... ({i+1}/{len(blocks_in_district)})")
                raw = fetch_historical_data(blk["block"], blk["lat"], blk["lon"])
                agg = compute_yearly_aggregates(raw) if raw is not None else None
                
                if agg is not None:
                    jj = agg["jjas_rainfall"].values
                    sp = compute_spi(jj)
                    mk = mann_kendall_test(jj)
                    all_results.append({
                        "Block": blk["block"], "District": blk["district"], "Risk": blk["risk"],
                        "Crops": blk["crops"],
                        "Mean JJAS (mm)": round(np.mean(jj)),
                        "CV": round(np.std(jj) / np.mean(jj), 3) if np.mean(jj) > 0 else 0,
                        "Drought Years": int(np.sum(sp < -1)),
                        "Severe Droughts": int(np.sum(sp < -1.5)),
                        "Worst Year": int(agg.loc[np.argmin(jj), "year"]),
                        "Worst (mm)": round(min(jj)),
                        "Trend": mk["trend"],
                        "Significant": "YES" if mk["significant"] else "No",
                        "Sen Slope": mk["sen_slope"],
                        "spi_series": sp.tolist(),
                        "years": agg["year"].tolist(),
                    })
                time.sleep(3)  # 3 second delay between blocks to avoid 429
            
            progress.empty()
            st.session_state[f"all_blocks_{sel_district}"] = all_results
        
        all_data = st.session_state[f"all_blocks_{sel_district}"]
        
        # Summary table
        table_df = pd.DataFrame([{k: v for k, v in r.items() if k not in ["spi_series", "years"]} for r in all_data])
        st.dataframe(table_df, use_container_width=True, hide_index=True)
        
        # SPI Heatmap
        st.markdown(f"### SPI Heatmap — All Blocks in {sel_district} (1995-2024)")
        if all_data:
            heatmap_data = []
            for r in all_data:
                for j, y in enumerate(r["years"]):
                    heatmap_data.append({"Block": r["Block"], "Year": y, "SPI": r["spi_series"][j]})
            hm_df = pd.DataFrame(heatmap_data)
            pivot = hm_df.pivot(index="Block", columns="Year", values="SPI")
            
            fig = go.Figure(data=go.Heatmap(
                z=pivot.values, x=pivot.columns, y=pivot.index,
                colorscale=[[0, "#7f1d1d"], [0.25, "#dc2626"], [0.35, "#f97316"],
                           [0.5, "#16a34a"], [0.65, "#38bdf8"], [0.75, "#3b82f6"], [1, "#1e3a8a"]],
                zmid=0, zmin=-3, zmax=3, colorbar=dict(title="SPI")))
            fig.update_layout(title=f"Block-Level SPI Heatmap — {sel_district}", template="plotly_dark", height=max(350, len(all_data) * 35),
                             paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
            st.plotly_chart(fig, use_container_width=True)
            
            # Bar chart comparison
            st.markdown(f"### Mean JJAS Rainfall — Block Comparison")
            bar_df = pd.DataFrame([{"Block": r["Block"], "Mean JJAS": r["Mean JJAS (mm)"], "Drought Years": r["Drought Years"]} for r in all_data])
            fig2 = go.Figure()
            fig2.add_trace(go.Bar(x=bar_df["Block"], y=bar_df["Mean JJAS"], marker_color="#00d4ff", name="Mean JJAS (mm)"))
            fig2.update_layout(title=f"Block-wise Mean JJAS Rainfall in {sel_district}", template="plotly_dark",
                              height=350, paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
            st.plotly_chart(fig2, use_container_width=True)
    else:
        st.info(f"👈 Click **'Fetch All {len(blocks_in_district)} Blocks in {sel_district}'** in the sidebar to load block-level comparison.")


# ── TAB 8: LIVE WEATHER ──
with tab8:
    st.subheader(f"🌤️ Live Weather — {selected['block']} Block, {selected['district']} District")
    
    with st.spinner("Fetching live weather..."):
        weather = fetch_current_weather(selected["lat"], selected["lon"])
    
    if weather:
        cur = weather.get("current", {})
        daily = weather.get("daily", {})
        
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("🌡️ Temperature", f"{cur.get('temperature_2m', 'N/A')}°C")
        c2.metric("💧 Humidity", f"{cur.get('relative_humidity_2m', 'N/A')}%")
        c3.metric("🌧️ Precipitation", f"{cur.get('precipitation', 0)} mm")
        c4.metric("💨 Wind", f"{cur.get('wind_speed_10m', 'N/A')} km/h")
        c5.metric("☁️ Conditions", get_weather_description(cur.get("weather_code", 0)))
        
        if daily.get("time"):
            st.markdown("### 7-Day Forecast")
            forecast_df = pd.DataFrame({
                "Date": daily["time"],
                "Max Temp (°C)": daily.get("temperature_2m_max", []),
                "Min Temp (°C)": daily.get("temperature_2m_min", []),
                "Precipitation (mm)": daily.get("precipitation_sum", []),
                "Rain Probability (%)": daily.get("precipitation_probability_max", []),
            })
            
            fig = make_subplots(specs=[[{"secondary_y": True}]])
            fig.add_trace(go.Bar(x=forecast_df["Date"], y=forecast_df["Precipitation (mm)"],
                                name="Precipitation", marker_color="#3b82f6", opacity=0.6), secondary_y=False)
            fig.add_trace(go.Scatter(x=forecast_df["Date"], y=forecast_df["Max Temp (°C)"],
                                    name="Max Temp", line=dict(color="#ef4444", width=2)), secondary_y=True)
            fig.add_trace(go.Scatter(x=forecast_df["Date"], y=forecast_df["Min Temp (°C)"],
                                    name="Min Temp", line=dict(color="#00d4ff", width=2)), secondary_y=True)
            fig.update_layout(title="7-Day Forecast", template="plotly_dark", height=350,
                             paper_bgcolor="#060c18", plot_bgcolor="#0d1525")
            fig.update_yaxes(title_text="Precipitation (mm)", secondary_y=False)
            fig.update_yaxes(title_text="Temperature (°C)", secondary_y=True)
            st.plotly_chart(fig, use_container_width=True)
            
            st.dataframe(forecast_df, use_container_width=True, hide_index=True)
    else:
        st.warning("Could not fetch live weather. Check your internet connection.")


# ── TAB 9: BLOCK MAP ──
with tab9:
    st.subheader(f"📍 Block Location Map — {sel_district} District")
    
    # Map of blocks in selected district
    map_blocks = get_blocks_for_district(sel_district)
    map_df = pd.DataFrame(map_blocks)
    
    risk_colors = {"Drought": "#ef4444", "Flood": "#3b82f6", "Mixed": "#f59e0b", "Heat Stress": "#f97316"}
    map_df["color"] = map_df["risk"].map(risk_colors)
    map_df["size"] = 15
    
    # Highlight selected block
    map_df.loc[map_df["block"] == selected["block"], "size"] = 25
    
    fig_map = go.Figure()
    for risk_type, color in risk_colors.items():
        subset = map_df[map_df["risk"] == risk_type]
        if len(subset) > 0:
            fig_map.add_trace(go.Scattergeo(
                lat=subset["lat"], lon=subset["lon"],
                text=subset.apply(lambda r: f"<b>{r['block']}</b><br>{r['district']}, {r['state']}<br>Risk: {r['risk']}<br>Crops: {r['crops']}<br>Lat: {r['lat']}° Lon: {r['lon']}°", axis=1),
                hoverinfo="text",
                marker=dict(size=subset["size"], color=color, opacity=0.85,
                           line=dict(width=1, color="white")),
                name=risk_type
            ))
    
    center_lat = map_df["lat"].mean()
    center_lon = map_df["lon"].mean()
    
    fig_map.update_geos(
        scope="asia",
        center=dict(lat=center_lat, lon=center_lon),
        projection_scale=35,
        showland=True, landcolor="#0d1525",
        showocean=True, oceancolor="#060c18",
        showlakes=True, lakecolor="#1a2744",
        showrivers=True, rivercolor="#1e3a5f",
        showcountries=True, countrycolor="#1e3a5f",
        showsubunits=True, subunitcolor="#1e3a5f",
    )
    fig_map.update_layout(
        title=f"All {len(map_blocks)} Blocks in {sel_district} — Color by Risk Type",
        template="plotly_dark", height=500,
        paper_bgcolor="#060c18", plot_bgcolor="#060c18",
        geo=dict(bgcolor="#060c18"),
        legend=dict(x=0.01, y=0.99, bgcolor="rgba(13,21,37,0.8)", font=dict(size=11)),
        margin=dict(l=0, r=0, t=40, b=0),
    )
    st.plotly_chart(fig_map, use_container_width=True)
    
    # All 6 districts overview map
    st.subheader("🌍 All 6 Districts — Full Study Area")
    all_df = pd.DataFrame(BLOCKS)
    all_df["color"] = all_df["risk"].map(risk_colors)
    
    fig_all = go.Figure()
    for risk_type, color in risk_colors.items():
        subset = all_df[all_df["risk"] == risk_type]
        if len(subset) > 0:
            fig_all.add_trace(go.Scattergeo(
                lat=subset["lat"], lon=subset["lon"],
                text=subset.apply(lambda r: f"<b>{r['block']}</b><br>{r['district']}, {r['state']}<br>Risk: {r['risk']}", axis=1),
                hoverinfo="text",
                marker=dict(size=8, color=color, opacity=0.8),
                name=risk_type
            ))
    
    fig_all.update_geos(
        scope="asia",
        center=dict(lat=23.5, lon=79.5),
        projection_scale=8,
        showland=True, landcolor="#0d1525",
        showocean=True, oceancolor="#060c18",
        showcountries=True, countrycolor="#1e3a5f",
    )
    fig_all.update_layout(
        title=f"All 81 Blocks across 6 Districts",
        template="plotly_dark", height=500,
        paper_bgcolor="#060c18", plot_bgcolor="#060c18",
        geo=dict(bgcolor="#060c18"),
        margin=dict(l=0, r=0, t=40, b=0),
    )
    st.plotly_chart(fig_all, use_container_width=True)
    
    # Block info table
    st.subheader(f"📋 Block Details — {sel_district}")
    info_df = pd.DataFrame(map_blocks)[["block", "region", "risk", "crops", "lat", "lon", "bank"]]
    info_df.columns = ["Block", "Region", "Risk", "Crops", "Latitude", "Longitude", "Bank"]
    st.dataframe(info_df, use_container_width=True, hide_index=True)


# ═══════════════════════════════════════════════════════════════
# EXCEL EXPORT
# ═══════════════════════════════════════════════════════════════
if export_excel:
    with st.spinner("📊 Generating Excel export..."):
        _blk = selected["block"]
        _dist = selected["district"]
        _fname = f"BIRD_NIBM_Climate_{_blk}_{_dist}.xlsx"
        excel_path = os.path.join(DATA_DIR, _fname)
        
        with pd.ExcelWriter(excel_path, engine="xlsxwriter") as writer:
            # Sheet 1: Yearly Data
            yearly_df.to_excel(writer, sheet_name="Yearly_Data", index=False)
            
            # Sheet 2: Statistics
            stats_df = pd.DataFrame([{
                "Block": selected["block"], "District": selected["district"], "State": selected["state"], "Region": selected["region"],
                "Risk_Type": selected["risk"], "Mean_JJAS_mm": mean_jjas, "SD_JJAS_mm": sd_jjas,
                "CV": cv_jjas, "Drought_Years_SPI_below_neg1": drought_years,
                "Severe_Drought_SPI_below_neg1_5": severe_drought, "Wet_Years_SPI_above_1": wet_years,
                "Mean_Rabi_Tmax_C": mean_rabi_tmax,
                "MK_Rainfall_Z": mk_rainfall["Z"], "MK_Rainfall_pvalue": mk_rainfall["p_value"],
                "MK_Rainfall_Sen_Slope": mk_rainfall["sen_slope"], "MK_Rainfall_Significant": mk_rainfall["significant"],
                "MK_Temp_Z": mk_temperature["Z"], "MK_Temp_pvalue": mk_temperature["p_value"],
                "MK_Temp_Sen_Slope": mk_temperature["sen_slope"], "MK_Temp_Significant": mk_temperature["significant"],
            }])
            stats_df.to_excel(writer, sheet_name="Statistics", index=False)
            
            # Sheet 3: Scenarios
            scenarios.to_excel(writer, sheet_name="Scenarios", index=False)
            
            # Sheet 4: Split Sample
            split_df = pd.DataFrame([split])
            split_df.to_excel(writer, sheet_name="Split_Sample", index=False)
            
            # Sheet 5: Return Periods
            rp_df = pd.DataFrame(return_periods)
            rp_df.to_excel(writer, sheet_name="Return_Periods", index=False)
            
            # Sheet 6: Monthly data (if raw available)
            if raw_df is not None:
                monthly_agg = raw_df.groupby(["year", "month"]).agg(
                    rainfall=("precipitation", "sum"),
                    tmax_mean=("tmax", "mean"),
                    tmin_mean=("tmin", "mean")
                ).reset_index()
                monthly_agg.to_excel(writer, sheet_name="Monthly_Data", index=False)
        
        st.success(f"✅ Excel saved to: `{excel_path}`")
        
        with open(excel_path, "rb") as f:
            st.download_button("📥 Download Excel", f, file_name=_fname,
                             mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ═══════════════════════════════════════════════════════════════
# FOOTER
# ═══════════════════════════════════════════════════════════════
st.markdown("---")
st.markdown("""
<div style="text-align:center;font-size:10px;color:#5b6b8a">
    <b>BIRD-NIBM Climate Data Intelligence Dashboard v2.0 — BLOCK LEVEL</b><br>
    81 Blocks | 6 Districts | 2 States | Data: Open-Meteo ERA5 Reanalysis | 
    SPI: Gamma MLE (scipy) | Trends: Mann-Kendall + Sen's Slope (WMO) | 
    Scenarios: Weibull Return Periods | Live Weather: Open-Meteo Forecast API<br>
    © 2025 BIRD-NIBM Research Project
</div>
""", unsafe_allow_html=True)
