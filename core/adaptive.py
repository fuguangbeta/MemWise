# -*- coding: utf-8 -*-
"""6.0.160 闭环自适应强度控制器（AIMD，仅调整现有清理的强度，不改目标硬阈值）。
每模式维护 i∈[0.1,1]：UI 无感且连续好窗 → 小步加；UI 出现大迟到 → 折半。
初始 0.5 精确中性（cooldown×1.0、sweep 0.75s=旧值），所以无数据时行为不变。
阈值来自 6.0.159 实读：无感窗 ui 最大 14–19ms、最大尖峰 91ms 用户也未感觉卡。
因此 bad 只认 >150ms；25–150ms 为中性观察。"""
import threading
import time
from collections import deque

from core.modes import ADAPTIVE_POLICIES


class AdaptiveController:
    CQ_I_GAP = 0.15   # 6.0.183：入场从 i_max 提前到 i_max−0.15（full 0.85）；只影响探索时机

    def __init__(self):
        self._st = {m: {"i": float(ADAPTIVE_POLICIES[m]["init"]), "good": 0, "bad": 0, "best": None, "n": 0,
                        "bad_streak": 0, "hold": 0, "sweep_pause_until": 0.0, "gstreak": 0, "cq_left": 0, "cq_cool": 0, "cq_start_best": None, "cq_tries": 0,
                        "target_pause_until": 0.0, "all_pause_until": 0.0}
                    for m in ("normal", "deep", "full", "extreme")}
        self._ctx = {m: "" for m in self._st}
        self._lock = threading.Lock()
        self._pcth = {m: deque(maxlen=20) for m in ("normal", "deep", "full", "extreme")}

    def intensity(self, mode):
        return float(self._st.get(mode, self._st["normal"])["i"])

    def target_for(self, mode, base):
        """AD-2 动态目标：好窗 best + 余量，夹 [base, base×max_mul]；无 best → base。"""
        try:
            from core.modes import TARGET_DYNAMIC, TARGET_DYNAMIC_EXTREME_MAX_MUL
            s = self._st.get(mode)
            b = s.get("best") if s else None
            if b is None:
                return float(base)
            val = float(b) + float(TARGET_DYNAMIC.get("headroom_pt", 0.5))
            if int(s.get("cq_left", 0) or 0) > 0:
                val -= 1.0
            _mm = float(TARGET_DYNAMIC.get("max_mul", 1.5))
            if mode == "extreme":
                _mm = float(TARGET_DYNAMIC_EXTREME_MAX_MUL)
            hi = float(base) * _mm
            return max(float(base), min(hi, val))
        except Exception:
            return float(base)

    def cooldown_mul(self, mode):
        """模式差异化：mul=1+cd_gain*(0.5−i) 再夹到该模式 clamp。i=0.5 恒为 1.0。"""
        pol = ADAPTIVE_POLICIES.get(mode, ADAPTIVE_POLICIES["normal"])
        i = self.intensity(mode)
        v = 1.0 + float(pol["cd_gain"]) * (0.5 - i)
        lo, hi = pol["cd_clamp"]
        return max(lo, min(hi, v))

    def sweep_time_s(self, mode="full"):
        """i=0.5 → 0.75s（旧值）；i=1 → 1.125s；i=0.1 → 0.45s。"""
        i = self.intensity(mode)
        return max(0.25, 0.75 + 0.75 * (i - 0.5))

    def update(self, mode, ui_ms, pct=None, freed_mb=0.0, pf=0.0):
        if mode not in self._st:
            return
        try:
            ui = float(ui_ms)
        except Exception:
            return
        if ui < 0:
            return
        pol = ADAPTIVE_POLICIES.get(mode, ADAPTIVE_POLICIES["normal"])
        now = time.time()
        try:
            if pct is not None:
                self._pcth[mode].append(float(pct))
        except Exception:
            pass
        with self._lock:
            s = self._st[mode]
            s["n"] += 1
            try:
                _lp = s.get("last_pct")
                if _lp is not None and pct is not None and abs(float(pct) - float(_lp)) >= 3.0:
                    # 6.0.192 C1：extreme 相位跳变只作废旧 best，不把当前（可能高的）pct 写成 best；好窗再重学
                    s["best"] = None if mode == "extreme" else float(pct)
                    s["gstreak"] = 0
                    s["hold"] = 3
                    s["cq_left"] = 0
                s["last_pct"] = float(pct) if pct is not None else _lp
            except Exception:
                pass
            if ui > pol["bad_ms"]:
                nbad = int(s.get("bad_streak", 0)) + 1
                s["bad_streak"] = nbad
                s["bad"] += 1
                s["good"] = 0
                s["gstreak"] = 0
                if nbad == 1:
                    s["i"] = max(pol["i_min"], s["i"] * 0.80)
                    s["sweep_pause_until"] = now + 120.0
                elif nbad == 2:
                    s["i"] = max(pol["i_min"], s["i"] * 0.5)
                    s["sweep_pause_until"] = now + 120.0
                    s["target_pause_until"] = now + 120.0
                else:
                    s["i"] = max(pol["i_min"], s["i"] * 0.5)
                    s["all_pause_until"] = now + 180.0
            elif ui <= pol["good_ms"]:
                s["good"] += 1
                s["bad"] = 0
                s["bad_streak"] = 0
                s["gstreak"] = int(s.get("gstreak", 0)) + 1
                try:
                    if pct is not None and (s["best"] is None or float(pct) < s["best"]):
                        s["best"] = float(pct)
                except Exception:
                    pass
                if int(s.get("hold", 0)) > 0:
                    s["hold"] = int(s["hold"]) - 1
                elif s["good"] >= int(pol["streak"]):
                    s["i"] = min(pol["i_max"], s["i"] + pol["step"])
                    s["good"] = 0
            else:
                s["gstreak"] = 0
            # AD-2b 目标探索档：i≥i_max−CQ_I_GAP 且连续 3 好窗 → 试 5 窗 target−1；达成→继续，失败→3 窗冷却
            try:
                if s.get("cq_left", 0) > 0:
                    s["cq_left"] -= 1
                    if ui > pol["bad_ms"]:
                        s["cq_left"] = 0; s["cq_cool"] = 3
                    elif s["cq_left"] == 0:
                        _b0 = s.get("cq_start_best")
                        if _b0 is not None and s.get("best") is not None and s["best"] < _b0 - 1e-9:
                            s["cq_cool"] = 0
                        else:
                            s["cq_cool"] = 3
                else:
                    if s.get("cq_cool", 0) > 0:
                        s["cq_cool"] -= 1
                    if (s.get("cq_cool", 0) <= 0 and s["i"] >= float(pol["i_max"]) - self.CQ_I_GAP - 1e-9
                            and int(s.get("gstreak", 0)) >= 3 and s.get("best") is not None):
                        s["cq_left"] = 5; s["cq_start_best"] = float(s["best"]); s["cq_tries"] = int(s.get("cq_tries", 0)) + 1
            except Exception:
                pass

    def note_context(self, mode, name):
        """前台程序身份变化：降一档+3窗不加力；旧 score 折扣；不重置学习。"""
        if mode not in self._st:
            return
        n = str(name or "").strip().lower()
        if not n:
            return
        changed = False
        with self._lock:
            old = self._ctx.get(mode, "")
            if not old:
                self._ctx[mode] = n
                return
            if old != n:
                self._ctx[mode] = n
                pol = ADAPTIVE_POLICIES[mode]
                s = self._st[mode]
                s["i"] = max(pol["i_min"], s["i"] * 0.85)
                s["good"] = 0
                s["hold"] = 3
                changed = True
        if changed:
            try:
                from core.procscore import PROCSCORE
                PROCSCORE.discount(mode, 0.60)
            except Exception:
                pass

    def _paused(self, mode, key):
        s = self._st.get(mode)
        if not s:
            return False
        now = time.time()
        return (now < float(s.get("all_pause_until", 0.0) or 0.0) or
                now < float(s.get(key, 0.0) or 0.0))

    def sweep_paused(self, mode):
        return self._paused(mode, "sweep_pause_until")

    def target_paused(self, mode):
        return self._paused(mode, "target_pause_until")

    def margin_for(self, mode, base):
        """6.0.180：触发边距 = clamp(1.5σ(最近20窗pct), 下限 base, 上限3.0)。"""
        try:
            h = self._pcth.get(mode)
            if h and len(h) >= 5:
                import statistics as _st
                sd = _st.pstdev(list(h))
                return max(float(base), min(3.0, 1.5 * float(sd)))
        except Exception:
            pass
        return float(base)

    def stat_str(self, mode):
        s = self._st.get(mode) or self._st["normal"]
        try:
            b = "%.1f" % s["best"] if s["best"] is not None else "-"
        except Exception:
            b = "-"
        return "%.2f/%s" % (float(s["i"]), b)


ADAPT = AdaptiveController()

