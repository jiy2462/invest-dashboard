"""Lightweight Charts 관심종목 차트: 파이썬이 넘기는 데이터 확인 (네트워크 불필요)."""
from datetime import date
from pathlib import Path

import pandas as pd

from lib import lwchart, ui


def _df(freq="B", n=30, start="2026-10-01"):
    idx = pd.date_range(start, periods=n, freq=freq)
    close = pd.Series(range(100, 100 + n), index=idx, dtype=float)
    return pd.DataFrame({"Open": close - 1, "High": close + 2, "Low": close - 2, "Close": close,
                         "Volume": 1000}, index=idx)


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
    assert [l["dash"] for l in data["lines"]] == [True]  # 구간 등락률 점선 (추세선은 trends로 따로)
    assert data["trends"] == [{"a": [fri, 99.0], "b": [int(pd.Timestamp("2026-10-20", tz="UTC").timestamp()), 110.0],
                               "text": "지지선", "color": ui.PURPLE}]
    assert data["decimals"] == 0
    assert [m["time"] for m in data["marks"]] == sorted(m["time"] for m in data["marks"])
    assert memo["text"] == "</script><b>메모"  # 글자는 JSON으로 넘기고 화면엔 글자로만 그려요


def test_weekly_drawings_and_theme():
    df = _df("W-MON", 10)
    drawings = [{"kind": "trendline", "points": [{"t": "2026-10-07", "p": 1}, {"t": "2026-10-09", "p": 2}], "text": ""}]
    data = lwchart.payload(df, interval="1wk", days=None, drawings=drawings, name="A", symbol="AAPL",
                           currency="USD", dark=True)
    # 추세선은 주봉이어도 봉에 맞추지 않고 저장된 날짜 그대로 넘겨요 (같은 주 안의 두 점도 그대로)
    assert [t["a"][0] for t in data["trends"]] == [int(pd.Timestamp("2026-10-07", tz="UTC").timestamp())]
    assert data["decimals"] == 2
    assert dict(data["mas"])[120] == ui._TOKENS["ink"][1]
    assert data["theme"]["dark"] is True


COMPONENT = Path(lwchart.__file__).resolve().parent.parent / "components" / "lwchart" / "index.html"


def test_ruler_tool_is_in_chart_and_sends_dates():
    doc = COMPONENT.read_text()
    assert 'id="ruler"' in doc and "등락률 재기" in doc
    assert "attachPrimitive" in doc  # 잰 구간을 차트 위에 그려요
    assert "streamlit:setComponentValue" in doc and "t0:" in doc and "t1:" in doc
    assert f"lightweight-charts@{lwchart.LWC_VERSION}/" in doc


def test_tool_result():
    first, last = date(2026, 1, 2), date(2026, 11, 5)
    v = {"id": 1, "symbol": "AAPL", "t0": "2026-08-03", "t1": "2026-06-01", "p0": 210.5, "p1": 190.25}
    # 오른쪽→왼쪽으로 눌러도 날짜 순서대로 (가격도 같이 바뀜). kind가 없으면 등락률 재기
    assert lwchart.tool_result(v, "AAPL", first, last) == {
        "kind": "measure", "d0": date(2026, 6, 1), "d1": date(2026, 8, 3), "p0": 190.25, "p1": 210.5,
        "t0": "2026-06-01", "t1": "2026-08-03"}
    t = lwchart.tool_result({**v, "kind": "trend"}, "AAPL", first, last)
    assert t["kind"] == "trend" and (t["p0"], t["p1"]) == (190.25, 210.5)
    assert lwchart.tool_result(v, "MSFT", first, last) is None  # 다른 종목에서 만든 값
    assert lwchart.tool_result({**v, "t1": "2027-01-01"}, "AAPL", first, last)["d1"] == last
    assert lwchart.tool_result({**v, "t1": "2026-08-03"}, "AAPL", first, last) is None  # 하루짜리
    assert lwchart.tool_result({**v, "p0": None}, "AAPL", first, last)["p1"] is None
    assert lwchart.tool_result(None, "AAPL", first, last) is None


def test_trend_tool_in_chart():
    doc = COMPONENT.read_text()
    assert 'id="trend"' in doc and "추세선 긋기" in doc
    assert "kind: trend ? 'trend' : 'measure'" in doc
    assert "logicalToTime" in doc and "timeToLogical" in doc  # 미래 칸·봉 사이 시각까지 그대로


def test_trend_tool_keeps_future_and_intraday_time():
    """추세선은 시세 없는 미래 날짜도, 30분봉 시:분도 그대로 (구간 등락률만 차트 기간 안으로)."""
    first, last = date(2026, 1, 2), date(2026, 11, 5)
    v = {"id": 1, "kind": "trend", "symbol": "AAPL", "t0": "2026-10-01", "t1": "2027-03-15", "p0": 100, "p1": 130}
    t = lwchart.tool_result(v, "AAPL", first, last)
    assert (t["d1"], t["t1"]) == (date(2027, 3, 15), "2027-03-15")
    assert lwchart.tool_result({**v, "kind": "measure"}, "AAPL", first, last)["d1"] == last
    i = lwchart.tool_result({**v, "t0": "2026-11-05T09:30", "t1": "2026-11-05T14:00"}, "AAPL", first, last)
    assert (i["t0"], i["t1"]) == ("2026-11-05T09:30", "2026-11-05T14:00")
    assert lwchart.tool_result({**v, "t1": "2026-10-01"}, "AAPL", first, last) is None  # 같은 시각


def test_future_slots():
    d = _df()  # 2026-10-01부터 평일 30개 → 마지막 2026-11-11(수)
    f = lwchart.future_slots(d, "1d")
    days = [pd.Timestamp(x, unit="s") for x in f]
    assert days[0] == pd.Timestamp("2026-11-12") and all(x.dayofweek < 5 for x in days)
    assert days[-1] >= pd.Timestamp("2027-11-10")  # 1년
    # 저장된 추세선이 더 먼 미래까지 가면 그만큼 늘려요
    far = [{"kind": "trendline", "points": [{"t": "2026-10-02", "p": 1}, {"t": "2029-01-02", "p": 2}]}]
    assert pd.Timestamp(lwchart.future_slots(d, "1d", far)[-1], unit="s") >= pd.Timestamp("2029-01-02")
    wd = _df("W-MON", 10)
    w = [pd.Timestamp(x, unit="s") for x in lwchart.future_slots(wd, "1wk")]
    assert w[0] - wd.index[-1] == pd.Timedelta(weeks=1) and len(w) >= 104
    m = [pd.Timestamp(x, unit="s") for x in lwchart.future_slots(_df("MS", 12, "2026-01-01"), "1mo")]
    assert m[:2] == [pd.Timestamp("2027-01-01"), pd.Timestamp("2027-02-01")]
    i = lwchart.future_slots(_df("30min", 14, "2026-11-05 09:00"), "30m")
    it = [pd.Timestamp(x, unit="s") for x in i]
    assert it[0] == pd.Timestamp("2026-11-06 09:00") and it[13] == pd.Timestamp("2026-11-06 15:30")
    assert lwchart.future_slots(_df().iloc[:0], "1d") == []
