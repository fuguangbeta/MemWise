# -*- coding: utf-8 -*-
"""FW-2.0 TargetController：1s 触发决策 / B 窗口；不直接调用任何系统清理 API。

真正的配对 reclaim/base/memory 事务在 core.ops + Memory Gate（cleaner._exec_lock）中执行；
本控制器只做：内存/目标/守卫采样、B 窗口统计、触发条件（触发线/静默/冷却/退避）与请求引擎提交。
"""
import threading
import time

from core import winapi
from core.modes import effective_target, get_policy

# 完成→下一次目标的最小冷却（秒）；不是 start-to-start；目标事务耗时自然叠加。
COOLDOWN_AFTER_END = {m: get_policy(m).target_cooldown_s for m in ('normal', 'deep', 'full', 'extreme')}
# 连续低产退避：单次 <64MB 不触发（实验 B1 噪声），连续 2 次后按 2^(n-1) 放大，上限 60s。
LOW_YIELD_BYTES = 64 << 20
LOW_YIELD_BYTES_FULL = 16 << 20  # 6.0.145：full 目标事务低产释放门槛（仍保留 >0 才算有效）
LOW_YIELD_MAX_COOLDOWN = 60.0
LOW_YIELD_MAX_COOLDOWN_FULL = 24.0  # 6.0.150：full 低产退避上限 24s（原 60s）
# 结果低产线：完成后占用仍高于目标 +1 个百分点，也视为低产（释放了但没压到目标附近）。
LOW_YIELD_OVER_MARGIN = 1.0


class TargetController:
    def __init__(self, cleaner, judger, efis, cfg, engine=None, tick_s=1.0):
        self.cleaner = cleaner
        self.judger = judger
        self.efis = efis
        self.cfg = cfg
        self.engine = engine
        self.tick_s = float(tick_s)
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._win = self._new_window()
        self._last_end = {}
        self._low_streak = {}
        self._gain_ewma = {}   # AD-4：每模式近期 target 事务释放量 EWMA（字节）
        self._gain_n = {}      # AD-4：样本数（≥5 才启用自适应低产线）
        self._mode_seen = None
        self._last_pct = None
        self._low_events = 0

    @staticmethod
    def _new_window():
        return {'target': 0.0, 'ticks': 0, 'pct_sum': 0.0, 'pct_min': 1000.0,
                'pct_max': 0.0, 'above': 0, 'guard_skips': 0, 'cpu': 0.0}

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name='memwise-target', daemon=True)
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
        # 目标单一来源：ModePolicy.target（EFIS 不再保存/调整目标）。
        return effective_target(mode)

    def low_yield_bytes(self, mode):
        """AD-4（6.0.188）：低产线 = clamp(1.0×gain EWMA, 0.5×原固定值, 原固定值)。
        6.0.187 真机 ly 诊断实测下限塌到 3MB，低产窗/冷却明显抬升；下限改为 base 的一半。
        样本 <5 或 ewma=0 → 原固定值（旧行为）。"""
        base = LOW_YIELD_BYTES_FULL if mode == "full" else LOW_YIELD_BYTES
        try:
            if int(self._gain_n.get(mode, 0)) >= 5 and float(self._gain_ewma.get(mode, 0.0)) > 0:
                return max(float(base) * 0.5, min(float(base), float(self._gain_ewma[mode]) * 1.0))
        except Exception:
            pass
        return base

    def cooldown_for(self, mode):
        base = COOLDOWN_AFTER_END.get(mode, 30.0)
        n = int(self._low_streak.get(mode, 0) or 0)
        cd = min((LOW_YIELD_MAX_COOLDOWN_FULL if mode == "full" else LOW_YIELD_MAX_COOLDOWN),
                 base * (2 ** (n - 1))) if n >= 2 else base
        try:
            from core.adaptive import ADAPT
            cd = cd * ADAPT.cooldown_mul(mode)
        except Exception:
            pass
        return cd

    def can_start(self, mode, now=None):
        now = time.time() if now is None else float(now)
        last = float(self._last_end.get(mode, 0.0) or 0.0)
        if last <= 0.0:
            return True
        return (now - last) >= self.cooldown_for(mode)

    def note_target_result(self, mode, gain_bytes, now=None, pct=None):
        """目标事务完成后的完成时点与退避：释放 <64MB 或完成后占用仍高于目标+1 都算低产。

        pct 缺省取控制器最近一次 1s 采样（生产路径）；不改变任何现有释放/账本统计。
        """
        now = time.time() if now is None else float(now)
        with self._lock:
            self._last_end[mode] = now
            try:
                gain = int(gain_bytes or 0)
            except Exception:
                gain = 0
            if pct is None:
                pct = self._last_pct
            over = False
            if pct is not None:
                try:
                    over = float(pct) > (self._target_for(mode) + LOW_YIELD_OVER_MARGIN)
                except Exception:
                    over = False
            # B-first 模式（extreme）：完成后仍高于目标不触发结果低产；只保留释放不足的真实无收益门槛。
            # normal/deep/full 保持成本优先：完成后仍高于目标+1 也退避。
            try:
                _b_first = bool(get_policy(mode).target_b_first)
            except Exception:
                _b_first = False
            try:
                self._gain_ewma[mode] = 0.75 * float(self._gain_ewma.get(mode, 0.0)) + 0.25 * max(0, int(gain_bytes or 0))
                self._gain_n[mode] = int(self._gain_n.get(mode, 0)) + 1
            except Exception:
                pass
            _low_bytes = self.low_yield_bytes(mode)
            if gain < _low_bytes or (over and not _b_first):
                self._low_streak[mode] = int(self._low_streak.get(mode, 0) or 0) + 1
                self._low_events += 1
            else:
                self._low_streak[mode] = 0

    def reset_mode_state(self, mode=None):
        with self._lock:
            if mode is None:
                self._last_end.clear(); self._low_streak.clear()
            else:
                self._last_end.pop(mode, None); self._low_streak.pop(mode, None)

    def tick(self, now=None, mem=None, mode=None, efis_target=None, game=None, dragging=None, manual=None):
        """一次 1s 采样+触发请求。参数可注入（单元测试）；生产只传 now。"""
        now = time.time() if now is None else float(now)
        _cpu0 = time.thread_time()
        m = mem if mem is not None else winapi.get_memory_status()
        if not m:
            return
        pct = float(m.get('pct', 0.0) or 0.0)
        # 生产：目标事务跟随当前报告窗口的模式（切换模式/操作从下回合生效），
        # 避免 T1 旧模式而 B 目标已是新模式的跨窗混用；测试可显式注入 mode。
        if mode is None:
            _wm = getattr(getattr(self, 'engine', None), '_window_mode', None)
            if _wm in ('normal', 'deep', 'full', 'extreme'):
                mode = _wm
        mode = mode if mode in ('normal', 'deep', 'full', 'extreme') else str(self.cfg.get('clean_mode', 'normal'))
        policy = get_policy(mode)
        target = effective_target(mode, efis_target) if efis_target is not None else self._target_for(mode)
        _mg = policy.trigger_margin
        try:
            from core.adaptive import ADAPT
            _mg = ADAPT.margin_for(mode, _mg)
        except Exception:
            pass
        trigger = max(0.0, target - _mg)
        game = bool(self.cleaner.game_mode) if game is None else bool(game)
        dragging = bool(winapi.is_mouse_dragging()) if dragging is None else bool(dragging)
        manual = bool(getattr(self.cleaner, '_manual_run', False)) if manual is None else bool(manual)
        if self._mode_seen is not None and self._mode_seen != mode:
            self.reset_mode_state(mode)
        self._mode_seen = mode
        with self._lock:
            w = self._win
            w['target'] = target
            w['ticks'] += 1
            w['pct_sum'] += pct
            w['pct_min'] = min(w['pct_min'], pct)
            w['pct_max'] = max(w['pct_max'], pct)
            if pct > target:
                w['above'] += 1
            self._last_pct = pct
        def _blk(_c):
            try:
                _n = getattr(self.engine, '_tgt_note_block', None)
                if callable(_n):
                    _n(_c)
            except Exception:
                pass
        if pct <= trigger or game or manual:
            _blk('below' if pct <= trigger else ('game' if game else 'manual'))
            if (game or manual) and pct > trigger:  # D4-L1.2：与拖拽守卫同口径（pct>trigger 才算跳过）
                with self._lock:
                    self._win['guard_skips'] += 1
        elif policy.drag_guard and dragging:
            _blk('drag')
            with self._lock:
                self._win['guard_skips'] += 1
        else:
            _ap = False
            try:
                from core.adaptive import ADAPT
                _ap = bool(ADAPT.target_paused(mode))
            except Exception:
                pass
            if _ap:
                _blk('adapt')
            else:
                req = getattr(self.engine, 'request_target', None)
                if callable(req):
                    try:
                        req(mode, pct, now)
                    except Exception:
                        pass
        with self._lock:
            self._win['cpu'] += max(0.0, time.thread_time() - _cpu0)

    def window_stats(self, reset=True):
        """返回本窗口忙时统计；global/shell 计数由引擎用同一窗口账本覆盖后写入 B。"""
        with self._lock:
            w = dict(self._win)
            if reset:
                self._win = self._new_window()
        ticks = int(w.get('ticks') or 0)
        w['avg'] = (w.get('pct_sum', 0.0) / ticks) if ticks else 0.0
        w['min'] = w.get('pct_min', 0.0) if ticks else 0.0
        w['max'] = w.get('pct_max', 0.0) if ticks else 0.0
        return w
