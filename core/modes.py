# -*- coding: utf-8 -*-
"""清理模式名称/别名/策略的单一来源（2026-12-17 第5段 D4-L5.1；2026-12-17 忙时重构）。"""
from dataclasses import dataclass

MODE_NAMES = ("normal", "deep", "full", "extreme")
MODE_ABBR = {"n": "normal", "d": "deep", "f": "full", "e": "extreme"}


@dataclass(frozen=True)
class ModePolicy:
    """模式清理哲学的唯一权威表（cleaner/engine/pressure/ops/UI 均读它）。"""
    name: str
    target: float              # 模式目标（唯一来源；EFIS 不再保存/调整目标）
    trigger_margin: float      # 提前量：pct > target - margin 即触发（保住目标线以下）
    target_cooldown_s: float   # 目标事务完成后到下次可提交的最小冷却（秒）
    kalman_r: float            # 学习器观测噪声初值（模式级固定；不参与 EFIS 自动调参）
    global_ws: bool            # 是否允许系统级 MemoryEmptyWorkingSets（仍需 ws+modified 授权）
    system_shell: bool         # 是否允许逐进程清系统壳层（normal 否；full/extreme 由全局覆盖）
    foreground_protect: bool   # 是否保护前台/输入安全（normal/deep/full 是；extreme 否——2026-12-19 用户裁决 D4-L1.3）
    shell_interval_s: float    # 壳层逐进程清理的最小间隔（仅 deep/回退）
    drag_guard: bool           # 鼠标左键拖拽时跳过目标提交（不是 idle）
    ignore_operations: bool = False  # extreme 忽略 clean_operations 勾选
    target_b_first: bool = False     # extreme：目标未达时不因“完成后仍高于目标”退避（B 优先）


MODE_POLICIES = {
    "normal":  ModePolicy("normal",  50.0, 0.0, 30.0, 5.0, False, False, True,  0.0, True, False, False),
    "deep":    ModePolicy("deep",    40.0, 0.0, 3.0,  4.0, False, True,  True,  5.0, True, False, False),
    "full":    ModePolicy("full",    30.0, 2.0, 3.0,  3.0, False, True,  True,  2.0, True, False, True),  # 2026-12-20 6.0.150 冷却 6→3s；B-first
    "extreme": ModePolicy("extreme", 20.0, 2.0, 3.0,  2.0, True,  True,  False, 1.0, True, True,  True),
}


def get_policy(mode):
    return MODE_POLICIES.get(mode if mode in MODE_POLICIES else "normal", MODE_POLICIES["normal"])


def effective_target(mode, efis_target=None):
    """模式目标唯一来源；efis_target 参数仅为旧调用方兼容，不再参与计算。"""
    return float(get_policy(mode).target)


# 2026-12-20 6.0.153：WS-FREEZE（自动冷进程工作集硬上限）参数表——四模式单一来源。
# None=关闭；ratio: cap=max(floor, ws_after*ratio)；per_window: 每窗最多新冻结 PID 数；pf_max: PF 增量阈值/60s
WS_FREEZE_POLICIES = {
    "normal": None,
    "deep": {"ratio": 1.50, "floor": 64 << 20, "per_window": 4, "pf_max": 300},
    "full": {"ratio": 1.25, "floor": 16 << 20, "per_window": 12, "pf_max": 300},
    "extreme": {"ratio": 1.10, "floor": 32 << 20, "per_window": 24, "pf_max": 300},
}


def get_ws_freeze_policy(mode):
    return WS_FREEZE_POLICIES.get(mode)
