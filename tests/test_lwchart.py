"""Lightweight Charts 관심종목 차트: 파이썬이 넘기는 데이터 확인 (네트워크 불필요)."""
import json

import pandas as pd

from lib import lwchart, ui


def _df(freq="B", n=30, start="2026-10-01"):
    idx = pd.date_range(start, periods=n, freq=freq)
    close = pd.Series(range(100, 100 + n), index=idx, dtype=float)
    return pd.DataFrame({"Open": close - 1, "High": close + 2, "Low": close - 2, "Close": close,
                         "Volume": 1000}, index=idx)


def _data(doc: str) -> dict:
    line = next(l for l in doc.splitlines() if l.startswith("<script>const D = "))
    return json.loads(line[len("<script>const D = "):-len(";</script>")].replace("<\\/", "</"))


def test_bars_are_utc_seconds_of_exchange_local_time():
    df = _df("30min", 3, "2026-11-05 09:00")
    b = lwchart.bars(df)
    assert b["t"][0] == int(pd.Timestamp("2026-11-05 09:00", tz="UTC").timestamp())
    assert b["t"][1] - b["t"][0] == 1800
    assert b["c"] == [100.0, 101.0, 102.0]


def test_drawings_snap_to_bar_and_measure_percent():
    df = _df()
    drawings = [
        {"kind": "trendline", "points": [{"t": "2026-10-02", "p": 99}, {"t": "2026-10-20", "p": 110}], "text": "지지선"},
        {"kind": "text", "points": [{"t": "2026-10-04", "p": 105}], "text": "</script><b>메모"},  # 일요일 → 금요일 봉
        {"kind": "measure", "points": [{"t": "2026-10-01"}, {"t": "2026-10-10"}], "text": None},
        {"kind": "text", "points": [{"t": "2020-01-01", "p": 1}], "text": "범위 밖"},
    ]
    data = lwchart.payload(df, interval="1d", days=365, drawings=drawings, name="삼성전자",
                           symbol="005930.KS", currency="KRW", dark=False)
    t = data["bars"]["t"]
    fri = int(pd.Timestamp("2026-10-02", tz="UTC").timestamp())
    assert fri in t
    texts = [m["text"] for m in data["marks"]]
    assert "범위 밖" not in texts
    memo = next(m for m in data["marks"] if m["text"].endswith("메모"))
    assert memo["time"] == fri and memo["price"] == 105
    pct = next(m for m in data["marks"] if m["text"].endswith("%"))
    assert pct["text"] == "+6.00%" and pct["color"] == ui.UP  # 100 → 106
    assert [l["dash"] for l in data["lines"]] == [False, True]
    assert data["decimals"] == 0
    assert [m["time"] for m in data["marks"]] == sorted(m["time"] for m in data["marks"])

    doc = lwchart.html(data)
    assert "</script><b>" not in doc  # 메모 글자가 스크립트를 끊지 않아요
    assert _data(doc)["marks"] == data["marks"]
    assert lwchart.LWC_URL in doc


def test_weekly_drawings_and_theme():
    df = _df("W-MON", 10)
    drawings = [{"kind": "trendline", "points": [{"t": "2026-10-07", "p": 1}, {"t": "2026-10-09", "p": 2}], "text": ""}]
    data = lwchart.payload(df, interval="1wk", days=None, drawings=drawings, name="A", symbol="AAPL",
                           currency="USD", dark=True)
    assert data["lines"] == []  # 같은 주 안의 두 점은 선을 만들 수 없어요
    assert data["decimals"] == 2
    assert dict(data["mas"])[120] == ui._TOKENS["ink"][1]
    assert data["theme"]["dark"] is True


def test_ruler_tool_is_in_chart():
    doc = lwchart.html(lwchart.payload(_df(), interval="1d", days=365, drawings=[], name="A", symbol="AAPL",
                                       currency="USD", dark=False))
    assert 'id="ruler"' in doc and "등락률 재기" in doc
    assert "attachPrimitive" in doc  # 잰 구간을 차트 위에 그려요
