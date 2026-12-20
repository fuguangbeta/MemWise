"""
EFIS 调参器 —— 因果诊断驱动的 10 参数自适应
目标（target）与 kalman_r 由 ModePolicy 单一给值；EFIS 只调有消费方/规则的操作参数。
按清理模式 4 组隔离（每组白名单见 MODE_TUNE_WHITELIST）；状态 schema v6（整套重置基线）
"""
from core.modes import get_policy, effective_target
import os, time, json
from collections import deque


# ── 分类 B：EFIS 诊断用的「显著量」绝对线（语义与物理内存规模相关）──
# 2026-10-15 实验：固定绝对值在不同规模机器上有效性漂移（见 cleaner 同区注释）；S=1 时行为不变。
DEEPEN_WASTE_BYTES = 10 << 20   # 深清额外释放均值低于此值 ⇒ 判定「深清无收益」
L3_GAIN_BYTES = 50 << 20        # L3 单次额外释放均值低于此值 ⇒ 判定「L3 收益不足」


def _scale():
    """本机规模系数（2026-11-25 审查 D4-L5.1：这两个诊断阈值此前未随内存规模缩放，
    大内存机上"收益不足"更易成立、把参数往激进推）。S=1 时逐位不变。"""
    try:
        from .winapi import memory_scale
        return float(memory_scale())
    except Exception:
        return 1.0

PARAMS = {
    "deepen_theta":       {"min": 0.30, "max": 0.80, "default": 0.60, "step": 0.05},
    "layer3_agg_gate":    {"min": 0.30, "max": 0.70, "default": 0.60, "step": 0.05},
    "pid_kp":             {"min": 0.45, "max": 2.00, "default": 0.60, "step": 0.10},  # min 0.45：防漂移触底（0.30 时高压峰值 agg 仅 0.38，稳态豁免失效）
    "pid_kd":             {"min": 0.05, "max": 0.35, "default": 0.10, "step": 0.05},  # max 0.35：防漂移触顶（0.50 的 D 项振荡尖峰，90 分位失真）
    "cooloff_base":       {"min": 60,   "max": 360,  "default": 360,  "step": 30},
    "learning_rate":      {"min": 0.10, "max": 0.90, "default": 0.50, "step": 0.05},  # EWMA 反馈学习率（λ）：接入 record_clean 的 gain/cost EWMA 主通道，fast/slow 趋势通道固定
    "composite_kalman_w": {"min": 0.10, "max": 0.50, "default": 0.30, "step": 0.05},
    "anchor_margin":      {"min": 0.05, "max": 0.30, "default": 0.15,  "step": 0.05},  # 稳态锚点抑制余量（P1-D：余量小=抑制更严/清理更多；余量大=更保守）
    # ── 活跃门（2026-09-11 审查 F22 新增）：原为硬编码常量，而这两个门是量化收益最大的单点
    #    （CPU 门在浏览器高峰/IDE 编译场景影响 18-26% 释放量、IO 门在下载/播放场景 4.9%），
    #    交给 EFIS 自适应才可能吃到上限。默认值与原常量逐字一致 ⇒ 行为零变化。──
    "cpu_gate":           {"min": 3.0,  "max": 25.0, "default": 8.0,   "step": 1.0},   # CPU 活跃门（%，占全机算力口径）
    "io_gate":            {"min": 1.0,  "max": 16.0, "default": 4.0,   "step": 1.0},   # IO 活跃门（MB/s）
}

def _param_bounds(mode, param):
    cfg = PARAMS[param]
    return cfg["min"], cfg["max"]

WINDOW = 5
EVAL_INTERVAL = 5
STATE_VERSION = 6   # v6：目标/kalman_r 迁入 ModePolicy；10 参数；旧状态备份后整套重置
# 同参数两次调整之间的最小间隔（轮）。2026-10-16 依据实测取值：cooloff_base 中位停留仅 10 轮、
# cpu_gate/io_gate 15 轮（其余参数 126~676 轮）——这三项被 _apply 的协方差冻结刻意豁免，
# 于是"同向连续 2 次才调"挡不住 A→B→A 交替（方向一换计数器就清零重来）。本常量只**延迟**
# 调整、不反转任何判定：dwell 期内丢弃本次症状累积，到期后按**新证据**重新累计 ⇒ 既不携带
# 过期证据，也不影响慢参数（其停留远大于 30）。仅内存态：不落盘、不涉状态 schema。
MIN_ADJUST_DWELL = 30

# ── 模式参数组（2026-09-26 用户定稿：删除场景维度）：每个清理模式一个参数组（懒创建），
#    模式切换互不污染。原有"模式×场景 16 组"那一层只切参数、不切清理深度（深度由模式本身
#    与用户设置决定），实测本机 16 组里 development 从未出现、还留有旧版场景名遗留的孤儿组，
#    收益小于复杂度，故整体移除；状态升级时每个模式保留当时生效的场景组，行为零跳变 ──
# 目标与 kalman_r 已迁入 ModePolicy（target / kalman_r），不再在 EFIS 状态/诊断里。
# 下列仅保留有消费方、有诊断规则的操作参数初始值；其余取 PARAMS 默认。
MODE_DEFAULTS = {
    "normal": {},
    "deep": {
        "cooloff_base": 240, "learning_rate": 0.60, "pid_kp": 0.80, "deepen_theta": 0.50,
    },
    "full": {
        "cooloff_base": 180, "learning_rate": 0.70,
    },
    # Extreme 独立组：状态/调参桶完全独立；在安全边界内放开响应与活跃门。
    # target 20 由 ModePolicy 固定，保持 best-effort；extreme 的 main/gap 都走 full 守卫，
    # pid/cpu_gate/io_gate 在 extreme 无消费方，故不在白名单、也不设模式初值。
    "extreme": {
        "cooloff_base": 60, "learning_rate": 0.85,
    },
}

# 每模式参与调参的参数白名单（无消费方的参数不参与调参，防无效调参污染他模式）：
# normal 全调；deep/full 的 main 轮恒触发 L3（gate 无消费）、跳过稳态锚点/回弹；但它们的 gap 轮
# 走 normal 轻量守卫，仍会读 anchor_margin（gap 的阻尼），故 anchor_margin 对 deep/full 有消费、可调。
# full 全档深清（deepen_theta 无消费）；extreme 的 main/gap 都走 full 守卫（只调 3 项）。
# ⚠ 响应类参数（pid_kp/pid_kd）在 gap 轻量阶段的 PID 输出真实生效
# （agg 强制 ≥0.8 仅作用于收割 optimize 分支）——full 必须保留调参（2026-08-16 实验实证）
MODE_TUNE_WHITELIST = {
    "normal": list(PARAMS.keys()),
    "deep": [k for k in PARAMS if k not in ("layer3_agg_gate",)],
    "full": [k for k in PARAMS if k not in ("layer3_agg_gate", "deepen_theta")],
    # extreme：main/gap 均走 full 守卫，L3 门/锚点/深清/PID/CPU/IO 门无消费方；只调 3 项有消费参数。
    "extreme": [k for k in PARAMS if k in ("cooloff_base", "learning_rate", "composite_kalman_w")],
}


class EfisController:

    def __init__(self, state_path=None):
        self.state_path = state_path
        # 模式参数组（懒创建）：mode_params[mode] = {"params": {...}, "symptoms": {...}}
        # 每个清理模式独立演进，切换模式零污染（2026-08-16 定稿；2026-09-26 删除场景维度）
        self.mode_params = {}
        self.current_mode = "normal"
        self._window = deque(maxlen=WINDOW)
        self._cycle = 0
        self._adjust_log = []
        self._last_change = {}      # param -> 最近一次调整的轮号（内存态；见 MIN_ADJUST_DWELL）
        self._dwell_skipped = 0     # 因最小停留被推迟的调整次数（诊断用）
        self._freeze_count = 0      # 因协方差冲突被冻结的参数次数（诊断用，1.4）
        self.load()

    def _group(self, mode=None):
        """取模式参数组，懒创建（冷启动 = PARAMS 默认 + 模式激进初始值）。
        mode=None 回退当前模式（非"normal"——否则调参会落到 normal 组，2026-08-16 修复）"""
        mode = mode if mode in MODE_TUNE_WHITELIST else self.current_mode
        g = self.mode_params.setdefault(mode, {})
        if "params" not in g:
            base = {k: v["default"] for k, v in PARAMS.items()}
            base.update(MODE_DEFAULTS.get(mode, {}))
            g["params"] = base
            g["symptoms"] = {}
        return g

    @staticmethod
    def _merge_group(target, src, mode=None):
        """把载入的组数据并入目标组：参数按 PARAMS 边界钳制、症状只留非零数值。
        载入路径专用（v3/v4/v5 三条分支共用，避免三处重复钳制逻辑）；非法数值跳过该键
        （旧实现直接抛错会被外层 except 捕获而重置全部参数组）"""
        params = src.get("params", {})
        if isinstance(params, dict):
            for k, v in params.items():
                if k not in PARAMS:
                    continue
                try:
                    _lo, _hi = _param_bounds(mode, k)
                    target["params"][k] = max(_lo, min(_hi, float(v)))
                except (TypeError, ValueError):
                    continue
        sym = src.get("symptoms", {})
        if isinstance(sym, dict):
            target["symptoms"] = {k: v for k, v in sym.items() if isinstance(v, (int, float)) and v != 0}

    @property
    def params(self):
        """当前生效参数（当前模式组；property 兼容既有消费方）"""
        return self._group()["params"]

    @property
    def _symptoms(self):
        return self._group()["symptoms"]

    def set_mode(self, mode):
        """切换当前清理模式（模式参数组独立；模式切换清空评估窗口——不同模式的
        统计口径不可比，防旧模式数据污染新模式诊断）"""
        if not isinstance(mode, str) or mode not in MODE_TUNE_WHITELIST:
            mode = "normal"
        if mode != self.current_mode:
            self.current_mode = mode
            self._window.clear()
            self._cycle = 0
            self._last_change.clear()   # 新模式=新上下文：不继承上一模式的停留计时钟

    def get_params(self, mode=None):
        """返回指定（或当前）模式的参数快照（浅拷贝）；target_usage/kalman_r 由 ModePolicy 只读注入。"""
        _m = mode or self.current_mode
        _p = dict(self._group(_m)["params"])
        try:
            _pol = get_policy(_m)
            _p["target_usage"] = float(effective_target(_m))
            _p["kalman_r"] = float(_pol.kalman_r)
        except Exception:
            pass
        return _p

    def _efis_state_path(self):
        """EFIS 状态文件路径 = 状态文件同目录下的 memwise_efis_state.json。
        2026-09-11 审查：原实现用 `state_path.replace("state.json", "efis_state.json")`——依赖
        文件名子串，一旦状态文件不叫 memwise_state.json（自定义/调试路径）就会推出错误路径并
        静默回退默认值（本次验收即因此暴露）。改为显式拼接，对真实路径行为逐字一致。"""
        return os.path.join(os.path.dirname(self.state_path), "memwise_efis_state.json")

    def _backup_old_state(self, efis_path, version):
        """旧调参状态先备份（.vN.bak / .old.bak；重名加序号），再重置——不丢旧证据。"""
        import shutil
        try:
            v = str(version) if version is not None else None
            dst = efis_path + (".v%s.bak" % v if v else ".old.bak")
            if os.path.exists(dst):
                i = 1
                while os.path.exists(dst + ".%d" % i):
                    i += 1
                dst = dst + ".%d" % i
            shutil.copy2(efis_path, dst)
            return dst
        except Exception:
            return ""

    def load(self):
        if not self.state_path:
            return
        efis_path = self._efis_state_path()
        if not os.path.exists(efis_path):
            return
        try:
            with open(efis_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("调参状态顶层不是对象")
            efis = data.get("efis", {})
            if not isinstance(efis, dict):
                raise ValueError("调参状态 efis 不是对象")
            version = efis.get("version", 3)
            if isinstance(version, bool) or not isinstance(version, (int, float)):
                raise ValueError("调参状态 version 类型非法: %r" % (version,))
            try:
                from core.engine import _event_log
            except Exception:
                _event_log = None
            if version < STATE_VERSION:
                # 6.0：整套 EFIS 重置。旧参数/症状/日志/cycle 不再沿用；
                # 先备份再重置，避免旧引擎调参成果与新目标/新事务语义混用。
                _dst = self._backup_old_state(efis_path, version)
                self.mode_params = {}
                self.current_mode = efis.get("current_mode", "normal")
                if self.current_mode not in MODE_TUNE_WHITELIST:
                    self.current_mode = "normal"
                self._window.clear()
                self._cycle = 0
                self._adjust_log = []
                self._last_change.clear()
                if _event_log:
                    _event_log("调参状态旧版(v%s)已备份%s并重置为 6.0 调参基线" % (version, ("为 " + os.path.basename(_dst)) if _dst else ""))
                self.save()
                return
            if version > STATE_VERSION:
                # 更高版本不静默覆盖：内存用默认，文件保留，等待新版本程序处理。
                self._readonly_high = True  # D3-L5.1：本次运行禁止 save 覆盖高版文件
                if _event_log:
                    _event_log("调参状态版本(v%s)高于当前(v%s)，本次按默认调参且不覆盖文件" % (version, STATE_VERSION))
                return
            for mode, g in efis.get("mode_params", {}).items():
                if mode not in MODE_TUNE_WHITELIST or not isinstance(g, dict):
                    continue
                if not isinstance(g.get("params"), dict):
                    continue
                self._merge_group(self._group(mode), g, mode)
            self.current_mode = efis.get("current_mode", "normal")
            if self.current_mode not in MODE_TUNE_WHITELIST:
                self.current_mode = "normal"
            self._cycle = efis.get("cycle_count", 0)
            self._adjust_log = efis.get("adjust_log", [])[-50:]
            # 非白名单参数在本模式无消费方：加载时归一为 PARAMS 默认，防旧状态残留伪调参值。
            _norm_changed = False
            for _m, g in self.mode_params.items():
                _allow = set(MODE_TUNE_WHITELIST.get(_m, []))
                _p = g.get("params", {})
                for _k in list(_p.keys()):
                    if _k not in _allow and _k in PARAMS:
                        if _p[_k] != PARAMS[_k]["default"]:
                            _p[_k] = PARAMS[_k]["default"]
                            _norm_changed = True
                        _syms = g.get("symptoms", {})
                        _syms.pop(_k + "+", None)
                        _syms.pop(_k + "-", None)
            # 顶格症状清洗（逐模式组）
            for _m, g in self.mode_params.items():
                syms = g.get("symptoms", {})
                for k in list(syms.keys()):
                    base = k[:-1]
                    if base not in PARAMS:
                        syms.pop(k, None)
                        continue
                    _lo, _hi = _param_bounds(_m, base)
                    if k.endswith("+") and g["params"].get(base, 0) >= _hi - 1e-9:
                        syms.pop(k, None)
                    elif k.endswith("-") and g["params"].get(base, 0) <= _lo + 1e-9:
                        syms.pop(k, None)
            if _norm_changed:
                self.save()
        except Exception as _e:
            try:
                from core.engine import _event_log
                _event_log("调参状态读取失败，已使用默认：%r" % (_e,))
            except Exception:
                pass
            self.mode_params = {}
            self.current_mode = "normal"
            self._cycle = 0
            self._adjust_log = []


    def save(self):
        if not self.state_path:
            return
        if getattr(self, "_readonly_high", False):
            return  # D3-L5.1：高版本调参状态只读
        efis_path = self._efis_state_path()
        mp = {}
        for mode, g in self.mode_params.items():
            mp[mode] = {"params": dict(g["params"]), "symptoms": dict(g.get("symptoms", {}))}
        data = {"efis": {
            "version": STATE_VERSION,   # v6：10 个操作参数；target/kalman_r 已迁入 ModePolicy
            "mode_params": mp,
            "current_mode": self.current_mode,
            "cycle_count": self._cycle,
            "adjust_log": self._adjust_log[-50:],
            "last_save": time.time(),
        }}
        # tmp 附加进程号（2026-09-06 审查 F3）：跨进程并发写退化为"最后写者胜"而非交错损坏
        tmp = f"{efis_path}.{os.getpid()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())   # 原子替换 + 落盘（2026-11-20 审查 11.4）
            os.replace(tmp, efis_path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass

    def tick(self, stats):
        # 模式同步（幂等：engine 周期末已 set_mode；直接调 tick 的路径（测试/CLI）也正确）
        if stats.get("mode") in MODE_TUNE_WHITELIST:
            self.set_mode(stats["mode"])
        # 游戏态冻结（2026-08-30）：游戏周期的统计被设计性抑制主导（系统级操作跳过/
        # 游戏期磁盘类/目标跳过、试探禁用、仅非游戏进程可清），释放口径不具备调参归因意义——不进入
        # 任何参数组的评估窗口，防止学习器与保护意图对抗（如锚点自平衡在游戏期收紧
        # 余量=游戏期清更狠）。翻转周期整周期隔离：清空窗口，游戏退出后从干净起点
        # 重新累积；进程画像/树权重等全局面照常学习（与隔离规格哲学一致）
        if stats.get("game"):
            self._window.clear()
            return ""
        if not MODE_TUNE_WHITELIST.get(self.current_mode):
            # 2026-12-10：现行四模式白名单均非空 ⇒ 本分支当前不可达；保留为**未来新模式**的
            # 防御（未登记白名单的模式不得进入调参，否则 _diagnose 会按空白名单空转）。
            # 不可达性由回归「四模式白名单均非空」断言守护（防御需有测试，红线要求）。
            return ""
        self._window.append(stats)
        self._cycle += 1
        if self._cycle % EVAL_INTERVAL != 0 or len(self._window) < WINDOW:
            return ""
        diag = self._diagnose()
        if diag:
            n_before = len(self._adjust_log)
            # 模式调参白名单（2026-08-16）：本模式无消费方的参数不参与调参——
            # 防无效调参（如 full 的 PID 被 agg 覆盖、deep/full 的 L3 门恒无消费）
            diag = {k: v for k, v in diag.items() if k in MODE_TUNE_WHITELIST[self.current_mode]}
            self._apply(diag)
            self.save()
            if len(self._adjust_log) > n_before:
                return self._format_log()
        return ""  # 无实际调整不播报：顶格/症状未满/冲突冻结时不得重播旧记录（曾见 0.60→0.50 连续重播 11 轮）

    def _diagnose(self):
        w = list(self._window)
        n = len(w)
        # 压力取 B 窗口 1 秒采样（报告末值只作回退）；目标取 ModePolicy 单一来源。
        if all(s.get("b_avg") is not None for s in w):
            mem_avg = sum(float(s["b_avg"]) for s in w) / n
            mem_hi = max(float(s.get("b_max", s["b_avg"])) for s in w)
            mem_lo = min(float(s.get("b_min", s["b_avg"])) for s in w)
        else:
            mem_avg = sum(s["mem_pct"] for s in w) / n
            mem_hi = max(s["mem_pct"] for s in w)
            mem_lo = min(s["mem_pct"] for s in w)
        mem_amp = (mem_hi - mem_lo) / max(mem_avg, 1)
        freed_total = sum(s.get("cycle_freed", 0) for s in w)
        pf_total = sum(s.get("pf_delta", 0) for s in w)
        trimmed_total = sum(s.get("trimmed_cnt", 0) for s in w)
        cycles_sec = sum(s.get("cycle_duration", 30) for s in w)
        deepen_cnt = sum(s.get("deepen_cnt", 0) for s in w)
        deepen_extra = sum(s.get("deepen_extra", 0) for s in w)
        deepen_waste = (deepen_cnt > 0 and deepen_extra / max(deepen_cnt, 1) < DEEPEN_WASTE_BYTES * _scale())
        layer3_ran = sum(1 for s in w if s.get("layer3_ran"))
        cool_cnt = sum(s.get("cooldown_cnt", 0) for s in w)
        repeat_fail = sum(s.get("repeat_fail", 0) for s in w)
        theta_mean = sum(s.get("theta_mean", 0.3) for s in w) / n
        theta_above = sum(s.get("theta_above_06", 0) for s in w) / n
        agg_mean = sum(s.get("agg", 0.5) for s in w) / n
        agg_change = sum(abs(s.get("agg", 0.5) - agg_mean) for s in w) / n
        results = {}
        target = float(effective_target(self.current_mode))
        if deepen_waste and deepen_cnt > 0:
            results["deepen_theta"] = +1
        elif theta_above < 0.15 and mem_avg > target:
            results["deepen_theta"] = -1
        mode = w[-1].get("mode", "normal") if w else "normal"
        if mode == "normal":
            # 仅 normal 模式寻优（deep/full 无条件执行 Layer3，调 gate 无消费方会空转）
            if layer3_ran < n * 0.1 and mem_avg > target:
                results["layer3_agg_gate"] = -1
            elif layer3_ran >= n * 0.9 and deepen_extra / max(layer3_ran, 1) < L3_GAIN_BYTES * _scale():
                results["layer3_agg_gate"] = +1
        if mem_amp > 0.10 or (agg_change > 0.2 and pf_total / max(cycles_sec, 1) > 80):
            results["pid_kp"] = -1
        elif mem_avg > target + 5 and trimmed_total > 0:
            results["pid_kp"] = +1
        if mem_amp > 0.08:
            results["pid_kd"] = +1
        elif mem_amp < 0.03 and mem_avg < target:
            # 振幅极小且内存低于目标 → 系统稳定，降低微分阻尼（原只有 +1 单向爬升）
            results["pid_kd"] = -1
        if cool_cnt > trimmed_total * 0.2:
            results["cooloff_base"] = -1
        elif repeat_fail > max(trimmed_total * 0.05, 2):
            results["cooloff_base"] = +1
        # 学习率（EWMA λ）：系统振荡大 → 降（平滑反馈，抑制 θ 抖动）；
        # 稳定 + 压力低于目标 + 释放平庸 → 升（加速适应行为变化）
        if mem_amp > 0.10 or (agg_change > 0.2 and pf_total / max(cycles_sec, 1) > 80):
            results["learning_rate"] = -1
        elif mem_amp < 0.04 and mem_avg < target and trimmed_total > 0 \
                and freed_total / max(trimmed_total, 1) < 60:
            results["learning_rate"] = +1
        if trimmed_total > 0 and freed_total / max(trimmed_total, 1) < 20:
            results["composite_kalman_w"] = -1
        elif trimmed_total > 0 and freed_total / max(trimmed_total, 1) > 100:
            # 平均每进程释放充足 → 回升 Kalman 权重（原只有 -1 单向下降）
            results["composite_kalman_w"] = +1
        # 锚点抑制自平衡（压缩能力兜底）：抑制拦截多但内存仍高于目标 → 收紧抑制余量
        # （多清）；无抑制且内存低于目标 → 放宽余量（更保守）。防"抑制过度压不下去"
        suppress_avg = sum(s.get("suppress_cnt", 0) for s in w) / n
        if suppress_avg > 0 and mem_avg > target:
            results["anchor_margin"] = -1
        elif suppress_avg == 0 and mem_avg < target - 5:
            results["anchor_margin"] = +1
        # 活跃门自平衡（2026-09-11 审查 F22）：内存高于目标却清不动（每轮能清的进程数不足 1）
        # → 放宽门限，让更忙的进程也参与清理；清理失败偏多 → 收紧门限，少碰活跃进程以降低无谓 PF
        if mem_avg > target and trimmed_total < n:
            results["cpu_gate"] = +1
            results["io_gate"] = +1
        elif repeat_fail > max(trimmed_total * 0.05, 2):
            results["cpu_gate"] = -1
            results["io_gate"] = -1
        return results

    def _apply(self, diag):
        # 协方差监控：检测参数反向调整，冻结变动幅度较小的一方
        # 豁免：anchor_margin 的"-1"语义=收紧抑制=更激进（与 pid_kp+ 同向，符号相反
        # 但非补偿振荡）；cpu_gate/io_gate 是活跃准入量（放宽≠与 PID 反向调节）——一并排除防误冻结
        # （曾见抑制自平衡被 pid_kp 反向冻结失效）
        _no_freeze = ("anchor_margin", "cpu_gate", "io_gate")
        conflicting = {}
        for p1, d1 in diag.items():
            if d1 == 0 or p1 in _no_freeze: continue
            for p2, d2 in diag.items():
                if p2 <= p1 or d2 == 0 or p2 in _no_freeze: continue
                if (d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0):
                    # 反向调整 → 冻结 step 较小的
                    if PARAMS[p1]["step"] < PARAMS[p2]["step"]:
                        conflicting[p1] = 0
                    else:
                        conflicting[p2] = 0
        for p in conflicting:
            diag[p] = 0
        self._freeze_count += len(conflicting)
        for param, direction in diag.items():
            if direction == 0:
                continue
            cfg = PARAMS[param]
            _lo, _hi = _param_bounds(self.current_mode, param)
            step = cfg["step"]
            cur = self.params[param]
            key = f"{param}{'+' if direction > 0 else '-'}"
            # 最小停留（2026-10-16）：距上次调整不足 MIN_ADJUST_DWELL 轮则推迟本次，并丢弃累积
            # （不带过期证据；到期后按新证据重新累计）。依据与取舍见 MIN_ADJUST_DWELL 常量注释。
            _last = self._last_change.get(param)
            if _last is not None and (self._cycle - _last) < MIN_ADJUST_DWELL:
                self._dwell_skipped += 1
                self._symptoms.pop(key, None)
                continue
            prev = self._symptoms.get(key, 0)
            # 参数已在该方向顶格：症状无调整空间，直接清除（防无界累积，曾见 pid_kd+ 涨到 264）
            if (direction > 0 and cur >= _hi - 1e-9) or (direction < 0 and cur <= _lo + 1e-9):
                self._symptoms.pop(key, None)
                continue
            if prev != 0 and (direction > 0) == (prev > 0):
                self._symptoms[key] = prev + (1 if direction > 0 else -1)
            else:
                self._symptoms[key] = 1 if direction > 0 else -1
                continue
            if abs(self._symptoms[key]) < 2:
                continue
            new_val = cur + direction * step
            new_val = max(_lo, min(_hi, new_val))
            if abs(new_val - cur) <= 0.001:
                # 已到参数边界，症状无调整空间：清除防无界累积（曾见 pid_kd+ 涨到 264）
                self._symptoms.pop(key, None)
                continue
            self._adjust_log.append({
                    "cycle": self._cycle, "param": param,
                    "old": cur, "new": new_val,
                    "reason": f"symptom_x{abs(self._symptoms[key])}",
                })
            self.params[param] = new_val
            self._last_change[param] = self._cycle   # 记停留钟（见 MIN_ADJUST_DWELL）
            self._symptoms.pop(key, None)  # 删除而非置0，防止dict无限膨胀
            # 内存中保留最近200条，防长期运行无限增长（持久化截取50条在save中）
            if len(self._adjust_log) > 200:
                self._adjust_log = self._adjust_log[-100:]

    def _format_log(self):
        if not self._adjust_log:
            return ""
        PARAM_CN = {"deepen_theta":"深度门槛","layer3_agg_gate":"深层清理","pid_kp":"响应速度",
                    "pid_kd":"抑制震荡",
                    "cooloff_base":"失败冷却","composite_kalman_w":"卡尔曼权重",
                    "learning_rate":"学习速率",
                    "anchor_margin":"锚点余量",
                    "cpu_gate":"CPU活跃门","io_gate":"IO活跃门"}
        last = self._adjust_log[-1]
        cn = PARAM_CN.get(last['param'], last['param'])
        return f"EFIS调整{cn}: {last['old']:.2f}→{last['new']:.2f}"
