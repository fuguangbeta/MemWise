"""
PARES Judger — PID 压力控制器 + Thompson Sampling 联合判定
"""
import time
import os, random, threading
from .learner import is_protected_system, _is_self_process
from . import winapi
from .stable import EXPLORE_RATE
from .rebound import _key as _norm_ws_path  # 路径规范化（与 stable/锚点同规则）

def _mb(b):
    return b / (1 << 20)

# PID 默认参数（与 config.DEFAULT_CFG 对齐，2026-08-30 审查 C：原 ki/kd 数值互换系历史遗留）
DEFAULT_KP = 1.0    # 比例系数 — 响应当前压力 (更积极)
DEFAULT_KI = 0.15   # 积分系数 — 消除稳态误差
DEFAULT_KD = 0.1    # 微分系数 — 抑制震荡 (快速升压时提前响应)
TARGET_USAGE = 60.0  # 目标内存使用率 (%) — 仅 EFIS 缺失时的兜底；生产路径由 EFIS 模式参数覆盖
                     # （实际始终被 efis_params.target_usage 覆盖；2026-09-06 审查 F12 检测：
                     # 2 处真实消费，保留）
# 进程工作集下限（全模式统一）：低于 1MB 的进程即便清到极限也只释放几百 KB，却要付出一次
# EmptyWorkingSet 系统调用与 PF 抖动，不值得。2026-10-15 实测：9.6 天里该门拦下 79,776 次
# （约 32 次/周期）；原「游戏模式 0.5MB」覆盖项从未生效（决策层放行、执行层仍按 1MB 拒绝）
# 已删除，三处（can_trim / can_probe / cleaner._trim_process）统一引用本常量。
MIN_WS_BYTES = 1 << 20
# full 模式的 agg 下限（单一常量）：cleaner 强制写入、judger 预览推导共用一个值
FULL_AGG = 0.8
# 系统目录进程（%SystemRoot% / Program Files*）的额外 θ 底线：无论清理模式（含 full）
# 都要求高置信度才动——系统组件/常见应用的冷页回收收益低、误清代价高。
# 与模式价值底线（deep 0.12 / full 0.06）**叠加**：先过本门，再过模式底线。
SYS_DIR_MIN_THETA = 0.3
SYS_DIR_MIN_THETA_FULL = 0.2   # full 的"必须尽全力"：系统目录底线放宽（仍高于模式价值底线）

def _system_path_prefixes():
    """系统目录前缀（动态获取，非硬编码 C 盘——换机器/系统盘非 C 盘时依然有效）"""
    if _system_path_prefixes._cache is not None:
        return _system_path_prefixes._cache
    prefixes = set()
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    prefixes.add(root.lower() + "\\")
    for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        v = os.environ.get(k)
        if v:
            prefixes.add(v.lower() + "\\")
    _system_path_prefixes._cache = tuple(sorted(prefixes))
    return _system_path_prefixes._cache

_system_path_prefixes._cache = None


class PidController:
    """PID 连续反馈控制器"""

    def __init__(self, kp=DEFAULT_KP, ki=DEFAULT_KI, kd=DEFAULT_KD, target=TARGET_USAGE):
        self.kp = kp
        self.ki = ki
        self.kd = kd
        self.target = target
        self._integral = 0.0
        self._prev_error = 0.0
        self._last_time = time.time()
        self._windup_limit = 20.0  # 抗饱和

    def update(self, current_usage):
        """根据当前内存使用率计算 aggressiveness ∈ [0,1] · 三区增益调度"""
        now = time.time()
        dt = max(0.5, min(10.0, now - self._last_time))
        error = current_usage - self.target
        
        # 三区增益调度：低/中/高压使用不同的响应强度
        if current_usage < 40:
            zone_kp, zone_kd = 0.3, 0.05
        elif current_usage < 75:
            zone_kp, zone_kd = self.kp, self.kd
        else:
            zone_kp, zone_kd = min(2.0, self.kp * 1.5), min(0.20, self.kd * 1.5)

        # P
        p_term = zone_kp * error

        # I (带抗饱和)
        self._integral += error * dt
        self._integral = max(-self._windup_limit, min(self._windup_limit, self._integral))
        i_term = self.ki * self._integral

        # D
        d_term = zone_kd * (error - self._prev_error) / dt if dt > 0 else 0.0

        # 输出
        output = p_term + i_term + d_term
        self._prev_error = error
        self._last_time = now

        # 归一化到 [0, 1]
        aggressiveness = max(0.0, min(1.0, output / 50.0))
        return aggressiveness

    def reset(self):
        self._integral = 0.0
        self._prev_error = 0.0
        self._last_time = time.time()


class PareJudger:
    """PARES 判定器 — PID + Thompson 联合决策 + 游戏模式激进阈值"""

    def __init__(self, learner, config):
        self.learner = learner
        self.cfg = config
        self.game_mode = False
        self._game_pid_set = set()  # 当前检测到的游戏进程 PID 集合（精确保护）
        efis_cfg = config.get("efis_params", {})
        self.pid = PidController(
            kp=efis_cfg.get("pid_kp", config.get("kp", DEFAULT_KP)),
            ki=config.get("ki", DEFAULT_KI),
            kd=efis_cfg.get("pid_kd", config.get("kd", DEFAULT_KD)),
            target=efis_cfg.get("target_usage", TARGET_USAGE),
        )
        self.aggressiveness = 0.0
        self._last_mem_pct = 50
        self.cooldown = {}
        self.pf_before = {}
        # 清后 WS 基线：{name: {create: (ws, ts)}}（2026-11-11 两级键）。
        # 旧实现把实例身份存成单值 _post_clean_create，同名多实例下后写覆盖前写 ⇒ 除最后
        # 清理的那个实例外，其余实例 create 永不匹配、基线被当 0 放行（实测：实例 A 清理后，
        # 实例 B 的 "WS未填满" 门恒失效）。两级键让每个实例各自持基线，时间戳并入元组。
        self._post_clean_ws = {}
        self._probe_last_time = {}
        # ── P0-C 连续低活动确认：{name: (连续低活动轮数, 时间戳)} ──
        self._low_activity = {}
        # ── P1-E IO 活跃判定缓存：{pid: (累计IO字节, 时间戳)}（按需采样差分速率）──
        self._io_cache = {}
        # ── 手动优化标志（cleaner 每轮同步）：手动时跳过自动化保守门（前台冷却/连续确认/锚点抑制），
        #    保留实时安全门（CPU/IO 活跃——正在干活的程序手动也不清）──
        self._manual_mode = False
        # ── 锚点抑制计数（EFIS 自平衡诊断用：每轮被"稳态抑制"拦截的次数——
        #    抑制多但内存仍高 → EFIS 自动收紧抑制余量，保证压缩能力兜底）──
        self.suppress_cnt = 0
        # ── 清理模式严格度（cleaner 每轮同步）：模式决定"时间等待类"守卫的严格度——
        #    normal 标准 / deep 减半 / full 跳过（极限=不等、立即清）；
        #    "效率类"守卫（锚点/回弹）模式无关——极限≠白忙 ──
        self._mode_guard = "normal"
        self._protect_input = True  # 2026-12-19（D4-L1.3）：full 恢复保护前台；仅 extreme False（cleaner 按策略同步）
        self._fg_protect_pids = set()  # 2026-12-19：前台进程树（含同程序实例/子进程）保护集
        self._auto_frozen_pids = set()   # 2026-12-20 6.0.153：WS-FREEZE 自动冻结 PID
        # ── 并发锁（2026-08-14 审查）：trim 池线程（check_feedback 的 pf_delta_total 累加、
        #    can_trim 的 suppress_cnt 自增）与守护主线程（update_activity 重置）并发——
        #    无锁 += 会因 read-modify-write 交错丢更新（EFIS 诊断输入失真）──
        self._lock = threading.Lock()
        # ── PF 自身速率基线（2026-09-11 审查 F47）：{pid: (pf, t)} 上次观测 + {pid: 速率 EWMA} ──
        # 用途：把"进程本来就在干活产生的页错"从"本次清理的副作用"里扣除，否则活跃回填进程
        # 会被 PF 判据恒判失败（实测连续 6 次 6/6 判 PF超标、β 2→7、清后基线永不建立）
        self._pf_hist = {}
        self._pf_rate = {}
        # ── 工作集硬上限生效中的规范化路径（frozenset 快照，判定门无锁 O(1) 读；
        #    由引擎周期起点与 GUI 规则变更后经 set_capped_paths 重建——设计 v2.1）──
        self._capped_paths = frozenset()
        # 自身实例 PID 集（主进程 + 看门狗）——路径不可读时的兜底排除（9.2）
        self._self_pids = set()

    @staticmethod
    def theta_floor(guard=None):
        """模式价值底线（单一来源）：deep 0.12 / full 0.06 / normal 0（extreme 归 full）。
        2026-12-17（第5段 D4-L1.1）：L2 can_trim 与 L3 深度候选共用，避免 normal 两处口径不一致。"""
        _g = guard or "normal"
        _g = "full" if _g == "extreme" else _g
        return {"deep": 0.12, "full": 0.06}.get(_g, 0.0)

    # ── 清后基线（按 进程名 × 实例 create 两级）──
    @staticmethod
    def _bl_key(create):
        """实例键；create 读取失败（权限/长路径）时为 None ⇒ 归入"未知实例"组。"""
        return create if create is not None else None

    def bl_get(self, name, create):
        """取该实例的清后基线 (ws, ts)；无记录或结构异常返回 (0, 0.0)。"""
        m = self._post_clean_ws.get(str(name or "").lower())
        if not isinstance(m, dict):
            return 0, 0.0
        rec = m.get(self._bl_key(create))
        if not isinstance(rec, (tuple, list)) or len(rec) < 2:
            return 0, 0.0
        return rec[0], rec[1]

    def bl_set(self, name, create, ws, ts):
        self._post_clean_ws.setdefault(str(name or "").lower(), {})[self._bl_key(create)] = (ws, ts)

    def bl_drop(self, name, create=None):
        """删实例基线；create 省略表示删该进程名的全部实例。"""
        k = str(name or "").lower()
        if create is None:
            self._post_clean_ws.pop(k, None)
            return
        m = self._post_clean_ws.get(k)
        if isinstance(m, dict):
            m.pop(self._bl_key(create), None)
            if not m:
                self._post_clean_ws.pop(k, None)

    def set_self_pids(self, pids):
        """自身实例 PID 集（主进程 + 看门狗）；路径读不到时按 PID 精确排除。"""
        self._self_pids = set(int(p) for p in (pids or ()) if p)

    def set_capped_paths(self, paths):
        """重建硬上限判定快照（frozenset；调用方持 engine._ws_cap_lock）。"""
        self._capped_paths = frozenset(p for p in (paths or ()) if p)

    def ws_cap_blocked(self, path):
        """第八道门统一判定：该路径是否处于工作集硬上限生效中。

        ⛔ 必须在全部清理通道调用（判定层 can_trim/can_probe、执行层 _trim_process、
        fast-track 重清、试探 _probe_process、Layer3 阶段 D、full 回弹二轮）。
        2026-10-15 桩实验实测：只补 2 处的旧实现下 fast retrim 与 _trim_process 仍会对被钉
        进程执行 EmptyWorkingSet（实测调用发生），正是 v2.2 B2 要防的硬缺页回填抖动。
        _capped_paths 为空时短路返回 False，未设规则的用户零开销、零行为变化。
        """
        if not self._capped_paths or not path:
            return False
        return _norm_ws_path(path) in self._capped_paths

    def _gate(self, key, default):
        """读取 EFIS 可调门限（2026-09-11 审查 F22 接线；缺失/非法时回退默认值——
        旧状态文件、旧 config、内部调用路径都安全）"""
        try:
            v = float(self.cfg.get("efis_params", {}).get(key, default))
            return v if v > 0 else default
        except (TypeError, ValueError):
            return default

    def sync_pid_from_cfg(self):
        """把 efis_params 的响应类参数（pid_kp/pid_kd/target_usage）同步进 PidController。

        PID 增益此前只在构造期读取 efis_params，运行期给 judger.cfg["efis_params"]
        赋值（模式切换/EFIS 调参/配置热加载/手动优化取参）都不会触达 pid 对象 ⇒
        切模式后 PID 仍按旧模式增益输出 agg（实测差 0.33）、运行期调参延迟到重启。
        所有"参数组永久变更"的赋值点必须在赋值后调用本方法；紧急 full 的临时换参
        不调用（窗口内 optimize 强制 agg≥0.8，full 组增益无可消费效果）。
        缺键保持现值（旧配置/测试构造安全）；非法值跳过不抛错。"""
        ef = self.cfg.get("efis_params") or {}
        try:
            self.pid.kp = float(ef.get("pid_kp", self.pid.kp))
            self.pid.kd = float(ef.get("pid_kd", self.pid.kd))
            self.pid.target = float(ef.get("target_usage", self.pid.target))
        except (TypeError, ValueError):
            pass

    def _emergency_pct(self):
        """用户设定的紧急触发阈值（默认 80，非法值回退）"""
        try:
            v = float(self.cfg.get("emergency_threshold", 80))
            return v if v > 0 else 80.0
        except (TypeError, ValueError):
            return 80.0

    def _high_pressure(self):
        """是否处于"高压让路"状态（2026-09-11 审查 F5 修正判据）。
        原判据只看 `aggressiveness >= 0.8`，而 normal 现有标定下全域 agg 上限仅 0.78
        （kp=0.6/target=60，实测）⇒ 该设计路径在 normal 下永不成立、锚点/回弹/WS 基线/前台冷却
        在高压时仍绝对拦截。现改为"agg≥0.8 或 使用率达到用户设定的紧急阈值"：正常值域内与原
        行为一致（默认 80%，而 80% 起本就由紧急 full 接管），用户调高阈值时高压让路即按新值生效。"""
        if self.aggressiveness >= 0.8:
            return True
        return float(getattr(self, "_last_mem_pct", 0) or 0) >= self._emergency_pct()

    # ── PID ──

    def _agg_label(self, v):
        """返回中文原文标签（2026-09-11 审查 F51：不得在此翻译——引擎把标签拼进日志消息，
        若提前翻译，日志历史里就固定了渲染期语言，来回切换语言时无法还原 ⇒ 翻译一律交给显示层）"""
        if v <= 0.01: return "极低"
        if v < 0.40: return "低"
        if v < 0.60: return "中"
        return "高"

    def _mem_label(self, pct):
        """返回中文原文标签（同 _agg_label：翻译上移到显示层）"""
        if pct < 30: return "充裕"
        if pct < 60: return "正常"
        if pct < 80: return "偏高"
        return "极高"

    def update_pressure(self, mem_usage_pct):
        """根据内存压力更新 PID，返回当前 aggressiveness；同时维护 30s 采样内存趋势（供策略树2）"""
        self._last_mem_pct = mem_usage_pct
        now = time.time()
        t_prev = getattr(self, '_mem_trend_t', 0.0)
        v_prev = getattr(self, '_mem_trend_v', None)
        if v_prev is None:
            self._mem_trend_v = mem_usage_pct
            self._mem_trend_t = now
            self._mem_trend = 0.0
        elif now - t_prev >= 30:
            raw = (mem_usage_pct - v_prev) / 100.0
            self._mem_trend = 0.5 * raw + 0.5 * getattr(self, '_mem_trend', 0.0)
            self._mem_trend_v = mem_usage_pct
            self._mem_trend_t = now
        self.aggressiveness = self.pid.update(mem_usage_pct)
        return self.aggressiveness

    # ── 决策 ──

    def can_trim(self, snap, manual=None, guard=None):
        """联合决策: PID × Thompson × 安全规则 (游戏模式下阈值更激进)。
        manual/guard 是**只读评估口径覆盖**（不改变对象状态）：手动优化的"候选预览"按
        manual=True + guard=<本次模式> 评估，与随后实际执行时同口径；缺省 None 沿用当前状态
        （守护周期与清理器内部调用保持原行为）。"""
        name = snap.name.lower()
        _mm = self._manual_mode if manual is None else bool(manual)
        if guard is None:
            _guard = getattr(self, "_mode_guard", "normal")
        else:
            # 与清理器的模式归一化同口径（cleaner.optimize：非三档模式一律按 normal）——
            # 否则预览用旧 guard、实际执行用另一 guard，两边又会不一致
            _guard = "full" if guard == "extreme" else (guard if guard in ("normal", "deep", "full") else "normal")

        # ── 游戏模式：游戏进程绝对保护（按实际检测 PID，精确到实例）──
        if self.game_mode and snap.pid in self._game_pid_set:
            return False, "游戏进程(保护)"

        # ── 本程序自身（含看门狗子进程/多实例）：按可执行路径精确排除（2026-09-11 审查 F48）──
        if _is_self_process(snap) or snap.pid in self._self_pids:
            return False, "程序自身"
        
        # 安全规则 (不变)
        if is_protected_system(name):
            return False, "系统核心进程"

        never = self.cfg.get("never", [])
        if name in never:
            return False, "用户黑名单"
        # ── 第八道门：工作集硬上限生效中的进程不清理——cap 本身即对该进程的持续处理，
        #    再叠加 EmptyWorkingSet 会让被钉页面逐页硬缺页回填（自造抖动，v2.2 B2）──
        if self.ws_cap_blocked(getattr(snap, "path", None)):
            return False, "已设硬上限"
        if snap.pid in getattr(self, "_auto_frozen_pids", set()):
            return False, "已自动冻结"

        is_fg = getattr(snap, "fg", False) or snap.pid in getattr(self, "_fg_protect_pids", set())

        fg_gate = 0.35  # 前台非游戏程序保持保护（游戏全屏时前台即游戏，已被 PID 保护）
        # 2026-11-11：预览口径必须与实际执行同源。full 的执行语义是 agg 强制 ≥0.8
        # （cleaner.run_process 在进 Layer2 之前设置）；预览时 judger.aggressiveness 仍是旧值，
        # 只看它会让候选预览漏掉前台进程、与实际清理名单不符（F53 同族遗漏面）。
        _eff_agg = FULL_AGG if _guard == "full" else self.aggressiveness
        _protect_fg = (guard in ("normal", "deep", "full")) if guard in ("normal", "deep", "full", "extreme") else bool(getattr(self, "_protect_input", True))
        if is_fg:
            if _protect_fg or _eff_agg < fg_gate:
                return False, "前台窗口"

        if snap.ws < MIN_WS_BYTES:
            return False, "工作集太小"

        # ── 前台/窗口冷却（P0-A + A 方案）：刚切走的进程不碰——有可见窗口 10 分钟
        #    （有窗口=用户可能随时切回），无窗口 5 分钟；deep 减半、full 跳过（极限=不等）；
        #    手动跳过（用户主动清理目标）；高压覆盖极端释放 ──
        now = time.time()
        if not is_fg and not _mm and not self._high_pressure() and _guard != "full":
            p_fg = self.learner.get_profile(name)
            if p_fg and p_fg.last_foreground_at:
                _win = getattr(snap, 'has_visible', False)
                _cd = (600 if _win else 300)
                if _guard == "deep":
                    _cd //= 2
                if now - p_fg.last_foreground_at < _cd:
                    return False, "刚切走"

        # ── CPU 活跃门（P0-C）：正在干活的进程不清（单轮实时信号；手动同样生效——安全维度；
        #    full 模式跳过——极限释放不设 CPU 门槛（量化：12% 门在浏览器高峰/IDE 编译场景
        #    拖累 18-26% 释放量，大内存进程恰是 CPU 活跃大户；3.x 无此门，full 回归同口径）──
        if _guard != "full":
            # 门限由 EFIS 自适应（2026-09-11 审查 F22）：cpu_gate 已纳入 PARAMS，默认 8% 与
            # 现状一致；该门在真实负载下影响 18-26% 释放量（见 optimization-specs），值得自调
            _cpu_gate = self._gate("cpu_gate", 8.0)
            if (getattr(snap, "cpu", 0.0) or 0.0) >= _cpu_gate:
                return False, "CPU活跃"

        # ── IO 活跃门（P1-E）：IO 密集（下载/播放/写盘）进程不清（按需采样差分；手动同样生效；
        #    full 模式跳过——量化：下载/播放场景 IO 门拖累 4.9%，极限模式回归 3.x 无门口径）──
        if _guard != "full" and self._io_active(snap.pid):
            return False, "IO活跃"

        # ── 连续低活动确认（P0-C）：按 PID 键（同名多实例互不干扰）；
        #    防瞬时脉冲误判；手动/高压跳过；确认轮数按模式梯度：normal 2 轮 / deep 1 轮 / full 跳过
        #    （2026-08-14 梯度修复：原仅 full 跳过——deep 与 normal 同级，深度模式名不副实）
        if _guard != "full" and not _mm and not self._high_pressure():
            _need = 2 if _guard == "normal" else 1
            _la = self._low_activity.get(snap.pid)
            if _la is None or _la[0] < _need:
                return False, "活动确认中"

        # ── WS 基线检查（替代旧冷却：判断是否已重新填满，不是干等时间）──
        # 判定窗口按回填速率动态化：慢回填拉长重评间隔（避免低效重复清），快回填保持灵敏；
        # 默认 1200s，范围 [120, 3600]；ws 已超基线时直接放行（不受窗口影响）
        # deep/full 跳过——极限模式不被"清后白清"保护拦阻（稳态豁免梯度，2026-08-14）
        # 按实例取基线（2026-11-11）：create 不同即不同实例，天然不继承，无需再作废
        baseline, bl_time = self.bl_get(name, getattr(snap, "create", None))
        if baseline > 0 and _guard not in ("deep", "full"):
            window = 1200
            p_win = self.learner.get_profile(name)
            if p_win and p_win.refill_ewma > 0:
                remain = max(0, baseline - snap.ws)
                if remain > 0:
                    est = int(remain / p_win.refill_ewma * 3)  # 预计回填时间 ×3 裕量
                    window = max(120, min(3600, est))
                else:
                    window = 120
            if now - bl_time <= window:
                if snap.ws <= baseline:return False, f"WS未填满({_mb(snap.ws)}/{_mb(baseline)})"
        # ── 稳态锚点抑制（P1-D）：低于应用自然稳态+余量 → 清了也白清。
        #    手动/高压跳过；探索机制（EXPLORE_RATE 概率放行）保持 Thompson 学习闭环验证锚点；
        #    deep/full 跳过——极限模式解除稳态锁（梯度，2026-08-14）──
        if not _mm and not self._high_pressure() and _guard not in ("deep", "full"):
            path_a = getattr(snap, "path", None)
            if path_a and self.learner.stable_anchors.should_suppress(
                    path_a, snap.ws, self.cfg.get("efis_params", {}).get("anchor_margin", 0.15)):
                if random.random() >= EXPLORE_RATE:
                    with self._lock:  # 与 update_activity 重置并发，锁内自增防计数丢失
                        self.suppress_cnt += 1
                    return False, "稳态抑制"
        # ── 回弹自动后退（B 方案）：清后回填率高的组件进入后退期（不重复白清）；
        #    手动/高压跳过；EWMA 回落自动解除；探索放行（5%）保持数据流——
        #    防后退死锁：进程行为变化后探测清理产生新回弹数据，EWMA 快速回落解除；
        #    deep/full 跳过——极限模式不后退（梯度，2026-08-14）──
        if not _mm and not self._high_pressure() and _guard not in ("deep", "full"):
            path_b = getattr(snap, "path", None)
            if path_b and self.learner.rebound.in_backoff(path_b, now):
                if random.random() >= EXPLORE_RATE:
                    return False, "回弹后退"
        # ── 失败冷却检查（仅 mark_failed 设置的）──
        cd = self.cooldown.get(name, 0)
        if now < cd: return False, f"失败冷却中({int(cd-now)}s)"

        # ── WS 回弹覆盖 ──
        bl, _blt = self.bl_get(snap.name.lower(), getattr(snap, "create", None))
        if bl > 0 and snap.ws >= bl * 2.0:
            theta = 1.0
        else:
            theta = self.learner.thompson_score(name)

        # ── 系统目录进程: 需要高 θ 值（L3 走同一判定，防梯度不一致）──
        path = getattr(snap, "path", None)
        if self.is_system_dir_low_theta(path, theta, _guard):
            return False, "系统目录进程(概率不足)"

        # ── 模式价值底线（MuseRAM MinIdleScore 同构的干净梯度）：
        #    deep 0.12 / full 0.06 / normal 无——极限模式也保留极低价值底线，
        #    防完全无价值进程（θ≈0）白付 PF。WS 回弹覆盖时 theta=1.0，不触发 ✅ ──
        _theta_floor = self.theta_floor(_guard)
        if _theta_floor and theta < _theta_floor:
            return False, "价值不足"

        # 2026-12-10：策略投票层整层删除（恒真证明见 core/policy.py 头注）。
        # 价值/压力已由上方 θ 底线、系统目录门与执行通道的稳态/回弹/冷却门承担。
        return True, f"θ={theta:.2f}"

    def execution_allowed(self, snap, guard=None, manual=None, check_io=True,
                         check_activity=True, check_anchor=True, check_rebound=True,
                         check_cooldown=True):
        """P10：执行通道的统一复检（决策门 → 真正动手之间可能已过数秒）。
        与 can_trim 同语义：full 跳过**时间等待类**守卫（冷却除外）；手动/高压跳过活动/锚点/
        回弹但保留 CPU/IO；deep 跳过锚点/回弹（活动确认 1 轮）；normal 全部生效。
        check_cooldown（2026-11-11）：失败冷却是"刚失败别急着重试"，不是时间等待类守卫，
        故 full 同样尊重。此前冷却只在 can_trim 一处生效，导致 L3 阶段 D / gap fast-track /
        full 回弹二轮全部绕行、同轮重复清理刚失败的进程（实证：mark_failed 后 _trim_precheck
        与 _l3_collect 均放行）。试探通道传 False（can_probe 已有独立冷却门，保留探索语义）。
        只读，不改变 suppress_cnt/随机探索的既有统计口径（锚点探索仍按 EXPLORE_RATE）。
        返回 (ok, reason)。"""
        if snap is None:
            return True, ""
        _g = "full" if guard == "extreme" else (guard if guard in ("normal", "deep", "full") else getattr(self, "_mode_guard", "normal"))
        _protect_fg = (guard in ("normal", "deep", "full")) if guard in ("normal", "deep", "full", "extreme") else bool(getattr(self, "_protect_input", True))
        _mm = self._manual_mode if manual is None else bool(manual)
        if check_cooldown:
            # 与 can_trim 的冷却门**同源无条件**（那里也不因手动而跳过）：冷却语义是
            # "刚失败过，别急着重试"，手动清理同样受用——否则手动轮会把守护轮刚判失败的
            # 进程立刻再清一遍。试探通道由调用方传 check_cooldown=False 保留探索语义。
            if time.time() < self.cooldown.get(str(getattr(snap, "name", "") or "").lower(), 0):
                return False, "失败冷却中"
        # 2026-11-25 审查 D4-L2.1：执行闸门补齐五类硬保护——此前只有 can_trim 有，
        # 各执行通道（L3 阶段 D / fast retrim / 回弹二轮 / 执行前复检）靠各自补门，新增通道极易漏。
        _nm = str(getattr(snap, "name", "") or "").lower()
        if self.game_mode and snap.pid in self._game_pid_set:
            return False, "游戏进程(保护)"
        if _is_self_process(snap) or snap.pid in self._self_pids:
            return False, "程序自身"
        if _nm and is_protected_system(_nm):
            return False, "系统核心进程"
        if _nm and _nm in (self.cfg.get("never", []) or []):
            return False, "用户黑名单"
        if self.ws_cap_blocked(getattr(snap, "path", None)):
            return False, "已设硬上限"
        if snap.pid in getattr(self, "_auto_frozen_pids", set()):
            return False, "已自动冻结"
        if _g == "full" and not _protect_fg:
            return True, "# D4-L1.3：仅 extreme 跳过活动/锚点回弹/CPU-IO 门；full 走下方安全门"
        _hp = self._high_pressure()
        if not (_mm or _hp):
            if check_activity:
                _need = 2 if _g == "normal" else 1
                _la = self._low_activity.get(snap.pid)
                if _la is None or _la[0] < _need:
                    return False, "活动确认中"
            _path = getattr(snap, "path", None)
            if check_anchor and _g == "normal" and _path:
                try:
                    _margin = self.cfg.get("efis_params", {}).get("anchor_margin", 0.15)
                    if self.learner.stable_anchors.should_suppress(_path, snap.ws, _margin):
                        if random.random() >= EXPLORE_RATE:
                            return False, "稳态抑制"
                except Exception:
                    # 2026-12-10 B3-5：执行层异常 fail-closed（与决策层同语义）；
                    # 试探通道走 can_probe，不经过本函数。
                    return False, "锚点判定异常"
            if check_rebound and _g == "normal" and _path:
                try:
                    if self.learner.rebound.in_backoff(_path, time.time()):
                        if random.random() >= EXPLORE_RATE:
                            return False, "回弹后退"
                except Exception:
                    return False, "回弹判定异常"
        # CPU / IO 实时门：full 之外的所有模式（含手动/高压）都保留
        try:
            if (getattr(snap, "cpu", 0) or 0) >= self._gate("cpu_gate", 8.0):
                return False, "CPU活跃"
        except Exception:
            pass
        if check_io:
            try:
                if self._io_active(snap.pid):
                    return False, "IO活跃"
            except Exception:
                pass
        return True, ""

    def can_probe(self, snap):
        """是否可以对进程执行微型试探 — 按 WS 大小 + θ + 间隔"""
        name = snap.name.lower()
        # 系统核心 / 本程序自身（含看门狗）不试探（2026-09-11 审查 F48）
        if is_protected_system(name) or _is_self_process(snap) or snap.pid in self._self_pids:
            return False
        # 游戏模式：不试探（流畅优先，只做确定性清理）
        if self.game_mode:
            return False
        # 用户黑名单：不参与试探性清理
        never = self.cfg.get("never", [])
        if name in never:
            return False
        # 硬上限生效中：不试探（与 can_trim 第八道门同口径，设计 v2.2；统一走 ws_cap_blocked）
        if self.ws_cap_blocked(getattr(snap, "path", None)):
            return False
        if snap.pid in getattr(self, "_auto_frozen_pids", set()):
            return False
        # 失败冷却中的进程不试探（2026-11-08）：冷却语义是"别反复动它"，而试探同样是
        # EWS 执行通道，绕过会让冷却形同虚设。锚点/回弹保持放行——探针正是她们的探索通道。
        if time.time() < self.cooldown.get(name, 0):
            return False
        # WS 下限（2026-09-11 审查 F48 恢复）：与 _trim_process 的"WS太小"门槛同为 1 MB。
        # 低于此值的进程即便清到极限也只释放几百 KB，却要为每次试探付出 0.2 s 等待 + PF 抖动；
        # 实测 373 个画像累计试探 207.6 万次、53 个"WS<20MB 却试探>5000 次"的画像即源于此。
        if (getattr(snap, "ws", 0) or 0) < MIN_WS_BYTES:
            return False
        # 前台进程不 probe，避免干扰
        if getattr(snap, "fg", False) or snap.pid in getattr(self, "_fg_protect_pids", set()):return False
        # θ 过低且有足够样本时暂时跳过探测，但冷却后重新评估
        theta = self.learner.thompson_score(name)
        profile = self.learner.get_profile(name)
        if profile and profile.total_samples >= 5 and theta < 0.2:
            # 低θ进程并非永久禁止：超过 10 分钟（600s）未被 probe 则重新给机会
            last = self._probe_last_time.get(name, 0)
            if last > 0 and time.time() - last < 600:return False
            # 冷却已过 → 允许重新 probe
        # 动态 probe 间隔：根据候选进程数自动调整
        # 策略加速：高分进程缩短探测间隔
        boost = 1.0
        if hasattr(self, 'learner') and hasattr(self.learner, 'policy'):
            state = {"mem_pct": getattr(self, '_last_mem_pct', 50), "mem_trend": getattr(self, '_mem_trend', 0.0),
                     "emergency": self._emergency_pct(),
                     "probe_last_time": self._probe_last_time}
            ok, _ = self.learner.policy.should_probe(name, state, self.learner)
            boost = 0.3 if ok else 1.0
        # 零释放退避（2026-09-11 审查 F48）：连续多次"成功但零释放"= 该目标无收益，
        # 拉长间隔 20 倍（能力保留，只是不再空耗 0.2 s/次 + PF 抖动）
        _zz = getattr(profile, "probe_zero", 0) if profile else 0
        dynamic_interval = int(getattr(self, '_probe_dynamic_interval', 120) * boost
                               * (20 if _zz >= 3 else 1))
        last = self._probe_last_time.get(name, 0)
        if last > 0 and time.time() - last < dynamic_interval:return False
        return True

    # ── 冷却管理 ──

    def mark_trimmed(self, name, freed=0, ws_before=0, pf_delta=0, ws_after=0, create=None):
        """记录 WS 基线 — 替代旧冷却。不设时间锁，下次 tick 靠数据判断是否值得再清。
        ws_after=0 时（进程已退出）不记录基线；create 用于区分同名新实例（P15）"""
        name = name.lower()
        now = time.time()
        # 清理后 WS 基线 + 时间戳（按实例存：同名多实例各自独立）
        if ws_after > 0:
            self.bl_set(name, create, ws_after, now)
        else:
            self.bl_drop(name, create)
        # 超时计数衰减：成功清理 1 次，timeout_count -1
        p = self.learner.get_profile(name)
        if p and hasattr(p, 'timeout_count') and p.timeout_count > 0:
            p.timeout_count -= 1

    def mark_failed(self, name, fail_count=1):
        """失败冷却: 超时/失败次数越多，冷却越长（最多 4 倍）"""
        name = name.lower()
        efis = self.cfg.get("efis_params", {})
        cooloff_base = efis.get("cooloff_base", 360)  # 与 EFIS PARAMS 默认一致（原 300 口径不一）
        cd = cooloff_base * min(4, fail_count)
        # 自适应冷却：快速回填（>256KB/s）的进程缩短冷却，普通回填保持基准
        if hasattr(self.learner, 'get_profile'):
            p = self.learner.get_profile(name)
            if p and hasattr(p, 'refill_ewma') and p.refill_ewma > (256 << 10):
                ratio = min(5.0, p.refill_ewma / 100.0)
                cd = max(60, cd / ratio)
        self.cooldown[name] = time.time() + cd

    def mark_probed(self, name):
        """Probe 后记录时间戳（控制间隔）"""
        self._probe_last_time[name.lower()] = time.time()

    # ── PF 反馈 ──

    def record_pf_before(self, pid, pf):
        """记录清理前 PF，并同步维护该进程"自身 PF 速率"（2026-09-11 审查 F47）：
        两次观测差分/时间 → EWMA。用于把"进程本来就在工作产生的页错"从清理副作用里扣除。"""
        now = time.time()
        prev = self._pf_hist.get(pid)
        if prev is not None:
            dpf = pf - prev[0]
            dtp = now - prev[1]
            if dpf >= 0 and dtp >= 0.5:
                r = dpf / dtp
                self._pf_rate[pid] = 0.5 * r + 0.5 * self._pf_rate.get(pid, r)
        self._pf_hist[pid] = (pf, now)
        self.pf_before[pid] = (pf, now)

    def check_feedback(self, pid, pf_after, ws_before, ws_after, passes=2, name=None):
        """检查清理效果，返回 (ok, freed, pf_delta)。PF 判据的允许量在原有基线之上叠加工序
        自身的 PF 速率推算量（2026-09-11 审查 F47）：活跃回填进程的页错主要来自它自己在工作，
        原先一律算作"本次清理的副作用"⇒ 这类进程恒判失败（实测 6/6）、β 单调升、清后基线永不
        建立。扣除自身速率后，判据重新只衡量"清理本身带来的额外代价"，原基线全部保留。"""
        entry = self.pf_before.pop(pid, None)
        if entry is None:
            # 无 PF 基线（清理前内存读取失败）：freed 按两次工作集实测差计，不得把
            # 清理前总量 ws_before 当释放量返回——否则该路径统计与学习信号按全量虚增
            # （2026-09-26 审查 F1 端到端实证：实放 70MB 曾记 200MB）
            return True, max(0, ws_before - ws_after), 0
        pf_before, t_before = entry
        dt = max(1.0, time.time() - t_before)
        pf_delta = max(0, pf_after - pf_before)
        with self._lock:  # trim 池并发调用，锁内累加防丢更新
            self.pf_delta_total = getattr(self, "pf_delta_total", 0) + pf_delta
        freed = max(0, ws_before - ws_after)
        # PF 成本：6.0.167 AD-1 —— 与 ProcScoreBoard 共用 pfcost.expected_cost（profile.cost_ewma）
        # own = 按该进程自身速率推算的正常页错；无画像时 expected=40×passes（与旧公式等价）
        own = int(self._pf_rate.get(pid, 0.0) * dt)
        try:
            from .pfcost import expected_cost, allowed_pf as _pf_allowed
            _prof = self.learner.get_profile(name) if name else None
            allowed_pf = _pf_allowed(own, expected_cost(_prof, passes), freed, passes, dt)
        except Exception:
            allowed_pf = max(120, int(50 * dt), int(freed / (1 << 20) * 10), passes * 40) + own
        ok = pf_delta <= allowed_pf
        return ok, freed, pf_delta

    def purge_expired(self):
        """清理过期决策状态。取值/删除一律防御式（.get/.pop(k, None)）——straggler trim
        线程（_bounded_submit 超时任务自然跑完）会并发 写入/删除 这些字典（check_feedback
        的 pf_before.pop、mark_trimmed 的基线写/删、update_activity/_io_active 的写），
        裸取值在理论交错下会 KeyError 击落守护线程（2026-09-28 审查；与 2026-08-30 F2
        字典快照防护同哲学：根除类别）。清理语义与防御式改写前逐字一致。"""
        with self._lock:
            now = time.time()
            for k in list(self.cooldown.keys()):
                if self.cooldown.get(k, 0) < now:
                    self.cooldown.pop(k, None)
            # 清理过期 WS 基线（>1小时，按实例判定；外层空了连名一起删）
            for k in list(self._post_clean_ws.keys()):
                m = self._post_clean_ws.get(k)
                if not isinstance(m, dict):
                    self._post_clean_ws.pop(k, None)
                    continue
                # 2026-12-15（D5-L4.1）：内层 dict 也须快照——straggler 超时线程的 bl_set
                # 会并发写同一 m；只快照外层仍会在 m.items() 迭代中抛 RuntimeError。
                for c in [c for c, rec in list(m.items()) if not rec or now - rec[1] > 3600]:
                    m.pop(c, None)
                if not m:
                    self._post_clean_ws.pop(k, None)
            # 清理过期 PF 缓存
            for k in list(self.pf_before.keys()):
                _e = self.pf_before.get(k)
                if _e and now - _e[1] > 60:
                    self.pf_before.pop(k, None)
            # 清理过期 PF 速率基线（与 pf_before 同窗口，2026-09-11 审查 F47）
            for k in list(self._pf_hist.keys()):
                _e = self._pf_hist.get(k)
                if _e and now - _e[1] > 600:
                    self._pf_hist.pop(k, None)
                    self._pf_rate.pop(k, None)
            # 清理过期试探时间戳（>30分钟无活动的进程）
            for k in list(self._probe_last_time.keys()):
                if now - self._probe_last_time.get(k, 0) > 1800:
                    self._probe_last_time.pop(k, None)
            # 清理过期低活动计数（>30分钟未更新）
            for k in list(self._low_activity.keys()):
                _e = self._low_activity.get(k)
                if _e and now - _e[1] > 1800:
                    self._low_activity.pop(k, None)
            # 清理过期 IO 缓存（>60s 未采样）
            for k in list(self._io_cache.keys()):
                _e = self._io_cache.get(k)
                if _e and now - _e[1] > 60:
                    self._io_cache.pop(k, None)
            # 锚点过期（7 天无更新）
            try:
                self.learner.stable_anchors.purge_expired(now)
            except Exception:
                pass
            # 回弹观察过期 + 后退期到期清理（字典保留键值，到期由 in_backoff 判定）
            try:
                self.learner.rebound.purge_expired(now)
            except Exception:
                pass

    # ── P0-C 连续低活动确认 / P1-E IO 活跃 / P1-D 锚点喂样 ──

    def update_activity(self, snaps):
        """每轮更新连续低活动计数（按 PID 键——同名多实例进程互不干扰）：
        CPU<8% 连续 2 轮才可清（活跃即清零重来）。
        进程身份校验：创建时间变化（进程重启）→ 计数清零重新确认（防新实例继承旧计数）。
        同时每轮重置锚点抑制计数（GUI/CLI 口径统一；EFIS 周期末读最近一轮计数）"""
        with self._lock:
            self.suppress_cnt = 0
        now = time.time()
        _cpu_gate = self._gate("cpu_gate", 8.0)   # 与 can_trim 同一门限来源（EFIS 可调）
        for s in snaps:
            cpu = getattr(s, "cpu", 0.0) or 0.0
            create = getattr(s, "create", None)
            prev = self._low_activity.get(s.pid)
            if prev is not None and len(prev) >= 3 and prev[2] != create:
                prev = None  # 进程重启：旧计数作废，重新确认
            if cpu < _cpu_gate:
                self._low_activity[s.pid] = (prev[0] + 1 if prev else 1, now, create)
            else:
                self._low_activity.pop(s.pid, None)

    def _io_active_relaxed(self, pid, gate_mb=4.0):
        """sweep 专用：按固定 gate_mb 判 IO 活跃；不改变 _io_cache 的 strict 语义。"""
        try:
            now = time.time()
            prev = self._io_cache.get(pid)
            io = winapi.get_process_io_counters(pid)
            if io is None:
                return False
            if prev is None or len(prev) < 3:
                self._io_cache[pid] = (io, now, None)
                return False
            dt = now - prev[1]
            if dt <= 0.1 or io < prev[0]:
                if len(prev) >= 3 and prev[2] is not None:
                    return bool(prev[2])
                return False
            rate = (io - prev[0]) / dt
            strict = rate > (self._gate("io_gate", 4.0) * (1 << 20))
            self._io_cache[pid] = (io, now, strict)
            return rate > (gate_mb * (1 << 20))
        except Exception:
            return False

    def _io_active(self, pid):
        """IO 活跃判定（按需采样：读一次累计计数与缓存差分速率；首轮无基线不拦截）。
        实时安全门：与 CPU 活跃门一致，高压同样尊重——活跃进程清理无效且加剧卡顿。
        2026-11-24（14.1）：1s TTL 缓存判定结果，同一轮/同一秒内 can_trim、_trim_precheck、
        fast retrim 不再对同一 PID 重复 OpenProcess+GetProcessIoCounters。"""
        now = time.time()
        prev = self._io_cache.get(pid)
        # 命中：已有有效判定且未过期 ⇒ 直接复用（IO 速率是秒级量，1s 内不改变语义）
        if prev is not None and len(prev) >= 3 and prev[2] is not None and now - prev[1] < 1.0:
            return bool(prev[2])
        io = winapi.get_process_io_counters(pid)
        if io is None:
            return False
        if prev is None:
            self._io_cache[pid] = (io, now, None)
            return False
        dt = now - prev[1]
        if dt <= 0.1:
            # 采样间隔过短：保留旧基线，等下一次再算（避免 0.1s 内误判为不活跃）
            return False
        if io < prev[0]:
            self._io_cache[pid] = (io, now, False)
            return False
        active = (io - prev[0]) / dt > (self._gate("io_gate", 4.0) * (1 << 20))
        self._io_cache[pid] = (io, now, active)
        return active

    def update_anchors(self, snaps, now=None):
        """喂锚点自然 WS 样本：排除清理后回填期（120s——回填不是自然稳态，防锚点被压低）；
        顺带驱动回弹观察（B 方案：比对快照 WS 结算回填率）"""
        now = now or time.time()
        # list() 快照迭代（2026-09-28 审查）：mark_trimmed（trim 线程）可能并发写本字典，
        # 直接迭代 .items() 会 RuntimeError 击落调用线程（与 purge/pop_info 同款防护）
        exclude = {n for n, m in list(self._post_clean_ws.items())
                   if isinstance(m, dict) and any(rec and now - rec[1] < 120 for rec in list(m.values()))}
        self.learner.stable_anchors.feed(snaps, now, exclude)
        self.learner.rebound.observe(snaps, now)

    @staticmethod
    def _is_cap_protected(path):
        """工作集硬上限的保护边界：只禁 %SystemRoot%（系统组件）。
        Program Files 属普通应用，允许用户显式设置（2026-11-06 用户拍板）——
        与 _is_system_path 分离：后者还服务于“系统目录进程需高 θ”的清理判定，语义不同。"""
        if not path:
            return False
        try:
            root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
            return path.lower().startswith(root.lower() + "\\")
        except Exception:
            return False

    def is_system_dir_low_theta(self, path, theta, guard=None):
        """系统目录进程的额外 θ 底线（L2/L3 同源，2026-11-08；2026-11-20 full 放宽）。
        常规/deep 用 0.3；full 用 0.2（仍高于模式价值底线 0.06）——日志显示每轮有 50-60 个
        Program Files 应用被 0.3 拦掉，full 的压缩目标需要更多候选。path 缺失不拦截。"""
        _g = "full" if guard == "extreme" else (guard if guard in ("normal", "deep", "full") else getattr(self, "_mode_guard", "normal"))
        _floor = SYS_DIR_MIN_THETA_FULL if _g == "full" else SYS_DIR_MIN_THETA
        return bool(path) and self._is_system_path(path) and theta < _floor

    @staticmethod
    def _is_system_path(path):
        if not path:
            return False
        p = path.lower()
        return any(p.startswith(prefix) for prefix in _system_path_prefixes())
