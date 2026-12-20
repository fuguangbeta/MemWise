# -*- coding: utf-8 -*-
"""6.0.160 闭环自适应强度控制器（AIMD，仅调整现有清理的强度，不改目标硬阈值）。
每模式维护 i∈[0.1,1]：UI 无感且连续好窗 → 小步加；UI 出现大迟到 → 折半。
初始 0.5 精确中性（cooldown×1.0、sweep 0.75s=旧值），所以无数据时行为不变。
阈值来自 6.0.159 实读：无感窗 ui 最大 14–19ms、最大尖峰 91ms 用户也未感觉卡。
因此 bad 只认 >150ms；25–150ms 为中性观察。"""
import threading

from core.modes import ADAPTIVE_POLICIES


class AdaptiveController:
    def __init__(self):
        self._st = {m: {"i": float(ADAPTIVE_POLICIES[m]["init"]), "good": 0, "bad": 0, "best": None, "n": 0}
                    for m in ("normal", "deep", "full", "extreme")}
        self._lock = threading.Lock()

    def intensity(self, mode):
        return float(self._st.get(mode, self._st["normal"])["i"])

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
        with self._lock:
            s = self._st[mode]
            s["n"] += 1
            if ui > pol["bad_ms"]:
                s["i"] = max(pol["i_min"], s["i"] * pol["decay"])
                s["bad"] += 1
                s["good"] = 0
            elif ui <= pol["good_ms"]:
                s["good"] += 1
                s["bad"] = 0
                try:
                    if pct is not None and (s["best"] is None or float(pct) < s["best"]):
                        s["best"] = float(pct)
                except Exception:
                    pass
                if s["good"] >= int(pol["streak"]):
                    s["i"] = min(pol["i_max"], s["i"] + pol["step"])
                    s["good"] = 0
            # good_ms < ui <= bad_ms: 中性，不奖不罚

    def stat_str(self, mode):
        s = self._st.get(mode) or self._st["normal"]
        try:
            b = "%.1f" % s["best"] if s["best"] is not None else "-"
        except Exception:
            b = "-"
        return "%.2f/%s" % (float(s["i"]), b)


ADAPT = AdaptiveController()

