"""관심종목 차트용 시세·기간·이동평균선 설정. 그리기는 lib/lwchart.py(Lightweight Charts)가 한다."""
from __future__ import annotations

import pandas as pd
import streamlit as st
import yfinance as yf

from lib import ui

UP, DOWN = ui.UP, ui.DOWN
# 5 빨강 · 20 노랑 · 50 초록 · 120 검정(다크 모드에선 흰색) · 200 분홍
MA_COLORS = {5: ui.RED, 20: ui.YELLOW, 50: ui.GREEN, 120: "#1D1D1F", 200: ui.PINK}


def ma_color(n: int) -> str:
    return ui.ink() if n == 120 else MA_COLORS[n]
INTERVALS = {"30분봉": "30m", "일봉": "1d", "주봉": "1wk", "월봉": "1mo"}
PERIODS = {"1개월": 30, "3개월": 91, "6개월": 182, "1년": 365, "3년": 1095, "5년": 1826, "10년": 3652, "최대": None}


MA_BUFFER_DAYS = 300  # 200일선을 화면 첫날부터 그리려면 필요한 과거 (휴장일 여유 포함)


def history_period(interval: str, days: int | None) -> str:
    """보여줄 기간 + 이동평균선 계산분만 받도록 yfinance period를 고른다 (일봉 '최대'는 수십 년치라 느림)."""
    if interval == "30m":
        return "60d"
    if interval != "1d" or days is None:
        return "max"  # 주봉·월봉은 '최대'도 가볍다
    need = days + MA_BUFFER_DAYS
    for limit, period in ((730, "2y"), (1826, "5y"), (3652, "10y")):
        if need <= limit:
            return period
    return "max"


@st.cache_data(ttl=900, show_spinner=False)
def fetch_ohlcv(symbol: str, interval: str, period: str | None = None) -> pd.DataFrame:
    """필요한 기간만 받아 두고 화면에서 기간을 자른다(긴 이동평균선 계산용)."""
    period = period or ("60d" if interval == "30m" else "max")
    df = yf.Ticker(symbol).history(period=period, interval=interval, auto_adjust=False)
    if df is None or df.empty:
        return pd.DataFrame()
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Close"])
    idx = pd.to_datetime(df.index)
    # 거래소 현지 시각 그대로 두고 시간대 정보만 뗀다 (30분봉 장중 시간 표시용)
    df.index = idx.tz_localize(None) if idx.tz is not None else idx
    return df


def close_at(df: pd.DataFrame, t) -> float | None:
    """t 이전(같은 날 포함) 마지막 종가."""
    ts = pd.Timestamp(t)
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)
    sub = df.loc[:ts]
    return float(sub["Close"].iloc[-1]) if not sub.empty else None


def measure_pct(df: pd.DataFrame, t0, t1) -> float | None:
    p0, p1 = close_at(df, t0), close_at(df, t1)
    if p0 is None or p1 is None or p0 == 0:
        return None
    return (p1 / p0 - 1) * 100
