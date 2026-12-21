"""쌍바닥 + 거래량 신호 탐지 (순수 함수, 화면과 무관).

입력 DataFrame은 날짜 인덱스와 Open/High/Low/Close/Volume 열을 가진 일봉이다.
위치는 모두 정수 인덱스(iloc 기준)로 다룬다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd


@dataclass
class Params:
    """기법 수치. 화면 사이드바에서 바꿀 수 있다."""
    swing_order: int = 5          # 스윙 저점/고점 판정: 좌우 N봉 중 극값
    bottom_tol: float = 0.05      # 쌍바닥 두 저점 허용 오차(±)
    higher_low_max: float = 0.15  # 두 번째 저점이 이만큼까지 높아도 '높인 저점'으로 인정
    min_gap: int = 10             # 두 저점 사이 최소 봉 수
    max_gap: int = 80             # 두 저점 사이 최대 봉 수
    min_rebound: float = 0.05     # 두 저점 사이 반등 폭 최소
    min_drop: float = 0.20        # 첫 저점 이전 고점 대비 최소 하락 폭
    drop_lookback: int = 120      # 이전 고점을 찾는 기간(봉)
    vol_mult: float = 2.0         # 거래량 폭발 배수
    vol_avg_days: int = 20        # 평균 거래량 기간
    max_wait: int = 40            # 두 번째 저점 후 거래량 신호를 기다리는 최대 봉 수
    signal_valid_days: int = 60   # 신호를 '현재 유효'로 보는 기간(봉)
    forming_recent_days: int = 20 # 이 기간 안의 쌍바닥은 '형성 중'으로 표시
    zone_pct: float = 0.025       # 눌림 매수 구간 폭
    chase_pct: float = 0.15       # 신호일 종가 대비 이만큼 오르면 추격 금지
    level_min_gap: float = 0.10   # 숲 레벨끼리 최소 간격
    forest_order: int = 20        # 숲 레벨용 스윙 고점 판정 폭
    tree_lookback: int = 30       # 신호일 이전 나무 구간(봉)


@dataclass
class DoubleBottom:
    i1: int               # 왼쪽 엉덩이 위치
    i2: int               # 오른쪽 엉덩이 위치
    low1: float
    low2: float
    neckline: float       # 두 저점 사이 반등 고점
    prior_high: float     # 첫 저점 이전 고점
    drop_pct: float       # prior_high 대비 하락률
    dry_ratio: float      # 바닥 구간 평균 거래량 / 이전 구간 평균 거래량


@dataclass
class Signal:
    idx: int
    date: pd.Timestamp
    open: float
    high: float
    low: float
    close: float
    volume: float
    volume_ratio: float   # 평균 대비 배수
    change_pct: float     # 전일 대비 등락률(%)
    bottom: DoubleBottom
    score: int = 0
    score_detail: dict = field(default_factory=dict)
    chain: list[int] = field(default_factory=list)  # 첫 신호 → 갱신된 기준봉들 (마지막 = idx)


def swing_points(s: pd.Series | np.ndarray, order: int, kind: str, strict: bool = True) -> list[int]:
    """좌우 order봉 안에서 가장 낮은(kind='low') / 높은(kind='high') 봉의 위치.

    오른쪽으로 order봉이 확인된 점만 인정한다(아직 확정 안 된 최근 봉 제외).
    strict=True면 같은 값이 이어질 때 첫 봉만 쓴다. False면 같은 값도 모두 쓴다
    (같은 가격에서 여러 번 막힌 횟수를 셀 때).
    """
    a = np.asarray(s, dtype=float)
    n = len(a)
    out = []
    for i in range(n - order):
        left = max(0, i - order)
        win = a[left:i + order + 1]
        first = not strict or i == left
        if kind == "low":
            ok = a[i] == win.min() and (first or a[i] < a[left:i].min())
        else:
            ok = a[i] == win.max() and (first or a[i] > a[left:i].max())
        if ok:
            out.append(i)
    return out


def volume_ratio(df: pd.DataFrame, p: Params) -> pd.Series:
    """당일 거래량 / 직전 N일 평균 거래량 (당일 제외)."""
    avg = df["Volume"].shift(1).rolling(p.vol_avg_days, min_periods=max(5, p.vol_avg_days // 2)).mean()
    return df["Volume"] / avg.replace(0, np.nan)


def volume_spikes(df: pd.DataFrame, p: Params) -> pd.Series:
    """상승을 만든 거래량 폭발: 양봉 + 전일 대비 상승 + 평균 대비 vol_mult배 이상."""
    ratio = volume_ratio(df, p)
    bull = (df["Close"] > df["Open"]) & (df["Close"] > df["Close"].shift(1))
    return bull & (ratio >= p.vol_mult)


def detect_double_bottoms(df: pd.DataFrame, p: Params) -> list[DoubleBottom]:
    low, high, vol = df["Low"].to_numpy(float), df["High"].to_numpy(float), df["Volume"].to_numpy(float)
    lows = swing_points(low, p.swing_order, "low")
    result = []
    for a, i1 in enumerate(lows):
        l1 = low[i1]
        if l1 <= 0:
            continue
        start = max(0, i1 - p.drop_lookback)
        if i1 - start < 5:
            continue
        prior_high = high[start:i1].max()
        if prior_high < l1 * (1 + p.min_drop):          # 1) 하락 후 바닥권
            continue
        for i2 in lows[a + 1:]:
            gap = i2 - i1
            if gap < p.min_gap:
                continue
            if gap > p.max_gap:
                break
            l2 = low[i2]
            if l2 < l1 * (1 - p.bottom_tol) or l2 > l1 * (1 + p.higher_low_max):
                continue                                  # 2) 비슷한 가격 또는 높인 저점
            if low[i1:i2 + 1].min() < l1 * (1 - p.bottom_tol):
                continue                                  # 사이에서 첫 저점을 크게 깨면 탈락
            neck = high[i1:i2].max()
            if neck < l1 * (1 + p.min_rebound):
                continue                                  # 반등이 있어야 쌍바닥
            prev_vol = vol[start:i1].mean()
            dry = vol[i1:i2 + 1].mean() / prev_vol if prev_vol > 0 else 1.0
            result.append(DoubleBottom(i1, i2, l1, l2, neck, prior_high,
                                       1 - l1 / prior_high, float(dry)))
    return result


def _score(db: DoubleBottom, ratio: float, chg: float, p: Params) -> tuple[int, dict]:
    detail = {
        "거래량 배수": round(35 * min(max(ratio - 1, 0) / 9, 1), 1),          # 10배면 만점
        "상승폭": round(25 * min(max(chg, 0) / 30, 1), 1),                    # +30%면 만점
        "쌍바닥 모양": 15.0 if db.low2 <= db.low1 * (1 + p.bottom_tol) else 10.0,
        "바닥 거래량 마름": 15.0 if db.dry_ratio <= 0.7 else (8.0 if db.dry_ratio <= 1.0 else 0.0),
        "하락 깊이": round(10 * min(db.drop_pct / 0.5, 1), 1),
    }
    return int(round(sum(detail.values()))), detail


def find_signals(df: pd.DataFrame, p: Params) -> list[Signal]:
    """쌍바닥 뒤 '상승 거래량 폭발' 기준봉(신호일)을 모은다. 날짜 순.

    첫 거래량 폭발 뒤에 '더 큰 거래량 + 직전 10봉 고점 돌파' 양봉이 나오면
    그날이 새 기준봉이 된다(영상: 앞서보다 강한 거래량으로 단기 고점을 뚫으면 매집).
    """
    if len(df) < p.vol_avg_days + 10:
        return []
    ratio = volume_ratio(df, p).to_numpy(float)
    spikes = volume_spikes(df, p).to_numpy(bool)
    low = df["Low"].to_numpy(float)
    open_ = df["Open"].to_numpy(float)
    close = df["Close"].to_numpy(float)
    vol = df["Volume"].to_numpy(float)
    prev10 = df["High"].shift(1).rolling(10, min_periods=1).max().to_numpy(float)
    n = len(df)

    def chain_from(k0: int) -> list[int]:
        chain = [k0]
        for k in range(k0 + 1, n):
            ref = chain[-1]
            if close[k] < open_[ref] or k - ref > p.signal_valid_days:
                break                                     # 손절선 이탈 또는 오래됨
            if spikes[k] and vol[k] > vol[ref] and close[k] > prev10[k]:
                chain.append(k)
        return chain

    chains: dict[int, list[int]] = {}
    best: dict[int, DoubleBottom] = {}
    for db in detect_double_bottoms(df, p):
        for k0 in range(db.i2 + 1, min(n, db.i2 + p.max_wait + 1)):
            if low[k0] < db.low2 * (1 - p.bottom_tol):
                break                                     # 바닥이 깨지면 무효
            if spikes[k0]:
                if k0 not in chains:
                    chains[k0] = chain_from(k0)
                k = chains[k0][-1]
                cur = best.get(k)
                # 같은 기준봉이면 진짜 바닥(더 낮은 두 번째 저점)을 쓴다
                if cur is None or db.low2 < cur.low2 or (db.low2 == cur.low2 and db.i2 > cur.i2):
                    best[k] = db
                break

    by_end = {c[-1]: c for c in chains.values()}
    signals = []
    for k in sorted(best):
        db = best[k]
        row = df.iloc[k]
        chg = (close[k] / close[k - 1] - 1) * 100 if k > 0 else 0.0
        score, detail = _score(db, ratio[k], chg, p)
        signals.append(Signal(k, df.index[k], float(row.Open), float(row.High), float(row.Low),
                              float(row.Close), float(row.Volume), float(ratio[k]), float(chg),
                              db, score, detail, by_end[k]))
    return signals


def forming_double_bottom(df: pd.DataFrame, p: Params) -> DoubleBottom | None:
    """최근에 만들어졌고 아직 거래량 신호가 없는 쌍바닥 (가장 최근 것)."""
    n = len(df)
    spikes = volume_spikes(df, p).to_numpy(bool)
    low = df["Low"].to_numpy(float)
    cands = [db for db in detect_double_bottoms(df, p) if db.i2 >= n - 1 - p.forming_recent_days]
    for db in sorted(cands, key=lambda d: d.i2, reverse=True):
        after = slice(db.i2 + 1, n)
        if spikes[after].any():
            continue
        if (low[after] < db.low2 * (1 - p.bottom_tol)).any():
            continue
        return db
    return None
