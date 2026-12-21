# -*- coding: utf-8 -*-
"""6.0.162 进程级收益/代价评分（第二层自适应）。
record() 在每次 EWS 后写 EWMA：freed MB 与 PF 增量。
score = freed_MB − λ × pf_MB（pf×4KB）；λ 由自适应强度 i 驱动：ui 差→i 降→λ 升。
rank() 用于 sweep 候选排序：未知/样本少按 WS 的探索权重；负分排到底；冷却 TTL 600s 后重探。"""
import threading
import time


class ProcScoreBoard:
    ALPHA = 0.30
    COOL_S = 600.0
    PF_BASE = 40.0      # 6.0.166：empty_ws 自身的基线 PF（judger check_feedback 文档 ~40/轮）不计入代价
    REFILL_W = 0.12     # 6.0.166：回填 MW/min 权重从 0.25 校准到 0.12，避免把正常进程误杀
    NEG_FLOOR = -1.0    # 6.0.166：score 必须低于 −1MB 才进入冷却，轻微负分只降权不冷却

    def __init__(self):
        self._st = {}
        self._flow = {}   # 6.0.186：按模式的当窗流量累计 [评估次数, 负分次数, 新进入冷却次数]
        self._lock = threading.Lock()

    def _lam(self, mode):
        try:
            from core.adaptive import ADAPT
            i = ADAPT.intensity(mode)
            return max(0.25, min(4.0, 1.0 + 2.0 * (0.5 - i)))
        except Exception:
            return 1.0

    def _score(self, mode, s):
        try:
            from core.pfcost import excess_pf
            _pfe = excess_pf(s["pf"], s.get("base", self.PF_BASE))
        except Exception:
            _pfe = max(0.0, float(s["pf"]) - self.PF_BASE)
        return (float(s["freed"]) - self._lam(mode) * _pfe * (4096.0 / (1 << 20))
                - self.REFILL_W * float(s.get("refill", 0.0)))

    def record(self, mode, name, freed, pf_delta, ok=True, refill_bps=0.0, base_pf=None):
        key = (mode, str(name or "").lower())
        a = self.ALPHA
        with self._lock:
            s = self._st.get(key)
            if s is None:
                s = {"freed": 0.0, "pf": 0.0, "refill": 0.0, "n": 0, "cool": 0.0,
                     "base": float(base_pf) if base_pf else self.PF_BASE}
                self._st[key] = s
            elif base_pf is not None:
                try:
                    s["base"] = (1.0 - a) * float(s.get("base", self.PF_BASE)) + a * float(base_pf)
                except Exception:
                    pass
            s["freed"] = (1.0 - a) * s["freed"] + a * (float(freed or 0) / (1 << 20))
            s["pf"] = (1.0 - a) * s["pf"] + a * float(pf_delta or 0)
            try:
                _rf = float(refill_bps or 0.0) * 60.0 / (1 << 20)
            except Exception:
                _rf = 0.0
            s["refill"] = (1.0 - a) * float(s.get("refill", 0.0)) + a * _rf
            s["n"] = int(s.get("n", 0)) + 1
            _now = time.time()
            _sc = self._score(mode, s)
            _neg = _sc < 0
            _newcool = False
            if s["n"] >= 3 and _sc < self.NEG_FLOOR:
                _newcool = float(s.get("cool") or 0.0) <= _now
                s["cool"] = _now + self.COOL_S
            _fl = self._flow.setdefault(mode, [0, 0, 0])
            _fl[0] += 1; _fl[1] += int(_neg); _fl[2] += int(_newcool)

    def rank(self, mode, name, ws_bytes):
        key = (mode, str(name or "").lower())
        now = time.time()
        with self._lock:
            s = self._st.get(key)
            if s is None or s["n"] < 2:
                return max(0.5, (float(ws_bytes or 0) / (1 << 20)) * 0.15)
            if float(s.get("cool") or 0.0) > now:
                return -1.0e9
            return self._score(mode, s)

    def discount(self, mode, factor):
        """上下文切换：旧上下文的 score 打折（不重置，冷却也不清）。"""
        try:
            f = float(factor)
        except Exception:
            return
        with self._lock:
            for (m, _nm), s in list(self._st.items()):
                if m != mode:
                    continue
                s["freed"] = float(s.get("freed", 0.0)) * f
                s["pf"] = float(s.get("pf", 0.0)) * f
                s["refill"] = float(s.get("refill", 0.0)) * f

    def is_cooling(self, mode, name):
        s = self._st.get((mode, str(name or "").lower()))
        return bool(s and float(s.get("cool") or 0.0) > time.time())

    def stat_str(self, mode):
        n = 0; cool = 0; neg = 0
        now = time.time()
        with self._lock:
            for (m, _nm), s in self._st.items():
                if m != mode:
                    continue
                n += 1
                if self._score(m, s) < 0:
                    neg += 1
                if float(s.get("cool") or 0.0) > now:
                    cool += 1
        return "%d/%d/%d" % (n, neg, cool)

    def flow(self, mode):
        """6.0.186：返回该模式累计 [评估次数, 负分次数, 新进入冷却次数]，由 D 行做窗差分。"""
        with self._lock:
            return tuple(self._flow.get(mode, (0, 0, 0)))


PROCSCORE = ProcScoreBoard()

