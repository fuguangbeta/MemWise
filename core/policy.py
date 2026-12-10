"""ProbePolicy — 试探决策策略（信息价值 / 记忆空缺 / 资源约束 / 因果好奇）。

2026-12-10：原「五树投票决策」整层删除（用户裁定「完全累赘」）。删因可复现、非判断：
- 三棵启用树（收益 / 压力 / 反事实）的得分域全为**非负**——压力树自 2026-11-25 把
  「内存充足 −1」改为 0 后不再产生负分；
- 通过阈值 normal 0 / deep −1 / full −2 ⇒ 总分与阈值的比较恒成立；
- 穷举 33 种状态（内存 5%~90% × 趋势）× 4 模式 ×（无画像/零画像）= 231 次调用，0 次否决；
- 真实日志 188,683 个投票样本、通过 188,542（99.93%，余下为改前旧代码）。
⇒ 该层对决策零影响，只让每个候选多算一次分；整层删除，试探策略保留。
"""
import time


class ProbePolicy:
    """试探决策：四路计分，>=1 即试探。"""

    @staticmethod
    def _emergency_of(state):
        """用户设定的紧急触发阈值（缺省 80，非法回退）——与清理门的阈值同口径"""
        try:
            v = float(state.get("emergency", 80))
            return v if v > 0 else 80.0
        except (TypeError, ValueError):
            return 80.0

    def should_probe(self, name, state, learner):
        """是否试探此进程 → (True/False, 理由)"""
        score = 0
        reasons = []

        p = learner.profiles.get(name.lower())

        # 信息价值 (不确定性越高越值得探)
        if p:
            uncertainty = 1.0 - p.kalman.confidence
            if uncertainty > 0.5:
                score += 2
                reasons.append("高不确定性")
            elif uncertainty > 0.3:
                score += 1
            else:
                score -= 1
                reasons.append("已充分了解")

            # 记忆空缺 (从未被试探过)
            if p.last_feedback_time == 0:
                score += 2
                reasons.append("从未试探")
        else:
            score += 1
            reasons.append("新进程")

        # 资源约束 (内存压力大时少 probe)
        mem_pct = state.get("mem_pct", 50)
        if mem_pct >= self._emergency_of(state):
            score -= 1
            reasons.append("内存紧张,少试探")
        elif mem_pct < 50:
            score += 1
            reasons.append("内存充足,可探索")

        # 因果好奇 (近期未被评估的进程值得再探)
        pt = state.get("probe_last_time", {})
        last_p = pt.get(name.lower(), 0)
        if last_p == 0 or time.time() - last_p > 1800:
            score += 1
            reasons.append("未充分评估")

        return score >= 1, "; ".join(reasons[:3]) if reasons else ""
