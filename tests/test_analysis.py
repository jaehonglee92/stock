import numpy as np
import pandas as pd
import pytest

from levels import build_plan, forest_levels, round_tick
from pattern import Params, detect_double_bottoms, find_signals, volume_spikes

SIGNAL = 241


def _path(points):
    """(위치, 가격) 꼭짓점을 직선으로 이은 종가 배열."""
    xs, ys = zip(*points)
    return np.interp(np.arange(xs[-1] + 1), xs, ys)


def make_df(signal_bullish=True, after=None, double_bottom=True):
    if double_bottom:
        close = _path([(0, 12000), (40, 20000), (80, 13000), (110, 15000), (200, 10000),
                       (215, 11200), (230, 10100)])
    else:
        close = _path([(0, 12000), (40, 20000), (80, 13000), (110, 15000), (230, 9000)])
    close = list(close)
    close += [10250, 10400] * 5                       # 231~240 횡보: 고점 약 10,500에서 여러 번 막힘
    close.append(11800 if signal_bullish else 10350)  # 241 신호일
    close += after if after is not None else [11500, 11200, 10900, 10700, 10600, 10650, 10600, 10620, 10600]
    close = np.array(close, float)

    open_ = np.r_[close[0], close[:-1]]
    if signal_bullish:
        open_[SIGNAL] = 10350
    else:
        open_[SIGNAL] = 11800
    high = np.where(close >= open_, close * 1.01, open_ * 1.003)  # 하락 봉은 윗꼬리가 짧다
    low = np.minimum(open_, close) * 0.99

    vol = np.full(len(close), 100_000.0)
    vol[110:200] = 120_000
    vol[200:SIGNAL] = 50_000                          # 바닥에서 거래량 마름
    vol[SIGNAL] = 500_000                             # 평소의 10배
    vol[SIGNAL + 1:] = 150_000
    idx = pd.bdate_range("2024-01-01", periods=len(close))
    return pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)


def test_signal_detected_on_volume_day():
    sigs = find_signals(make_df(), Params())
    assert sigs and sigs[-1].idx == SIGNAL
    s = sigs[-1]
    assert s.volume_ratio >= 2
    assert 190 <= s.bottom.i1 <= 205 and 225 <= s.bottom.i2 <= 240


def test_stop_is_signal_open_and_levels_ordered():
    plan = build_plan(make_df())
    assert plan.signal is not None
    assert plan.stop == round_tick(10350)
    assert plan.stop < plan.zone_low <= plan.zone_high < plan.targets[0]
    assert plan.zone_high <= plan.entry1
    assert plan.targets == sorted(plan.targets)
    assert plan.rr is not None and plan.rr > 1


def test_tree_support_is_repeated_short_high():
    plan = build_plan(make_df())
    assert plan.support_touches >= 2
    assert 10400 <= plan.support <= 10600           # 횡보 구간 고점 약 10,500


def test_forest_levels_from_past_highs_and_lows():
    plan = build_plan(make_df())
    assert plan.targets[0] == pytest.approx(12870, rel=0.02)   # 80번째 봉 저점 (과거 지지 → 이제 저항)
    assert plan.targets[1] == pytest.approx(15150, rel=0.02)   # 110번째 봉 고점
    assert plan.targets[2] == pytest.approx(20200, rel=0.02)   # 40번째 봉 고점


def test_signal_upgrades_on_stronger_breakout():
    # 신호 후 눌렸다가, 신호일보다 큰 거래량으로 단기 고점을 뚫는 양봉 → 기준봉·손절선 갱신
    df = make_df(after=[11500, 11300, 11400, 12400])
    last = len(df) - 1
    df.iloc[last, df.columns.get_loc("Open")] = 11450
    df.iloc[last, df.columns.get_loc("Volume")] = 900_000
    plan = build_plan(df)
    assert plan.signal.chain == [SIGNAL, last]
    assert plan.stop == round_tick(11450)


def test_stage_pullback_zone():
    assert build_plan(make_df()).stage == 4


def test_stage_stop_broken():
    plan = build_plan(make_df(after=[11000, 10500, 10200, 10000, 9900]))
    assert plan.stage == 6


def test_stage_level1_reached():
    plan = build_plan(make_df(after=[12500, 13500, 14500, 15300, 15000]))
    assert plan.stage == 5


def test_stage_chase():
    # 1레벨(12,870) 아래에서 신호일 종가 대비 +5% 이상 오른 상태
    plan = build_plan(make_df(after=[12100, 12300, 12500]), Params(chase_pct=0.05))
    assert plan.stage == 7


def test_stage_signal_waiting():
    plan = build_plan(make_df(after=[11900, 11700, 11600]))
    assert plan.stage == 3


def test_falling_volume_is_not_signal():
    df = make_df(signal_bullish=False)
    assert not volume_spikes(df, Params()).iloc[SIGNAL]
    assert all(s.idx != SIGNAL for s in find_signals(df, Params()))


def test_no_double_bottom_no_signal():
    df = make_df(double_bottom=False)
    assert not [s for s in find_signals(df, Params()) if s.idx == SIGNAL]
    plan = build_plan(df)
    assert plan.stage in (1, 2)
    assert plan.stop is None


def test_double_bottom_rejects_deep_break():
    df = make_df()
    df.iloc[220, df.columns.get_loc("Low")] = 9000   # 사이에서 첫 저점을 크게 깸
    assert not [d for d in detect_double_bottoms(df, Params()) if d.i1 < 220 < d.i2]


def test_forest_levels_above_reference_only():
    df = make_df()
    lv = forest_levels(df.iloc[:SIGNAL], 11800, Params())
    assert all(x > 11800 for x in lv) and len(lv) <= 3
