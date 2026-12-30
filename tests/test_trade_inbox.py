"""알림 대기함: 알림 글 읽기 규칙과 화면 (네트워크 불필요)."""
from datetime import date, datetime

import pandas as pd

from lib import trade_inbox as ib
from tests import fakes
from tests.test_pages import run
from tests.test_portfolio import seed


def selected_tab(at) -> str:
    """화면에 처음 골라져 보일 탭 이름 (st.tabs의 default_tab_index)."""
    def walk(node):
        proto = getattr(node, "proto", None)
        if proto is not None and hasattr(proto, "tab_container") and proto.HasField("tab_container"):
            return proto.tab_container.default_tab_index
        for child in (node.children.values() if isinstance(getattr(node, "children", None), dict) else []):
            found = walk(child)
            if found is not None:
                return found
    return at.tabs[walk(at._tree)].label

ASSETS = pd.DataFrame([
    {"symbol": "360750.KS", "name": "TIGER 미국S&P500", "currency": "KRW"},
    {"symbol": "QQQM", "name": "Invesco NASDAQ 100 ETF", "currency": "USD"},
    {"symbol": "SGOV", "name": "iShares 0-3 Month Treasury Bond ETF", "currency": "USD"},
    {"symbol": "BTC-KRW", "name": "비트코인", "currency": "KRW"},
    {"symbol": "MANUAL:KRX 금현물", "name": "KRX 금현물", "currency": "KRW"},
])
GOT = datetime(2026, 11, 7, 10, 30, tzinfo=ib.KST)


def test_parse_korean_buy():
    g = ib.parse("한국투자증권", "[체결안내] TIGER 미국S&P500 매수 체결\n체결수량: 3주\n체결단가: 21,350원", "kis", ASSETS, GOT)
    assert (g["side"], g["symbol"], g["quantity"], g["price"], g["currency"]) == ("buy", "360750.KS", 3, 21350, "KRW")
    assert g["trade_date"] == date(2026, 11, 7)


def test_parse_us_sell_by_ticker_and_date():
    g = ib.parse("메리츠증권", "2026.11.06 QQQM 매도 체결 수량 2 가격 $245.10 수수료 0.12", "meritz", ASSETS, GOT)
    assert (g["side"], g["symbol"], g["quantity"], g["price"], g["fee"], g["currency"]) == \
        ("sell", "QQQM", 2, 245.10, 0.12, "USD")
    assert g["trade_date"] == date(2026, 11, 6)


def test_parse_dividend_and_upbit_coin():
    g = ib.parse("메리츠증권", "SGOV 배당금 입금 안내 11/5 입금액 USD 12.34", "meritz", ASSETS, GOT)
    assert (g["side"], g["symbol"], g["quantity"], g["price"]) == ("dividend", "SGOV", 0, 12.34)
    assert g["trade_date"] == date(2026, 11, 5)
    u = ib.parse("업비트", "BTC 매수 주문이 체결되었어요. 0.0012 BTC 평균가 152,000,000원", "upbit", ASSETS, GOT)
    assert (u["side"], u["symbol"], u["quantity"], u["price"]) == ("buy", "BTC-KRW", 0.0012, 152000000)


def test_parse_unknown_leaves_blanks():
    g = ib.parse("카카오톡", "오늘 저녁 뭐 먹어?", "other", ASSETS, GOT)
    assert g["side"] is None and g["symbol"] is None and g["price"] is None


def test_account_for_source():
    acc = pd.DataFrame([{"id": 1, "name": "ISA", "broker": "한국투자증권"}, {"id": 4, "name": "업비트", "broker": "업비트"},
                        {"id": 3, "name": "NH 금현물", "broker": "NH투자증권"}])
    assert ib.account_for("upbit", acc) == 4
    assert ib.account_for("kis", acc) == 1
    assert ib.account_for("nh", acc) == 3
    assert ib.account_for("other", acc) is None


def test_account_for_remembers_last_account_of_symbol():
    acc = pd.DataFrame([{"id": 1, "name": "ISA", "broker": "한국투자증권"},
                        {"id": 2, "name": "메리츠 미국", "broker": "메리츠증권"},
                        {"id": 6, "name": "연금저축 1(세액공제용)", "broker": "한국투자증권"}])
    hist = pd.DataFrame([
        {"id": 10, "trade_date": date(2026, 12, 10), "account_id": 1, "symbol": "379810.KS"},
        {"id": 12, "trade_date": date(2026, 12, 11), "account_id": 6, "symbol": "379810.KS"},
        {"id": 11, "trade_date": date(2026, 12, 11), "account_id": 1, "symbol": "379810.KS"},
        {"id": 13, "trade_date": date(2026, 12, 12), "account_id": 2, "symbol": "379810.KS"},  # 다른 회사 계좌
        {"id": 14, "trade_date": date(2026, 12, 9), "account_id": 1, "symbol": "360750.KS"},
    ])
    # 한국투자증권 알림 → 한투 계좌 중 이 종목을 마지막으로 저장한 계좌 (날짜가 같으면 나중에 넣은 것)
    assert ib.account_for("kis", acc, hist, "379810.KS") == 6
    assert ib.account_for("kis", acc, hist, "360750.KS") == 1
    # 기록 없는 종목, 종목 모름 → 회사의 첫 계좌
    assert ib.account_for("kis", acc, hist, "069500.KS") == 1
    assert ib.account_for("kis", acc, hist, None) == 1
    # 메리츠 알림인데 메리츠 계좌 기록이 있으면 그 계좌, 회사를 모르면 마지막 계좌
    assert ib.account_for("meritz", acc, hist, "379810.KS") == 2
    assert ib.account_for("other", acc, hist, "379810.KS") == 2
    assert ib.account_for("other", acc, hist, "069500.KS") is None


def test_inbox_tab_saves_and_ignores():
    seed()
    fakes.TABLES["trade_inbox"] += [
        {"id": 1, "received_at": "2026-11-07T01:30:00+00:00", "source": "meritz", "title": "메리츠증권",
         "body": "SPYM 매수 체결 수량 4주 단가 $88.25", "status": "pending", "transaction_id": None, "handled_at": None},
        {"id": 2, "received_at": "2026-11-07T01:31:00+00:00", "source": "other", "title": "광고",
         "body": "이벤트 안내", "status": "pending", "transaction_id": None, "handled_at": None},
    ]
    at = run("portfolio")
    assert not at.exception
    assert "알림 대기함 2" in [t.label for t in at.tabs]
    assert at.selectbox(key="ib1-symbol").value == "SPYM"
    assert at.selectbox(key="ib1-account-SPYM").value == 2
    assert at.number_input(key="ib1-qty").value == 4
    assert at.number_input(key="ib1-price").value == 88.25
    assert at.button(key="ib2-save").disabled           # 종목·값을 못 읽은 알림은 바로 못 넣는다
    assert selected_tab(at) == "보유 현황"
    at.button(key="ib1-save").click().run()
    assert not at.exception
    assert selected_tab(at) == "알림 대기함 1"     # 건수가 바뀌어도 대기함 탭에 그대로 머문다
    t = fakes.TABLES["transactions"][-1]
    assert (t["symbol"], t["side"], t["quantity"], t["price"], t["account_id"], t["memo"]) == \
        ("SPYM", "buy", 4, 88.25, 2, "알림 자동 입력")
    first = next(r for r in fakes.TABLES["trade_inbox"] if r["id"] == 1)
    assert first["status"] == "done" and first["transaction_id"] == t["id"]

    at.button(key="ib2-ignore").click().run()
    assert not at.exception
    assert next(r for r in fakes.TABLES["trade_inbox"] if r["id"] == 2)["status"] == "ignored"
    assert "알림 대기함" in [t.label for t in at.tabs]
    assert selected_tab(at) == "알림 대기함"
    at.button(key="ib-restore-btn").click().run()
    assert selected_tab(at) == "알림 대기함 1"
    assert next(r for r in fakes.TABLES["trade_inbox"] if r["id"] == 2)["status"] == "pending"
    assert at.selectbox(key="ib2-symbol").value is None  # 못 읽은 종목은 비워 둔다


def test_inbox_defaults_to_last_account_of_symbol():
    seed()
    fakes.TABLES["accounts"].append({"id": 8, "name": "한투 ISA", "broker": "한국투자증권", "currency": "KRW"})
    fakes.TABLES["accounts"].append({"id": 9, "name": "연금저축 1", "broker": "한국투자증권", "currency": "KRW"})
    fakes.TABLES["transactions"].append({"id": 990, "trade_date": "2026-11-01", "account_id": 9, "symbol": "SPYM",
                                         "side": "buy", "quantity": 1, "price": 80, "currency": "USD", "fee": 0,
                                         "fx_rate": 1400, "memo": None})
    fakes.TABLES["trade_inbox"] += [
        {"id": 7, "received_at": "2026-11-07T01:30:00+00:00", "source": "kis", "title": "한국투자증권",
         "body": "SPYM 매수 체결 수량 2주 단가 $88.25", "status": "pending", "transaction_id": None, "handled_at": None},
    ]
    at = run("portfolio")
    assert not at.exception
    assert at.selectbox(key="ib7-account-SPYM").value == 9


def test_auto_filtered_label_and_restore():
    seed()
    fakes.TABLES["trade_inbox"] += [
        {"id": 5, "received_at": "2026-11-10T15:18:55+00:00", "source": "meritz", "title": None,
         "body": "메리츠증권\n[알림] SGOV 3주 처리 완료", "status": "ignored", "transaction_id": None,
         "handled_at": "2026-11-10T15:18:55+00:00", "raw": {"body": "x", "skip_reason": "체결·배당 말을 못 찾음"}},
    ]
    assert ib.status_label("ignored", {"skip_reason": "x"}) == "자동 거름"
    assert ib.status_label("ignored", {"body": "x"}) == "무시함"
    at = run("portfolio")
    assert not at.exception
    table = next(d.value for d in at.dataframe if "상태" in d.value.columns)
    assert list(table["상태"]) == ["자동 거름"]
    at.button(key="ib-restore-btn").click().run()
    assert next(r for r in fakes.TABLES["trade_inbox"] if r["id"] == 5)["status"] == "pending"


def test_parse_real_meritz_overseas_fill():
    # 2026-11-10 실제 메리츠증권 카톡 알림 형식 (주문수량보다 체결수량을 쓴다)
    body = ("메리츠증권\n[메리츠증권] 해외주식 주문체결 안내\n\n계좌명 : 장*영\n계좌번호 : 3030**93-01\n"
            "종목명 : ISHARES 0-3M TREASURY BOND(SGOV)\n매매구분 : 매도\n체결단가 : USD 100.5100\n"
            "주문수량 : 5주\n체결수량 : 3주\n체결금액 : USD 301.53\n체결일자 : 11/10")
    g = ib.parse(None, body, "meritz", ASSETS, datetime(2026, 11, 11, 0, 18, tzinfo=ib.KST))
    assert (g["side"], g["symbol"], g["quantity"], g["price"], g["currency"], g["trade_date"]) == \
        ("sell", "SGOV", 3, 100.51, "USD", date(2026, 11, 10))


def test_parse_decomposed_hangul_from_shortcut():
    """아이폰 단축어가 한글을 자모로 쪼개(NFD) 보낸 실제 메리츠 알림(2026-11-11)도 읽는다."""
    import unicodedata
    text = ("메리츠증권\n[메리츠증권] 해외주식 주문체결 안내\n\n종목명 : ISHARES 0-3M TREASURY BOND(SGOV)\n"
            "매매구분 : 매도\n체결단가 : USD 100.5200\n주문수량 : 1주\n체결수량 : 1주\n체결금액 : USD 100.52\n체결일자 : 11/11")
    nfd = unicodedata.normalize("NFD", text)
    assert nfd != text
    g = ib.parse(None, nfd, "meritz", ASSETS, datetime(2026, 11, 12, 1, 34, tzinfo=ib.KST))
    assert (g["side"], g["symbol"], g["quantity"], g["price"], g["currency"]) == ("sell", "SGOV", 1, 100.52, "USD")
    assert g["trade_date"] == date(2026, 11, 11)


def test_parse_nh_gold_alias():
    """NH 금현물 체결 알림의 '금 99.99K'·'M04020000'은 등록한 'KRX 금현물'로 잡는다 (줄바꿈 없이 와도)."""
    multi = ("NH투자증권\n[NH투자증권] 매수 주문체결 알림\n\n종 목 명 : 금 99.99K\n종목코드 : M04020000   \n"
             "체결종류 : 매수 전량체결\n체결수량 : 1g\n체결단가 : 174,350원\n주문번호 : 0003297534")
    one_line = ("NH투자증권 [NH투자증권] 매수 주문체결 알림  종 목 명 : 금 99.99K 종목코드 : M04020000  "
                "체결종류 : 매수 전량체결 체결수량 : 1g 체결단가 : 168,310원 주문번호 : 0003371511")
    for body, price in ((multi, 174350), (one_line, 168310)):
        g = ib.parse(None, body, "nh", ASSETS, GOT)
        assert (g["side"], g["symbol"], g["quantity"], g["price"], g["currency"]) == \
            ("buy", "MANUAL:KRX 금현물", 1, price, "KRW")
    # 금현물을 등록하지 않았으면 없는 종목을 만들어 넣지 않는다.
    assert ib.parse(None, multi, "nh", ASSETS[ASSETS["symbol"] != "MANUAL:KRX 금현물"], GOT)["symbol"] is None


def test_account_no_reads_masked_number():
    body = ("\n한국투자증권\n[한국투자증권 체결안내]15:30\n*계좌번호:43****26-22\n*계좌명:홍길동\n"
            "*매매구분:현금매수체결\n*종목명:KODEX 미국나스닥100(379810)\n*체결수량:16주")
    assert ib.account_no(None, body) == "43****26-22"
    assert ib.account_no(None, "계좌번호 : 123-45-678901") == "123-45-678901"
    assert ib.account_no("카카오톡", "오늘 저녁 뭐 먹어?") is None


def test_account_for_prefers_known_account_number():
    acc = pd.DataFrame([{"id": 1, "name": "ISA", "broker": "한국투자증권"},
                        {"id": 6, "name": "연금저축 1(세액공제용)", "broker": "한국투자증권"},
                        {"id": 7, "name": "연금저축 비과세", "broker": "한국투자증권"}])
    hist = pd.DataFrame([{"id": 12, "trade_date": date(2026, 12, 11), "account_id": 6, "symbol": "379810.KS"}])
    nums = {"43****26-22": 7, "64****95-22": 6, "11****11-01": 99}
    # 같은 종목을 연금저축 1에서 샀어도, 알림 계좌번호가 비과세 계좌면 비과세 계좌
    assert ib.account_for("kis", acc, hist, "379810.KS", "43****26-22", nums) == 7
    # 모르는 번호 → 예전 규칙(이 종목을 마지막으로 저장한 계좌)
    assert ib.account_for("kis", acc, hist, "379810.KS", "99****99-01", nums) == 6
    # 지운 계좌를 가리키는 번호는 무시
    assert ib.account_for("kis", acc, hist, "379810.KS", "11****11-01", nums) == 6
    assert ib.account_for("kis", acc, hist, "379810.KS", None, nums) == 6


def test_learn_number_saves_only_changes(monkeypatch):
    from lib import portfolio as pf
    saved = []
    monkeypatch.setattr(pf, "set_setting", lambda k, v: saved.append((k, v)))
    nums = ib.learn_number({"43****26-22": 7}, "43****26-22", 7)
    assert saved == [] and nums == {"43****26-22": 7}
    nums = ib.learn_number(nums, "64****95-22", 6)
    assert saved == [(ib.NUMBERS_KEY, {"43****26-22": 7, "64****95-22": 6})]
    assert ib.learn_number(nums, None, 6) == nums and len(saved) == 1


SPYM_SELL = ("메리츠증권\n[메리츠증권] 해외주식 주문체결 안내\n\n계좌번호 : 11****11-01\n"
             "종목명 : SS SPDR PORTFOLIO S&P 500(SPYM)\n매매구분 : 매도\n체결단가 : USD 80.0000\n"
             "주문수량 : 12주\n체결수량 : 12주\n체결금액 : USD 960.00\n체결일자 : 12/28")
WITH_INDEX = pd.concat([ASSETS, pd.DataFrame([
    {"symbol": "^GSPC", "name": "S&P 500", "currency": "USD"},
    {"symbol": "SPYM", "name": "SPDR Portfolio S&P 500 ETF", "currency": "USD"},
    {"symbol": "0025N0.KS", "name": "TIGER TDF2045 Qualifying", "currency": "KRW"},
])], ignore_index=True)


def test_parse_prefers_ticker_over_index_name():
    """실제 메리츠 알림 형식(값은 바꿈): 관심종목의 지수 'S&P 500'(^GSPC)이 아니라 괄호 안 티커 SPYM으로 잡는다."""
    g = ib.parse(None, SPYM_SELL, "meritz", WITH_INDEX, datetime(2026, 12, 29, 6, 0, tzinfo=ib.KST))
    assert (g["side"], g["symbol"], g["quantity"], g["price"]) == ("sell", "SPYM", 12, 80)
    div = "[메리츠증권] 해외주식 분배금 입금 안내\n종목명 : SS SPDR PORTFOLIO S&P 500 (SPYM)\n세후금액 : USD 5.00"
    assert ib.parse(None, div, "meritz", WITH_INDEX, GOT)["symbol"] == "SPYM"
    assert ib.match_symbol(SPYM_SELL.replace("\n", " "), WITH_INDEX) == "SPYM"      # 줄바꿈 없이 와도
    assert ib.match_symbol("*종목명:TIGER TDF2045 적격(0025N0)\n*체결수량:81주", WITH_INDEX) == "0025N0.KS"


def test_unregistered_code_is_left_blank_and_index_never_matches():
    no_spym = WITH_INDEX[WITH_INDEX["symbol"] != "SPYM"]
    assert ib.match_symbol(SPYM_SELL, no_spym) is None
    assert ib.match_symbol("S&P 500 매수 체결", no_spym) is None
    assert ib.match_symbol("*종목명:TIGER 미국S&P500 다른ETF(999999)\n*체결수량:1주", WITH_INDEX) is None
    # 괄호가 코드가 아니면(환헤지·합성) 예전처럼 이름으로 찾는다
    assert ib.match_symbol("* 종목명 : TIGER 미국S&P500(H)\n* 입금액 : 100원", WITH_INDEX) == "360750.KS"


def test_inbox_warns_when_selling_more_than_held():
    seed()
    fakes.TABLES["trade_inbox"] += [
        {"id": 1, "received_at": "2026-12-28T21:00:00+00:00", "source": "meritz", "title": None, "body": SPYM_SELL,
         "status": "pending", "transaction_id": None, "handled_at": None}]
    at = run("portfolio")
    assert not at.exception
    assert any("보유 기록(10)보다 많이" in w.value for w in at.warning)
