# -*- coding: utf-8 -*-
"""忙时内存压力控制器（2026-12-17 四模式重构）。

设计：
- 1s 级闭环：不依赖 idle；只看内存是否超过模式目标、冷却、鼠标拖拽/游戏守卫；
- full：逐进程系统级后台回收（保护桌面/任务栏/自身/前台/硬关键）+ standby/low；失败回退壳层；
- extreme：保持全面，MemoryEmptyWorkingSets + standby/low；
- deep：系统壳层后台组件逐进程（保护界面/前台，不全局）；normal：不碰系统项；
- 统计按 60s 窗口由 engine 汇总，控制器不写日志、不刷 UI。
"""
import threading
import time

from core import winapi
from core.modes import effective_target, get_policy


class MemoryPressureController:
    def __init__(self, cleaner, judger, efis, cfg, tick_s=1.0):
        self.cleaner = cleaner
        self.judger = judger
        self.efis = efis
        self.cfg = cfg
        self.tick_s = float(tick_s)
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._last_global = 0.0
        self._last_shell = 0.0
        self._win = self._new_window()

    @staticmethod
    def _new_window():
        return {"target": 0.0, "ticks": 0, "pct_sum": 0.0, "pct_min": 1000.0,
                "pct_max": 0.0, "above": 0, "global_rounds": 0, "shell_rounds": 0,
                "guard_skips": 0, "cpu": 0.0}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="memwise-pressure", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def join(self, timeout=2.0):
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _run(self):
        while not self._stop.is_set():
            _t0 = time.monotonic()
            try:
                self.tick()
            except Exception:
                pass
            _wait = max(0.05, self.tick_s - (time.monotonic() - _t0))
            self._stop.wait(_wait)

    def _target_for(self, mode):
        _ep = None
        try:
            _ep = (self.efis.get_params(mode) or {}).get("target_usage")
        except Exception:
            _ep = None
        return effective_target(mode, _ep)

    def tick(self, now=None, mem=None, mode=None, efis_target=None, game=None, dragging=None, manual=None):
        """一次决策。参数可注入（单元测试）；生产只传 now。"""
        now = time.time() if now is None else float(now)
        _cpu0 = time.thread_time()
        m = mem if mem is not None else winapi.get_memory_status()
        if not m:
            return
        pct = float(m.get("pct", 0.0) or 0.0)
        mode = mode if mode in ("normal", "deep", "full", "extreme") else str(self.cfg.get("clean_mode", "normal"))
        policy = get_policy(mode)
        target = effective_target(mode, efis_target) if efis_target is not None else self._target_for(mode)
        trigger = max(0.0, target - policy.trigger_margin)
        game = bool(self.cleaner.game_mode) if game is None else bool(game)
        dragging = bool(winapi.is_mouse_dragging()) if dragging is None else bool(dragging)
        manual = bool(getattr(self.cleaner, "_manual_run", False)) if manual is None else bool(manual)
        ops = self.cfg.get("clean_operations")
        ws_enabled = bool(policy.ignore_operations or (ops is None) or ("ws" in (ops or [])))
        _allow_sb = bool(policy.ignore_operations or (ops is None) or ("standby" in (ops or [])))
        # 统计窗口（始终记录，包括守卫跳过；60s 由 engine 取走并重置）
        with self._lock:
            w = self._win
            w["target"] = target
            w["ticks"] += 1
            w["pct_sum"] += pct
            w["pct_min"] = min(w["pct_min"], pct)
            w["pct_max"] = max(w["pct_max"], pct)
            if pct > target:
                w["above"] += 1
        if pct <= trigger or game or manual:
            if pct > target and (game or manual):
                with self._lock:
                    self._win["guard_skips"] += 1
        else:
            # 鼠标拖拽守卫：不是 idle；只在按住左键（拖窗/框选）时跳过，松手即恢复
            if policy.drag_guard and dragging:
                with self._lock:
                    self._win["guard_skips"] += 1
            elif policy.global_ws and ws_enabled:
                if now - self._last_global >= policy.global_cooldown_s:
                    _ok = False
                    try:
                        _ok, _freed = self.cleaner.reclaim_global(include_standby=_allow_sb, include_low=_allow_sb,
                                                                  protect=(mode != "extreme"))
                    except Exception:
                        _ok, _freed = False, 0
                    self._last_global = now
                    with self._lock:
                        self._win["global_rounds"] += 1
                    if not _ok and policy.system_shell:
                        if now - self._last_shell >= policy.shell_interval_s:
                            try:
                                self.cleaner.reclaim_shell(protect_foreground=policy.foreground_protect,
                                                           include_dwm=True,
                                                           protect_ui=(mode != "extreme"))
                            except Exception:
                                pass
                            self._last_shell = now
                            with self._lock:
                                self._win["shell_rounds"] += 1
            elif policy.system_shell and ws_enabled:
                if now - self._last_shell >= policy.shell_interval_s:
                    try:
                        self.cleaner.reclaim_shell(protect_foreground=policy.foreground_protect,
                                                   include_dwm=False,
                                                   protect_ui=(mode != "extreme"))
                    except Exception:
                        pass
                    self._last_shell = now
                    with self._lock:
                        self._win["shell_rounds"] += 1
        with self._lock:
            self._win["cpu"] += max(0.0, time.thread_time() - _cpu0)

    def window_stats(self, reset=True):
        """返回本 60s 窗口的忙时统计；reset=True 后重新开窗。"""
        with self._lock:
            w = dict(self._win)
            if reset:
                self._win = self._new_window()
        ticks = int(w.get("ticks") or 0)
        avg = (w.get("pct_sum", 0.0) / ticks) if ticks else 0.0
        w["avg"] = avg
        w["min"] = w.get("pct_min", 0.0) if ticks else 0.0
        w["max"] = w.get("pct_max", 0.0) if ticks else 0.0
        return w
