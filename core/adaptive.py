# -*- coding: utf-8 -*-
"""6.0.160 闭环自适应强度控制器（AIMD，仅调整现有清理的强度，不改目标硬阈值）。
每模式维护 i∈[0.1,1]：UI 无感且连续好窗 → 小步加；UI 出现大迟到 → 折半。
初始 0.5 精确中性（cooldown×1.0、sweep 0.75s=旧值），所以无数据时行为不变。
阈值来自 6.0.159 实读：无感窗 ui 最大 14–19ms、最大尖峰 91ms 用户也未感觉卡。
因此 bad 只认 >150ms；25–150ms 为中性观察。"""
import threading


class AdaptiveController:
    INIT = 0.5
    GOOD_MS = 25.0
    BAD_MS = 150.0
    STEP = 0.07
    DECAY = 0.5

    def __init__(self):
        self._st = {m: {"i": self.INIT, "good": 0, "bad": 0, "best": None, "n": 0}
                    for m in ("normal", "deep", "full", "extreme")}
        self._lock = threading.Lock()

    def intensity(self, mode):
        return float(self._st.get(mode, self._st["normal"])["i"])

    def cooldown_mul(self, mode):
        """i=0.5 → 1.0（不变）；i=1 → 0.6（更高强度）；i=0.1 → 1.32（更保守）。"""
        i = self.intensity(mode)
        return max(0.5, 1.0 + 0.8 * (self.INIT - i))

    def sweep_time_s(self, mode="full"):
        """i=0.5 → 0.75s（旧值）；i=1 → 1.125s；i=0.1 → 0.45s。"""
        i = self.intensity(mode)
        return max(0.25, 0.75 + 0.75 * (i - self.INIT))

    def update(self, mode, ui_ms, pct=None, freed_mb=0.0, pf=0.0):
        if mode not in self._st:
            return
        try:
            ui = float(ui_ms)
        except Exception:
            return
        if ui < 0:
            return
        with self._lock:
            s = self._st[mode]
            s["n"] += 1
            if ui > self.BAD_MS:
                s["i"] = max(0.10, s["i"] * self.DECAY)
                s["bad"] += 1
                s["good"] = 0
            elif ui <= self.GOOD_MS:
                s["good"] += 1
                s["bad"] = 0
                try:
                    if pct is not None and (s["best"] is None or float(pct) < s["best"]):
                        s["best"] = float(pct)
                except Exception:
                    pass
                if s["good"] >= 3:
                    s["i"] = min(1.0, s["i"] + self.STEP)
                    s["good"] = 0
            # 25 < ui <= 150: 中性，不奖不罚

    def stat_str(self, mode):
        s = self._st.get(mode) or self._st["normal"]
        try:
            b = "%.1f" % s["best"] if s["best"] is not None else "-"
        except Exception:
            b = "-"
        return "%.2f/%s" % (float(s["i"]), b)


ADAPT = AdaptiveController()

