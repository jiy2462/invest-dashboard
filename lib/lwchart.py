"""관심종목 캔들차트를 TradingView Lightweight Charts(v5)로 그린다.

파이썬은 시세(OHLCV)와 저장된 그림을 숫자로 정리해 넘기고, 이동평균선·RSI 계산과 그리기는
브라우저 안의 Lightweight Charts가 한다. 차트는 components/lwchart/index.html (Streamlit 컴포넌트)이고,
'등락률 재기'·'추세선 긋기'로 누른 두 점(날짜·가격)을 파이썬으로 돌려준다.
"""
from __future__ import annotations

import json
import math
from datetime import date
from pathlib import Path

import pandas as pd
import streamlit.components.v1 as components

from lib import ui
from lib.charting import MA_COLORS, close_at

LWC_VERSION = "5.3.0"  # components/lwchart/index.html 의 스크립트 주소와 같게
HEIGHT = 720
_EPOCH = pd.Timestamp("1970-01-01")


def _num(x: float) -> float | None:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return float(f"{float(x):.7g}")  # 유효숫자 7자리면 화면에 충분하고 데이터가 가벼워져요


def _secs(ts) -> int:
    """거래소 현지 시각(시간대 없음)을 그대로 UTC 초로 바꾼다. 화면에서도 UTC로 읽어 현지 시각이 그대로 보인다."""
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        ts = ts.tz_localize(None)
    return int((ts - _EPOCH) // pd.Timedelta(seconds=1))


def decimals_for(currency: str | None, last_close: float | None) -> int:
    if currency == "KRW":
        return 0
    if last_close is not None and abs(last_close) < 1:
        return 4
    return 2


def bars(df: pd.DataFrame) -> dict:
    """열 단위 배열(가볍게): t·o·h·l·c·v."""
    d = df[~df.index.duplicated(keep="last")].sort_index()
    d = d.dropna(subset=["Open", "High", "Low", "Close"])
    vol = d["Volume"].fillna(0) if "Volume" in d else pd.Series(0, index=d.index)
    return {
        "t": [_secs(t) for t in d.index],
        "o": [_num(x) for x in d["Open"]],
        "h": [_num(x) for x in d["High"]],
        "l": [_num(x) for x in d["Low"]],
        "c": [_num(x) for x in d["Close"]],
        "v": [int(x) for x in vol],
    }


FUTURE_MAX_DAYS = 3660  # 미래 칸은 길어도 10년까지만


def _ts(t) -> pd.Timestamp | None:
    try:
        ts = pd.Timestamp(t)
    except (TypeError, ValueError):
        return None
    if ts is pd.NaT:
        return None
    return ts.tz_localize(None) if ts.tzinfo is not None else ts


def future_slots(df: pd.DataFrame, interval: str, drawings: list[dict] | None = None) -> list[int]:
    """마지막 봉 뒤의 빈 칸(시세 없는 미래 시각). 추세선을 미래까지 긋고, 저장된 미래 점을 그 자리에 그리려고 쓴다.

    일봉: 평일 1년, 주봉: 2년, 월봉: 5년, 30분봉: 마지막 거래일과 같은 시각들로 20거래일.
    저장된 추세선이 더 먼 미래까지 가면 그만큼 늘린다(최대 10년).
    """
    if df.empty:
        return []
    last = _ts(df.index.max())
    ends = [_ts(p.get("t")) for d in drawings or [] if d.get("kind") == "trendline" for p in d.get("points") or []]
    far = max([e for e in ends if e is not None] + [last])
    cap = last + pd.Timedelta(days=FUTURE_MAX_DAYS)
    if interval == "30m":
        day = df.index[df.index.normalize() == last.normalize()]
        clock = sorted({t - t.normalize() for t in pd.DatetimeIndex(day)}) or [pd.Timedelta(0)]
        horizon = min(cap, max(last + pd.tseries.offsets.BDay(20), far + pd.Timedelta(days=3)))
        days = pd.bdate_range(last.normalize() + pd.Timedelta(days=1), horizon.normalize())
        out = [d + c for d in days for c in clock]
    elif interval == "1wk":
        horizon = min(cap, max(last + pd.Timedelta(weeks=104), far + pd.Timedelta(weeks=2)))
        out = list(pd.date_range(last + pd.Timedelta(weeks=1), horizon, freq="7D"))
    elif interval == "1mo":
        horizon = min(cap, max(last + pd.DateOffset(years=5), far + pd.DateOffset(months=2)))
        out, k = [], 1
        while (t := last + pd.DateOffset(months=k)) <= horizon:
            out.append(t)
            k += 1
    else:
        horizon = min(cap, max(last + pd.DateOffset(years=1), far + pd.Timedelta(days=14)))
        out = list(pd.bdate_range(last + pd.Timedelta(days=1), horizon))
    return [_secs(t) for t in out]


def _bar_at(times: list[int], t) -> int | None:
    """t(날짜·시각) 이전의 마지막 봉 시각. 데이터보다 앞이면 None, 뒤면 마지막 봉."""
    s = _secs(pd.Timestamp(t))
    if not times or s < times[0]:
        return None
    lo, hi = 0, len(times) - 1
    while lo < hi:
        m = (lo + hi + 1) // 2
        if times[m] <= s:
            lo = m
        else:
            hi = m - 1
    return times[lo]


def drawing_items(df: pd.DataFrame, times: list[int], drawings: list[dict]) -> tuple[list[dict], list[dict], list[dict]]:
    """저장된 그림 → (선 목록, 표시 목록, 추세선 목록).

    메모·구간 등락률은 지금 봉(일·주·월·30분)에서 그 날짜가 든 봉에 맞춘다.
    추세선은 봉에 맞추지 않고 저장된 시각·가격 그대로 넘긴다 (차트가 봉 사이·미래 칸까지 정확히 그림).
    """
    lines, marks, trends = [], [], []
    for d in drawings or []:
        pts = d.get("points") or []
        kind, text = d.get("kind"), (d.get("text") or "").strip()
        if kind == "trendline" and len(pts) == 2:
            ta, tb = _ts(pts[0].get("t")), _ts(pts[1].get("t"))
            pa, pb = _num(pts[0].get("p")), _num(pts[1].get("p"))
            if ta is None or tb is None or ta == tb or not pa or not pb:
                continue
            (ta, pa), (tb, pb) = sorted([(ta, pa), (tb, pb)])
            trends.append({"a": [_secs(ta), pa], "b": [_secs(tb), pb], "text": text, "color": ui.PURPLE})
        elif kind == "text" and pts:
            a, p = _bar_at(times, pts[0]["t"]), _num(pts[0].get("p"))
            if a is not None and p is not None:
                marks.append({"time": a, "price": p, "text": text, "color": "ink", "shape": "arrowDown"})
        elif kind == "measure" and len(pts) == 2:
            a, b = _bar_at(times, pts[0]["t"]), _bar_at(times, pts[1]["t"])
            p0, p1 = close_at(df, pts[0]["t"]), close_at(df, pts[1]["t"])
            if a is None or b is None or a >= b or not p0 or p1 is None:
                continue
            pct = (p1 / p0 - 1) * 100
            color = ui.UP if pct >= 0 else ui.DOWN
            lines.append({"pts": [[a, _num(p0)], [b, _num(p1)]], "color": color, "dash": True})
            marks.append({"time": b, "price": _num(p1), "text": f"{pct:+.2f}%", "color": color, "shape": "circle"})
    marks.sort(key=lambda m: m["time"])
    return lines, marks, trends


def payload(df: pd.DataFrame, *, interval: str, days: int | None, drawings: list[dict],
            name: str, symbol: str, currency: str | None, dark: bool) -> dict:
    b = bars(df)
    b["f"] = future_slots(df, interval, drawings)
    lines, marks, trends = drawing_items(df, b["t"], drawings)
    last = b["c"][-1] if b["c"] else None
    light_dark = 1 if dark else 0
    pick = lambda k: ui._TOKENS[k][light_dark]  # noqa: E731
    return {
        "bars": b, "interval": interval, "days": days, "name": name, "symbol": symbol,
        "decimals": decimals_for(currency, last), "lines": lines, "marks": marks, "trends": trends,
        "mas": [[n, pick("ink") if n == 120 else c] for n, c in MA_COLORS.items()],
        "theme": {"dark": dark, "ink": pick("ink"), "muted": pick("muted"), "line": pick("hairline"),
                  "up": ui.UP, "down": ui.DOWN, "purple": ui.PURPLE, "gray": ui.GRAY},
    }


def tool_result(value: dict | None, symbol: str, first: date, last: date) -> dict | None:
    """차트에서 두 번 눌러 만든 것('등락률 재기'·'추세선 긋기') → '차트에 추가' 칸에 채울 값.

    {kind: "measure"|"trend", d0, d1, p0, p1, t0, t1} (시각 순서대로). t0·t1은 차트가 보낸 시각 글자 그대로
    (30분봉이면 'YYYY-MM-DDTHH:MM')라 저장할 때 쓴다. 구간 등락률은 이 차트 기간 안으로 맞추고,
    추세선은 시세 없는 미래 날짜도 그대로 둔다. 다른 종목 값이거나 같은 시각 두 점이면 None.
    """
    if not value or value.get("symbol") != symbol:
        return None
    kind = "trend" if value.get("kind") == "trend" else "measure"
    pts = []
    for i in (0, 1):
        raw = str(value.get(f"t{i}") or "")
        ts = _ts(raw) if raw else None
        if ts is None:
            return None
        pts.append((ts, raw, value.get(f"p{i}")))
    pts.sort(key=lambda x: x[0])
    (s0, t0, p0), (s1, t1, p1) = pts
    if kind == "measure":
        d0, d1 = (max(first, min(s.date(), last)) for s in (s0, s1))
        if d0 >= d1:
            return None
        t0, t1 = d0.isoformat(), d1.isoformat()
    else:
        if s0 >= s1:
            return None
        d0, d1 = s0.date(), s1.date()
    num = lambda p: float(p) if isinstance(p, (int, float)) and p > 0 else None  # noqa: E731
    return {"kind": kind, "d0": d0, "d1": d1, "p0": num(p0), "p1": num(p1), "t0": t0, "t1": t1}


_COMPONENT = components.declare_component("lwchart", path=str(Path(__file__).resolve().parent.parent / "components" / "lwchart"))


def render(df: pd.DataFrame, *, key: str = "lwchart", **kw) -> dict | None:
    """차트를 그리고, 두 번 눌러 마지막에 만든 것을 돌려준다.

    {id, kind: measure|trend, symbol, interval, t0, t1, p0, p1, pct} 또는 None.
    """
    data = payload(df, dark=ui.is_dark(), **kw)
    return _COMPONENT(data=json.dumps(data, ensure_ascii=False, separators=(",", ":")), height=HEIGHT,
                      key=key, default=None)
