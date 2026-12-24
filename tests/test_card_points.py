"""카드 포인트 추정 규칙과 화면 (네트워크 불필요)."""
from datetime import datetime

import pandas as pd
import pytest

from lib import card_points as cp
from lib import spending as sp
from tests import fakes
from tests.test_pages import run
from tests.test_spending import _alert


def _df(*rows):
    """(일, 거래처, 금액[, 카드 번호]) → sp.load()와 같은 모양의 표. 일이 (월, 일)이면 그 달."""
    out = []
    for i, (day, merchant, amount, *no) in enumerate(rows):
        mo, d = day if isinstance(day, tuple) else (12, day)
        out.append({"id": i + 1, "card": "shinhan", "kind": "cancel" if amount < 0 else "pay", "merchant": merchant,
                    "amount": float(amount), "currency": "KRW", "when": datetime(2026, mo, d, 12, tzinfo=sp.KST),
                    "body": f"[신한카드({no[0] if no else '9380'})승인] 홍*동"})
    return pd.DataFrame(out)


def _est(df, **cfg):
    return cp.estimate(df, "2026-12", {**cp.DEFAULTS, **cfg})


@pytest.mark.parametrize("merchant, cat", [
    ("홈플러스 강남점", "special"), ("(주)이마트 성수점", "special"), ("롯데쇼핑주식회사 본", "special"),
    ("한무쇼핑(주)무역센터", "special"), ("씨제이온스타일", "special"), ("롯데마트 서울역점", "special"),
    ("트레이더스 홀세일클", "special"), ("URS 해외사용신판", "special"), ("AMAZON URS 해외사용신판", "special"),
    # 마트 안의 다른 가게·편의점·슈퍼·아울렛은 특별 적립이 아니다
    ("롯데리아 홈플러스강", "base"), ("(주)액세서리 홈플러스 강", "base"), ("이마트24 강남점", "base"),
    ("홈플러스익스프레스 역삼", "base"), ("이마트에브리데이", "base"), ("현대아울렛 스페이스", "base"),
    ("(주)호텔롯데 롯데월", "base"), ("쿠팡", "base"), (None, "base"),
    ("행복주유소", "fuel"), ("서울시 카카오페이2", "none"), ("서울시설공단", "base"),
    ("기준, 10월 후불교통비(버스/지하철등) 입니다.", "none"),
])
def test_classify(merchant, cat):
    assert cp.classify(merchant) == cat


def test_rates_cancel_and_other_months():
    e = _est(_df((1, "쿠팡", 10_050), (2, "홈플러스 강남점", 30_000), (3, "쿠팡", -5_000), (4, "서울시 카카오페이2", 78_820),
                 ((11, 30), "쿠팡", 1_000_000)))
    assert e["by"]["base"]["points"] == 201 - 100
    assert e["by"]["special"]["points"] == 1500 and e["by"]["none"]["points"] == 0
    assert e["total"] == 1601 and e["prev_spend"] == 1_000_000
    assert list(e["daily"]) == [201, 1701, 1601, 1601]


def test_fuel_twice_a_month_then_base():
    e = _est(_df((1, "행복주유소", 60_000), (2, "행복주유소", 150_000), (2, "행복주유소", -150_000),
                 (3, "행복주유소", 30_000), (9, "행복주유소", 50_000)), fuel_price=1800)
    assert list(e["rows"]["points"]) == [2000, 0, 0, 1000, 1000]     # 취소된 주유는 횟수에서 빠지고, 세 번째는 2%
    assert e["fuel_used"] == 2


def test_fuel_amount_limit():
    e = _est(_df((1, "행복주유소", 150_000), (2, "행복주유소", 90_000)), fuel_price=1800)
    assert list(e["rows"]["points"]) == [5000, 1666]                 # 두 번째는 20만원까지 남은 5만원만


def test_cap_overrides_and_cards():
    df = _df((1, "쿠팡", 3_000_000), (2, "동네가게", 100_000, "3123"))
    e = _est(df)
    assert (e["raw"], e["total"], e["daily"].iloc[-1]) == (62_000, cp.CAP, cp.CAP)
    assert _est(df, merchants={"동네가게": "special"})["raw"] == 65_000
    assert _est(df, skip_cards=["9380"])["raw"] == 2_000
    assert cp.DEFAULTS["skip_cards"] == ["059"]


def test_rejected_payment_is_not_counted():
    df = _df((1, "쿠팡", 10_000), (2, "놀이공원", 30_000))
    df.loc[1, "body"] = "[신한카드승인 거절] 홍*동(3123)\n- 거절금액: 30,000원(일시불)"
    assert _est(df)["raw"] == 200


def test_empty():
    e = cp.estimate(pd.DataFrame(columns=sp.COLUMNS), "2026-12", cp.DEFAULTS)
    assert e["total"] == 0 and e["rows"].empty


def test_points_card_on_page_and_save():
    now = datetime.now(sp.KST).isoformat()
    row = dict(kind="pay", spent_at=now, parse_version=sp.PARSER_VERSION)
    fakes.TABLES["card_expenses"] += [
        _alert(1, "shinhan", "[신한카드(9380)승인]", merchant="쿠팡", amount=100_000, **row),
        _alert(2, "shinhan", "[신한카드(3123)승인]", merchant="홈플러스 강남점", amount=20_000, **row),
        _alert(3, "hyundai", "현대카드", merchant="쿠팡", amount=900_000, **row)]
    at = run("spending")
    assert not at.exception
    assert "3,000P" in " ".join(m.value for m in at.markdown)         # 2,000 + 1,000, 현대카드는 빼고
    at.multiselect(key="sp-pt-cards").set_value(["9380"])
    at.number_input(key="sp-pt-fuel").set_value(1700)
    [b for b in at.button if b.label == "포인트 설정 저장"][0].click().run()
    assert not at.exception
    saved = fakes.TABLES["app_settings"][-1]["value"]
    assert saved["skip_cards"] == ["3123"] and saved["fuel_price"] == 1700
    assert "2,000P" in " ".join(m.value for m in at.markdown)
