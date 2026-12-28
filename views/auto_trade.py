import pandas as pd
import streamlit as st

from lib import auto_trade as at
from lib import symbols, ui

st.title("자동매매")
st.html("""
<style>
@media (max-width: 640px) {
  .st-key-card-at-status [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 0.5rem !important; }
  .st-key-card-at-status [data-testid="stColumn"] { flex: 1 1 0 !important; min-width: 0 !important; }
  .st-key-card-at-status .ios-value { font-size: 1.05rem; }
  .st-key-card-at-status .ios-delta { font-size: 0.72rem; }
}
</style>
""")
st.caption("날짜·계좌·종목·수량을 예약해 두면 그날 종가 단일가(15:21에 주문) 또는 시가 단일가(08:40에 주문)에 "
           "넉넉한 지정가로 주문해서 종가(시가)로 체결되게 해요. 장이 끝나면 체결을 확인하고 남은 수량은 취소해요.")

try:
    cfg = at.load_settings()
    orders = at.load_orders()
except Exception:
    st.error("자동매매 표를 읽지 못했어요. Supabase에 `supabase/008_auto_orders.sql`이 적용됐는지 확인해 주세요.")
    st.stop()

now = at.now_kst()
today = now.date()
pending = orders[orders["status"] == "pending"] if not orders.empty else orders


def acct_label(a) -> str:
    return at.ACCOUNTS.get(a, {}).get("label", a)


def unit(a) -> str:
    return at.ACCOUNTS.get(a, {}).get("unit", "")


def num_txt(col: pd.Series) -> list[str]:
    """숫자는 천 단위 쉼표, 비어 있으면 빈칸(표에 None이 보이지 않게)."""
    vals = pd.to_numeric(col, errors="coerce")
    return ["" if pd.isna(v) else f"{v:,.0f}" for v in vals]


# ── 상태 ──────────────────────────────────────────────────
mode = at.mode_label(cfg)
with ui.card("at-status"):
    c1, c2, c3 = st.columns(3)
    c1.markdown(ui.stat("실행 방식", mode,
                        {"꺼짐": "예약만 쌓여요", "모의 실행": "주문 안 보냄",
                         "실제 주문": "증권사로 주문"}[mode],
                        color={"꺼짐": ui.GRAY, "모의 실행": ui.INDIGO, "실제 주문": ui.RED}[mode]),
                unsafe_allow_html=True)
    n_today = int((pending["trade_date"] == today).sum()) if not pending.empty else 0
    c2.markdown(ui.stat("오늘 예약", f"{n_today}건", f"전체 대기 {len(pending)}건"), unsafe_allow_html=True)
    nxt = at.next_run(orders, now)
    when_txt, _, cnt_txt = nxt.partition(" · ")
    c3.markdown(ui.stat("다음 실행", when_txt, cnt_txt), unsafe_allow_html=True)
    if mode == "꺼짐":
        st.caption("지금은 꺼져 있어서 예약 시각이 돼도 주문하지 않아요(‘건너뜀’으로 남아요). 아래 ‘설정’에서 켤 수 있어요.")

# 오늘 주문이 나가지 않은 예약이 있으면 맨 위에 알린다(예정된 주문 목록에서는 사라지므로)
if not orders.empty:
    missed = orders[(orders["trade_date"] == today) & (orders["status"] == "failed")]
    if not missed.empty:
        lines = "\n".join(f"- {acct_label(r.account)} · {r.name or r.symbol} {int(r.qty)}{unit(r.account)} "
                          f"{'매수' if r.side == 'buy' else '매도'}: {r.message or '이유 없음'}"
                          for r in missed.itertuples())
        st.error(f"오늘 예약 {len(missed)}건이 주문되지 않았어요.\n\n{lines}", icon=":material/error:")

# ── 예약 추가 ─────────────────────────────────────────────
st.subheader("예약 추가")
with ui.card("at-new"):
    r1 = st.columns([1, 1, 1.2])
    d = r1[0].date_input("날짜", at.default_date(now), min_value=today, key="at-date")
    account = r1[1].selectbox("계좌", list(at.ACCOUNTS), format_func=acct_label, key="at-account")
    session = r1[2].segmented_control("시점", list(at.SESSIONS), format_func=at.SESSIONS.get, default="close",
                                      key="at-session") or "close"

    if account == "nh_gold":
        symbol, name = at.GOLD_SYMBOL, at.GOLD_NAME
        st.markdown(f"종목: **{at.GOLD_NAME}** · `{at.GOLD_SYMBOL}` (1g 단위)")
    else:
        q = st.text_input("종목 검색", placeholder="이름 또는 6자리 코드 (예: TIGER 미국S&P500, 360750)", key="at-q")
        if q.strip():
            found = [r for r in symbols.search(q, limit=20) if str(r["symbol"]).endswith((".KS", ".KQ"))]
            if q.strip().isdigit() and len(q.strip()) == 6 and not any(at.code_of(r["symbol"]) == q.strip() for r in found):
                found.insert(0, {"symbol": q.strip(), "name": q.strip()})
        else:
            found = at.holding_options()
        if found:
            pick = st.selectbox("종목", range(len(found)), key="at-pick",
                                format_func=lambda i: f"{found[i]['name']} · {at.code_of(found[i]['symbol'])}")
            symbol, name = found[pick]["symbol"], found[pick]["name"]
            if not q.strip():
                st.caption("포트폴리오에 있는 국내 종목이에요. 다른 종목은 위에서 검색해 주세요.")
        else:
            symbol, name = "", ""
            st.caption("검색 결과가 없어요. ETF는 이름이 안 나오면 6자리 코드를 그대로 넣어 주세요.")

    r2 = st.columns([1.2, 1, 1.6])
    side = r2[0].segmented_control("구분", ["buy", "sell"], format_func={"buy": "매수", "sell": "매도"}.get,
                                   default="buy", key="at-side") or "buy"
    qty = r2[1].number_input(f"수량 ({unit(account)})", min_value=1, step=1, value=1, key="at-qty")
    memo = r2[2].text_input("메모 (선택)", key="at-memo")

    if st.button("예약하기", type="primary", icon=":material/event_available:", key="at-add"):
        err = at.validate(d, account, symbol, side, qty, session, now)
        if not err and side == "buy":
            err = at.over_limit(cfg, side, qty, at.estimate_price(account, symbol))
        if err:
            st.warning(err)
        else:
            at.add_order(d, account, symbol, name, side, qty, session, memo)
            st.toast(f"{d:%m/%d} {at.SESSIONS[session].split(' ')[0]} · {name} {int(qty)}{unit(account)} "
                     f"{'매수' if side == 'buy' else '매도'} 예약했어요.")
            st.rerun()

# ── 예정된 주문 ───────────────────────────────────────────
st.subheader("예정된 주문")
if pending.empty:
    st.info("대기 중인 예약이 없어요.")
else:
    with ui.card("at-pending"):
        for r in pending.sort_values(["trade_date", "session", "id"]).itertuples():
            c = st.columns([1.3, 3.2, 1])
            when = "오늘" if r.trade_date == today else f"{r.trade_date:%m/%d}({'월화수목금토일'[r.trade_date.weekday()]})"
            c[0].markdown(f"**{when}** {at.SESSIONS[r.session].split(' ')[0]}")
            side_txt = f"<span style='color:{ui.UP if r.side == 'buy' else ui.DOWN};font-weight:600'>" \
                       f"{'매수' if r.side == 'buy' else '매도'}</span>"
            memo_txt = f" · {r.memo}" if isinstance(r.memo, str) and r.memo else ""
            c[1].markdown(f"{acct_label(r.account)} · **{r.name or r.symbol}** {int(r.qty)}{unit(r.account)} "
                          f"{side_txt}{memo_txt}", unsafe_allow_html=True)
            if c[2].button("취소", key=f"at-cancel-{r.id}", icon=":material/close:"):
                at.cancel_order(int(r.id))
                st.toast("예약을 취소했어요.")
                st.rerun()

# ── 지난 기록 ─────────────────────────────────────────────
done = orders[orders["status"] != "pending"] if not orders.empty else orders
if not done.empty:
    st.subheader("주문 기록")
    acc_f = st.segmented_control("계좌", ["전체"] + list(at.ACCOUNTS), default="전체", key="at-hist-acc",
                                 format_func=lambda a: a if a == "전체" else acct_label(a)) or "전체"
    view = done if acc_f == "전체" else done[done["account"] == acc_f]
    table = pd.DataFrame({
        "날짜": view["trade_date"].values,
        "시점": view["session"].map(lambda s: at.SESSIONS.get(s, s).split(" ")[0]).values,
        "계좌": view["account"].map(acct_label).values,
        "종목": view["name"].fillna(view["symbol"]).values,
        "구분": view["side"].map({"buy": "매수", "sell": "매도"}).values,
        "수량": view["qty"].astype(float).values,
        "상태": view["status"].map(lambda s: at.STATUS.get(s, (s,))[0]).values,
        "지정가": num_txt(view["order_price"]),
        "체결수량": num_txt(view["filled_qty"]),
        "체결가": num_txt(view["avg_price"]),
        "내용": view["message"].fillna("").values,
    })
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "날짜": st.column_config.DateColumn("날짜", format="MM/DD", width="small"),
        "수량": st.column_config.NumberColumn("수량", format="localized", width="small"),
        "체결수량": st.column_config.TextColumn("체결수량", width="small"),
        "내용": st.column_config.TextColumn("내용", width="large"),
    })

# ── 설정 · 연결 시험 ──────────────────────────────────────
with st.expander("설정 · 연결 시험"):
    with st.form("at-settings"):
        s1, s2 = st.columns(2)
        enabled = s1.toggle("자동매매 켜기", cfg["enabled"], key="at-enabled",
                            help="끄면 예약 시각이 돼도 주문하지 않아요(전체 정지 스위치).")
        dry = s2.toggle("모의 실행 (주문을 보내지 않음)", cfg["dry_run"], key="at-dry",
                        help="켜 두면 시세를 받아 낼 지정가만 계산해 기록해요. 실제 주문은 이걸 끈 뒤부터 나가요.")
        s3, s4 = st.columns(2)
        buf = s3.number_input("지정가 여유 (%)", 0.1, 5.0, float(cfg["buffer_pct"]), 0.1, key="at-buf",
                              help="매수는 예상체결가 × (1+여유), 매도는 × (1−여유)로 내요. 단일가에서는 이 값이 "
                                   "상한(하한) 역할만 하고 체결은 결정된 단일가로 돼요.")
        mx = s4.number_input("1회 최대 매수금액 (원)", 10_000, 1_000_000_000, int(cfg["max_order_krw"]), 100_000,
                             key="at-max", help="매수 지정가 × 수량이 이 금액을 넘으면 주문하지 않아요(잘못 넣은 큰 매수 방지). "
                                                "매도는 매도 가능 수량(보유 수량)까지만 나가서 이 한도를 적용하지 않아요.")
        if st.form_submit_button("설정 저장", type="primary"):
            at.save_settings({"enabled": enabled, "dry_run": dry, "buffer_pct": buf, "max_order_krw": mx})
            st.toast("설정을 저장했어요.")
            st.rerun()

    st.markdown("**연결 시험** — 증권사 토큰·시세·주문가능금액만 확인해요. 주문은 나가지 않아요.")
    if st.button("연결 시험", icon=":material/wifi_tethering:", key="at-ping"):
        try:
            res = at.call_function("ping").get("results", {})
            for a, v in res.items():
                if v.get("ok"):
                    st.success(f"{acct_label(a)}: 연결됨 · {v.get('sample')} 현재가 {v.get('price', 0):,.0f}원 · "
                               f"주문가능 {v.get('cash', 0):,.0f}원")
                else:
                    st.warning(f"{acct_label(a)}: {v.get('error')}")
        except at.FunctionError as e:
            st.error(str(e))

    st.markdown("**장중 시험 주문** — 평일 09:00~15:15에 체결되지 않을 낮은 가격(현재가 × 0.95)으로 "
                "1주(1g)를 매수 주문하고 바로 취소해요. 계좌번호·주문 필드가 맞는지 확인하는 용도예요.")
    t1, t2 = st.columns([1, 1])
    t_acc = t1.selectbox("계좌", list(at.ACCOUNTS), format_func=acct_label, key="at-test-acc")
    t_sym = t2.text_input("종목코드", at.GOLD_SYMBOL if t_acc == "nh_gold" else "069500", key=f"at-test-sym-{t_acc}")
    sure = st.checkbox("실제 증권사로 주문이 나갔다가 취소되는 것을 알고 있어요", key="at-test-sure")
    if st.button("시험 주문 보내기", disabled=not sure, key="at-test"):
        try:
            res = at.call_function("test_order", {"account": t_acc, "symbol": t_sym.strip()}, timeout=90)
            (st.success if res.get("ok") else st.warning)(" → ".join(res.get("steps", [])) or res.get("error", ""))
        except at.FunctionError as e:
            st.error(str(e))
