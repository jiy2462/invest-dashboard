"""카드 포인트 추정: 지출관리에 쌓인 신한카드 결제 내역에 Hi-Point 적립 규칙을 적용한다.

규칙(사용자 설명 2026-12-24 + 신한카드 Hi-Point 상품 안내):
- 기본 2%, 특별 적립처 5%(CJ온스타일·롯데마트·롯데백화점·이마트·트레이더스·현대백화점·홈플러스와
  'URS 해외사용신판'이 붙은 해외 결제). 둘은 겹치지 않는다.
  슈퍼(이마트에브리데이·홈플러스익스프레스·롯데슈퍼)·온라인몰·문화센터는 기본 적립이다.
- 주유는 월 2회(합쳐서 20만원)까지 리터당 60원. 알림에 리터 수가 없어 카드사 식대로 `금액 × 60 ÷ 기준 휘발유가`.
  넘는 주유는 기본 적립이다.
- 지방세·수도요금은 적립이 없다. 후불교통비는 Hi-Point가 아닌 카드(059)의 것이라 뺀다(알림에 카드 번호가 없음).
- 매월 1일~말일, 모두 합쳐 5만 포인트까지. 가족카드도 한도를 함께 쓴다.
설정과 가맹점별로 고친 구분은 app_settings 한 줄(key=card_points)에 저장한다.
"""
from __future__ import annotations

import math
import re
import unicodedata

import pandas as pd

from lib.db import get_client

KEY = "card_points"
CARD = "shinhan"
CAP = 50_000                # 월 적립 한도(포인트)
FUEL_PER_LITER = 60
FUEL_TIMES = 2              # 월 리터당 적립 횟수
FUEL_MAX = 200_000          # 월 리터당 적립 주유 금액
FULL_RATE_SPEND = 1_500_000     # 지난달 이만큼 써야 2%·5%
CATS = {"base": "기본", "special": "특별", "fuel": "주유", "none": "적립 제외"}
# skip_cards: Hi-Point가 아닌 카드 번호(사용자 확인 2026-12-24)
# fuel_price: 전국 평균 휘발유가(오피넷 2026년 12월 셋째 주 1,833.5원)
DEFAULTS = {"base": 2.0, "special": 5.0, "fuel_price": 1830, "skip_cards": ["059"], "merchants": {}}

# 가맹점 이름의 '맨 앞'만 본다: '롯데리아 홈플러스강남'처럼 마트 안에 든 다른 가게는 특별 적립이 아니다.
_SPECIAL = re.compile(r"(롯데쇼핑|롯데백화점|롯데마트|현대백화점|한무쇼핑|이마트|트레이더스|홈플러스"
                      r"|(CJ|씨제이)(온스타일|오쇼핑|ENM|이엔엠|몰|MALL))")
_OVERSEAS = re.compile(r"URS해외|해외사용신판")      # 이름 어디에 붙어 있어도 특별 적립
_NOT_SPECIAL = re.compile(r"이마트24|에브리데이|익스프레스|슈퍼|문화센터|온라인|(이마트|롯데마트|홈플러스)몰")
_FUEL = re.compile(r"주유소|S-?OIL|에쓰오일|오일뱅크")
_NONE = re.compile(r"지방세|수도요금|상수도|이택스|위택스|후불교통|^서울시(?!설)")
_REJECTED = re.compile(r"승인\s*거절|거절\s*사유")     # 결제되지 않은 알림
_CARD_NO = re.compile(r"신한\s*카드\s*\(\s*(\d{3,4})\s*\)")


def load() -> dict:
    rows = get_client().table("app_settings").select("*").eq("key", KEY).execute().data or []
    return {**DEFAULTS, **((rows[0]["value"] if rows else None) or {})}


def save(cfg: dict) -> None:
    get_client().table("app_settings").upsert({"key": KEY, "value": cfg}, on_conflict="key").execute()


def norm(merchant) -> str:
    """가맹점 이름 비교용: 회사 표시와 공백을 뺀 대문자."""
    s = unicodedata.normalize("NFC", merchant) if isinstance(merchant, str) else ""
    return re.sub(r"\(주\)|\(유\)|㈜|주식회사|유한회사|\s", "", s).upper()


def classify(merchant, overrides: dict | None = None) -> str:
    n = norm(merchant)
    if n in (overrides or {}):
        return overrides[n]
    if _NONE.search(n):
        return "none"
    if _FUEL.search(n):
        return "fuel"
    if _OVERSEAS.search(n):
        return "special"
    if _SPECIAL.match(n) and not _NOT_SPECIAL.search(n):
        return "special"
    return "base"


def card_no(body) -> str:
    """알림 원문의 카드 번호. 자동납부·직접 입력처럼 번호가 없으면 빈 글자."""
    m = _CARD_NO.search(unicodedata.normalize("NFC", body)) if isinstance(body, str) else None
    return m.group(1) if m else ""


def _pts(amount: float, rate: float) -> int:
    """원 미만은 버린다. 취소(음수)는 준 만큼 뺀다. (1e-6: 소수 오차로 1포인트가 덜 나오는 것 방지)"""
    return int(math.copysign(math.floor(abs(amount) * rate + 1e-6), amount))


def rows_for(df: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """포인트를 계산할 신한카드 원화 결제·취소 줄(카드 번호 `no` 포함)."""
    if df.empty:
        return df.assign(no=[])
    d = df[(df["card"] == CARD) & df["kind"].notna() & df["amount"].notna() & df["when"].notna()
           & (df["currency"].fillna("KRW") == "KRW")].copy()
    d = d[~d["body"].map(lambda b: bool(_REJECTED.search(unicodedata.normalize("NFC", b or ""))))]
    d["no"] = d["body"].map(card_no)
    return d[~d["no"].isin(cfg["skip_cards"])]


def _drop_canceled_fuel(d: pd.DataFrame) -> set:
    """취소된 주유와 그 취소 줄. 주유소는 먼저 크게 승인하고 취소하는 일이 있어 횟수에서 뺀다."""
    gone: set = set()
    for i, r in d[d["amount"] < 0].iterrows():
        same = [j for j, p in d.iterrows() if j not in gone and p["amount"] == -r["amount"]
                and norm(p["merchant"]) == norm(r["merchant"])]
        if same:
            gone |= {i, same[-1]}
    return gone


def estimate(df: pd.DataFrame, month: str, cfg: dict) -> dict:
    """month('2026-12') 한 달의 예상 포인트.

    rows: 줄마다 구분(cat)·포인트(points), total: 한도를 적용한 합, raw: 한도 전 합,
    by: 구분별 {amount, points}, fuel_used: 리터당 적립을 받은 횟수, daily: 날짜별 누적(한도 적용),
    prev_spend: 지난달 이용액
    """
    d = rows_for(df, cfg)
    ym = d["when"].map(lambda w: w.strftime("%Y-%m")) if not d.empty else pd.Series(dtype=str)
    prev = str(pd.Period(month, "M") - 1)
    prev_spend = float(d.loc[ym == prev, "amount"].sum()) if not d.empty else 0.0
    if not d.empty:
        d = d[ym == month].sort_values(["when", "id"], kind="stable")
    d = d.assign(cat=[classify(m, cfg["merchants"]) for m in d["merchant"]] if not d.empty else [])

    fuel = d[d["cat"] == "fuel"]
    gone = _drop_canceled_fuel(fuel)
    base, special = cfg["base"] / 100, cfg["special"] / 100
    used, used_amt, points = 0, 0.0, []
    for i, r in d.iterrows():
        a = float(r["amount"])
        if r["cat"] == "none" or i in gone:
            points.append(0)
        elif r["cat"] == "special":
            points.append(_pts(a, special))
        elif r["cat"] == "fuel" and (a < 0 or (used < FUEL_TIMES and used_amt < FUEL_MAX)):
            if a > 0:
                a = min(a, FUEL_MAX - used_amt)
                used, used_amt = used + 1, used_amt + a
            points.append(_pts(a, FUEL_PER_LITER / cfg["fuel_price"]))
        else:
            points.append(_pts(a, base))
    d = d.assign(points=points)
    raw = int(sum(points))
    by = {c: {"amount": float(d.loc[d["cat"] == c, "amount"].sum()), "points": int(d.loc[d["cat"] == c, "points"].sum())}
          for c in CATS}
    daily = d.groupby(d["when"].map(lambda w: w.date()))["points"].sum().cumsum().clip(0, CAP) \
        if not d.empty else pd.Series(dtype=float)
    return {"rows": d, "total": max(0, min(raw, CAP)), "raw": raw, "by": by, "fuel_used": used, "daily": daily,
            "prev_spend": prev_spend}
