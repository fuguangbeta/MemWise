# -*- coding: utf-8 -*-
"""6.0.167 AD-1：PF 代价尺统一（设计见 docs/adaptive-design.md §3）。

此前两把尺：
  - judger.check_feedback: allowed_pf = max(120, 50*dt, freed_MB*10, passes*40) + own
  - ProcScoreBoard: PF_BASE = 40（对每个进程固定）

现在统一为「该进程每次清理的 PF 预期代价」= profile.cost_ewma（学习层已有）：
  判定（ok）: allowed_pf = own + max(120, 50*dt, 40*passes, 1.5*expected, 10*freed_MB)
  评分（罚）: excess_pf = max(0, pf_delta - expected)
无历史时 expected = 40*passes -> 与旧公式等价（passes=2 时 1.5*80=120=噪声底）。
"""

PF_DEFAULT_PER_PASS = 40.0
PF_EXPECT_MARGIN = 1.5
PF_FREED_RATE = 10.0
PF_NOISE_FLOOR = 120.0
PF_NOISE_RATE = 50.0


def expected_cost(profile, passes):
    """一次清理的预期 PF 总代价。有画像（≥3 次清理且 cost_ewma>0）用 cost_ewma，否则 40×passes。"""
    try:
        if profile is not None and int(getattr(profile, "clean_count", 0) or 0) >= 3:
            c = float(getattr(profile, "cost_ewma", 0.0) or 0.0)
            if c > 0:
                return c
    except Exception:
        pass
    return PF_DEFAULT_PER_PASS * max(1, int(passes or 1))


def allowed_pf(own_pf, expected, freed_bytes, passes, dt):
    """ok 门槛：own（自身速率）+ max(噪声底, 40×passes, 1.5×expected, 10×freed_MB)。"""
    try:
        _dt = max(0.0, float(dt))
    except Exception:
        _dt = 1.0
    try:
        _mb = max(0.0, float(freed_bytes or 0)) / float(1 << 20)
    except Exception:
        _mb = 0.0
    try:
        _exp = float(expected or 0.0)
    except Exception:
        _exp = 0.0
    return float(own_pf or 0.0) + max(PF_NOISE_FLOOR, PF_NOISE_RATE * _dt,
                                     PF_DEFAULT_PER_PASS * max(1, int(passes or 1)),
                                     PF_EXPECT_MARGIN * _exp, PF_FREED_RATE * _mb)


def excess_pf(pf_delta, expected):
    """超出预期代价的部分（评分惩罚用），最少 0。"""
    try:
        return max(0.0, float(pf_delta or 0.0) - float(expected or 0.0))
    except Exception:
        return 0.0
