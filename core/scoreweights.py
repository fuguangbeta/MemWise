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
    ETA = 0.02

    def __init__(self):
        self._w = list(self.BASE)
        self._lock = threading.Lock()
        self._n = 0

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
            err = r - p
            w = self._w
            for i in range(3):
                v = w[i] + self.ETA * err * phi[i]
                v = max(self.LO[i], min(self.HI[i], v))
                w[i] = v
            self._n += 1

    def stat_str(self):
        with self._lock:
            return "%.2f/%.2f/%.2f" % tuple(self._w)

    def n(self):
        return self._n


SCOREW = ScoreWeights()

