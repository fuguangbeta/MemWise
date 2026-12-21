# -*- coding: utf-8 -*-
"""6.0.187 AD-3 终局：候选排序权重唯一定义（固定 base，无状态、无在线学习）。

6.0.177–6.181 的臂式在线试验经预注册 60 窗裁决为阴性（77 窗复核无 arm 达标），
永久回到 base 四元组 (kw, ws, reg, cost) = (0.30, 0.20, 0.20, -0.15)。
kw/tw 不再由 EFIS composite_kalman_w 调（该参数自 6.0.180 起实际已无消费，6.0.187 移除）。
"""
BASE_KW = 0.30
BASE_WS = 0.20
BASE_REG = 0.20
BASE_COST = -0.15


class SortWeights:
    """只读静态权重；weights() 返回实际消费的四元组 (kw, ws, reg, cost)。"""
    BASE = (BASE_KW, BASE_WS, BASE_REG, BASE_COST)

    def weights(self):
        return self.BASE

    def stat_str(self):
        return "%.2f/%.2f/%.2f/%.2f" % self.BASE


SORTW = SortWeights()
