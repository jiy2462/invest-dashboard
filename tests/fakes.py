"""네트워크 없이 화면을 시험하기 위한 가짜 Supabase 클라이언트와 가짜 시세.

작업 환경에서 Yahoo·ECOS·Supabase 접속이 막혀 있어도 Streamlit AppTest로 화면을 돌려 볼 수 있다.
"""
from __future__ import annotations

import copy
from datetime import datetime

import numpy as np
import pandas as pd

TABLES: dict[str, list[dict]] = {}


def reset_db() -> None:
    TABLES.clear()
    AUTO_PRICES.clear()
    FEEDS.clear()
    CATALOG.clear()
    YT_CALLS.clear()
    PAGES.clear()
    rows = [("^GSPC", "S&P 500", "지수"), ("^KS11", "코스피", "지수"), ("KRW=X", "원/달러", "환율"),
            ("^TNX", "미국 10년물", "금리"), ("ecos:KR10Y", "한국 10년물", "금리")]
    TABLES["indicator_settings"] = [
        dict(id=i + 1, symbol=s, source="ecos" if s.startswith("ecos:") else "yfinance",
             display_name=n, group_name=g, sort_order=i + 1, is_visible=True)
        for i, (s, n, g) in enumerate(rows)
    ]
    for t in ("assets", "watchlist", "chart_drawings", "accounts", "transactions", "target_allocation",
              "cash_balances", "portfolio_snapshots", "app_settings", "fx_exchanges", "backtest_presets", "backtest_runs",
              "quotes", "daily_quotes", "youtube_channels", "videos", "daily_videos", "trade_inbox",
              "card_expenses", "auto_orders"):
        TABLES[t] = []


class _Res:
    def __init__(self, data):
        self.data = data


class _Query:
    def __init__(self, table: str):
        self.t, self.op, self.payload, self.filters, self.cols = table, "select", None, [], "*"
        self.on_conflict, self.rng = None, None

    def select(self, cols="*"):
        self.op, self.cols = "select", cols
        return self

    def order(self, *a, **k):
        return self

    def limit(self, *a):
        return self

    def range(self, start, end):
        self.rng = (start, end)
        return self

    def in_(self, k, vals):
        self.filters.append((k, ("in", tuple(vals))))
        return self

    def eq(self, k, v):
        self.filters.append((k, v))
        return self

    def delete(self):
        self.op = "delete"
        return self

    def update(self, p):
        self.op, self.payload = "update", p
        return self

    def insert(self, p):
        self.op, self.payload = "insert", p
        return self

    def upsert(self, p, on_conflict=None):
        self.op, self.payload, self.on_conflict = "upsert", p, on_conflict
        return self

    def _match(self, r):
        return all(r.get(k) in v[1] if isinstance(v, tuple) and v and v[0] == "in" else r.get(k) == v
                   for k, v in self.filters)

    def execute(self):
        rows = TABLES.setdefault(self.t, [])
        if self.op == "select":
            out = [copy.deepcopy(r) for r in rows if self._match(r)]
            if "assets(" in self.cols:
                for r in out:
                    a = next((x for x in TABLES["assets"] if x["symbol"] == r["symbol"]), None)
                    r["assets"] = {"name": a["name"], "currency": a["currency"]} if a else None
            key = "sort_order" if self.t == "indicator_settings" else "id"
            out = sorted(out, key=lambda r: r.get(key) or 0)
            if self.rng:
                out = out[self.rng[0]:self.rng[1] + 1]
            return _Res(out)
        if self.op in ("insert", "upsert") and isinstance(self.payload, list):
            done = []
            for one in self.payload:
                q = _Query(self.t)
                q.op, q.payload, q.on_conflict = self.op, one, self.on_conflict
                done += q.execute().data
            return _Res(done)
        if self.op in ("insert", "upsert"):
            if self.op == "upsert":
                keys = self.on_conflict.split(",")
                for r in rows:
                    if all(r.get(k) == self.payload[k] for k in keys):
                        r.update(self.payload)
                        return _Res([r])
            nid = max([r.get("id", 0) or 0 for r in rows] + [0]) + 1
            row = {"id": nid, "created_at": datetime.now().isoformat(), **self.payload}
            rows.append(row)
            return _Res([row])
        if self.op == "delete":
            rows[:] = [r for r in rows if not self._match(r)]
        if self.op == "update":
            for r in rows:
                if self._match(r):
                    r.update(self.payload)
        return _Res([])


class FakeClient:
    def table(self, name):
        return _Query(name)


BASE = {"^GSPC": 6800, "^KS11": 4000, "KRW=X": 1430, "^TNX": 4.1, "005930.KS": 98000, "AAPL": 270, "SPYM": 86,
        "BTC-USD": 75000, "BTC-KRW": 110_000_000}


def fake_ohlcv(symbol: str, interval: str, period: str | None = None) -> pd.DataFrame:
    if symbol not in BASE:
        return pd.DataFrame()
    n = 60 * 13 if interval == "30m" else 800
    freq = {"30m": "30min", "1d": "B", "1wk": "W-FRI", "1mo": "ME"}[interval]
    idx = pd.date_range(end="2026-11-05 15:00", periods=n, freq=freq)
    if interval == "30m":
        idx = idx[(idx.hour >= 9) & (idx.hour < 16) & (idx.dayofweek < 5)]
    rng = np.random.default_rng(abs(hash(symbol)) % 1000)
    close = BASE[symbol] * np.exp(np.cumsum(rng.normal(0, 0.012, len(idx))))
    open_ = close * (1 + rng.normal(0, 0.004, len(idx)))
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * 1.006,
                         "Low": np.minimum(open_, close) * 0.994, "Close": close,
                         "Volume": rng.integers(1e5, 1e6, len(idx))}, index=idx)


def fake_hourly(symbol: str) -> pd.DataFrame:
    """1시간봉 60일치 (UTC, 시간대 포함). 비트코인처럼 주말에도 이어진다."""
    if symbol not in BASE:
        return pd.DataFrame()
    idx = pd.date_range(end="2026-11-05 22:00", periods=24 * 60, freq="h", tz="UTC")
    rng = np.random.default_rng(11)
    close = BASE[symbol] * np.exp(np.cumsum(rng.normal(0, 0.004, len(idx))))
    open_ = np.r_[close[0], close[:-1]]
    return pd.DataFrame({"Open": open_, "High": np.maximum(open_, close) * 1.002,
                         "Low": np.minimum(open_, close) * 0.998, "Close": close}, index=idx)


def fake_closes(symbols) -> pd.DataFrame:
    return pd.DataFrame({s: fake_ohlcv(s, "1d")["Close"] for s in symbols if s in BASE})


AUTO_PRICES: dict[str, float] = {}  # 네이버 시세 대신 (테스트에서 채움)

KRX = pd.DataFrame([{"symbol": "005930.KS", "name": "삼성전자", "market": "KOSPI"},
                    {"symbol": "005935.KS", "name": "삼성전자우", "market": "KOSPI"},
                    {"symbol": "247540.KQ", "name": "에코프로비엠", "market": "KOSDAQ"}])


def fake_fear_greed() -> pd.Series:
    idx = pd.date_range(end="2026-11-05", periods=300, freq="D")
    rng = np.random.default_rng(7)
    wave = 50 + 30 * np.sin(np.arange(len(idx)) / 25) + rng.normal(0, 4, len(idx))
    return pd.Series(np.clip(wave, 2, 98), index=idx)


def install() -> None:
    """앱 모듈의 네트워크 함수를 가짜로 바꾼다."""
    import lib.auth as auth
    import lib.auto_trade as auto_trade
    import lib.backtest as backtest
    import lib.btc_trading as btc_trading
    import lib.card_points as card_points
    import lib.charting as charting
    import lib.fear_greed as fear_greed
    import lib.indicators as indicators
    import lib.insight as insight
    import lib.kr_rates as kr_rates
    import lib.live_quote as live_quote
    import lib.market as market
    import lib.pledge as pledge
    import lib.portfolio as portfolio
    import lib.symbols as symbols
    import lib.spending as spending
    import lib.trade_inbox as trade_inbox
    import lib.watchlist as watchlist

    reset_db()
    auth.get_client = insight.get_client = lambda: FakeClient()
    insight.fetch_feed = fake_feed
    insight.fetch_page = fake_page
    insight.yt_get = fake_yt_get
    indicators.get_client = watchlist.get_client = portfolio.get_client = backtest.get_client = \
        trade_inbox.get_client = spending.get_client = pledge.get_client = btc_trading.get_client = \
        auto_trade.get_client = card_points.get_client = lambda: FakeClient()
    btc_trading.fetch_hourly = fake_hourly
    btc_trading.fetch_live = lambda symbol: None
    backtest.fetch_history = fake_history
    backtest.fetch_fred_krw = lambda: fake_history(("DEXKOUS",))["DEXKOUS"]
    market.fetch_yf_closes = fake_closes
    market.fetch_yf_ohlc = lambda syms: {s: fake_ohlcv(s, "1d") for s in syms if s in BASE}
    market.fetch_yf_ohlc_cached = market.fetch_yf_ohlc
    market.validate_yf_symbol = lambda s: s in BASE
    market.auto_price = lambda s: AUTO_PRICES.get(s)
    charting.fetch_ohlcv = fake_ohlcv

    def no_naver(symbol, now=None):
        raise ConnectionError("테스트: 접속 안 함")

    live_quote.fetch_yahoo = lambda syms: {}
    live_quote.fetch_naver = no_naver

    def offline(code, *a, **k):
        raise kr_rates.KrRateError("테스트: 접속 안 함")

    fear_greed.fetch = fake_fear_greed
    kr_rates.fetch_naver = kr_rates.fetch_cnbc = offline
    symbols.krx_listing = lambda: KRX
    symbols.yf_search = lambda q: [{"symbol": "AAPL", "name": "Apple Inc.", "market": "NASDAQ"}] if "app" in q.lower() else []
    symbols.currency_for = lambda s: "KRW" if s.endswith(".KS") else "USD"


# 백테스트용 긴 시세: 티커별 첫 거래일 (실제와 비슷하게)
HIST_START = {"SPY": "1993-01-29", "VFINX": "1980-01-02", "^GSPC": "1985-01-02", "QQQ": "1999-03-10",
              "^NDX": "1985-10-01", "TLT": "2002-07-30", "VUSTX": "1986-05-19", "IEF": "2002-07-30",
              "VFITX": "1991-10-28", "GLD": "2004-11-18", "GC=F": "2000-08-30", "BIL": "2007-05-30",
              "^IRX": "1985-01-02", "KRW=X": "2003-12-01", "DEXKOUS": "1981-04-13", "069500.KS": "2002-10-14",
              "^KS11": "1996-07-01", "DBC": "2006-02-06", "BTC-USD": "2014-09-17", "SCHD": "2011-10-20",
              "VT": "2008-06-26", "005930.KS": "2000-01-04"}
HIST_LEVEL = {"^IRX": 4.0, "KRW=X": 1200.0, "DEXKOUS": 1100.0}


def fake_history(tickers) -> dict[str, pd.Series]:
    out = {}
    for t in tickers:
        if t not in HIST_START:
            continue
        idx = pd.bdate_range(HIST_START[t], "2026-11-05")
        rng = np.random.default_rng(sum(map(ord, t)))
        if t in HIST_LEVEL:  # 금리·환율: 수준 주변에서 출렁임
            vals = HIST_LEVEL[t] * np.exp(np.cumsum(rng.normal(0, 0.002, len(idx))))
        else:
            vals = 100 * np.exp(np.cumsum(rng.normal(0.0003, 0.01, len(idx))))
        out[t] = pd.Series(vals, index=idx)
    return out


# ── 유튜브 RSS (가짜) ───────────────────────────────────────
FEEDS: dict[str, list[dict]] = {}   # 채널 ID → [{"id", "title", "days_ago", "desc"}]
PAGES: dict[str, str] = {}          # 채널 페이지 주소 → HTML


def feed_xml(channel_id: str, name: str, entries: list[dict], now: datetime | None = None) -> str:
    from datetime import timedelta, timezone
    from xml.sax.saxutils import escape

    now = now or datetime.now(timezone.utc)
    items = "".join(f"""
  <entry>
    <yt:videoId>{e['id']}</yt:videoId><yt:channelId>{channel_id}</yt:channelId>
    <title>{escape(e['title'])}</title>
    <published>{(now - timedelta(days=e.get('days_ago', 1))).isoformat()}</published>
    <media:group><media:description>{escape(e.get('desc', ''))}</media:description>
      <media:thumbnail url="https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg" width="480" height="360"/></media:group>
  </entry>""" for e in entries)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns:media="http://search.yahoo.com/mrss/"
      xmlns="http://www.w3.org/2005/Atom"><title>{name}</title>{items}
</feed>"""


def fake_feed(channel_id: str) -> str:
    if channel_id not in FEEDS:
        raise RuntimeError("404")
    name, entries = FEEDS[channel_id]
    return feed_xml(channel_id, name, entries)


def fake_page(url: str) -> str:
    if url not in PAGES:
        raise RuntimeError("404")
    return PAGES[url]


# ── YouTube Data API (가짜) ─────────────────────────────────
CATALOG: dict[str, list[dict]] = {}  # 채널 ID → [{"id", "title", "days_ago", "sec"}] (최신순)
YT_CALLS: list[tuple[str, dict]] = []


def fake_yt_get(path: str, params: dict) -> dict:
    from datetime import timedelta, timezone

    YT_CALLS.append((path, dict(params)))
    now = datetime.now(timezone.utc)
    if path == "playlistItems":
        cid = "UC" + params["playlistId"][2:]
        if cid not in CATALOG:
            raise RuntimeError("playlistNotFound")
        entries, size = CATALOG[cid], params.get("maxResults", 50)
        start = int(params.get("pageToken") or 0)
        page = entries[start:start + size]
        items = [{"snippet": {"title": e["title"], "description": e.get("desc", ""),
                              "thumbnails": {"high": {"url": f"https://i.ytimg.com/vi/{e['id']}/hqdefault.jpg"}}},
                  "contentDetails": {"videoId": e["id"],
                                     "videoPublishedAt": (now - timedelta(days=e.get("days_ago", 1))).isoformat()}}
                 for e in page]
        out = {"items": items, "pageInfo": {"totalResults": len(entries)}}
        if start + size < len(entries):
            out["nextPageToken"] = str(start + size)
        return out
    if path == "videos":
        secs = {e["id"]: e.get("sec", 600) for es in CATALOG.values() for e in es}
        return {"items": [{"id": i, "contentDetails": {"duration": f"PT{secs[i]}S"}}
                          for i in params["id"].split(",") if i in secs and secs[i] is not None]}
    raise RuntimeError(path)
