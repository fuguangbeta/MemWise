# -*- coding: utf-8 -*-
"""6.0.177 AD-3 -> 臂式自适应：候选排序权重在 4 个固定 arm 间 Thompson 采样。

此前连续 LMS 失败（v1 顶格 / v2 未装 / v3 钉死+振荡）。
改为：不做梯度，只比较整窗实际结果（reward=U=freed_MB−PF_MB）。
- 每窗选一个 arm（Beta 后验采样），整窗用该权重排序
- 窗末 observe(mode, reward)：reward > 最近 20 窗中位 → 该 arm 成功(alpha+1)，否则 beta+1
- 前 8 窗只记录不判决；60 窗后若某 arm 成功率 >0.75（≥10 次试）→ 锁定
"""
import random
import statistics
import threading
from collections import deque

ARMS = {
    "base": (0.30, 0.20, 0.20, -0.15),
    "wsize": (0.30, 0.30, 0.20, -0.15),
    "wcost": (0.30, 0.20, 0.20, -0.225),
    "wchurn": (0.30, 0.20, 0.30, -0.15),
    "wfreed": (0.40, 0.20, 0.20, -0.15),
    "wtheta": (0.20, 0.20, 0.20, -0.15),
}
MODES = ("normal", "deep", "full", "extreme")


class WeightBandit:
    MIN_WIN = 8
    RECENT = 20
    LOCK_AFTER = 60
    LOCK_RATE = 0.75

    def __init__(self):
        self._lock = threading.Lock()
        self._st = {m: {a: [1.0, 1.0] for a in ARMS} for m in MODES}
        self._cur = {m: "base" for m in MODES}
        self._recent = {m: deque(maxlen=self.RECENT) for m in MODES}
        self._n = {m: 0 for m in MODES}
        self._locked = {m: None for m in MODES}

    def _sample(self, ab):
        return random.betavariate(max(0.01, ab[0]), max(0.01, ab[1]))

    def pick(self, mode):
        st = self._st.get(mode) or self._st["full"]
        return max(st, key=lambda k: self._sample(st[k]))

    def weights(self, mode):
        with self._lock:
            return ARMS[self._cur.get(mode, "base")]

    def current(self, mode):
        with self._lock:
            return self._cur.get(mode, "base")

    def observe(self, mode, reward):
        """窗口结束：给当前 arm 记成功/失败，再为下一窗抽 arm。"""
        if mode not in self._st:
            return
        with self._lock:
            rec = self._recent[mode]
            cur = self._cur[mode]
            if len(rec) >= self.MIN_WIN:
                med = statistics.median(rec)
                if float(reward) > med:
                    self._st[mode][cur][0] += 1.0
                else:
                    self._st[mode][cur][1] += 1.0
            rec.append(float(reward))
            self._n[mode] += 1
            if self._locked[mode] is None and self._n[mode] >= self.LOCK_AFTER:
                best = None
                for a, ab in self._st[mode].items():
                    trials = (ab[0] + ab[1]) - 2.0
                    rate = ab[0] / max(1.0, ab[0] + ab[1])
                    if trials >= 10 and rate >= self.LOCK_RATE and (best is None or rate > best[1]):
                        best = (a, rate)
                if best is not None:
                    self._locked[mode] = best[0]
            self._cur[mode] = self._locked[mode] or self.pick(mode)

    def stat(self, mode):
        with self._lock:
            cur = self._cur.get(mode, "base")
            ab = self._st[mode][cur]
            return "%s:%d/%d" % (cur, int(ab[0]), int(ab[1]))

    def stat_weights(self, mode):
        """6.0.181：D 行 sw= 唯一来源——当前臂实际用于排序的四元组 (kw, ws, reg, cost)。"""
        return "%.2f/%.2f/%.2f/%.2f" % tuple(self.weights(mode))


WB = WeightBandit()
