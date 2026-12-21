"""숲 레벨, 나무 지지선, 손절가, 매수·익절 계획, 현재 단계 판정 (순수 함수)."""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from pattern import (DoubleBottom, Params, Signal, detect_double_bottoms, find_signals,
                     forming_double_bottom, swing_points, volume_ratio, volume_spikes)

STAGES = {
    1: "신호 없음",
    2: "쌍바닥 형성 중",
    3: "신호 발생",
    4: "눌림 매수 구간 진입",
    5: "1레벨 도달",
    6: "손절 이탈",
    7: "추격 금지 / 관망",
}


def tick(price: float) -> int:
    """한국 주식 호가 단위."""
    for limit, t in ((2000, 1), (5000, 5), (20000, 10), (50000, 50), (200000, 100), (500000, 500)):
        if price < limit:
            return t
    return 1000


def round_tick(price: float | None) -> float | None:
    if price is None or not np.isfinite(price):
        return None
    t = tick(price)
    return float(round(price / t) * t)


@dataclass
class Plan:
    stage: int
    current_price: float
    current_date: pd.Timestamp
    signal: Signal | None = None
    bottom: DoubleBottom | None = None      # 신호의 쌍바닥 또는 형성 중인 쌍바닥
    entry1: float | None = None             # 1차(돌파) 매수가 = 신호일 종가
    zone_low: float | None = None           # 2차(눌림) 매수 구간
    zone_high: float | None = None
    support: float | None = None            # 나무의 단기 저항→지지 가격
    support_source: str = ""                # '60분봉' / '일봉' / '쌍바닥 넥라인' / '신호 양봉 중간'
    support_touches: int = 0
    stop: float | None = None               # 신호일 시가
    ref_stop: float | None = None           # 쌍바닥 두 번째 저점
    targets: list[float] = field(default_factory=list)  # 1·2·3레벨
    rr: float | None = None                 # 2차 매수 구간 중간 기준 손익비 (1레벨/손절)
    accumulation_dates: list[pd.Timestamp] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # 신호 없음일 때 부족한 조건
    history: list[Signal] = field(default_factory=list)

    @property
    def stage_name(self) -> str:
        return STAGES[self.stage]


def _cluster(prices: list[float], pct: float) -> list[list[float]]:
    """가까운 가격끼리(pct 이내) 묶는다."""
    groups: list[list[float]] = []
    for x in sorted(prices):
        if groups and x <= groups[-1][0] * (1 + pct):
            groups[-1].append(x)
        else:
            groups.append([x])
    return groups


def forest_levels(df: pd.DataFrame, ref_price: float, p: Params, n_levels: int = 3) -> list[float]:
    """숲(긴 일봉)의 주요 고점·저점·급등 출발점 중 ref_price 위의 가격을 가까운 순으로 n개.

    지금보다 위에 있는 과거 큰 저점은 '지지였다가 깨진 자리'라 이제 저항이 된다.
    가까운 후보끼리 묶은 뒤 묶음의 가장 낮은 가격(먼저 만나는 저항)을 레벨로 쓴다.
    """
    if df.empty:
        return []
    high, low = df["High"].to_numpy(float), df["Low"].to_numpy(float)
    cands = [high[i] for i in swing_points(high, p.forest_order, "high")]
    cands += [low[i] for i in swing_points(low, p.forest_order, "low")]
    # 급등 출발점: 과거에 큰 거래량으로 크게 오른 양봉의 시가
    ratio = volume_ratio(df, p)
    chg = df["Close"].pct_change() * 100
    big = (df["Close"] > df["Open"]) & (chg >= 15) & (ratio >= 3)
    cands += df.loc[big, "Open"].astype(float).tolist()
    cands.append(float(high.max()))                       # 역사적 고점
    above = [c for c in cands if c > ref_price * 1.03]
    levels = [min(g) for g in _cluster(above, p.level_min_gap)]
    return [round_tick(x) for x in levels[:n_levels]]


def tree_support(daily: pd.DataFrame, sig: Signal, p: Params,
                 hourly: pd.DataFrame | None = None) -> tuple[float, str, int]:
    """신호일 직전 '나무' 구간에서 여러 번 막혔던 단기 고점(돌파 후 지지선).

    ±1.5% 안에 여러 번 닿은 고가 가격대 중 가장 높은 것을 고른다.
    눌림이 오면 위에서부터 처음 만나는 지지선이기 때문이다.
    """
    start_i = max(0, sig.idx - p.tree_lookback)
    start_date, sig_date = daily.index[start_i], daily.index[sig.idx].normalize()
    source, highs, min_touch = "일봉", None, 2
    if hourly is not None and not hourly.empty:
        h = hourly[(hourly.index >= start_date) & (hourly.index < sig_date)]
        if len(h) >= 30:
            highs, source, min_touch = h["High"].to_numpy(float), "60분봉", 3   # 60분봉은 모든 봉의 고가
    if highs is None:
        hh = daily["High"].iloc[start_i:sig.idx].to_numpy(float)
        highs = np.array([hh[i] for i in swing_points(hh, 2, "high", strict=False)])

    lo, hi = sig.open * 1.005, sig.close
    cand = np.array([x for x in highs if lo < x < hi])
    for top in sorted(set(cand), reverse=True):
        near = cand[np.abs(cand / top - 1) <= 0.015]
        if len(near) >= min_touch:
            return float(np.median(near)), source, len(near)
    neck = sig.bottom.neckline
    if lo < neck < hi:
        return float(neck), "쌍바닥 넥라인", 1
    return (sig.open + sig.close) / 2, "신호 양봉 중간", 0


def _won(x: float | None) -> str:
    return "-" if x is None else f"{x:,.0f}원"


def build_plan(df: pd.DataFrame, p: Params | None = None, hourly: pd.DataFrame | None = None) -> Plan:
    """일봉(필요하면 60분봉)으로 현재 단계와 타점을 계산한다."""
    p = p or Params()
    n = len(df)
    cur = float(df["Close"].iloc[-1])
    plan = Plan(stage=1, current_price=cur, current_date=df.index[-1])
    signals = find_signals(df, p)
    plan.history = signals

    latest = signals[-1] if signals else None
    if latest is not None and latest.idx >= n - 1 - p.signal_valid_days:
        _plan_with_signal(plan, df, latest, p, hourly)
        return plan

    # --- 유효한 신호가 없을 때 ---
    plan.targets = forest_levels(df, cur, p)
    db = forming_double_bottom(df, p)
    if db is not None:
        plan.stage, plan.bottom, plan.ref_stop = 2, db, round_tick(db.low2)
        plan.reasons += [
            f"{df.index[db.i1]:%Y-%m-%d} 저점 {_won(db.low1)}(왼쪽 엉덩이) → 반등 고점 {_won(db.neckline)} → "
            f"{df.index[db.i2]:%Y-%m-%d} 저점 {_won(db.low2)}(오른쪽 엉덩이)로 쌍바닥이 만들어졌습니다.",
            f"아직 평소의 {p.vol_mult:g}배 넘는 거래량으로 오른 양봉이 없습니다. 신호가 나오면 그날 시가가 손절선이 됩니다.",
            f"그 전에 {_won(db.low2)} 아래로 깨지면 쌍바닥은 무효입니다.",
        ]
        return plan

    recent = df.iloc[-250:]
    sub_dbs = [d for d in detect_double_bottoms(df, p) if d.i2 >= n - 250]
    spikes_recent = int(volume_spikes(df, p).iloc[-250:].sum())
    drop = 1 - cur / float(recent["High"].max())
    if not sub_dbs:
        plan.missing.append("최근 1년 안에 쌍바닥(바닥을 두 번 지킨 모양)이 없습니다.")
    if spikes_recent == 0:
        plan.missing.append(f"최근 1년 안에 평소의 {p.vol_mult:g}배 넘는 거래량으로 오른 양봉이 없습니다.")
    elif sub_dbs:
        plan.missing.append("쌍바닥과 거래량 폭발이 순서대로(쌍바닥 → 거래량) 이어진 적이 최근에는 없습니다.")
    if drop < p.min_drop:
        plan.missing.append(f"1년 고점 대비 {drop:.0%} 하락이라 '바닥권'으로 보기 어렵습니다(기준 {p.min_drop:.0%}).")
    if latest is not None:
        plan.missing.append(f"마지막 신호는 {latest.date:%Y-%m-%d}({n - 1 - latest.idx}봉 전)로 유효 기간"
                            f"({p.signal_valid_days}봉)이 지났습니다.")
    plan.reasons.append("기법 조건이 맞지 않아 매수 구간을 만들지 않았습니다. 관심 종목에 넣고 지켜보세요.")
    return plan


def _plan_with_signal(plan: Plan, df: pd.DataFrame, sig: Signal, p: Params, hourly) -> None:
    n, cur = len(df), plan.current_price
    db = sig.bottom
    plan.signal, plan.bottom = sig, db
    plan.entry1 = round_tick(sig.close)
    plan.stop = round_tick(sig.open)
    plan.ref_stop = round_tick(db.low2)

    support, source, touches = tree_support(df, sig, p, hourly)
    plan.support, plan.support_source, plan.support_touches = round_tick(support), source, touches
    zl = max(support, sig.open * 1.005)
    zh = min(support * (1 + p.zone_pct), sig.close)
    plan.zone_low, plan.zone_high = round_tick(zl), round_tick(max(zh, zl))

    # 숲: 신호일 이전의 과거 차트에서 신호일 종가 위 레벨
    plan.targets = forest_levels(df.iloc[:sig.idx], sig.close, p)
    if plan.targets:
        mid = (plan.zone_low + plan.zone_high) / 2
        risk = mid - plan.stop
        plan.rr = (plan.targets[0] - mid) / risk if risk > 0 else None

    post = df.iloc[sig.idx + 1:]
    # 매집/추가 상승 신호로 기준봉이 갱신된 날들
    plan.accumulation_dates = [df.index[i] for i in sig.chain[1:]]

    stop_broken = cur < plan.stop or (not post.empty and (post["Close"] < plan.stop).any())
    l1_hit = bool(plan.targets) and (not post.empty and post["High"].max() >= plan.targets[0])
    new_high = not post.empty and cur >= post["Close"].max() and cur > sig.close * 1.08
    chase = cur >= sig.close * (1 + p.chase_pct) or new_high

    if stop_broken:
        plan.stage = 6
    elif l1_hit:
        plan.stage = 5
    elif plan.zone_low <= cur <= plan.zone_high:
        plan.stage = 4
    elif chase:
        plan.stage = 7
    else:
        plan.stage = 3

    # --- 근거 문장 ---
    d = df.index
    plan.reasons += [
        f"쌍바닥: {d[db.i1]:%Y-%m-%d} 저점 {_won(db.low1)}(왼쪽 엉덩이) → 반등 고점 {_won(db.neckline)} → "
        f"{d[db.i2]:%Y-%m-%d} 저점 {_won(db.low2)}(오른쪽 엉덩이). 이전 고점 {_won(db.prior_high)}에서 "
        f"{db.drop_pct:.0%} 빠진 바닥권입니다.",
        f"신호일: {sig.date:%Y-%m-%d}에 평소의 {sig.volume_ratio:.1f}배 거래량으로 {sig.change_pct:+.1f}% 양봉 "
        f"→ 이날 시가 {_won(plan.stop)}이 손절선입니다(큰돈이 처음 들어온 자리).",
        f"나무: 신호 전 {source}에서 {touches}번 막혔던 {_won(plan.support)}이 돌파 후 지지선이 됩니다 "
        f"→ 2차(눌림) 매수 구간 {_won(plan.zone_low)} ~ {_won(plan.zone_high)}." if touches >= 2 else
        f"나무: 신호 전 여러 번 막힌 단기 고점이 뚜렷하지 않아 {source} {_won(plan.support)}을 눌림 지지선으로 씁니다 "
        f"→ 2차 매수 구간 {_won(plan.zone_low)} ~ {_won(plan.zone_high)}.",
    ]
    if plan.targets:
        lv = ", ".join(f"{i + 1}레벨 {_won(t)}" for i, t in enumerate(plan.targets))
        plan.reasons.append(f"숲: 과거 차트의 주요 고점·저점(지지→저항)·급등 출발점 기준 {lv}. "
                            f"1레벨에서 절반 익절, 나머지는 2레벨까지 보되 손절선 이탈 시 정리합니다.")
    else:
        plan.reasons.append("숲: 신호일 위로 과거 저항이 없습니다(신고가 영역). 목표가는 추세가 꺾일 때까지 보유로 대신합니다.")
    if db.dry_ratio <= 0.7:
        plan.reasons.append(f"바닥 구간 거래량이 이전의 {db.dry_ratio:.0%} 수준으로 말라 있었습니다(좋은 신호).")
    if plan.accumulation_dates:
        steps = " → ".join(f"{d[i]:%Y-%m-%d}" for i in sig.chain)
        plan.reasons.append(f"매집/추가 상승 신호: 기준봉 {steps}. 앞서보다 큰 거래량으로 단기 고점을 뚫을 때마다 "
                            f"기준봉과 손절선(그날 시가)을 올렸습니다.")
    if plan.rr is not None and plan.rr < 1:
        plan.warnings.append(f"손익비가 1:{plan.rr:.1f}로 낮습니다. 1레벨까지 남은 수익보다 손절 위험이 큽니다.")
    if plan.zone_low and (plan.zone_low / plan.stop - 1) < 0.01:
        plan.warnings.append("매수 구간이 손절선과 거의 붙어 있어 작은 흔들림에도 손절될 수 있습니다.")
    ma20 = df["Close"].rolling(20).mean().iloc[-1]
    if plan.stage in (3, 4, 5) and np.isfinite(ma20) and cur < ma20:
        plan.warnings.append("현재가가 20일선 아래입니다(옵션 기준: 보유 물량 정리 검토).")

    stage_msg = {
        3: "신호가 나왔습니다. 1차(돌파)는 비중 50% 이내로만, 핵심은 눌림 구간까지 기다리는 것입니다.",
        4: "현재가가 눌림 매수 구간 안에 있습니다. 분할 매수 구간이며, 손절선 이탈 시 바로 정리합니다.",
        5: "1레벨 목표에 도달했습니다. 보유 물량의 절반 익절 구간입니다. 새로 사는 것은 추격 매수입니다.",
        6: f"신호일 시가 {_won(plan.stop)} 아래로 마감한 적이 있어 이 신호는 무효(하방 추세)입니다.",
        7: "신호 이후 이미 많이 올랐습니다. 추격 매수 대신 눌림 구간까지 내려오는지 지켜보세요.",
    }
    plan.reasons.insert(0, stage_msg[plan.stage])
