# -*- coding: utf-8 -*-
"""清理模式名称/别名/策略的单一来源（2026-12-17 第5段 D4-L5.1；2026-12-17 忙时重构）。"""
from dataclasses import dataclass

MODE_NAMES = ("normal", "deep", "full", "extreme")
MODE_ABBR = {"n": "normal", "d": "deep", "f": "full", "e": "extreme"}


@dataclass(frozen=True)
class ModePolicy:
    """模式清理哲学的唯一权威表（cleaner/engine/pressure/UI 均读它）。"""
    name: str
    target_cap: float          # 控制器目标上限；实际目标 = min(EFIS target_usage, cap)
    trigger_margin: float      # 提前量：pct > target - margin 即触发（保住目标线以下）
    global_ws: bool            # 是否允许系统级 MemoryEmptyWorkingSets
    global_cooldown_s: float   # 两次全局清空的最小间隔
    system_shell: bool         # 是否允许逐进程清系统壳层（normal 否；full/deep 保护界面，extreme 由全局覆盖）
    foreground_protect: bool   # 是否保护前台 PID 树（normal/deep/full 是；extreme 否）
    shell_interval_s: float    # 壳层逐进程清理的最小间隔（仅 deep/回退）
    game_skip_global: bool     # 游戏模式是否跳过全局/壳层
    drag_guard: bool           # 鼠标左键拖拽时跳过全局/壳层（不是 idle）
    ignore_operations: bool = False  # extreme 忽略 clean_operations 勾选


MODE_POLICIES = {
    "normal": ModePolicy("normal", 50.0, 0.0, False, 0.0, False, True, 0.0, True, True, False),
    "deep":   ModePolicy("deep",   40.0, 0.0, False, 0.0, True,  True, 5.0, True, True, False),
    "full":   ModePolicy("full",   30.0, 2.0, True,  6.0, True,  True,  2.0, True, True, False),
    "extreme": ModePolicy("extreme", 20.0, 2.0, True, 3.0, True, False, 1.0, False, True, True),
}


def get_policy(mode):
    return MODE_POLICIES.get(mode if mode in MODE_POLICIES else "normal", MODE_POLICIES["normal"])


def effective_target(mode, efis_target=None):
    """控制器目标：EFIS 自适应目标与模式上限取小；EFIS 缺失时用模式上限。"""
    cap = get_policy(mode).target_cap
    try:
        t = float(efis_target)
    except (TypeError, ValueError):
        return cap
    return max(0.0, min(t, cap))
