# -*- coding: utf-8 -*-
"""6.0.169 AD-3：候选排序权重的在线学习（设计见 docs/adaptive-design.md §5）。

_composite_score_v2 的 5 个手工权重中，theta 与 x_freed 已由 EFIS 的 composite_kalman_w 调；
另有 3 个从未验证的常数：WS 0.2、regrowth 0.2、cost −0.15。
本模块只让这 3 个权重由「预测 vs 实际释放」的在线最小二乘（LMS）调整：
  err = reward − pred；w_i += ETA · err · φ_i
  reward = min(1, freed / COMPOSITE_FREED_SCALE)
  clamp 到基线的 ±50%（保守）。初始值 = 旧公式逐位一致 → 没有数据时行为不变。
"""
import threading


class ScoreWeights:
    BASE = (0.20, 0.20, -0.15)     # ws, regrowth, cost
    LO = (0.10, 0.10, -0.225)
    HI = (0.30, 0.30, -0.075)
    ETA = 0.01
    WARMUP = 8
    MEAN_ALPHA = 0.10
    ANCHOR = 0.002
    BUDGET = 0.40
    DEADBAND = 0.05

    def __init__(self):
        self._w = list(self.BASE)
        self._lock = threading.Lock()
        self._n = 0
        self._rm = None
        self._pm = None

    def weights(self):
        with self._lock:
            return tuple(self._w)

    def update(self, feats, reward, pred):
        """feats = 归一后的 5 元 (theta, freed, ws, regrowth, cost)；只更新后 3 个权重。"""
        try:
            phi = (float(feats[2] or 0.0), float(feats[3] or 0.0), float(feats[4] or 0.0))
            r = float(reward)
            p = float(pred)
        except Exception:
            return
        r = max(0.0, min(1.0, r))
        with self._lock:
            if self._rm is None:
                self._rm, self._pm = r, p
            else:
                self._rm += self.MEAN_ALPHA * (r - self._rm)
                self._pm += self.MEAN_ALPHA * (p - self._pm)
            self._n += 1
            if self._n < self.WARMUP:
                return
            err = (r - self._rm) - (p - self._pm)
            if abs(err) < self.DEADBAND:
                return
            w = self._w
            for i in range(3):
                v = w[i] + self.ETA * err * phi[i] + self.ANCHOR * (self.BASE[i] - w[i])
                v = max(self.LO[i], min(self.HI[i], v))
                w[i] = v
            _s = w[0] + w[1]
            if _s > 1e-9:
                _f = self.BUDGET / _s
                w[0] = max(self.LO[0], min(self.HI[0], w[0] * _f))
                w[1] = max(self.LO[1], min(self.HI[1], w[1] * _f))

    def stat_str(self):
        with self._lock:
            return "%.2f/%.2f/%.2f" % tuple(self._w)

    def n(self):
        return self._n


SCOREW = ScoreWeights()

