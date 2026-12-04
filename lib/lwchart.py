"""관심종목 캔들차트를 TradingView Lightweight Charts(v5)로 그린다.

파이썬은 시세(OHLCV)와 저장된 그림을 숫자로 정리해 넘기고, 이동평균선·RSI 계산과 그리기는
브라우저 안의 Lightweight Charts가 한다. 차트는 st.iframe(HTML 문자열)로 넣는다.
"""
from __future__ import annotations

import json
import math

import pandas as pd
import streamlit as st

from lib import ui
from lib.charting import MA_COLORS, close_at

LWC_VERSION = "5.3.0"
LWC_URL = f"https://cdn.jsdelivr.net/npm/lightweight-charts@{LWC_VERSION}/dist/lightweight-charts.standalone.production.js"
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


def drawing_items(df: pd.DataFrame, times: list[int], drawings: list[dict]) -> tuple[list[dict], list[dict]]:
    """저장된 그림 → (선 목록, 표시 목록). 날짜는 지금 봉(일·주·월·30분)에서 그 날짜가 든 봉에 맞춘다."""
    lines, marks = [], []
    for d in drawings or []:
        pts = d.get("points") or []
        kind, text = d.get("kind"), (d.get("text") or "").strip()
        if kind == "trendline" and len(pts) == 2:
            a, b = _bar_at(times, pts[0]["t"]), _bar_at(times, pts[1]["t"])
            pa, pb = _num(pts[0].get("p")), _num(pts[1].get("p"))
            if a is None or b is None or a == b or pa is None or pb is None:
                continue
            (a, pa), (b, pb) = sorted([(a, pa), (b, pb)])
            lines.append({"pts": [[a, pa], [b, pb]], "color": ui.ORANGE, "dash": False})
            if text:
                marks.append({"time": b, "price": pb, "text": text, "color": ui.ORANGE, "shape": "circle"})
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
    return lines, marks


def payload(df: pd.DataFrame, *, interval: str, days: int | None, drawings: list[dict],
            name: str, symbol: str, currency: str | None, dark: bool) -> dict:
    b = bars(df)
    lines, marks = drawing_items(df, b["t"], drawings)
    last = b["c"][-1] if b["c"] else None
    light_dark = 1 if dark else 0
    pick = lambda k: ui._TOKENS[k][light_dark]  # noqa: E731
    return {
        "bars": b, "interval": interval, "days": days, "name": name, "symbol": symbol,
        "decimals": decimals_for(currency, last), "lines": lines, "marks": marks,
        "mas": [[n, pick("ink") if n == 120 else c] for n, c in MA_COLORS.items()],
        "theme": {"dark": dark, "ink": pick("ink"), "muted": pick("muted"), "line": pick("hairline"),
                  "up": ui.UP, "down": ui.DOWN, "purple": ui.PURPLE, "gray": ui.GRAY},
    }


def html(data: dict) -> str:
    # </script> 같은 글자가 데이터에 있어도 스크립트가 끊기지 않게
    js = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return _TEMPLATE.replace("__DATA__", js).replace("__LWC_URL__", LWC_URL)


def render(df: pd.DataFrame, **kw) -> None:
    doc = html(payload(df, dark=ui.is_dark(), **kw))
    if hasattr(st, "iframe"):
        st.iframe(doc, height=HEIGHT, alt=f"{kw.get('name', '')} 캔들차트")
    else:  # 오래된 Streamlit
        import streamlit.components.v1 as components
        components.html(doc, height=HEIGHT)


_TEMPLATE = r"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*{box-sizing:border-box;min-width:0}
html,body{margin:0;height:100%;background:transparent;overflow:hidden}
body{display:flex;flex-direction:column;font:13px/1.45 -apple-system,BlinkMacSystemFont,"SF Pro Text","Apple SD Gothic Neo","Noto Sans KR",system-ui,sans-serif;-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums}
#lg{padding:2px 2px 8px;flex:none}
#nm{font-size:17px;font-weight:600;letter-spacing:-.01em;margin-bottom:2px}
.row{display:flex;flex-wrap:wrap;gap:2px 10px}
.row span{white-space:nowrap}
.k{opacity:.65;margin-right:3px}
#ma{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
#ma button{font:inherit;font-size:13px;border-radius:999px;padding:4px 10px;min-height:30px;cursor:pointer;background:none;display:flex;align-items:center;gap:6px;font-variant-numeric:tabular-nums}
#ma button i{width:10px;height:3px;border-radius:2px}
#ma button[aria-pressed=false]{opacity:.38}
#ruler{font:inherit;font-size:13px;border-radius:999px;padding:4px 11px;min-height:30px;cursor:pointer;background:none;display:flex;align-items:center;gap:6px;color:inherit}
#ruler[aria-pressed=true]{background:#007AFF;border-color:#007AFF!important;color:#fff}
#ruler svg{width:16px;height:16px}
#tools{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px;margin-top:6px}
#rh{opacity:.75}
#wrap{position:relative;flex:1 1 auto}
#chart{position:absolute;inset:0}
#err{padding:20px 4px}
</style></head><body>
<div id="lg"><div id="nm"></div><div class="row" id="ohlc"></div><div id="ma"></div>
<div id="tools"><button id="ruler" type="button" aria-pressed="false" title="눌러서 켠 뒤 차트에서 시작점과 끝점을 차례로 누르세요 (Esc: 지우기)"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><g transform="rotate(-30 12 12)"><rect x="2.5" y="8" width="19" height="8" rx="1.5"/><path d="M6.5 8v3M9.5 8v4.5M12.5 8v3M15.5 8v4.5M18.5 8v3"/></g></svg><span>등락률 재기</span></button><span id="rh"></span></div></div>
<div id="wrap"><div id="chart"></div></div>
<script>const D = __DATA__;</script>
<script src="__LWC_URL__"></script>
<script>
{
const $ = id => document.getElementById(id);
const L = window.LightweightCharts, T = D.theme, B = D.bars, N = B.t.length;
document.body.style.color = T.ink;
$('nm').textContent = `${D.name} (${D.symbol})`;
if (!L || !N) {
  const e = document.createElement('div'); e.id = 'err';
  e.textContent = !L ? '차트 프로그램(Lightweight Charts)을 불러오지 못했어요. 새로고침해 주세요.' : '시세가 없어요.';
  document.body.appendChild(e);
} else {
const fmt = new Intl.NumberFormat('ko-KR', { minimumFractionDigits: D.decimals, maximumFractionDigits: D.decimals });
const fmtV = v => v >= 1e8 ? (v / 1e8).toFixed(1) + '억' : v >= 1e4 ? Math.round(v / 1e4).toLocaleString('ko-KR') + '만' : v.toLocaleString('ko-KR');
const intra = D.interval === '30m';
const dp = t => { const d = new Date(t * 1000), z = n => String(n).padStart(2, '0');
  return { y: d.getUTCFullYear(), m: d.getUTCMonth() + 1, d: d.getUTCDate(), hm: `${z(d.getUTCHours())}:${z(d.getUTCMinutes())}`, s: `${d.getUTCFullYear()}.${z(d.getUTCMonth() + 1)}.${z(d.getUTCDate())}` }; };
const dLabel = t => { const p = dp(t); return intra ? `${p.s} ${p.hm}` : p.s; };
const KEY = 'lwc-ma-off';
let off = new Set(); try { off = new Set(JSON.parse(localStorage.getItem(KEY) || '[]')); } catch (e) {}

const chart = L.createChart($('chart'), {
  autoSize: true,
  layout: { background: { type: 'solid', color: 'rgba(0,0,0,0)' }, textColor: T.muted, fontSize: 12,
    fontFamily: '-apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo","Noto Sans KR",sans-serif',
    panes: { separatorColor: T.line, separatorHoverColor: 'rgba(0,122,255,0.25)', enableResize: true } },
  grid: { vertLines: { color: T.dark ? 'rgba(84,84,88,0.22)' : 'rgba(60,60,67,0.06)' }, horzLines: { color: T.dark ? 'rgba(84,84,88,0.22)' : 'rgba(60,60,67,0.06)' } },
  crosshair: { mode: L.CrosshairMode.Normal,
    vertLine: { color: T.gray, style: L.LineStyle.Dashed, labelBackgroundColor: T.dark ? '#3A3A3C' : '#636366' },
    horzLine: { color: T.gray, style: L.LineStyle.Dashed, labelBackgroundColor: T.dark ? '#3A3A3C' : '#636366' } },
  localization: { locale: 'ko-KR', priceFormatter: p => fmt.format(p), timeFormatter: dLabel },
  rightPriceScale: { borderVisible: false, scaleMargins: { top: 0.06, bottom: 0.04 } },
  timeScale: { borderVisible: false, rightOffset: 4, timeVisible: intra, minBarSpacing: 0.2,
    tickMarkFormatter: (t, k) => { const p = dp(t); return k === 0 ? String(p.y) : k === 1 ? `${p.m}월` : k === 2 ? `${p.d}일` : p.hm; } },
  // 휴대폰에서 차트 위를 위아래로 쓸면 화면이 스크롤되게 (좌우로 쓸면 차트 이동)
  handleScroll: { vertTouchDrag: false },
});
const UP = T.up, DOWN = T.down;
const candle = chart.addSeries(L.CandlestickSeries, { upColor: UP, downColor: DOWN, borderUpColor: UP, borderDownColor: DOWN,
  wickUpColor: UP, wickDownColor: DOWN, priceLineVisible: false });
candle.setData(B.t.map((t, i) => ({ time: t, open: B.o[i], high: B.h[i], low: B.l[i], close: B.c[i] })));

const maS = {};
for (const [n, color] of D.mas) {
  const s = chart.addSeries(L.LineSeries, { color, lineWidth: 1.3, priceLineVisible: false, lastValueVisible: false,
    crosshairMarkerVisible: false, visible: !off.has(n) });
  let sum = 0;
  s.setData(B.t.map((t, i) => { sum += B.c[i]; if (i >= n) sum -= B.c[i - n]; return i < n - 1 ? { time: t } : { time: t, value: sum / n }; }));
  maS[n] = s;
}
// 저장된 그림: 추세선·구간 등락률 선, 메모·등락률 표시
for (const ln of D.lines) {
  const s = chart.addSeries(L.LineSeries, { color: ln.color, lineWidth: ln.dash ? 1.5 : 2, lineStyle: ln.dash ? L.LineStyle.Dashed : L.LineStyle.Solid,
    priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false });
  s.setData(ln.pts.map(([time, value]) => ({ time, value })));
}
if (D.marks.length) L.createSeriesMarkers(candle, D.marks.map(m => ({ time: m.time, price: m.price, position: 'atPriceTop',
  shape: m.shape, color: m.color === 'ink' ? T.ink : m.color, text: m.text, size: m.shape === 'circle' ? 0.6 : 1 })));

let pane = 1;
if (B.v.some(v => v > 0)) {
  const vol = chart.addSeries(L.HistogramSeries, { priceFormat: { type: 'custom', formatter: fmtV }, priceLineVisible: false, lastValueVisible: false }, pane++);
  vol.setData(B.t.map((t, i) => ({ time: t, value: B.v[i], color: B.c[i] >= B.o[i] ? 'rgba(255,59,48,0.5)' : 'rgba(0,122,255,0.5)' })));
}
// RSI(14): 와일더 방식 (앱의 charting.rsi와 같은 계산)
const rsiPane = pane;
const rsi = chart.addSeries(L.LineSeries, { color: T.purple, lineWidth: 1.3, priceLineVisible: false, crosshairMarkerVisible: false,
  priceFormat: { type: 'custom', formatter: v => v.toFixed(0) },
  autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }, rsiPane);
{
  const a = 1 / 14; let g = 0, l = 0;
  rsi.setData(B.t.map((t, i) => {
    if (!i) return { time: t };
    const d = B.c[i] - B.c[i - 1], gu = Math.max(d, 0), lo = Math.max(-d, 0);
    if (i === 1) { g = gu; l = lo; } else { g += a * (gu - g); l += a * (lo - l); }
    return i < 14 ? { time: t } : { time: t, value: l === 0 ? 100 : 100 - 100 / (1 + g / l) };
  }));
}
for (const lv of [30, 70]) rsi.createPriceLine({ price: lv, color: T.gray, lineWidth: 1, lineStyle: L.LineStyle.Dotted, axisLabelVisible: false, title: '' });
const H = $('wrap').clientHeight || 600, P = chart.panes();
if (P.length === 3) { P[1].setHeight(Math.round(H * 0.14)); P[2].setHeight(Math.round(H * 0.17)); }
else if (P.length === 2) P[1].setHeight(Math.round(H * 0.2));

// 보여줄 기간
const last = B.t[N - 1];
if (D.days == null) chart.timeScale().fitContent();
else chart.timeScale().setVisibleRange({ from: Math.max(B.t[0], last - D.days * 86400), to: last });

// ── 등락률 재기(자): 시작점·끝점을 차례로 누르면 그 사이 등락률·가격 차이·기간을 보여줘요 ──
const R = { on: false, a: null, b: null, done: false };
const rgba = (hex, a) => { const n = parseInt(hex.slice(1), 16); return `rgba(${n >> 16},${n >> 8 & 255},${n & 255},${a})`; };
const sign = x => (x >= 0 ? '+' : '');
function rulerText() {
  const pct = (R.b.p / R.a.p - 1) * 100, diff = R.b.p - R.a.p;
  const cl = l => Math.max(0, Math.min(N - 1, Math.round(l)));
  const nb = Math.round(R.b.l) - Math.round(R.a.l), dd = Math.round(Math.abs(B.t[cl(R.b.l)] - B.t[cl(R.a.l)]) / 86400);
  return [`${sign(pct)}${pct.toFixed(2)}%  (${sign(diff)}${fmt.format(diff)})`, intra || !dd ? `${Math.abs(nb)}봉` : `${Math.abs(nb)}봉 · ${dd}일`, pct];
}
function drawRuler(target) {
  if (!R.a || !R.b) return;
  target.useMediaCoordinateSpace(({ context: c, mediaSize: m }) => {
    const ts = chart.timeScale(), x1 = ts.logicalToCoordinate(R.a.l), x2 = ts.logicalToCoordinate(R.b.l);
    const y1 = candle.priceToCoordinate(R.a.p), y2 = candle.priceToCoordinate(R.b.p);
    if ([x1, x2, y1, y2].some(v => v === null)) return;
    const [l1, l2, pct] = rulerText(), col = pct >= 0 ? UP : DOWN;
    const L0 = Math.min(x1, x2), T0 = Math.min(y1, y2), W = Math.abs(x2 - x1), Hh = Math.abs(y2 - y1);
    c.save();
    c.fillStyle = rgba(col, T.dark ? 0.22 : 0.13); c.fillRect(L0, T0, W, Hh);
    c.strokeStyle = col; c.lineWidth = 1.5;
    const arrow = (xa, ya, xb, yb) => { c.beginPath(); c.moveTo(xa, ya); c.lineTo(xb, yb); c.stroke();
      const g = Math.atan2(yb - ya, xb - xa), k = 6; if (Math.hypot(xb - xa, yb - ya) < 10) return;
      c.beginPath(); c.moveTo(xb, yb); c.lineTo(xb - k * Math.cos(g - 0.5), yb - k * Math.sin(g - 0.5));
      c.moveTo(xb, yb); c.lineTo(xb - k * Math.cos(g + 0.5), yb - k * Math.sin(g + 0.5)); c.stroke(); };
    const xm = (x1 + x2) / 2, ym = (y1 + y2) / 2;
    arrow(xm, y1, xm, y2); arrow(x1, ym, x2, ym);
    c.font = '600 12px -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",sans-serif';
    const w = Math.max(c.measureText(l1).width, c.measureText(l2).width) + 16, h = 38;
    let bx = Math.min(Math.max(xm - w / 2, 2), m.width - w - 2);
    let by = pct >= 0 ? T0 - h - 6 : T0 + Hh + 6;
    if (by < 2) by = T0 + Hh + 6; if (by + h > m.height - 2) by = Math.max(2, T0 - h - 6);
    c.fillStyle = col; c.beginPath(); c.roundRect ? c.roundRect(bx, by, w, h, 7) : c.rect(bx, by, w, h); c.fill();
    c.fillStyle = '#fff'; c.textAlign = 'center'; c.textBaseline = 'middle';
    c.fillText(l1, bx + w / 2, by + 12); c.font = '12px -apple-system,BlinkMacSystemFont,"Apple SD Gothic Neo",sans-serif'; c.fillText(l2, bx + w / 2, by + 27);
    c.restore();
  });
}
const rulerPrim = { req: null, attached(p) { this.req = p.requestUpdate; }, detached() { this.req = null; }, updateAllViews() {},
  paneViews() { return [{ zOrder: () => 'top', renderer: () => ({ draw: drawRuler }) }]; } };
candle.attachPrimitive(rulerPrim);
const redraw = () => rulerPrim.req && rulerPrim.req();
function hint() {
  $('rh').textContent = !R.on ? '' : !R.a ? '차트에서 시작점을 누르세요' : !R.done ? '끝점을 누르세요' : `${rulerText()[0]} · 다시 누르면 새로 재요`;
}
function rulerOff() { R.a = R.b = null; R.done = false; redraw(); hint(); }
$('ruler').style.border = `1px solid ${T.line}`;
$('ruler').addEventListener('click', () => { R.on = !R.on; $('ruler').setAttribute('aria-pressed', R.on); rulerOff(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') rulerOff(); });
const pointAt = p => { if (!p.point || (p.paneIndex !== undefined && p.paneIndex !== 0)) return null;
  const l = chart.timeScale().coordinateToLogical(p.point.x), pr = candle.coordinateToPrice(p.point.y);
  return l === null || pr === null || !(pr > 0) ? null : { l: Math.round(l), p: pr }; };
// 누르기는 직접 받아요 (차트 자체 클릭 알림은 0.5초 안에 다시 누르면 빠져요). 끌어서 옮긴 건 누르기로 치지 않아요.
let down = null;
$('chart').addEventListener('pointerdown', e => { down = { x: e.clientX, y: e.clientY }; }, true);
$('chart').addEventListener('pointerup', e => {
  if (!R.on || !down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 6) return;
  const r = $('chart').getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top;
  if (y > chart.panes()[0].getHeight() || x > r.width - chart.priceScale('right').width()) return;
  const q = pointAt({ point: { x, y }, paneIndex: 0 }); if (!q) return;
  if (!R.a || R.done) { R.a = q; R.b = { ...q }; R.done = false; } else { R.b = q; R.done = true; }
  redraw(); hint();
}, true);
chart.subscribeCrosshairMove(p => { if (R.on && R.a && !R.done) { const q = pointAt(p); if (q) { R.b = q; redraw(); hint(); } } });

// 위쪽 값 표시 (커서·손가락이 있는 봉, 없으면 마지막 봉)
const idx = new Map(B.t.map((t, i) => [t, i]));
const span = (k, v, color) => { const s = document.createElement('span'); if (k) { const e = document.createElement('span'); e.className = 'k'; e.textContent = k; s.appendChild(e); }
  const x = document.createElement('span'); x.textContent = v; if (color) x.style.color = color; s.appendChild(x); return s; };
function legend(i) {
  const ch = i > 0 ? (B.c[i] / B.c[i - 1] - 1) * 100 : 0;
  const parts = [span('', dLabel(B.t[i])), span('시', fmt.format(B.o[i])), span('고', fmt.format(B.h[i])), span('저', fmt.format(B.l[i])),
    span('종', `${fmt.format(B.c[i])} ${ch >= 0 ? '+' : ''}${ch.toFixed(2)}%`, ch >= 0 ? UP : DOWN)];
  if (B.v[i] > 0) parts.push(span('거래량', fmtV(B.v[i])));
  $('ohlc').replaceChildren(...parts);
  for (const [n] of D.mas) {
    const p = maS[n].dataByIndex(i), b = $('ma-' + n);
    b.lastChild.textContent = `${n}일 ${p && p.value !== undefined ? fmt.format(p.value) : '–'}`;
  }
}
$('ma').replaceChildren(...D.mas.map(([n, color]) => {
  const b = document.createElement('button'); b.id = 'ma-' + n; b.type = 'button';
  b.style.color = color; b.style.border = `1px solid ${T.line}`; b.setAttribute('aria-pressed', !off.has(n)); b.title = '눌러서 켜고 끄기';
  const i = document.createElement('i'); i.style.background = color; b.append(i, document.createElement('span'));
  b.addEventListener('click', () => { off.has(n) ? off.delete(n) : off.add(n); maS[n].applyOptions({ visible: !off.has(n) });
    b.setAttribute('aria-pressed', !off.has(n)); try { localStorage.setItem(KEY, JSON.stringify([...off])); } catch (e) {} });
  return b;
}));
chart.subscribeCrosshairMove(p => legend(p.time !== undefined && idx.has(p.time) ? idx.get(p.time) : N - 1));
legend(N - 1);
}
}
</script></body></html>"""
