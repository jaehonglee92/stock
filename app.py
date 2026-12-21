"""주식 타점 분석기 — Streamlit 화면.  실행: streamlit run app.py"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

import data
from levels import Plan, build_plan
from pattern import Params

st.set_page_config(page_title="주식 타점 분석기", page_icon="📈", layout="wide")

STAGE_COLOR = {1: "#6b7280", 2: "#2563eb", 3: "#7c3aed", 4: "#16a34a", 5: "#d97706", 6: "#dc2626", 7: "#ea580c"}
UP, DOWN = "#e5484d", "#3b82f6"  # 국내 관례: 상승 빨강, 하락 파랑
DISCLAIMER = "투자 판단의 참고용이며 투자 권유가 아닙니다. 모든 투자 결정과 손익의 책임은 본인에게 있습니다."


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def cached_listing() -> pd.DataFrame:
    return data.load_listing()


@st.cache_data(ttl=600, show_spinner=False)
def cached_daily(code: str, market: str) -> pd.DataFrame:
    return data.load_daily(code, market)


@st.cache_data(ttl=600, show_spinner=False)
def cached_hourly(code: str, market: str):
    return data.load_hourly(code, market)


def md(text: str) -> str:
    return text.replace("~", "\\~")  # 마크다운 취소선 방지


def won(x) -> str:
    return "-" if x is None else f"{x:,.0f}원"


def pct(x, cur) -> str:
    return "-" if x is None else f"{x / cur - 1:+.1%}"


# ---------------------------------------------------------------- 사이드바
def sidebar_params() -> tuple[Params, bool]:
    d = Params()
    with st.sidebar:
        st.header("기법 설정")
        st.caption("기본값은 영상 설명 기준입니다. 바꾸면 바로 다시 분석합니다.")
        st.subheader("쌍바닥")
        tol = st.slider("두 저점 허용 오차 (±%)", 1, 15, int(d.bottom_tol * 100))
        hl = st.slider("높인 저점 허용 (최대 +%)", 0, 30, int(d.higher_low_max * 100))
        gap = st.slider("두 저점 사이 간격 (봉)", 3, 200, (d.min_gap, d.max_gap))
        drop = st.slider("이전 고점 대비 최소 하락 (%)", 5, 70, int(d.min_drop * 100))
        st.subheader("거래량")
        mult = st.slider("거래량 폭발 배수 (평균 대비)", 1.5, 10.0, d.vol_mult, 0.5)
        avg = st.slider("평균 거래량 기간 (일)", 5, 60, d.vol_avg_days)
        wait = st.slider("두 번째 저점 후 신호 대기 (봉)", 5, 120, d.max_wait)
        st.subheader("타점")
        valid = st.slider("신호 유효 기간 (봉)", 10, 250, d.signal_valid_days)
        zone = st.slider("눌림 매수 구간 폭 (%)", 1.0, 8.0, d.zone_pct * 100, 0.5)
        chase = st.slider("추격 금지 기준 (신호일 종가 대비 +%)", 5, 50, int(d.chase_pct * 100))
        swing = st.slider("저점 판정 폭 (좌우 봉 수)", 2, 15, d.swing_order)
        use_hourly = st.checkbox("60분봉 사용 (나무)", value=True)
    p = Params(swing_order=swing, bottom_tol=tol / 100, higher_low_max=hl / 100, min_gap=gap[0], max_gap=gap[1],
               min_drop=drop / 100, vol_mult=mult, vol_avg_days=avg, max_wait=wait, signal_valid_days=valid,
               zone_pct=zone / 100, chase_pct=chase / 100)
    return p, use_hourly


# ---------------------------------------------------------------- 표
def plan_table(plan: Plan) -> pd.DataFrame:
    cur = plan.current_price
    rows = []

    def add(name, price, memo, price_text=None):
        if price is not None:
            rows.append({"구분": name, "가격": price_text or won(price), "현재가 대비": pct(price, cur), "설명": memo})

    add("1차 매수 (돌파)", plan.entry1, "신호일 종가. 계획 비중의 50% 이내, 선택 사항")
    if plan.zone_low is not None:
        mid = (plan.zone_low + plan.zone_high) / 2
        add("2차 매수 (눌림, 분할)", mid, f"나무의 단기 저항→지지 ({plan.support_source})",
            f"{won(plan.zone_low)} ~ {won(plan.zone_high)}")
    add("손절가 (신호일 시가)", plan.stop, "종가가 이 아래로 마감하면 정리")
    add("참고 손절 (쌍바닥 2번째 저점)", plan.ref_stop,
        "쌍바닥 무효 기준" if plan.signal is None else "신호일 시가보다 넓은 참고선")
    memo = ["1차 목표: 보유량 절반 익절", "나머지 물량 목표 (1레벨 돌파 후)", "참고 (2레벨 돌파 후)"]
    for i, t in enumerate(plan.targets):
        add(f"{i + 1}레벨 (익절)", t, memo[i])
    if plan.rr is not None:
        rows.append({"구분": "손익비 (2차 매수 기준)", "가격": f"1 : {plan.rr:.1f}", "현재가 대비": "",
                     "설명": "1레벨까지 수익 ÷ 손절까지 손실"})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 차트
def _price_lines(fig: go.Figure, plan: Plan, row=None, ymax=None, with_targets=True):
    kw = dict(row=row, col=1) if row else {}
    if plan.zone_low is not None:
        fig.add_hrect(y0=plan.zone_low, y1=plan.zone_high, fillcolor="#16a34a", opacity=0.15, line_width=0,
                      annotation_text="2차 매수 구간", annotation_position="top left", **kw)
    if plan.stop is not None:
        fig.add_hline(y=plan.stop, line=dict(color="#dc2626", width=2),
                      annotation_text=f"손절 {plan.stop:,.0f}", annotation_position="bottom left", **kw)
    if plan.ref_stop is not None:
        fig.add_hline(y=plan.ref_stop, line=dict(color="#dc2626", width=1, dash="dot"),
                      annotation_text=f"쌍바닥 저점 {plan.ref_stop:,.0f}", annotation_position="bottom right", **kw)
    if plan.entry1 is not None:
        fig.add_hline(y=plan.entry1, line=dict(color="#7c3aed", width=1, dash="dash"),
                      annotation_text=f"1차 매수 {plan.entry1:,.0f}", annotation_position="top right", **kw)
    if with_targets:
        for i, t in enumerate(plan.targets):
            if ymax is None or t <= ymax:
                fig.add_hline(y=t, line=dict(color="#d97706", width=1.5, dash="dash"),
                              annotation_text=f"{i + 1}레벨 {t:,.0f}", annotation_position="top left", **kw)


def forest_chart(df: pd.DataFrame, plan: Plan, view: str) -> tuple[go.Figure, list[str]]:
    n = len(df)
    anchor = plan.signal.bottom.i1 if plan.signal else (plan.bottom.i1 if plan.bottom else n - 250)
    start = {"신호 주변": max(0, anchor - 120), "최근 2년": max(0, n - 500), "전체": 0}[view]
    v = df.iloc[start:]
    ma5, ma20 = df["Close"].rolling(5).mean().iloc[start:], df["Close"].rolling(20).mean().iloc[start:]

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.76, 0.24], vertical_spacing=0.03)
    fig.add_trace(go.Candlestick(x=v.index, open=v.Open, high=v.High, low=v.Low, close=v.Close, name="일봉",
                                 increasing_line_color=UP, decreasing_line_color=DOWN), row=1, col=1)
    fig.add_trace(go.Scatter(x=v.index, y=ma5, name="5일선", line=dict(color="#f59e0b", width=1)), row=1, col=1)
    fig.add_trace(go.Scatter(x=v.index, y=ma20, name="20일선", line=dict(color="#10b981", width=1)), row=1, col=1)

    colors = [UP if c >= o else DOWN for o, c in zip(v.Open, v.Close)]
    if plan.signal and plan.signal.idx >= start:
        colors[plan.signal.idx - start] = "#facc15"
    fig.add_trace(go.Bar(x=v.index, y=v.Volume, marker_color=colors, name="거래량", showlegend=False), row=2, col=1)

    db = plan.bottom
    if db is not None and db.i1 >= start:
        fig.add_trace(go.Scatter(x=[df.index[db.i1], df.index[db.i2]], y=[db.low1 * 0.985, db.low2 * 0.985],
                                 mode="markers+text", text=["왼쪽 엉덩이", "오른쪽 엉덩이"], textposition="bottom center",
                                 marker=dict(symbol="circle", size=10, color="#2563eb"), name="쌍바닥"), row=1, col=1)
    if plan.signal and plan.signal.idx >= start:
        s = plan.signal
        fig.add_trace(go.Scatter(x=[s.date], y=[s.low * 0.97], mode="markers+text", text=["신호일"],
                                 textposition="bottom center", marker=dict(symbol="triangle-up", size=14, color="#facc15",
                                 line=dict(color="#111", width=1)), name="신호일"), row=1, col=1)

    # 먼 레벨 때문에 캔들이 납작해지지 않게: 화면에 1레벨까지만 맞춘다
    lows = [v.Low.min()] + [x for x in (plan.stop, plan.ref_stop) if x is not None]
    highs = [v.High.max()] + plan.targets[:1]
    y0, y1 = min(lows) * 0.95, max(highs) * 1.06
    _price_lines(fig, plan, row=1, ymax=y1)
    hidden = [f"{i + 1}레벨 {t:,.0f}원" for i, t in enumerate(plan.targets) if t > y1]

    fig.update_yaxes(range=[y0, y1], row=1, col=1)
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])], rangeslider_visible=False)
    fig.update_layout(height=620, margin=dict(l=10, r=10, t=50, b=10), legend=dict(orientation="h", y=1.09),
                      hovermode="x unified")
    return fig, hidden


def tree_chart(df: pd.DataFrame, hourly: pd.DataFrame | None, plan: Plan, p: Params) -> tuple[go.Figure, str]:
    sig = plan.signal
    start_i = max(0, sig.idx - p.tree_lookback)
    if hourly is not None and not hourly.empty and hourly.index[0] <= df.index[start_i]:
        v, label = hourly[hourly.index >= df.index[start_i]], "60분봉"
        x = v.index.strftime("%m-%d %H시")
    else:
        v, label = df.iloc[start_i:], "일봉"
        x = v.index.strftime("%Y-%m-%d")
    fig = go.Figure(go.Candlestick(x=x, open=v.Open, high=v.High, low=v.Low, close=v.Close, name=label,
                                   increasing_line_color=UP, decreasing_line_color=DOWN))
    _price_lines(fig, plan, with_targets=False)
    if plan.support is not None:
        fig.add_hline(y=plan.support, line=dict(color="#16a34a", width=1.5, dash="dot"),
                      annotation_text=f"단기 저항→지지 {plan.support:,.0f}", annotation_position="bottom right")
    sig_label = sig.date.strftime("%m-%d") if label == "60분봉" else sig.date.strftime("%Y-%m-%d")
    first = next((xx for xx in x if xx.startswith(sig_label)), None)
    if first is not None:  # add_vline은 문자열 축에서 주석 위치 계산이 깨져서 직접 그린다
        fig.add_shape(type="line", x0=first, x1=first, y0=0, y1=1, yref="paper",
                      line=dict(color="#facc15", width=2))
        fig.add_annotation(x=first, y=1, yref="paper", text="신호일", showarrow=False, yanchor="bottom")
    fig.update_xaxes(type="category", nticks=12, rangeslider_visible=False)
    fig.update_layout(height=420, margin=dict(l=10, r=10, t=30, b=10), showlegend=False)
    return fig, label


# ---------------------------------------------------------------- 본문
def main():
    p, use_hourly = sidebar_params()
    st.title("📈 주식 타점 분석기")
    st.caption("쌍바닥 + 거래량 + 지지·저항 눌림목 매매 기법 (초보자용) · 코스피/코스닥")

    with st.form("query"):
        c1, c2 = st.columns([5, 1])
        q = c1.text_input("종목명 또는 종목코드", value=st.session_state.get("q", ""),
                          placeholder="예: 삼성전자 또는 005930", label_visibility="collapsed")
        if c2.form_submit_button("분석", type="primary", use_container_width=True):
            st.session_state.q = q.strip()
    q = st.session_state.get("q", "")
    if not q:
        st.info("종목명(예: 삼성전자) 또는 6자리 종목코드(예: 005930)를 입력하고 **분석**을 누르세요.")
        st.caption(DISCLAIMER)
        return

    try:
        with st.spinner("종목 목록 불러오는 중..."):
            listing = cached_listing()
        cands = data.search(q, listing)
        if cands.empty:
            st.error(f"'{q}'에 해당하는 종목을 찾을 수 없습니다. 이름이나 6자리 코드를 다시 확인하세요.")
            return
        if len(cands) > 1:
            opts = cands.head(50).to_dict("records")
            pick = st.selectbox(f"'{q}' 검색 결과 {len(cands)}개 — 종목을 고르세요", opts,
                                format_func=lambda r: f"{r['Name']} ({r['Code']}, {r['Market']})")
        else:
            pick = cands.iloc[0].to_dict()
        code, name, market = pick["Code"], pick["Name"], pick.get("Market", "")

        with st.spinner(f"{name} 시세 불러오는 중..."):
            df = cached_daily(code, market)
            hourly, hourly_msg = cached_hourly(code, market) if use_hourly else (None, "60분봉 사용을 껐습니다. 일봉으로 계산했습니다.")
    except data.DataError as e:
        st.error(str(e))
        return

    if len(df) < 120:
        st.error(f"{name}은(는) 시세가 {len(df)}일치뿐이라 숲(과거 차트)을 보기 어렵습니다. 상장 후 120거래일 이상인 종목만 분석합니다.")
        return

    plan = build_plan(df, p, hourly)
    for w in data.data_warnings(df) + plan.warnings:
        st.warning(w)
    if plan.signal is not None and hourly_msg and plan.support_source != "60분봉":
        st.info(hourly_msg)

    # 요약 카드
    cur = plan.current_price
    c1, c2, c3 = st.columns([1.1, 1.6, 1])
    chg = cur / df["Close"].iloc[-2] - 1
    c1.metric(f"{name} ({code})", won(cur), f"{chg:+.2%}", help=f"기준일 {plan.current_date:%Y-%m-%d}")
    color = STAGE_COLOR[plan.stage]
    c2.markdown(f"""<div style="border-left:8px solid {color};padding:10px 16px;border-radius:6px;
        background:{color}14"><div style="font-size:0.85rem;color:#6b7280">현재 단계 {plan.stage}/7</div>
        <div style="font-size:1.8rem;font-weight:700;color:{color}">{plan.stage_name}</div></div>""",
                unsafe_allow_html=True)
    c3.metric("신뢰도 점수", f"{plan.signal.score} / 100" if plan.signal else "-")
    st.markdown(md(f"**한 줄 요약** — {plan.reasons[0]}"))

    # 타점 표
    table = plan_table(plan)
    if not table.empty:
        st.subheader("타점")
        st.dataframe(table, hide_index=True, use_container_width=True)
    if plan.missing:
        st.subheader("부족한 조건")
        for m in plan.missing:
            st.markdown(md(f"- {m}"))

    # 숲
    st.subheader("숲 — 일봉 전체 흐름")
    views = ["신호 주변", "최근 2년", "전체"]
    view = st.radio("기간", views, index=0 if (plan.signal or plan.bottom) else 1, horizontal=True,
                    label_visibility="collapsed")
    fig, hidden = forest_chart(df, plan, view)
    st.plotly_chart(fig, use_container_width=True)
    if hidden:
        st.caption("화면 밖 레벨: " + ", ".join(hidden) + " (차트를 축소하면 보입니다)")

    # 나무
    if plan.signal is not None:
        fig2, label = tree_chart(df, hourly, plan, p)
        st.subheader(f"나무 — 신호 전후 {label}")
        st.plotly_chart(fig2, use_container_width=True)

    # 근거
    st.subheader("근거")
    for r in plan.reasons[1:] or plan.reasons:
        st.markdown(md(f"- {r}"))
    if plan.signal is not None:
        st.markdown("- 상승은 보통 **N자형**(오르고 → 쉬고 → 다시 오름)으로 갑니다. 신호 뒤 눌림은 기회로 봅니다.")
        with st.expander("신뢰도 점수 내역"):
            st.dataframe(pd.DataFrame([{"항목": k, "점수": v} for k, v in plan.signal.score_detail.items()]),
                         hide_index=True)

    if plan.history:
        with st.expander(f"과거 신호 목록 ({len(plan.history)}개)"):
            st.dataframe(pd.DataFrame([{
                "신호일": s.date.strftime("%Y-%m-%d"), "시가(손절선)": f"{s.open:,.0f}", "종가": f"{s.close:,.0f}",
                "거래량 배수": f"{s.volume_ratio:.1f}배", "등락률": f"{s.change_pct:+.1f}%",
                "쌍바닥 저점": f"{s.bottom.low1:,.0f} / {s.bottom.low2:,.0f}", "점수": s.score,
            } for s in reversed(plan.history)]), hide_index=True, use_container_width=True)

    st.divider()
    st.caption("⚠️ " + DISCLAIMER)


main()
