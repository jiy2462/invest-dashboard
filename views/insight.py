import pandas as pd
import streamlit as st

from lib import insight as ins
from lib import ui
from lib.quotes_data import THEMES

st.title("오늘의 인사이트")

try:
    ins.seed_quotes()
    channels = ins.list_channels()
except Exception:
    st.error("DB에 연결하지 못했어요. Supabase에 `supabase/005_insight.sql`이 적용됐는지 확인해 주세요.")
    st.stop()

today = ins.today_kst()

# 오늘 것이 없으면 만든다 (한 세션에서 한 번만)
if st.session_state.get("insight_checked") != today:
    with st.spinner("오늘의 명언과 추천 영상을 고르는 중…"):
        res = ins.ensure_today(today)
    st.session_state.insight_checked = today
    st.session_state.insight_errors = res["errors"]


def run_with_context(label: str, fn):
    """포트폴리오·시장 요약을 불러와 fn(p, m)을 실행하고 오류를 남긴다."""
    with st.spinner(label):
        p, m, errs = ins.load_contexts()
        _, more = fn(p, m)
    st.session_state.insight_errors = errs + more
    st.rerun()


def quote_card(q: dict, key: str) -> None:
    with ui.card(f"quote-{key}"):
        st.markdown(f"#### “{q['quote_ko']}”")
        if q.get("quote_original"):
            st.caption(q["quote_original"])
        src = f" · {q['source']}" if q.get("source") else ""
        st.markdown(f"**— {q['guru']}**{src}  ·  `{q.get('theme') or ''}`")
        st.markdown("**투자 철학**")
        st.write(q.get("meaning") or q.get("philosophy") or "")
        st.markdown("**지금 내 포트폴리오에 주는 의미**")
        st.write(q.get("my_portfolio_note") or "")
        if q.get("made_by") == "claude":
            st.caption("해설: Claude")


try:
    OPEN_IN = ins.open_in()
except Exception:
    OPEN_IN = "default"
try:
    UA = st.context.headers.get("User-Agent") or ""
except Exception:
    UA = ""


def link(video_id: str) -> str:
    return ins.video_url(video_id, OPEN_IN, UA)


def video_card(v: dict, d, key: str) -> None:
    with ui.card(f"video-{key}"):
        c1, c2 = st.columns([1, 2])
        if v.get("thumbnail_url"):
            c1.image(v["thumbnail_url"], width="stretch")
        url = link(v["video_id"])
        c2.markdown(f"**[{v['title']}]({url})**")
        pub = str(v.get("published_at") or "")[:10]
        c2.caption(f"{v.get('channel_name') or ''} · {pub}")
        if v.get("reason"):
            c2.write(v["reason"])
        b1, b2, _ = c2.columns([1, 1, 2])
        if b1.button("✅ 봤어요" if v.get("watched") else "봤어요", key=f"w-{key}"):
            ins.mark_video(d, v["video_id"], watched=not v.get("watched"))
            st.rerun()
        if b2.button("❤️ 좋아요" if v.get("liked") else "좋아요", key=f"l-{key}"):
            ins.mark_video(d, v["video_id"], liked=not v.get("liked"))
            st.rerun()


def video_list(vs: list[dict]) -> None:
    """소개 문장 없는 새 영상: 한 줄씩."""
    for v in vs:
        url = link(v["video_id"])
        pub = str(v.get("published_at") or "")[:10]
        st.markdown(f"- [{v['title']}]({url})  \n  <span style='color:{ui.tok('muted')}'>"
                    f"{v.get('channel_name') or ''} · {pub}</span>", unsafe_allow_html=True)


def video_sections(vids: list[dict], d, prefix: str, empty_pick: str) -> None:
    picks = [v for v in vids if v.get("kind") != "new"]
    new = [v for v in vids if v.get("kind") == "new"]
    st.markdown("##### 채널 전체 영상에서 고른 4개")
    if not picks:
        st.caption(empty_pick)
    for i, v in enumerate(picks):
        video_card(v, d, f"{prefix}p{i}")
    st.markdown(f"##### 새로 올라온 영상 · 최근 {ins.NEW_VIDEO_DAYS}일")
    if not new:
        st.caption(f"최근 {ins.NEW_VIDEO_DAYS}일 안에 올라온 새 영상이 없어요.")
    cards = [v for v in new if v.get("reason")]
    rest = [v for v in new if not v.get("reason")]
    for i, v in enumerate(cards):
        video_card(v, d, f"{prefix}n{i}")
    if rest:
        with ui.card(f"newlist-{prefix}"):
            with st.expander(f"새 영상 {len(rest)}개 더 보기"):
                video_list(rest)


QUOTES_TAB = "명언 목록"
# 명언을 추가한 뒤 다시 그릴 때는 명언 목록 탭을 골라 둔 채로 그린다.
tab_today, tab_hist, tab_ch, tab_q = st.tabs(
    ["오늘", "지난 기록", "채널 관리", QUOTES_TAB],
    default=QUOTES_TAB if st.session_state.pop("insight-stay-quotes", False) else None)

with tab_today:
    errs = st.session_state.get("insight_errors") or []
    if errs:
        with st.expander(f"알림 {len(errs)}건", expanded=False):
            for e in errs:
                st.caption(e)
    if not ins.claude_enabled():
        st.caption("AI 해설이 꺼져 있어 기본 해설을 보여 드려요. Secrets에 `ANTHROPIC_API_KEY`를 넣으면 Claude가 매일 해설과 추천 이유를 써요.")

    st.subheader(f"오늘의 명언 · {today:%m월 %d일}")
    quotes = ins.daily_quotes(today)
    for i, q in enumerate(quotes):
        quote_card(q, f"t{i}")
    c1, c2, _ = st.columns([1, 1, 2])
    if c1.button("다른 명언 뽑기", key="reroll"):
        run_with_context("새 명언을 고르는 중…", lambda p, m: ins.make_quotes(today, p, m, reroll=True))
    if c2.button("해설 다시 만들기", key="renote", disabled=not quotes):
        run_with_context("해설을 새로 쓰는 중…", lambda p, m: ins.make_quotes(today, p, m, same_quotes=True))

    st.subheader("오늘의 추천 영상")
    active = [c for c in channels if c.get("is_active", True)]
    if not active:
        st.info("추천에 쓸 유튜브 채널이 아직 없어요. ‘채널 관리’ 탭에서 구독 중인 경제 채널을 넣어 주세요.")
    else:
        if ins.youtube_api_key():
            st.caption("구독 채널의 모든 영상 중에서 지금 시장에 맞는 영상과 무작위로 고른 영상을 섞어 추천해요.")
        else:
            st.caption("지금은 채널 RSS로 모은 영상(채널마다 최신 15개, 매일 쌓여요) 중에서 골라요. "
                       "Secrets에 `YOUTUBE_API_KEY`를 넣으면 채널의 모든 영상에서 골라요.")
        video_sections(ins.daily_videos(today), today, "t",
                       "오늘 추천할 지난 영상을 찾지 못했어요. 아래 ‘영상 다시 고르기’를 눌러 보세요.")
        if st.button("영상 다시 고르기", key="revideo"):
            run_with_context("채널 영상을 읽고 고르는 중…", lambda p, m: ins.make_videos(today, p, m, reroll=True))

with tab_hist:
    dates = sorted(set(ins.quote_dates()) | set(ins.video_dates()), reverse=True)
    past = [d for d in dates if d != today]
    if not past:
        st.caption("아직 지난 기록이 없어요. 내일부터 여기서 지난 명언과 추천을 다시 볼 수 있어요.")
    else:
        d = st.selectbox("날짜", past, format_func=lambda x: f"{x:%Y-%m-%d (%a)}")
        for i, q in enumerate(ins.daily_quotes(d)):
            quote_card(q, f"h{i}")
        hv = ins.daily_videos(d)
        if hv:
            st.subheader("추천 영상")
            video_sections(hv, d, "h", "이날은 전체 영상 추천이 없었어요.")

with tab_ch:
    st.caption("구독 중인 경제 채널을 넣어 두면 매일 그 채널들의 영상 중에서 추천해요. "
               "채널 주소(youtube.com/@이름), @이름, 채널 ID(UC로 시작) 모두 돼요.")
    if st.session_state.get("channel_msg"):
        st.success(st.session_state.pop("channel_msg"))
    with st.form("add-channel", clear_on_submit=True):
        c1, c2 = st.columns([4, 1])
        text = c1.text_input("채널 주소", placeholder="https://www.youtube.com/@채널이름", label_visibility="collapsed")
        if c2.form_submit_button("추가", width="stretch") and text.strip():
            try:
                cid, name = ins.resolve_channel(text)
                ins.add_channel(cid, name)
                st.session_state.channel_msg = (f"‘{name}’ 채널을 추가했어요. ‘오늘’ 탭에서 ‘영상 다시 고르기’를 누르면 "
                                                "바로 반영돼요. (API 키가 있으면 처음 한 번은 채널 전체 영상을 읽느라 조금 걸려요.)")
                st.rerun()
            except ins.ChannelError as e:
                st.error(str(e))

    with st.expander("Google 테이크아웃 구독 목록(CSV)으로 한꺼번에 넣기"):
        st.caption("takeout.google.com → YouTube → ‘구독정보’만 선택해 내보내면 subscriptions.csv가 생겨요. "
                   "경제 채널만 골라 넣으세요.")
        up = st.file_uploader("subscriptions.csv", type=["csv"], key="takeout")
        if up is not None:
            try:
                found = ins.parse_takeout(pd.read_csv(up))
            except Exception as e:
                found = []
                st.error(f"CSV를 읽지 못했어요: {e}")
            have = {c["channel_id"] for c in channels}
            new = [(cid, n) for cid, n in found if cid not in have]
            if found and not new:
                st.caption("CSV의 채널이 모두 이미 들어 있어요.")
            if new:
                pick = st.multiselect(f"넣을 채널 ({len(new)}개 중)", new, format_func=lambda x: x[1])
                if st.button("선택한 채널 넣기", disabled=not pick):
                    for cid, n in pick:
                        ins.add_channel(cid, n)
                    st.rerun()

    brave = st.toggle("영상 링크를 Brave 앱으로 열기", value=OPEN_IN == "brave", key="open-brave",
                      help="휴대폰(iPhone·Android)에서 영상 제목을 누르면 Brave 앱에서 열려요. "
                           "Brave가 없는 Android는 원래 브라우저로 열려요. 컴퓨터에서는 브라우저를 고를 수 없어서, "
                           "대시보드를 Brave에서 열면 영상도 Brave에서 열려요.")
    if brave != (OPEN_IN == "brave"):
        ins.set_open_in("brave" if brave else "default")
        st.rerun()

    if channels:
        st.markdown(f"**채널 {len(channels)}개**")
        catalog = ins.catalog_state() if ins.youtube_api_key() else {}
        for c in channels:
            c1, c2, c3 = st.columns([5, 1, 1])
            info = catalog.get(c["channel_id"]) or {}
            note = f"  \n<span style='color:{ui.tok('muted')}'>영상 {info['count']:,}개 모음</span>" if info.get("count") else ""
            c1.markdown(f"[{c['channel_name']}](https://www.youtube.com/channel/{c['channel_id']}){note}",
                        unsafe_allow_html=True)
            on = c2.toggle("사용", value=bool(c.get("is_active", True)), key=f"on-{c['channel_id']}")
            if on != bool(c.get("is_active", True)):
                ins.set_channel_active(c["channel_id"], on)
                st.rerun()
            if c3.button("삭제", key=f"del-{c['channel_id']}"):
                ins.delete_channel(c["channel_id"])
                st.rerun()

with tab_q:
    if st.session_state.get("quote_msg"):
        st.success(st.session_state.pop("quote_msg"))
    rows = ins.list_quotes()
    st.caption(f"명언 {len(rows)}개 중 {sum(1 for r in rows if r.get('is_active', True))}개를 사용 중이에요. "
               "‘사용’을 끄면 더 이상 뽑히지 않아요. 문구도 바로 고칠 수 있어요.")
    cols = ["id", "is_active", "guru", "quote_ko", "theme", "quote_original", "source", "philosophy"]
    df = pd.DataFrame(rows, columns=cols)
    df["is_active"] = df["is_active"].fillna(True).astype(bool)
    edited = st.data_editor(
        df, hide_index=True, width="stretch", key="quotes-editor", disabled=["id"],
        column_config={
            "id": None,
            "is_active": st.column_config.CheckboxColumn("사용", width="small"),
            "guru": st.column_config.TextColumn("구루"),
            "quote_ko": st.column_config.TextColumn("명언", width="large"),
            "theme": st.column_config.SelectboxColumn("주제", options=THEMES),
            "quote_original": st.column_config.TextColumn("원문"),
            "source": st.column_config.TextColumn("출처"),
            "philosophy": st.column_config.TextColumn("투자 철학 풀이", width="large"),
        },
    )
    if st.button("변경 저장", key="save-quotes"):
        orig = df.set_index("id")
        n = 0
        for _, r in edited.iterrows():
            o = orig.loc[r["id"]]
            changes = {c: (None if pd.isna(r[c]) else r[c]) for c in cols[1:]
                       if not (pd.isna(r[c]) and pd.isna(o[c])) and r[c] != o[c]}
            if changes:
                ins.update_quote(int(r["id"]), changes)
                n += 1
        st.success(f"{n}개 명언을 고쳤어요." if n else "바뀐 내용이 없어요.")

    with st.expander("명언 직접 추가"):
        with st.form("add-quote", clear_on_submit=True):
            g = st.text_input("구루")
            k = st.text_area("명언 (한글)")
            o = st.text_input("원문 (선택)")
            s = st.text_input("출처 (선택)")
            t = st.selectbox("주제", THEMES)
            ph = st.text_area("투자 철학 풀이 (선택)")
            if st.form_submit_button("추가"):
                if not (g.strip() and k.strip()):
                    st.warning("구루와 명언(한글)은 꼭 적어 주세요.")
                else:
                    ins.add_quote({"guru": g.strip(), "quote_ko": k.strip(), "quote_original": o.strip(),
                                   "source": s.strip(), "theme": t, "philosophy": ph.strip()})
                    # 목록은 이 폼보다 위에 이미 그려졌으므로, 다시 그려야 새 명언이 보인다.
                    st.session_state["quote_msg"] = f"‘{g.strip()}’ 명언을 추가했어요. 목록 맨 아래에 있어요."
                    st.session_state["insight-stay-quotes"] = True
                    st.rerun()
