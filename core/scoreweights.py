# -*- coding: utf-8 -*-
"""6.0.182 AD-3 终局：候选排序权重唯一定义（固定 base，无状态、无在线学习）。

6.0.177–6.181 的臂式在线试验经预注册 60 窗裁决为阴性（77 窗复核无 arm 达标），
永久回到固定 base：ws=0.20、regrowth=0.20、cost=-0.15。
kw/tw 仍由 EFIS 的 composite_kalman_w 统一决定（kw=w, tw=0.6-w）；
默认 kw=0.30 时即完整 base 四元组 (0.30, 0.20, 0.20, -0.15)。
"""
BASE_WS = 0.20
BASE_REG = 0.20
BASE_COST = -0.15
DEFAULT_KW = 0.30


class SortWeights:
    """只读静态权重。weights(kw) 返回实际消费的四元组 (kw, ws, reg, cost)。"""
    BASE = (BASE_WS, BASE_REG, BASE_COST)
    KW_DEFAULT = DEFAULT_KW

    def weights(self, kw=None):
        try:
            v = float(DEFAULT_KW if kw is None else kw)
        except Exception:
            v = DEFAULT_KW
        return (v, BASE_WS, BASE_REG, BASE_COST)

    def stat_str(self, kw=None):
        return "%.2f/%.2f/%.2f/%.2f" % self.weights(kw)


SORTW = SortWeights()
