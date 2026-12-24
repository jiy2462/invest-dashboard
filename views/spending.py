from datetime import date, datetime, timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from lib import card_points as cp
from lib import spending as sp
from lib import ui

st.title("지출관리")

# 휴대폰(640px 이하): 합계 네 칸을 2×2로 둔다(Streamlit은 원래 1열로 쌓는다).
st.html("""
<style>
@media (max-width: 640px) {
  :is(.st-key-card-sp-summary, .st-key-sp-points-stats) [data-testid="stHorizontalBlock"] {
    flex-wrap: wrap !important; gap: 0.6rem !important;
  }
  :is(.st-key-card-sp-summary, .st-key-sp-points-stats) [data-testid="stColumn"] {
    flex: 1 1 calc(50% - 0.3rem) !important; min-width: calc(50% - 0.3rem) !important;
    max-width: calc(50% - 0.3rem) !important; width: calc(50% - 0.3rem) !important;
  }
  :is(.st-key-card-sp-summary, .st-key-sp-points-stats) .ios-value { font-size: 1.2rem; }
  .st-key-sp-points-stats [data-testid="stHorizontalBlock"] { row-gap: 1.4rem !important; }
}
</style>
""")

try:
    df = sp.load()
except Exception:
    st.error("지출 표를 읽지 못했어요. Supabase에 `supabase/007_card_expenses.sql`이 적용됐는지 확인해 주세요.")
    st.stop()

txn = df[df["kind"].notna()] if not df.empty else df
other = df[df["kind"].isna()] if not df.empty else df
now = datetime.now(sp.KST)

# ── 보기 조건 ─────────────────────────────────────────────
this_month = now.strftime("%Y-%m")
months = sorted({this_month} | ({w.strftime("%Y-%m") for w in txn["when"] if w} if not txn.empty else set()),
                reverse=True)
c1, c2, c3 = st.columns([1, 1, 1.4])
month = c1.selectbox("월", ["전체"] + months, index=months.index(this_month) + 1, key="sp-month",
                     format_func=lambda m: m if m == "전체" else f"{m[:4]}년 {int(m[5:])}월")
card = c2.selectbox("카드", ["전체", "shinhan", "hyundai", "other"], key="sp-card",
                    format_func=lambda c: c if c == "전체" else sp.CARDS[c])
status = c3.segmented_control("확인", ["전체", "확인 전", "확인 완료"], default="전체", key="sp-status") or "전체"

view = txn
if not view.empty:
    if month != "전체":
        view = view[view["when"].map(lambda w: w.strftime("%Y-%m") if w else "") == month]
    if card != "전체":
        view = view[view["card"] == card]

# ── 합계 ──────────────────────────────────────────────────
s = sp.month_summary(view)
with ui.card("sp-summary"):
    k1, k2, k3, k4 = st.columns(4)
    k1.markdown(ui.stat("결제", f"{s['pay']:,.0f}원", f"{int((view['kind'] == 'pay').sum()) if not view.empty else 0}건"),
                unsafe_allow_html=True)
    k2.markdown(ui.stat("취소", f"{s['cancel']:,.0f}원" if s["cancel"] else "0원", f"{int((view['kind'] == 'cancel').sum()) if not view.empty else 0}건",
                    color=ui.BLUE), unsafe_allow_html=True)
    k3.markdown(ui.stat("순지출", f"{s['net']:,.0f}원"), unsafe_allow_html=True)
    k4.markdown(ui.stat("확인 전", f"{s['unchecked']}건", "모두 확인했어요" if s["count"] and not s["unchecked"] else "",
                    color=ui.GREEN), unsafe_allow_html=True)
    if not view.empty and (view["currency"].fillna("KRW") != "KRW").any():
        fx = view[view["currency"] != "KRW"]
        st.caption("해외 결제는 합계에서 빠져 있어요: " + ", ".join(
            f"{c} {fx.loc[(fx['currency'] == c) & (fx['kind'] == 'pay'), 'amount'].sum():,.2f}"
            for c in sorted(fx["currency"].unique())))


# ── 신한 Hi-Point 포인트 추정 ────────────────────────────────
def _save_points(key: str, names: list[str], cards: list[str]) -> None:
    """가맹점별 구분과 적립 설정을 저장한다."""
    ss, cfg = st.session_state, cp.load()
    label_cat = {v: k for k, v in cp.CATS.items()}
    marks = dict(cfg["merchants"])
    for pos, change in ((ss.get(key) or {}).get("edited_rows") or {}).items():
        cat = label_cat.get(change.get("구분"))
        if cat:
            marks[cp.norm(names[int(pos)])] = cat
    picked = ss["sp-pt-cards"] if cards else []
    cfg.update(merchants=marks, base=ss["sp-pt-base"], special=ss["sp-pt-special"], fuel_price=ss["sp-pt-fuel"],
               skip_cards=[c for c in cards if c not in picked])
    cp.save(cfg)
    ss["sp-pt-ver"] = ss.get("sp-pt-ver", 0) + 1
    st.toast("포인트 설정을 저장했어요.")


def _daily_chart(daily: pd.Series, pt_month: str) -> go.Figure:
    first = date(int(pt_month[:4]), int(pt_month[5:]), 1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    days = pd.date_range(first, min(last, now.date())).date
    line = daily.reindex(days).ffill().fillna(0)
    fig = go.Figure(go.Scatter(x=list(days), y=line, mode="lines", line=dict(color=ui.BLUE, width=2),
                               hovertemplate="%{x|%m/%d} %{y:,.0f}P<extra></extra>"))
    fig.add_hline(y=cp.CAP, line=dict(color=ui.GRAY, width=1, dash="dot"),
                  annotation=dict(text="월 한도", font=dict(color=ui.GRAY, size=11)))
    fig.update_layout(height=220, margin=dict(l=0, r=0, t=16, b=0), showlegend=False, dragmode=False,
                      paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
    fig.update_xaxes(range=[first, last], tickformat="%m/%d", showgrid=False, fixedrange=True)
    fig.update_yaxes(range=[0, cp.CAP * 1.12], tickformat=",", gridcolor=ui.tok("hairline"), fixedrange=True)
    return fig


pcfg = cp.load()
pt_month = this_month if month == "전체" else month
pt = cp.estimate(df, pt_month, pcfg)
by = pt["by"]
with ui.card("sp-points"):
    st.markdown(f"**신한 Hi-Point 예상 포인트 · {int(pt_month[5:])}월**")
    with st.container(key="sp-points-stats"):
        p1, p2, p3, p4 = st.columns(4)
        left_pt = cp.CAP - pt["total"]
        p1.markdown(ui.stat("예상 적립", f"{pt['total']:,}P", f"한도까지 {left_pt:,}P" if left_pt else "월 한도를 채웠어요",
                            color=ui.BLUE if left_pt else ui.GREEN), unsafe_allow_html=True)
        p2.markdown(ui.stat(f"기본 {pcfg['base']:g}%", f"{by['base']['points']:,}P", f"{by['base']['amount']:,.0f}원",
                            color=ui.GRAY), unsafe_allow_html=True)
        p3.markdown(ui.stat(f"특별 {pcfg['special']:g}%", f"{by['special']['points']:,}P",
                            f"{by['special']['amount']:,.0f}원", color=ui.GRAY), unsafe_allow_html=True)
        p4.markdown(ui.stat("주유 60원/L", f"{by['fuel']['points']:,}P", f"{pt['fuel_used']}/{cp.FUEL_TIMES}회 사용",
                            color=ui.GRAY), unsafe_allow_html=True)
    st.progress(pt["total"] / cp.CAP)
    notes = ["결제 알림으로 계산한 추정치라 신한카드 앱 숫자와 다를 수 있어요."]
    if pt["raw"] > cp.CAP:
        notes.append(f"한도가 없었다면 {pt['raw']:,}P예요.")
    since = cp.rows_for(df, pcfg)["when"].min() if not df.empty else None
    if since is not None and not pd.isna(since) and since.strftime("%Y-%m") == pt_month and since.day > 1:
        notes.append(f"결제 기록이 {since.month}월 {since.day}일부터 있어 그 전 결제는 빠져 있어요.")
    elif 0 < pt["prev_spend"] < cp.FULL_RATE_SPEND:
        notes.append(f"지난달 기록된 이용액이 {pt['prev_spend']:,.0f}원이에요. 150만원을 못 채우면 적립률이 "
                     "2%·5%보다 낮아져요.")
    st.caption(" ".join(notes))

    with st.expander("날짜별 추이 · 적립 구분 고치기"):
        if pt["rows"].empty:
            st.caption("이 달에는 신한카드 결제가 없어요.")
        else:
            st.plotly_chart(_daily_chart(pt["daily"], pt_month), width="stretch", config={"displayModeBar": False},
                            key="sp-pt-chart")
        shops = pt["rows"].assign(merchant=pt["rows"]["merchant"].fillna("")).groupby(["merchant", "cat"], as_index=False) \
            .agg(amount=("amount", "sum"), points=("points", "sum")) if not pt["rows"].empty else pd.DataFrame()
        names: list[str] = []
        pt_key = f"sp-pt-editor-{st.session_state.get('sp-pt-ver', 0)}-{pt_month}"
        cards = sorted({n for n in df.loc[df["card"] == cp.CARD, "body"].map(cp.card_no) if n}) if not df.empty else []
        with st.form("sp-points-form", border=False, enter_to_submit=False):
            if not shops.empty:
                order = {"special": 0, "fuel": 1, "none": 2, "base": 3}
                shops = shops.assign(o=shops["cat"].map(order)).sort_values(["o", "points"], ascending=[True, False])
                names = list(shops["merchant"])
                pt_key += f"-{hash(tuple(names))}"
                st.data_editor(
                    pd.DataFrame({"거래처": names, "구분": shops["cat"].map(cp.CATS).values,
                                  "금액": shops["amount"].values, "포인트": shops["points"].values}),
                    hide_index=True, width="stretch", key=pt_key, disabled=["거래처", "금액", "포인트"],
                    column_config={
                        "구분": st.column_config.SelectboxColumn("구분", options=list(cp.CATS.values()), required=True,
                                                               width="small", help="고친 구분은 같은 거래처의 다음 결제에도 적용돼요."),
                        "금액": st.column_config.NumberColumn("금액", format="localized", width="small"),
                        "포인트": st.column_config.NumberColumn("포인트", format="localized", width="small"),
                    })
            f1, f2, f3 = st.columns(3)
            f1.number_input("기본 적립률 (%)", 0.0, 10.0, float(pcfg["base"]), 0.1, key="sp-pt-base")
            f2.number_input("특별 적립률 (%)", 0.0, 10.0, float(pcfg["special"]), 0.1, key="sp-pt-special")
            f3.number_input("기준 휘발유가 (원/L)", 500, 5000, int(pcfg["fuel_price"]), 10, key="sp-pt-fuel",
                            help="알림에는 리터 수가 없어서 주유 금액 × 60 ÷ 이 가격으로 계산해요.")
            if cards:
                st.multiselect("포인트를 계산할 신한카드 번호", cards, [c for c in cards if c not in pcfg["skip_cards"]],
                               key="sp-pt-cards", help="Hi-Point가 아닌 신한카드는 빼 주세요.")
            st.form_submit_button("포인트 설정 저장", type="primary", width="stretch", on_click=_save_points,
                                  args=(pt_key, names, cards))

if not view.empty and status != "전체":
    view = view[view["checked"] == (status == "확인 완료")]

# ── 내역 표 (확인 칸·값 바로 고치기) ─────────────────────────
ver = st.session_state.setdefault("sp-ver", 0)


def _save(key: str, ids: list[int], kinds: list, amounts: list, checked: list, check_all: bool = False) -> None:
    """표에서 모아 둔 변경(확인 칸·값)을 한 번에 저장한다. check_all이면 보이는 줄을 모두 확인으로."""
    edited = (st.session_state.get(key) or {}).get("edited_rows") or {}
    n = sp.apply_edits(edited, ids, kinds, amounts)
    if check_all:
        def final(p: int) -> bool:
            change = edited.get(p) or edited.get(str(p)) or {}
            return bool(change.get("확인", checked[p]))
        n += sp.set_checked_many([ids[p] for p in range(len(ids)) if not final(p)], True)
    st.session_state["sp-ver"] = st.session_state.get("sp-ver", 0) + 1   # 표를 새로 그려 줄 번호가 어긋나지 않게
    st.toast(f"{n}건 저장했어요." if n else "바뀐 내용이 없어요.")


if view.empty:
    st.info("아직 결제 알림이 없어요. 아이폰 단축어 설정을 마치면 카드 결제 알림이 여기에 쌓여요."
            if txn.empty else "조건에 맞는 내역이 없어요.")
else:
    show_ccy = (view["currency"].fillna("KRW") != "KRW").any()
    table = pd.DataFrame({
        "확인": view["checked"].values,
        "거래처": view["merchant"].fillna("").values,
        "금액": view["amount"].values,
        "일시": [w.replace(tzinfo=None) if w else None for w in view["when"]],
        "구분": view["kind"].map(sp.KINDS).values,
        "카드": view["card"].map(lambda c: sp.CARDS.get(c, c)).values,
        "통화": view["currency"].fillna("KRW").values,
        "할부": view["installment"].fillna("").values,
        "메모": view["memo"].fillna("").values,
    })
    if not show_ccy:
        table = table.drop(columns="통화")
    ids = [int(i) for i in view["id"]]
    kinds, amounts = list(view["kind"]), [None if pd.isna(a) else float(a) for a in view["amount"]]
    checked = [bool(c) for c in view["checked"]]
    # 보이는 줄이 바뀌면(필터·새 알림) 표 열쇠도 바뀌어, 저장 안 한 체크가 엉뚱한 줄에 붙지 않는다.
    key = f"sp-editor-{ver}-{hash(tuple(ids))}"
    args = (key, ids, kinds, amounts, checked)
    form = st.form("sp-table", border=False, enter_to_submit=False)
    form.data_editor(
        table, hide_index=True, width="stretch", key=key,
        disabled=["카드", "통화", "할부"],
        column_config={
            "확인": st.column_config.CheckboxColumn("확인", width="small", help="확인 완료한 내역에 체크"),
            "일시": st.column_config.DatetimeColumn("일시", format="MM/DD HH:mm", width="small"),
            "카드": st.column_config.TextColumn("카드", width="small"),
            "구분": st.column_config.SelectboxColumn("구분", options=list(sp.KINDS.values()), width="small",
                                                   required=True),
            "거래처": st.column_config.TextColumn("거래처", width="medium"),
            "금액": st.column_config.NumberColumn("금액", format="localized", width="small",
                                                 help="취소는 음수(-)로 보여요. 취소 줄에는 숫자만 넣어도 -로 저장돼요."),
            "할부": st.column_config.TextColumn("할부", width="small"),
            "메모": st.column_config.TextColumn("메모", width="medium"),
        },
    )
    left = sum(not c for c in checked)
    b1, b2 = form.columns(2)
    b1.form_submit_button("저장", type="primary", icon=":material/check:", width="stretch",
                          on_click=_save, args=args)
    b2.form_submit_button(f"보이는 내역 모두 확인 ({left}건)" if left else "보이는 내역 모두 확인",
                          icon=":material/done_all:", width="stretch", disabled=not left,
                          on_click=_save, args=args, kwargs={"check_all": True})
    form.caption("확인 칸을 여러 개 체크하거나 값을 고친 뒤 ‘저장’을 한 번 누르면 한꺼번에 저장돼요. "
                 "저장 전에 월·카드·확인 조건을 바꾸면 체크한 것이 사라져요. 취소 금액은 음수(-)로 보여요.")

# ── 아래: 직접 추가 · 원문 · 결제 알림이 아닌 것 ─────────────
with st.expander("직접 추가 (알림이 안 온 결제)"):
    with st.form("sp-add", clear_on_submit=True):
        a1, a2 = st.columns(2)
        a_date = a1.date_input("날짜", now.date(), key="sp-add-date")
        a_time = a2.time_input("시간", now.time().replace(second=0, microsecond=0), key="sp-add-time")
        a3, a4 = st.columns(2)
        a_card = a3.selectbox("카드", list(sp.CARDS), format_func=sp.CARDS.get, key="sp-add-card")
        a_kind = a4.radio("구분", list(sp.KINDS), format_func=sp.KINDS.get, horizontal=True, key="sp-add-kind")
        a_merchant = st.text_input("거래처", key="sp-add-merchant")
        a_amount = st.number_input("금액 (원)", min_value=0, step=1000, key="sp-add-amount")
        a_memo = st.text_input("메모 (선택)", key="sp-add-memo")
        if st.form_submit_button("추가", type="primary"):
            if a_merchant.strip() and a_amount > 0:
                sp.add_manual(datetime.combine(a_date, a_time, tzinfo=sp.KST), a_card, a_kind,
                              a_merchant.strip(), float(a_amount), a_memo.strip())
                st.rerun()
            else:
                st.warning("거래처와 금액을 넣어 주세요.")

if not df.empty:
    with st.expander("알림 원문 보기 · 삭제"):
        by_id = df.set_index("id")

        def _label(i) -> str:
            r = by_id.loc[i]
            what = r["merchant"] if isinstance(r["merchant"], str) and r["merchant"] else str(r["body"])
            when = f"{r['when']:%m/%d %H:%M} · " if r["when"] else ""
            return f"{when}{sp.CARDS.get(r['card'], r['card'])} · {what.replace(chr(10), ' ')[:30]}"

        pick = st.selectbox("알림", list(df["id"]), key="sp-raw", format_func=_label)
        r = by_id.loc[pick]
        st.text((f"{r['title']}\n" if isinstance(r["title"], str) and r["title"] else "") + str(r["body"]))
        st.caption(f"받은 때 {sp.to_kst(r['received_at']):%Y-%m-%d %H:%M}" if sp.to_kst(r["received_at"]) else "")
        if st.button("이 알림 삭제", key="sp-del"):
            sp.delete(int(pick))
            st.rerun()
    if not other.empty:
        with st.expander(f"결제 알림이 아닌 것 {len(other)}건"):
            st.caption("금액을 못 찾았거나 청구·광고 안내로 보이는 알림이에요. 결제가 맞다면 위 ‘직접 추가’로 넣어 주세요.")
            st.dataframe(pd.DataFrame({
                "받은 때": [f"{sp.to_kst(v):%m/%d %H:%M}" if sp.to_kst(v) else "" for v in other["received_at"]],
                "카드": other["card"].map(lambda c: sp.CARDS.get(c, c)),
                "내용": (other["title"].fillna("") + " " + other["body"].astype(str)).str.replace("\n", " ")
                .str.strip().str.slice(0, 90),
            }), hide_index=True, width="stretch")
            if st.button("모두 삭제", key="sp-del-other"):
                for i in other["id"]:
                    sp.delete(int(i))
                st.rerun()
