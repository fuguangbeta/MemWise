"""
PARES Cleaner — 3 层清理引擎
Layer 1: 系统级 (Standby/Modified/FileCache)
Layer 2: 进程级 (EmptyWorkingSet with Thompson/ROI/Probe)
Layer 3: 深度聚合 (高压力时重复执行)
"""
import time, concurrent.futures, threading, os, functools
from collections import deque
from . import winapi
from . import ops as system_ops
from .learner import (is_protected_system, is_system_shell,
                      _is_self_process, _is_self_path)
from .rebound import _key as _norm_ws_path
from .judger import MIN_WS_BYTES, FULL_AGG  # 工作集下限与 full agg 下限的单一来源
from .config import CLEAN_MODES


def _guard_for_mode(mode):
    """清理模式 → 判定守卫（extreme 用 full 守卫，其余沿用自身；未知模式回落 normal）。

    执行入口与 run_process 结束回落共用，保证本窗口内的守卫一致（模式切换下回合生效）。
    """
    return "full" if mode == "extreme" else (mode if mode in ("normal", "deep", "full") else "normal")

# 机器内存标度（2026-10-16 启用）：尺寸类阈值统一按 S 缩放（本机 S=1.0 ⇒ 逐位不变）
_S = winapi.memory_scale()

# ── 游戏进程名单（2026-08-11：默认不再内置，由用户自行配置——内置通用进程名
# （launcher/ac/ds/mc 等）会被常驻程序误匹配触发游戏模式；用户配置什么就识别什么，零误触发）──
GAME_PROCESSES = set()

# Layer3「回涨再清」的收益闸（2026-09-26 实测定稿）：内存充裕时要求回涨量 ≥ 下限才算候选，
# 占用达到阈值即不设下限（高压/紧急/深度需求下与旧版逐字一致）。
# 依据：低压力机器实测两周——占用恒 20%、每轮清 246 进程、平均每进程只释放 4.4MB、
# 回涨量是上轮释放的 131~393%（清完即长回），故小额反复清理只有开销没有收益。
L3_RETRIM_GROWTH_FLOOR = 8 << 20   # 8 MB
L3_RETRIM_PRESSURE_PCT = 45        # 内存占用 ≥45% 时不设下限（低于紧急阈值，与"高压豁免"同口径）

# ── 内存量级阈值（分类 B：语义是「对本机是否显著」，与物理内存规模相关）──
# 2026-10-15 实验（真实 206-242 进程 WS 分布 × k 倍机模拟）：固定绝对值在不同规模机器上
# 的有效性漂移达 4.3 倍（8MB 收益闸命中率 6.3%→27.2%）；此处统一提升为命名常量，为后续按
# S = 物理内存/16GB 标度做准备。S=1（本机）时 int(v*S)==v，行为逐位不变。
# ⚠ 分类 A（WS<1MB 门、PF 允许量、KB/s 速率门）语义是「清理代价是否划算」，不随规模缩放。
TIER_WS_DEEP = int((200 << 20) * _S)        # 进程深清档位：超过此 WS 视为大进程（全档多轮）
TIER_WS_MID = int((50 << 20) * _S)          # 中间档位（3 档）
MP_WS_NORMAL = int((100 << 20) * _S)        # MemoryPriority/EcoQoS 门槛（normal/deep：θ≥0.5 且 WS≥此值）
MP_WS_FULL = int((50 << 20) * _S)           # 同上（full 放宽：θ≥0.3 且 WS≥此值）
COMPOSITE_FREED_SCALE = int((200 << 20) * _S)   # 复合评分：预期释放量归一尺度
COMPOSITE_WS_SCALE = int((500 << 20) * _S)      # 复合评分：WS 归一尺度（与「大进程 +0.15」共用）
# full 恒全强度（FW-2.0）。

# full/extreme 专用收尾/页合并（不进入 normal/deep/gap/游戏）
# 2026-12-05 优化轮实测（三轮 60s 间隔）：每轮仍有 70–78MB 页可合、占用降 50–70MB 且 60s 只回涨 4MB，
# 单次 0.47–0.53s ⇒ 原「full 300s / extreme 走 else 取 900s」把收益饿死，且 extreme 反而比 full 更宽松（倒挂）。
_COMBINE_MIN_INTERVAL = 900       # 非 full/extreme（兜底）：15 分钟
_COMBINE_FULL_INTERVAL = 90       # full：90s（2026-12-05 用户要求再提一档；原 300s→120s→90s）
_COMBINE_EXTREME_INTERVAL = 45    # extreme：45s（修倒挂；极限模式本就接受额外开销）
_COMBINE_NOGAIN_BACKOFF = 600     # 无收益退避起点：600s（原 1800s；实测第二轮仍有 71MB 可合）
_COMBINE_NOGAIN_PAGES = 20        # 上一轮合并页数低于此值且内存宽裕 ⇒ 视为空转，退避
_COMBINE_NOGAIN_AVAIL = 0.70      # 「内存宽裕」阈值：可用率 > 70%
_COMBINE_MAX_BACKOFF = 3600       # 无收益/失败最大退避 1 小时

# 说明：原「重系统操作择时门」按用户空闲（idle）放行，忙时几乎不执行；
# 2026-12-17 忙时重构已整体删除。系统级清理由 core.pressure 的 1s 压力控制器负责，
# 60s 周期内的系统操作直接执行、不再按 idle 推迟；控制器有冷却/手势/游戏守卫。


class PareCleaner:
    """PARES 清理器 — 3 层引擎 + 游戏模式 + 内存优先级"""

    def __init__(self, judger):
        self.judger = judger
        self.game_mode = False
        self._game_mode_manual = False  # 用户手动设置过模式开关后，自动检测不再覆盖（直到再次手动切换/重启）
        self._manual_run = False  # 手动优化标志（_opt_worker 设置）：跳过自动化保守门，保留实时安全门
        self._low_pri_pids = set()
        self._mem_pri_set = set()  # 已设 MemoryPriority 的 PID（Nt 42 一次性特性：防重复无效调用）
        self._mem_pri_orig = {}    # {pid: 降低前读回的真实原值}（恢复用；通常 5=NORMAL）
        self._prio_set_n = 0       # 诊断计数：MemoryPriority 降为 1 成功次数（累计）
        self._prio_fail_by_name = {}  # 6.0.145：失败进程名计数（D 行 priof=）
        self._prio_fail_until = {}    # 6.0.148：MemoryPriority 失败 PID 冷却（300s，避免每轮重试）
        self._auto_freeze = {}            # 6.0.153 WS-FREEZE：{pid: {cap, orig_max, mode, pf, ts}}
        self._auto_freeze_new_n = 0
        self._auto_freeze_block_until = {}
        self._auto_freeze_released_n = 0
        self._auto_freeze_rel = {}          # 6.0.154：本窗解冻原因计数
        self._auto_freeze_skip = {}         # 6.0.156：本窗冻结跳过原因计数
        self._in_internal_gap = False
        self._prio_restored_n = 0  # 诊断计数：MemoryPriority 恢复成功次数（累计）
        self._prio_fail_n = 0      # 诊断计数：MemoryPriority 降为 1 失败次数（累计；区分“无候选”与“设置被拒”）
        self._fc_fail_streak = 0
        self._fc_backoff_until = 0.0
        self._fast_track = {}  # {pid: create} 高回填率进程，gap-fill 期间快速重清（create 供身份复检）
        self._iv_hist = []     # 6.0.178：本窗 _trim_interval 观测（D 行 iv= 中位）
        self._game_tree_mem = {}  # {pid: (create, miss)} 游戏树两轮记忆（2026-11-08）
        self._lock = threading.Lock()
        self._exec_lock = threading.RLock()  # 整轮优化互斥锁：手动优化与守护周期串行执行（防 _manual_run 标志污染/双份 trim）
        self._max_workers = min(os.cpu_count() or 2, 8)
        self._probe_executor = concurrent.futures.ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="memwise-probe")
        self._trim_executor = concurrent.futures.ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="memwise-trim")
        self.stats = {
            "standby": 0, "modified": 0, "filecache": 0, "volume": 0, "registry": 0,
            "ws_trim": 0, "probe": 0,
            "skipped": 0, "failed_feedback": 0,
            "freed_bytes": 0,  # 新实例从 0 起（旧 prev_freed 依赖 hasattr(self,'stats') 恒 False，等价 0）
            "deepen_cnt": 0, "deepen_extra": 0,
            "trim_rounds": 0,   # 进程实际执行轮数累加（5.2：区分"名义趟数"与"实际趟数"）
            "layer3_ran": 0,
            "full_rebound_cand": 0, "full_rebound_hits": 0,
        }
        self._info_msgs = []
        self._last_mode = None   # 最近一次 optimize 的**真实模式**（ERIS 按模式分桶取真值）；None ⇒
                                 # 尚未清理，ERIS 回退取配置模式（固定 "normal" 会把实际模式错记成
                                 # 模式标签与对应有效维规则都会失真——日志实测）
        self._trim_partial = False  # P25 预算截断标记（同上，默认值兜底）
        self._last_partial_drop = 0  # 本轮因预算/卡死未提交的候选数（诊断，5.1）
        self._cycle_reasons = {}   # 本轮 can_trim 拦截原因计数（日志诊断用）
        # ── D1–D6 只读诊断（2026-11-08）：只统计、不参与任何判定；输出受 log_to_file 门控 ──
        self._diag_cpu_hist = [0] * 7          # D1 **全体候选**的 cpu 桶（<3/3-6/6-8/8-12/12-16/16-25/≥25%）
        self._diag_cpu_rej = 0                  # D1 其中被 CPU 门拒绝的个数
        self._diag_supp_prev = {}               # D6 上一轮 name -> ws
        self._diag_supp = {}                    # D6 原因 -> [n, refill]
        self._combine_last = 0.0
        self._combine_backoff = _COMBINE_MIN_INTERVAL

    def pop_info(self):
        # 2026-12-10：先切片再 clear 会把「间隙里 append 的消息」一并丢弃（trim 线程并发）。
        # 改为按取走时的长度做切片删除：期间新增的条目留在队列里，不丢。
        n = len(self._info_msgs)
        msgs = self._info_msgs[:n]
        del self._info_msgs[:n]
        return msgs

    def _op_fail_note(self, op):
        """系统操作无效时留一次痕（2026-09-26 实测）：注册表清缓存调用在本机返回
        STATUS 0xC0000004（信息长度不匹配，两种标准形式均失败），卷冲刷两周计数全 0 ⇒
        勾选项看起来在执行、实际零效果。每个操作每次运行只记一次，走诊断通道，
        让"设置里的开关是否真的有效"可查（不删通道：其他 Windows 版本可能支持）。"""
        try:
            done = getattr(self, "_op_fail_noted", None)
            if done is None:
                done = set()
                self._op_fail_noted = done
            if op in done:
                return
            done.add(op)
            from core.engine import _diag_log
            _diag_log("系统操作无效: %s（本机调用未成功，效用为 0；可核对设置中该开关）" % op)
        except Exception:
            pass

    def _stats_inc(self, key, amount=1):
        """线程安全统计累加。守护线程与手动轻量清理可能并发写 stats，
        无锁 `+=` 会因 read-modify-write 交错丢失更新（统计失真）"""
        with self._lock:
            self.stats[key] = self.stats.get(key, 0) + amount

    def pop_game_msgs(self):
        """实时提取游戏检测/退出消息（其余消息留给 pop_info 批量处理）。
        就地切片赋值而非重新绑定（2026-09-11 审查 F30）：trim 池线程可能正 append 到旧列表
        对象，重新绑定会让那条消息永久丢失。
        2026-12-15（D5-L5.1/D5-L1.2）：生产端两条启停消息不带 🎮，原判据永远匹配不到；
        改为单遍按长度快照拆分，并同时匹配生产文案（保留 🎮 形态兼容历史/测试）。"""
        n = len(self._info_msgs)
        msgs = self._info_msgs[:n]
        game_msgs, rest = [], []
        for m in msgs:
            is_game = isinstance(m, str) and (
                "🎮" in m or m in ("检测到游戏运行 · 启用 游戏模式", "游戏已退出 · 恢复正常模式"))
            (game_msgs if is_game else rest).append(m)
        self._info_msgs[:n] = rest
        return game_msgs

    def __del__(self):
        try:
            self._probe_executor.shutdown(wait=False)
            self._trim_executor.shutdown(wait=False)
        except Exception:
            pass

    def shutdown(self):
        """安全关闭线程池"""
        try:
            self._auto_freeze_release_all()
        except Exception:
            pass
        self._probe_executor.shutdown(wait=False)
        self._trim_executor.shutdown(wait=False)

    def fast_retrim(self, pid, create=None, snap=None):
        """Fast trim for gap-fill; tracks release into freed_bytes.
        执行前复检（与 _trim_process 同款）：gap 期间用户可能切到该进程——低压前台拦截。
        身份与名单复检（2026-09-11 审查 F12）：PID 会被复用 ⇒ 创建时间不符即放弃，防止清到
        一个从未被决策过的进程；同时按可执行路径复核系统核心/用户黑名单/本程序自身
        （该路径原先只检查游戏 PID 集，其余保护名单全部缺失）。"""
        try:
            if self.judger.aggressiveness < 0.35 and winapi.get_foreground_pid() == pid:
                return 0
            path = winapi.get_process_path(pid)
            if create:
                t = winapi.get_process_times(pid)
                if not t or not t.get("create") or t["create"] != create:
                    return 0
            if path:
                if self.judger.ws_cap_blocked(path):
                    return 0   # 第八道门（2026-10-15 补）：fast-track 通道此前缺此门
                if pid in getattr(self.judger, "_auto_frozen_pids", set()):
                    return 0
                if _is_self_path(path):
                    return 0
                _nl = path.rsplit("\\", 1)[-1].lower()
                if is_protected_system(_nl) or _nl in self.judger.cfg.get("never", []):
                    return 0
            else:
                # path 读不到（权限/长路径）：按快照名兜底；连快照都没有则 fail-safe 放弃
                # （2026-11-20 审查 9.2：此前该分支没有任何名单检查）
                if snap is None:
                    return 0
                _nl = str(getattr(snap, "name", "") or "").lower()
                if _is_self_process(snap) or is_protected_system(_nl) or _nl in self.judger.cfg.get("never", []):
                    return 0
        except Exception:
            # 2026-11-25 审查 D5-L4.1：安全门异常必须 fail-closed（原 pass 后会继续 EWS，
            # 可能清到系统核心/黑名单/游戏/硬上限进程）。异常本身由调用方诊断统计体现。
            return 0
        # P10：fast-track 重清此前绕过了 CPU/IO/活动/锚点/回弹——决策可能已过数十秒，补统一复检
        if snap is not None:
            _okx, _whyx = self.judger.execution_allowed(snap)
            if not _okx:
                self._cycle_reasons[_whyx] = self._cycle_reasons.get(_whyx, 0) + 1
                return 0
        mem_pre = winapi.get_process_memory(pid)
        if not mem_pre:
            return 0
        if not winapi.empty_ws(pid):
            return 0
        time.sleep(0.1)
        mem_post = winapi.get_process_memory(pid)
        if mem_post:
            freed = max(0, mem_pre["ws"] - mem_post["ws"])
            self._stats_inc("freed_bytes", freed)
        return 1

    def begin_cycle(self, mode):
        """守护周期开头：只重置周期标记/模式；重操作不再按 idle 择时。"""
        self._cycle_any_trim = False
        _mode = mode if mode in CLEAN_MODES else "normal"
        self._last_mode = _mode
        try:
            from .modes import get_policy as _gp
            self.judger._protect_input = bool(_gp(_mode).foreground_protect)  # D4-L1.3
        except Exception:
            pass

    def _combine_base_interval(self):
        """该模式的 combine 基准间隔（秒）：extreme 45 / full 90 / 其他 900（常量见文件头）。
        2026-12-05：原实现只认 full（300s），extreme 落进 else 取 900s —— 越激进的模式反而越宽松。
        2026-12-10：注释里的 60/120 是更早口径，已按常量更正为 45/90。"""
        _m = getattr(self, "_last_mode", None) or "normal"
        if _m == "extreme":
            return _COMBINE_EXTREME_INTERVAL
        if _m == "full":
            return _COMBINE_FULL_INTERVAL
        return _COMBINE_MIN_INTERVAL

    def _combine_eligible(self):
        """combine 只由 full/extreme 收尾调用（与六项开关解耦）；节流/退避，避免每周期全系统扫描。"""
        if os.environ.get("MEMWISE_DISABLE_COMBINE") == "1":
            return False
        if self.game_mode:
            return False
        now = time.time()
        gap = now - self._combine_last
        _base = 60 if self._manual_run else self._combine_base_interval()
        floor = max(_base, self._combine_backoff)
        if gap < floor:
            return False
        # 空转保护（2026-12-05）：上一轮几乎没合并到页 + 内存宽裕 ⇒ 本轮跳过，退避到 NOGAIN_BACKOFF。
        # 只挡「确实没活干」的情形；内存一旦吃紧立刻恢复正常频率（合并此时最有价值）。
        try:
            _last_pages = int(getattr(self, "_combine_last_pages", 0) or 0)
        except Exception:
            _last_pages = 0
        # 只做**当轮判断、不落长期状态**：内存一旦吃紧（avail ≤ 70%）立刻恢复正常频率——
        # 合并最值钱的时刻正是压力上来的时候，不能被一次空转锁死十分钟。
        if (getattr(self, "_combine_last_pages", None) is not None
                and _last_pages < _COMBINE_NOGAIN_PAGES):
            _avail_frac = 0.0
            try:
                _m = winapi.get_memory_status() or {}
                _tot, _av = float(_m.get("total") or 0), float(_m.get("avail") or 0)
                _avail_frac = (_av / _tot) if _tot > 0 else 0.0
            except Exception:
                _avail_frac = 0.0
            if _avail_frac > _COMBINE_NOGAIN_AVAIL:
                return False
        return True

    def _note_combine_result(self, ok, pages, elapsed_ms):
        self._combine_last = time.time()
        self._combine_last_pages = int(pages or 0)
        _base = 60 if self._manual_run else self._combine_base_interval()
        if ok and pages > 0:
            self._combine_backoff = _base
        else:
            self._combine_backoff = min(_COMBINE_MAX_BACKOFF,
                                        max(_COMBINE_NOGAIN_BACKOFF, int(self._combine_backoff) * 2))
        if elapsed_ms > 1000:
            # 单次过慢（磁盘/系统繁忙）同样退避——原口径保留，起退点改为 NOGAIN_BACKOFF
            self._combine_backoff = min(_COMBINE_MAX_BACKOFF,
                                        max(_COMBINE_NOGAIN_BACKOFF, int(self._combine_backoff) * 2))

    # ── Layer 2: 进程级清理 ──

    def _probe_process(self, snap, learner):
        """微型试探 — 对不确定进程做轻量测试 (单次清理, ~0.2s 等待)
        执行入口同样过第八道门（2026-10-15 补：旧实现只依赖 can_probe 的判定，决策→执行
        间隔内新增规则时会漏；快照路径已在手，零额外系统调用）"""
        if self.judger.ws_cap_blocked(getattr(snap, "path", None)):
            return False, 0, 0
        # 执行期游戏态复检（2026-11-20 审查 9.1）：决策→执行之间游戏可能刚启动
        if self.game_mode and snap.pid in getattr(self.judger, "_game_pid_set", set()):
            return False, 0, 0
        # P10：试探同样是 EWS 执行通道；补 CPU/IO 实时门（活动/锚点/回弹不拦，保探索）
        _okx, _whyx = self.judger.execution_allowed(
            snap, check_activity=False, check_anchor=False, check_rebound=False,
            check_cooldown=False)   # 试探保留探索语义：can_probe 已有独立冷却门
        if not _okx:
            return False, 0, 0
        pid, name = snap.pid, snap.name
        # 实时读取作为基线（快照值在决策到执行的秒级间隙可能已自然收缩，旧值会虚增
        # 释放统计与学习信号，2026-09-26 审查 F2；读取失败回退快照值）——与 _trim_process 同口径
        mem_before = winapi.get_process_memory(pid)
        ws_before = mem_before["ws"] if mem_before else snap.ws
        pf_before = mem_before["pf"] if mem_before else None
        _t0 = time.time()
        # 试探同样要维护"自身 PF 速率"基线（2026-11-10 复核）：旧实现只有 trim 走
        # record_pf_before，probe 的 own 恒 0 ⇒ 活跃进程的 PF 全算成试探副作用，
        # 实测 811 次仅 26.7% 合格。与 check_feedback 同口径记录后，own 才有值。
        if pf_before is not None:
            self.judger.record_pf_before(pid, pf_before)
        if not winapi.empty_ws(pid):
            return False, 0, 0
        # 单次清理后等待 PF 稳定（游戏模式减半加速）
        time.sleep(0.15 if self.game_mode else 0.2)
        mem = winapi.get_process_memory(pid)
        if mem is None:
            with self._lock:
                # 进程退出≠试探收益：freed 记 0（防 Kalman 虚高；返回值保留 ws_before 供日志）
                learner.record_probe_result(name, True, self._efis_lr(), 0)
                self.judger.mark_probed(name)
            return True, ws_before, 0
        ws_after = mem["ws"]
        pf_after = mem["pf"]
        pf_delta = max(0, pf_after - pf_before) if pf_before is not None else 0
        freed = max(0, ws_before - ws_after)
        # 允许的 PF：至少 120（EmptyWorkingSet 自身开销 ~30-50 PF），或每释放 1MB 允许 10 个 PF，
        # 再加"进程自身 PF 速率 × 观测时长"（与 check_feedback 的 F47 同口径，2026-11-10 补齐）。
        allowed_pf = max(120, int(freed / (1 << 20) * 10)) + int(
            self.judger._pf_rate.get(pid, 0.0) * max(0.5, time.time() - _t0))
        ok = True if pf_before is None else pf_delta <= allowed_pf
        with self._lock:
            learner.record_probe_result(name, ok, self._efis_lr(), freed)
            self.judger.mark_probed(name)
            if ok and freed > 0:
                self.stats["freed_bytes"] += freed
            self.stats["probe"] += 1
        return ok, freed, pf_delta

    def _trim_process(self, snap, learner):
        """完整清理一个进程 (自适应多轮清理 + 反馈验证)"""
        _ok, _why = self._trim_precheck(snap)
        if not _ok:
            return False, 0, 0, _why
        pid, name = snap.pid, snap.name
        # 实时读取 WS，不用快照旧数据
        mem_before = winapi.get_process_memory(pid)
        ws_before = mem_before["ws"] if mem_before else snap.ws
        if ws_before < MIN_WS_BYTES:
            return False, 0, 0, "WS太小"
        if mem_before:
            self.judger.record_pf_before(pid, mem_before["pf"])

        # 用户配置上限（先读取，超大进程档位直接以此为天花板）
        max_p = self.judger.cfg.get("clean_passes", 4)
        try: max_p = int(max_p)
        except (ValueError, TypeError): max_p = 4
        # full 恒全强度：大进程至少 6 趟（配置上限内）。
        if getattr(self.judger, "_mode_guard", "normal") == "full":
            max_p = max(max_p, 6)

        deepen = self.judger.cfg.get("efis_params", {}).get("deepen_theta", 0.6)
        theta = learner.thompson_score(name)
        if getattr(self.judger, "_mode_guard", "normal") == "full":
            # full 模式：全档多轮深清（极限=每进程清到极限；轮间 3% 截断兜底防白等）
            passes = max_p; total_wait = 1.0 * (max_p / 4.0)
        elif ws_before > TIER_WS_DEEP or theta > deepen:
            # 天花板由用户设置决定，total_wait 等比缩放控制 PF
            passes = max_p; total_wait = 1.0 * (max_p / 4.0)
        elif ws_before > TIER_WS_MID:
            passes = min(3, max_p); total_wait = 0.6
        elif theta < 0.15:
            passes = 1; total_wait = 0.3
        else:
            passes = min(2, max_p); total_wait = 0.4

        interval = self._trim_interval(learner, name, getattr(self.judger, "_last_mem_pct", 50))
        try:
            self._iv_hist.append(float(interval))
        except Exception:
            pass
        t_wait = interval * 0.5
        _st, _a, _b = self._trim_execute(pid, name, learner, ws_before, passes, t_wait, total_wait,
                                          create=getattr(snap, "create", None))
        if _st == "early":
            return _a
        return self._trim_record(pid, name, snap, learner, ws_before, _a, _b, passes)

    def _trim_precheck(self, snap):
        """执行前复检：名单/硬上限/前台/游戏/IO/CPU 动态门（异常静默放行，保持历史行为）。"""
        pid = snap.pid
        # ── 执行前复检（P0-B）：决策到执行间隔数秒，期间用户可能切过去/游戏可能启动/
        #    开始 IO 密集（下载/播放）。低压时前台拦截；游戏 PID 集绝对保护；
        #    IO 活跃拦截与 can_trim/Layer3 同梯度——full 跳过（极限释放不设 IO 门槛，
        #    2026-08-30 审查：原无条件拦截使 full 的 IO 豁免在最后一步失效、与
        #    "清理正在工作的程序"承诺矛盾）──
        try:
            # 名单复核（与 fast retrim 同款防御纵深，2026-09-26 审查 F10）：决策到执行
            # 间隔数秒，用快照既有路径零成本复核，防期间名单变更后队列中的候选仍被执行
            _rt_path = getattr(snap, "path", None)
            if _rt_path:
                if self.judger.ws_cap_blocked(_rt_path):
                    return False, "已设硬上限"   # 第八道门（2026-10-15 补）
                if _is_self_path(_rt_path):
                    return False, "程序自身"
                _rt_name = _rt_path.rsplit("\\", 1)[-1].lower()
                if is_protected_system(_rt_name):
                    return False, "系统核心进程"
                if _rt_name in self.judger.cfg.get("never", []):
                    return False, "用户黑名单"
            else:
                # path 读取失败（权限/长路径）时按快照名兜底：系统核心/黑名单/自身仍必须拦，
                # 防执行层在"决策→执行"间隔内失去全部纵深（2026-11-08 复核）。
                _nm = str(getattr(snap, "name", "") or "").lower()
                if _nm and is_protected_system(_nm):
                    return False, "系统核心进程"
                if _nm and _nm in self.judger.cfg.get("never", []):
                    return False, "用户黑名单"
                if pid == os.getpid() or pid in getattr(self.judger, "_self_pids", set()):
                    return False, "程序自身"
            if ((getattr(self.judger, "_protect_input", False) or self.judger.aggressiveness < 0.35)
                    and (winapi.get_foreground_pid() == pid
                         or pid in getattr(self.judger, "_fg_protect_pids", set()))):
                return False, "执行前转前台"
            if self.game_mode and pid in self.judger._game_pid_set:
                return False, "执行前游戏启动"
            if (getattr(self.judger, "_mode_guard", "normal") != "full" or getattr(self.judger, "_protect_input", False)) and self.judger._io_active(pid):
                return False, "执行前IO活跃"
            # P10：执行前复检 CPU/活动（锚点/回弹在决策时刚判过，避免二次随机概率；IO 已判）
            _okx, _whyx = self.judger.execution_allowed(
                snap, check_io=False, check_anchor=False, check_rebound=False)
            if not _okx:
                return False, "执行前" + _whyx
        except Exception:
            # 2026-11-25 审查 D5-L4.1：复检层异常必须 fail-closed（原 pass 后放行 EWS）
            return False, "执行前复检异常"
        return True, ""

    def _trim_execute(self, pid, name, learner, ws_before, passes, t_wait, total_wait, create=None):
        """多轮 EWS + 轮间截断 + 等待/最终测量；返回 ("early", 结果) 或 ("ok", ws, pf)。"""
        rounds_done = 0
        round_freed = []  # 首轮实际释放（低效轮截断判定基准）
        prev_ws_ck = ws_before

        for round_idx in range(passes):
            rounds_done = round_idx + 1
            if not winapi.empty_ws(pid):
                with self._lock:
                    if round_idx == 0:
                        self.stats["skipped"] += 1
                self._stats_inc("trim_rounds", rounds_done)
                return "early", (False, 0, 0, "API失败"), None
            if round_idx < passes - 1:
                time.sleep(max(0.05, t_wait))
            # 轮间轻量测量：二轮起实际释放 < 首轮 3% 视为热页清理（回填不足），提前截断剩余轮
            # （EmptyWorkingSet 后几百 ms 内回填的是热页，再清收益低 PF 高；阈值 3% 兼顾慢回填进程）
            m_ck = winapi.get_process_memory(pid)
            if m_ck:
                freed_ck = max(0, prev_ws_ck - m_ck["ws"])
                if round_idx == 0:
                    round_freed.append(freed_ck)
                elif round_freed and freed_ck < max(1 << 20, round_freed[0] * 0.03):
                    break
                prev_ws_ck = m_ck["ws"]


        # 等待 PF 反馈测量：等待时长按【实际执行轮数】等比（2026-09-11 审查 F33 实测修正）——
        # 原先按"用户设定上限"计算，使空闲进程在 4/5/6 档时纯粹多等（实测 3 进程：2 档 3.4 s
        # vs 6 档 6.4 s，释放量完全相同 782.4 MB，多出的 ~3 s 全是未执行轮次的等待）；
        # 档位是用户意图的上限，程序在进程无更多可释放时自动提前结束 ⇒ 不再为未跑的轮次付费。
        elapsed = t_wait * max(0, rounds_done - 1)
        time.sleep(max(0.5, total_wait * (rounds_done / max(passes, 1)) - elapsed))
        mem = winapi.get_process_memory(pid)
        if mem is None:
            with self._lock:
                # 进程退出≠清理收益：freed 记 0（防 gain_ewma/Kalman 虚高→θ 虚高→新实例被过度清理）。
                # 2026-10-15 订正：返回值的 freed 同样记 0——旧实现返回 ws_before，桩实验实测结果卡会
                # 显示「✓ xxx.exe 1200 MB」（其实是进程自己退出），归因虚高；理由串已如实注明退出原因。
                learner.record_clean_result(name, True, freed=0, lr=self._efis_lr())
                self.judger.mark_trimmed(name, create=create)
                self.stats["ws_trim"] += 1
            self._stats_inc("trim_rounds", rounds_done)
            return "early", (True, 0, 0, "进程已退出·内存随之释放"), None
        self._stats_inc("trim_rounds", rounds_done)
        return "ok", mem["ws"], mem["pf"]

    def _trim_record(self, pid, name, snap, learner, ws_before, ws_after, pf_after, passes):
        """反馈判定 + 统计/学习/回弹记录；返回 (ok, freed, pf_delta, reason)。"""
        ok, freed, pf_delta = self.judger.check_feedback(
            pid, pf_after, ws_before, ws_after, passes, name=name
        )
        try:
            from .scoreweights import SCOREW
            _swf = self._composite_features(snap, learner)
            _swp = self._composite_score_v2(snap, learner)
            SCOREW.update(_swf, min(1.0, float(freed or 0) / float(COMPOSITE_FREED_SCALE)), _swp)
        except Exception:
            pass
        try:
            from .procscore import PROCSCORE
            from .pfcost import expected_cost as _pf_expected
            _rb = 0.0
            _base = None
            try:
                _prf = learner.get_profile(name)
                _rb = float(getattr(_prf, "refill_ewma", 0.0) or 0.0)
                _base = _pf_expected(_prf, passes)
            except Exception:
                pass
            PROCSCORE.record(getattr(self, "_mode_actual", "normal"), name, freed, pf_delta, ok, _rb, base_pf=_base)
        except Exception:
            pass
        with self._lock:
            # 先收后审：内存释放量始终计入，PF 增长仅影响学习信号
            if freed > 0:
                self.stats["freed_bytes"] += freed
            learner.record_clean_result(name, ok, freed, pf_delta, self._efis_lr())
            # 清后基线与学习判定解耦（2026-09-11 审查 F47）：活跃回填进程会因 PF 判据恒判失败，
            # 若基线只在成功时记录，这类进程将永远没有清后基线、Layer3 阶段 D 只能走 θ 门槛
            # （而 θ 又已被负向信号压低）⇒ 清理能力被系统性削弱。确有释放（或判定成功）即记基线；
            # 统计计数（ws_trim/deepen）仍只认成功，语义不变。
            if ws_after > 0 and (ok or freed > 0):
                self.judger.mark_trimmed(name, freed, ws_before, pf_delta, ws_after,
                                        create=getattr(snap, "create", None))
            if ok:
                self.stats["ws_trim"] += 1
                if getattr(snap, "fg", False):
                    self.stats["fg_trimmed"] = self.stats.get("fg_trimmed", 0) + 1
                if passes >= 2:
                    self.stats["deepen_cnt"] += 1
                    self.stats["deepen_extra"] += freed
                # 回弹追踪（B 方案）：记录释放量与清理后 WS，后续快照轮观察回填
                learner.rebound.begin(getattr(snap, "path", None), freed, ws_after, time.time())
            else:
                # PF 超标：仅记录负面学习信号，不丢弃已释放的字节
                p = learner.get_profile(name)
                self.judger.mark_failed(name, p.fail_cnt if p else 1)
                self.stats["failed_feedback"] += 1
        if ok:
            try:
                self._auto_freeze_try(snap, ws_before, ws_after)
            except Exception:
                pass
            return True, freed, pf_delta, "完成"
        return False, freed, pf_delta, "PF超标"



    def _efis_lr(self):
        """从 judger.cfg 读取 EFIS 调好的 learning_rate，供 learner 的收益/成本 EWMA 使用
        （本文件 4 处调用：record_probe_result ×2 / record_clean_result ×2；
        2026-09-26 订正：旧注释写"learner 侧暂未启用"，与实际调用点不符）"""
        efis = self.judger.cfg.get("efis_params", {})
        return efis.get("learning_rate", None)

    def _get_user_game_procs(self):
        """合并游戏进程名单（用户自定义，统一规范化：小写 + 补 .exe 后缀——
        配置中无后缀条目（手改 config/旧数据）也能精准匹配快照进程名）"""
        from .config import _norm_proc_name  # 2026-12-19 D2-L3.1：与配置归一/GUI 同一实现
        extra = {_norm_proc_name(n) for n in self.judger.cfg.get("game_processes", []) if n and str(n).strip()}
        return GAME_PROCESSES | extra

    def _build_game_pid_set(self, snaps):
        """游戏 PID 集 = 名单匹配进程 ∪ 其全部子进程树（BFS）∪ 上一轮已验证的树成员。
        反作弊/更新器/渲染子进程等一并绝对保护——游戏流畅性保护以进程树为单位。

        2026-11-08：旧实现只从"本轮仍能追到已命中祖先"出发，launcher（Steam/EA 等）
        退出后其子进程（游戏本体）立刻失去保护。这里加**两轮记忆**：上轮命中、本轮仍存活
        且 create 一致的 PID 继续受保护；连续 2 轮未再命中才淘汰（防 PID 复用误保护）。"""
        all_games = self._get_user_game_procs()
        children_of = {}
        direct = set()
        alive = {}
        for s in snaps:
            children_of.setdefault(s.parent, set()).add(s.pid)
            alive[s.pid] = getattr(s, "create", None)
            if s.name.lower() in all_games:
                direct.add(s.pid)
        result = set(direct)
        stack = list(direct)
        while stack:
            pid = stack.pop()
            for child in children_of.get(pid, ()):
                if child not in result:
                    result.add(child)
                    stack.append(child)
        mem = getattr(self, "_game_tree_mem", None) or {}
        new_mem = {pid: (alive.get(pid), 0) for pid in result}
        for pid, rec in mem.items():
            if pid in new_mem:
                continue
            try:
                create, miss = rec
            except Exception:
                create, miss = rec, 0
            cur = alive.get(pid, "gone")
            if cur == "gone":
                continue                      # 进程已退出：直接遗忘
            if create is not None and cur is not None and cur != create:
                continue                      # PID 复用：不继承保护
            if miss < 1:
                result.add(pid)
                new_mem[pid] = (create, miss + 1)
        self._game_tree_mem = new_mem
        return result

    def _build_fg_protect_set(self, snaps):
        """2026-12-19：前台保护扩为前台进程树（前台 PID ∪ 同程序名实例 ∪ 其全部子进程）。
        仅保护当前前台应用的树/同程序实例；其他后台照常走 full 的精准清理。"""
        direct = set(); names = set(); children = {}
        for sn in snaps:
            children.setdefault(getattr(sn, "parent", 0), set()).add(sn.pid)
            if getattr(sn, "fg", False):
                direct.add(sn.pid); names.add(sn.name.lower())
        res = set(direct)
        for sn in snaps:
            if sn.name.lower() in names and getattr(sn, 'has_visible', False):
                res.add(sn.pid)  # 同程序实例仅保护有可见窗口的（2026-12-19 6.0.138）
        stack = list(res)
        while stack:
            p = stack.pop()
            for c in children.get(p, ()):
                if c not in res:
                    res.add(c); stack.append(c)
        return res

    def _is_user_game_running(self, snaps):
        """检测游戏运行——仅用户自定义名单匹配（2026-08-11：全屏窗口不再独立触发，
        视频/远程桌面等全屏误判会误启游戏模式；用户配置什么就识别什么）"""
        all_games = self._get_user_game_procs()
        for s in snaps:
            if s.name.lower() in all_games:
                return True
        return False

    # 每 tick 最多清理的进程数，防止串行 sleep 堆积超时
    def _trim_interval(self, learner, name, mem_pct):
        _sc = 1.0
        try:
            from .adaptive import ADAPT
            _sc = float(ADAPT.cooldown_mul(getattr(self, "_mode_actual", "normal")))
        except Exception:
            _sc = 1.0
        p = learner.get_profile(name)
        if not p or not hasattr(p, 'kalman') or p.kalman.x_freed <= 0:
            return 0.3 * _sc
        target = 0.1 * p.kalman.x_freed
        rate = max(getattr(p, 'refill_ewma', 0), 10 << 10)
        base = min(target / rate, 2.0)
        pressure = 1.0 - 0.3 * (mem_pct / 100.0)
        return max(0.3 * _sc, min(base * pressure, 2.0 * _sc))

    def _composite_features(self, s, learner):
        """AD-3：归一后的 5 特征（theta, 预期释放, WS, 回填, 预期 PF 代价），[0..1]。"""
        name = s.name.lower()
        theta = learner.thompson_score(name)
        p = learner.get_profile(name)
        x_freed = (p.effective_freed if p and hasattr(p, 'effective_freed') else 0)   # 2026-11-11 可靠性加权
        x_cost = p.kalman.x_cost if (p and hasattr(p, 'kalman') and hasattr(p.kalman, 'x_cost')) else 0
        ws = int(s.ws or 0)
        bl, _blt = self.judger.bl_get(name, getattr(s, 'create', None))   # 2026-11-11 按实例取基线
        regrowth = ws / max(bl, 1) if bl > 0 else 1.0
        return (min(theta, 1.0),
                min(x_freed / COMPOSITE_FREED_SCALE, 1.0),
                min(ws / COMPOSITE_WS_SCALE, 1.0),
                min(regrowth, 2.0),
                min(x_cost / 500.0, 1.0))

    def _composite_score_v2(self, s, learner):
        """多维复合评分（θ/预期释放/WS/回弹/预期PF代价）——AD-3：后 3 权重由 scoreweights 在线学。"""
        name = s.name.lower()
        f0, f1, f2, f3, f4 = self._composite_features(s, learner)
        kw = self.judger.cfg.get("efis_params", {}).get("composite_kalman_w", 0.3)
        tw = 0.6 - kw
        w_ws, w_reg, w_cost = (0.20, 0.20, -0.15)
        try:
            from .weightbandit import WB
            _kwb, w_ws, w_reg, w_cost = WB.weights(getattr(self, "_mode_actual", "normal"))
            kw = float(_kwb); tw = 0.6 - kw
        except Exception:
            pass
        bonus = 0.0
        if int(s.ws or 0) > COMPOSITE_WS_SCALE:
            bonus += 0.15
        try:
            from .procscore import PROCSCORE
            _prs = PROCSCORE.rank(getattr(self, "_mode_actual", "normal"), name, s.ws)
            if _prs <= -1.0e8:
                return -1.0e9
            bonus += min(0.15, _prs * 0.01) if _prs > 0 else max(-0.15, _prs * 0.005)
        except Exception:
            pass
        return (tw * f0 + kw * f1 + w_ws * f2 + w_reg * f3 + w_cost * f4 + bonus)

    @staticmethod
    def _bounded_submit(executor, fn, items, max_inflight, per_task_timeout, idle_timeout=60.0, deadline=None):
        """滑动窗口分批提交：在途 ≤ max_inflight；超时判定基于任务的真实执行时长
        （排队等待不计时——排队任务保留在窗口直到开始执行，杜绝无辜进程排队超时被惩罚）。
        idle_timeout 无进展超时：仅当窗口长时间（默认 60s）既无任务完成也无任务开始时判定
        池线程卡死并放弃剩余项（防无限循环）；正常慢任务全程等待、零截断——v3.6.47 曾用
        总预算 20s 硬限导致每轮清理量被截断，恢复全量处理。
        返回 [(item, result)]；超时/异常任务的 result 为 None（任务自然跑完，结果丢弃）。"""
        out = []
        inflight = {}
        started = {}
        idx = 0
        n = len(items)
        last_progress = time.time()
        while idx < n or inflight:
            # P25：总预算到点后停止提交新项（已提交任务自然跑完，结果丢弃）；
            # 正常负载不会触达，只防大机器上的长链清理拖住进程 lane。
            if deadline is not None and idx < n and time.time() >= deadline:
                # 未提交项**不产出结果**（2026-11-11）。旧实现把它们标 None，调用方把 None
                # 当"执行超时"⇒ timeout_count+1 + mark_failed，一次没跑过的进程白吃冷却。
                # 现由调用方按 len(out) < len(items) 判 partial（_l2_probe/_l2_trim/_l3_submit 均已如此）。
                break
            if time.time() - last_progress > idle_timeout:
                # 无进展超时（池卡死）：剩余未提交项同样不产出结果（同 2026-11-11 口径）
                break
            while idx < n and len(inflight) < max_inflight:
                item = items[idx]; idx += 1

                def _tracked(it=item):
                    started[it] = time.time()  # 入口打时间戳：区分执行中与排队
                    return fn(it)

                inflight[executor.submit(_tracked)] = item
            if not inflight:
                break
            done, not_done = concurrent.futures.wait(
                inflight, timeout=per_task_timeout,
                return_when=concurrent.futures.FIRST_COMPLETED)
            if done:
                last_progress = time.time()
            for f in done:
                item = inflight.pop(f)
                started.pop(item, None)
                try:
                    r = f.result()
                except Exception:
                    r = None
                out.append((item, r))
            if not_done:
                # 只标记"已开始且执行超预算"的任务；排队中的继续留在窗口（不计时）
                expired = [f for f in list(not_done)
                           if time.time() - started.get(inflight[f], time.time()) >= per_task_timeout]
                for f in expired:
                    item = inflight.pop(f)
                    started.pop(item, None)
                    out.append((item, None))
                    last_progress = time.time()
        return out

    def _layer2_process(self, snaps, learner, deadline=None):
        """进程级清理 — 游戏检测 + Thompson/ROI 选进程 + 内存优先级"""
        self._l2_sync_game(snaps)
        candidates, probe_list = self._l2_classify(snaps)
        self._l2_priority(snaps, learner)
        probe_results = self._l2_probe(probe_list, learner, deadline)
        candidates = self._l2_rank(snaps, candidates, learner)
        results = self._l2_trim(candidates, learner, deadline)
        self._last_layer2_results = results
        return results, probe_results

    def _l2_sync_game(self, snaps):
        """手动标志同步 + 活动/锚点样本 + 游戏模式实时启停与 PID 保护集刷新。"""
        # 每轮同步手动标志 + 更新活动确认/锚点样本（can_trim 消费；手动优化跳过保守门）
        self.judger._manual_mode = self._manual_run
        self._cycle_reasons = {}
        self.judger.update_activity(snaps)
        self.judger.update_anchors(snaps)
        self.judger._fg_protect_pids = self._build_fg_protect_set(snaps)
        self.sync_game_mode(snaps, getattr(self, "_last_mode", None) or "normal")
        self._auto_freeze_tick(snaps)

    def sync_game_mode(self, snaps, mode=None):
        """游戏模式实时启停与 PID 保护集刷新（engine 0.5s gap 快照与 L2 共用；单点规则）。"""
        # ── 检测游戏模式 ──
        # Extreme 模式哲学：不避让游戏，也不允许游戏模式；此处强制归零。
        _mode = mode if mode in CLEAN_MODES else (getattr(self, "_last_mode", None) or "normal")
        if _mode == "extreme":
            self.game_mode = False
            self.judger.game_mode = False
            self.judger._game_pid_set.clear()
            self._game_tree_mem = {}
            self._game_mode_manual = False
            return
        game_on = self._is_user_game_running(snaps)
        if self._game_mode_manual:
            # 手动模式：模式开关由用户持有，自动检测只做数据维护
            if game_on:
                # 手动模式同样实时刷新保护集（含子进程树）——覆盖游戏期间后启动的子进程/新实例
                self.judger._game_pid_set = self._build_game_pid_set(snaps)
            elif not game_on and self.game_mode:
                # 游戏已退出：清空失效 PID 保护集（防 PID 复用误保护），模式保持手动开启
                self.judger._game_pid_set.clear()
                self._game_tree_mem = {}
        elif game_on and not self.game_mode:
            self._info_msgs.append("检测到游戏运行 · 启用 游戏模式")
            self.judger._game_pid_set = self._build_game_pid_set(snaps)
            self.judger.game_mode = True
            self.game_mode = True
        elif not game_on and self.game_mode:
            # 实时退出（2026-09-06 用户定稿：实时监测，游戏模式随游戏启停即时生效，
            # 无确认周期——与 engine gap 快照检测同口径，消除双计数节奏差）
            self._info_msgs.append("游戏已退出 · 恢复正常模式")
            self.judger.game_mode = False
            self.judger._game_pid_set.clear()
            self.game_mode = False
            self._game_tree_mem = {}
        else:
            self.game_mode = game_on
            self.judger.game_mode = game_on
        # 游戏运行期间每轮刷新 PID 保护集（覆盖游戏内后启动的子进程/新实例——含子进程树）
        if game_on:
            self.judger._game_pid_set = self._build_game_pid_set(snaps)


    def _l2_classify(self, snaps):
        """按 can_trim/can_probe 分拣候选与试探队列（拦截原因与 skipped 统计）。"""
        candidates = []
        probe_list = []

        SELF_PID = os.getpid()
        for s in snaps:
            # 排除本程序自身（含看门狗子进程/多实例——按可执行路径精确匹配，2026-09-11 审查 F48）
            if s.pid == SELF_PID or _is_self_process(s):
                continue
            # Trim 优先：能整理的不需要试探
            try:
                self._diag_note_candidate(s)   # D1：先记全体候选 cpu（不依赖是否被拦）
            except Exception:
                pass
            ok, reason = self.judger.can_trim(s)
            if not ok:
                try:
                    self._cycle_reasons[reason] = self._cycle_reasons.get(reason, 0) + 1
                except Exception:
                    pass
            if ok:
                candidates.append(s)
            else:
                try:
                    self._diag_note_reject(s, reason)   # D1/D6 只读
                except Exception:
                    pass
                if (getattr(self.judger, "_mode_guard", "normal") != "full" or getattr(self.judger, "_protect_input", False)) and self.judger.can_probe(s):
                    probe_list.append(s)
                self._stats_inc("skipped")  # 锁内统计（与池线程同口径，防竞态丢计数）

        self._diag_finish_round(snaps)   # D6：保存本轮 ws 供下一轮对比
        return candidates, probe_list

    # ── D1–D6 只读诊断（2026-11-08）：只统计，不改变任何判定结果 ──

    def _diag_note_candidate(self, s):
        """D1：记录**所有**进入决策的候选 cpu 分布（2026-11-08 修订）。
        旧口径只统计"被 CPU 门拒绝"的进程——实测 77 轮仅 6 个样本（cpu_gate 已被 EFIS
        调到 3%，多数进程低于它），永远凑不满判定所需样本。改为记录全体候选后，
        可算"门限提到 X 会多放行多少"，且每轮数十个样本。"""
        cpu = float(getattr(s, "cpu", 0.0) or 0.0)
        j = 0
        for edge in (3.0, 6.0, 8.0, 12.0, 16.0, 25.0):
            if cpu < edge:
                break
            j += 1
        self._diag_cpu_hist[min(j, 6)] += 1

    def _diag_note_reject(self, s, reason):
        """D1：CPU 门拒绝的 cpu 分布；D6：三类抑制的下一轮回涨率样本。"""
        if reason.startswith("CPU活跃"):
            self._diag_cpu_rej += 1   # 桶已在候选阶段记录（见 _diag_note_candidate）
        base = reason.split("(")[0]
        if base in ("稳态抑制", "回弹后退", "WS未填满"):
            slot = self._diag_supp.setdefault(base, [0, 0])
            # 7.1：诊断样本按实例（name,pid,create），与判定粒度一致；同名多实例不再互相覆盖
            prev = self._diag_supp_prev.get(self._diag_key(s))
            if prev and prev > 0:
                slot[0] += 1
                if (float(s.ws) - float(prev)) / float(prev) >= 0.6:
                    slot[1] += 1

    @staticmethod
    def _diag_key(s):
        """D6 诊断键：与判定粒度一致的实例键。"""
        return (str(getattr(s, "name", "")).lower(),
                getattr(s, "pid", 0), getattr(s, "create", None))

    def _diag_finish_round(self, snaps):
        cur = {}
        for s in snaps:
            try:
                cur[self._diag_key(s)] = s.ws
            except Exception:
                continue
        self._diag_supp_prev = cur

    def diag_snapshot(self, reset=True):
        """D1–D6 只读诊断快照（engine 周期末取用；reset=True 清空本轮计数，日志行自带数值）。"""
        out = {
            "cpu_hist": list(self._diag_cpu_hist),
            "cpu_rej": self._diag_cpu_rej,
            "supp": {k: list(v) for k, v in self._diag_supp.items()},
        }
        if reset:
            self._diag_cpu_hist = [0] * 7
            self._diag_cpu_rej = 0
            self._diag_supp = {}
        return out

    def _restore_priority(self, pid, eco=True, mem=True):
        """恢复该 PID 被本程序设置过的优先级/EcoQoS；memory 恢复真实原值（非固定 4）。"""
        try:
            if eco and pid in self._low_pri_pids:
                if winapi.set_eco_qos(pid, False):
                    self._low_pri_pids.discard(pid)
        except Exception:
            pass
        try:
            if mem and pid in self._mem_pri_set:
                _orig = self._mem_pri_orig.get(pid, 5)
                if winapi.set_memory_priority(pid, _orig if _orig in (1, 2, 3, 4, 5) else 5):
                    self._mem_pri_set.discard(pid)
                    self._mem_pri_orig.pop(pid, None)
                    self._prio_restored_n += 1
        except Exception:
            pass

    def _l2_priority(self, snaps, learner):
        """全局内存优先级 + EcoQoS（含游戏/前台恢复与退出 PID 清理）。

        2026-12-18 实验修正：MemoryPriority 只有 1..5 有效（0=ERROR_INVALID_PARAMETER，4=BELOW_NORMAL）；
        降低用 1，恢复用 get_memory_priority 读到的真实原值（通常 5=NORMAL）；设置失败不记集合。
        """
        _all_games = self._get_user_game_procs()
        never = self.judger.cfg.get("never", []) or []
        game_pids = getattr(self.judger, "_game_pid_set", set()) or set()
        _mode = getattr(self.judger, "_mode_guard", "normal")
        _actual = getattr(self, "_mode_actual", None) or ("full" if _mode == "full" else "normal")
        _is_full = (_actual == "full")
        _is_extreme = (_actual == "extreme")
        # 2026-12-19 用户批准：full 也恢复 EcoQoS（只对合格后台进程）；extreme 仍撤销（6.0.084 原裁决保留）
        if _is_extreme:
            for _pid in list(self._low_pri_pids):
                try:
                    winapi.set_eco_qos(_pid, False)
                except Exception:
                    pass
                self._low_pri_pids.discard(_pid)
        for s in snaps:
            pid = s.pid
            name = s.name.lower()
            if pid in game_pids:
                self._restore_priority(pid)
                continue
            if getattr(s, "fg", False) or pid in getattr(self.judger, "_fg_protect_pids", set()):
                self._restore_priority(pid)
                continue
            if is_protected_system(name) or name in never or _is_self_process(s) or name in _all_games:
                self._restore_priority(pid)
                continue
            theta = learner.thompson_score(name)
            _mp_thr = 0.3 if _mode == "full" else 0.5
            _mp_ws = MP_WS_FULL if _mode == "full" else MP_WS_NORMAL
            _qual = (theta >= _mp_thr and s.ws >= _mp_ws)
            if not _qual:
                self._restore_priority(pid)
                continue
            if time.time() < float(self._prio_fail_until.get(pid, 0.0) or 0.0):
                continue  # 6.0.148：失败 PID 冷却中（如 avp.exe），不每轮重试 syscall
            if not _is_extreme and pid not in self._low_pri_pids:
                if winapi.set_eco_qos(pid, True):
                    self._low_pri_pids.add(pid)
            if pid not in self._mem_pri_set:
                _orig = winapi.get_memory_priority(pid)
                if _orig not in (1, 2, 3, 4, 5):
                    _orig = 5
                if winapi.set_memory_priority(pid, 1):
                    self._mem_pri_set.add(pid)
                    self._mem_pri_orig[pid] = int(_orig)
                    self._prio_set_n += 1
                    self._prio_fail_until.pop(pid, None)
                else:
                    self._prio_fail_n += 1
                    self._prio_fail_until[pid] = time.time() + 300.0
                    try:
                        _pn = name[:20]
                        self._prio_fail_by_name[_pn] = int(self._prio_fail_by_name.get(_pn, 0)) + 1
                    except Exception:
                        pass
        # 已退出 PID 清簿记（不尝试恢复不存在的进程）
        alive = {s.pid for s in snaps}
        self._low_pri_pids &= alive
        dead = [pid for pid in list(self._mem_pri_set) if pid not in alive]
        for pid in dead:
            self._mem_pri_set.discard(pid)
            self._mem_pri_orig.pop(pid, None)
        for pid in list(self._mem_pri_orig):
            if pid not in alive:
                self._mem_pri_orig.pop(pid, None)
        for pid in list(self._prio_fail_until):
            if pid not in alive:
                self._prio_fail_until.pop(pid, None)

    def _l2_probe(self, probe_list, learner, deadline):
        """滑动窗口试探；超时记 probe_incomplete/skipped，返回 (snap, ok, freed)。"""
        # 动态 probe 间隔：候选多=>短间隔快速覆盖
        n_probe = len(probe_list)
        if n_probe > 30:
            self.judger._probe_dynamic_interval = 30
        elif n_probe > 10:
            self.judger._probe_dynamic_interval = 60
        else:
            self.judger._probe_dynamic_interval = 120

        # Probe — 滑动窗口并行（在途 ≤ 池×2，排队不计时；剩余进程下一轮重排后继续）
        probe_results = []
        if probe_list:
            fn = functools.partial(self._probe_process, learner=learner)
            _probe_out = self._bounded_submit(self._probe_executor, fn, probe_list,
                                              max_inflight=self._max_workers * 2,
                                              per_task_timeout=4, deadline=deadline)
            self._last_partial_drop = max(self._last_partial_drop,
                                          len(probe_list) - len(_probe_out))
            if len(_probe_out) < len(probe_list) or (deadline is not None and time.time() >= deadline):
                self._trim_partial = True
            for s, r in _probe_out:
                if r is None:
                    ok, freed = False, 0
                    with self._lock:
                        self.stats["skipped"] += 1
                        self.stats["probe_incomplete"] = self.stats.get("probe_incomplete", 0) + 1
                else:
                    ok, freed, _pf = r
                    if not ok:
                        # 试探"失败"的构成要分得清（2026-09-26 实测：日志侧成功率 27% 而画像侧 90%，
                        # 两者口径不同 ⇒ 分别计数，供诊断行区分"缺页超预算"与"未完成/超时"）
                        with self._lock:
                            self.stats["probe_pf_fail"] = self.stats.get("probe_pf_fail", 0) + 1
                probe_results.append((s, ok, freed))

        return probe_results

    def _l2_rank(self, snaps, candidates, learner):
        """增长/进程树加分 + Fast-track + 复合分排序；返回候选。"""
        # ── 预判式清理：对快速增长中的进程增加排序优先级 ──
        for s in candidates:
            p = learner.get_profile(s.name)
            if p and p.total_samples >= 5:
                slope = p.slope
                # 相对增长率 > 0.2%/tick（slope 单位字节/tick；原绝对值 0.002 字节/tick 几乎恒真，注释「快速增长」名不副实）
                if slope > s.ws * 0.002 and s.ws > 50 << 20:
                    s._growth_bonus = min(0.3, slope * 30)

        # ── 进程树感知：同一父进程的子进程批量排序 ──
        # 对 candidates 按父进程分组，同组内按 θ 降序
        # 浏览器(Chrome/Edge/Firefox)等有多子进程的应用优先批量清理
        # 父名用本轮快照 pid→name 映射（零额外系统调用——原逐进程
        # CreateToolhelp32Snapshot 全表扫描，浏览器 20+ 子进程时每轮重复开销大）
        pid2name = {s.pid: s.name for s in snaps}
        tree_bonus = {}
        for s in candidates:
            pname = s.name.lower()
            if any(b in pname for b in ["chrome", "msedge", "firefox", "brave", "opera", "electron"]):
                parent = pid2name.get(s.parent)
                if parent:
                    pn = parent.lower()
                    if pn not in tree_bonus:
                        tree_bonus[pn] = []
                    tree_bonus[pn].append(s)
        # 有多个子进程的父进程 → 子进程获得批量加分
        for pn, children in tree_bonus.items():
            if len(children) >= 3:
                for s in children:
                    now_bonus = getattr(s, '_growth_bonus', 0)
                    s._growth_bonus = now_bonus + 0.05  # 批量加分

        # Fast-track: high-refill PIDs for gap-fill re-trim
        # 梯度（2026-08-14）：normal >500KB/s；deep >350KB/s（深度模式回填压制更积极）；
        # full >200KB/s 或大 WS≥300MB——极限模式高频重清回填进程，抑制"压缩后回弹"
        self._fast_track = {}   # {pid: create}（2026-09-11 审查 F12：记录创建时间供重清前身份复检）
        _ft_g = getattr(self.judger, "_mode_guard", "normal")
        _FT_HALF_S = 30.0   # 6.0.180：回填半衰期阈值（秒）；t_half = gain_ewma/(2*refill_ewma)
        for s in candidates:
            p = learner.get_profile(s.name)
            if not p:
                continue
            try:
                _gn = float(getattr(p, "gain_ewma", 0) or 0)
                _rf = float(getattr(p, "refill_ewma", 0) or 0)
                if _gn > 0 and _rf > 0 and (_gn / (2.0 * _rf)) < _FT_HALF_S:
                    self._fast_track[s.pid] = getattr(s, "create", None)
            except Exception:
                pass
        candidates.sort(key=lambda s: -self._composite_score_v2(s, learner) - getattr(s, '_growth_bonus', 0))
        try:
            from .procscore import PROCSCORE
            _ms = getattr(self, "_mode_actual", "normal")
            candidates = [x for x in candidates if not PROCSCORE.is_cooling(_ms, x.name)]
        except Exception:
            pass
        return candidates

    def _l2_trim(self, candidates, learner, deadline):
        """分批提交清理；超时记 skipped/冷却，返回 (snap, ok, freed, reason)。"""
        results = []
        if candidates:
            fn = functools.partial(self._trim_process, learner=learner)
            # 并发平滑降级：高压（agg>0.6）全速 2×workers，低压力 1.5×（避免吞吐减半——
            # 使用率常态 <60% 时 agg≈0，恒 1× 会致每轮覆盖进程数减半）
            _agg = getattr(self.judger, 'aggressiveness', 0.5)
            max_inflight = int(self._max_workers * (1.5 + 0.5 * min(_agg / 0.6, 1.0)))
            _trim_out = self._bounded_submit(self._trim_executor, fn, candidates,
                                             max_inflight=max_inflight,
                                             per_task_timeout=8, deadline=deadline)
            self._last_partial_drop = max(self._last_partial_drop,
                                          len(candidates) - len(_trim_out))
            if len(_trim_out) < len(candidates) or (deadline is not None and time.time() >= deadline):
                self._trim_partial = True
            for s, r in _trim_out:
                if r is None:
                    # 执行超时（排队不计时）：只记 timeout_count/partial；**不写失败冷却/学习**。
                    # 2026-12-15（D5-L1.1）：任务仍在池中继续跑，稍后 _trim_record 会写真实
                    # 成功/失败；此处再 mark_failed 会与真实结果矛盾并双重记账。
                    ok, freed, pf_delta, reason = False, 0, 0, "超时"
                    with self._lock:
                        self.stats["skipped"] += 1
                        p = learner.get_profile(s.name.lower())
                        tc = getattr(p, 'timeout_count', 0) + 1 if p else 1
                        if p:
                            p.timeout_count = tc
                else:
                    ok, freed, pf_delta, reason = r
                results.append((s, ok, freed, reason))

        return results


    # ── Layer 3: 深度聚合 ──

    def _layer3_deep(self, snaps, learner, ops_filter=None, deadline=None):
        # FW-2.0：L3 只做进程深度聚合（阶段 D），系统操作已全部移交 core.ops 的独立 owner。
        if ops_filter is not None and "ws" not in set(ops_filter):
            return
        # 收益闸下限：内存充裕时用常量下限，占用达到阈值（高压/紧急/深度需求）时为 0 ⇒ 行为与旧版一致
        _mem_pct = int(getattr(self.judger, "_last_mem_pct", 50) or 50)
        _l3_floor = (2 << 20) if getattr(self.judger, "_mode_guard", "normal") == "full" else L3_RETRIM_GROWTH_FLOOR
        _l3_growth_floor = 0 if _mem_pct >= L3_RETRIM_PRESSURE_PCT else _l3_floor
        self._stats_inc("layer3_ran")
        # 开关优先：用户取消 ws 勾选时阶段 D 不得清理进程（阶段 A-C 系统操作仍按开关执行）
        if ops_filter is not None and "ws" not in ops_filter:
            return
        # 复用滑动窗口分批提交（在途限制 + 总预算），防一次性 submit 堆积拖垮池
        _cands = self._l3_collect(snaps, learner, _l3_growth_floor)
        self._last_l3_pids = {getattr(sg, "pid", None) for sg in _cands} - {None}
        if _cands:
            self._l3_submit(_cands, learner, deadline)

    def _l3_collect(self, snaps, learner, growth_floor):
        """阶段 D 候选筛选：安全门/活动/IO/锚点回弹/收益闸/θ 门槛；返回候选列表。"""
        layer2_pids = {t[0].pid for t in getattr(self, "_last_layer2_results", []) if t[1]}
        never = self.judger.cfg.get("never", []) or []
        d_candidates = []
        for s in snaps:
            if s.pid == os.getpid() or _is_self_process(s):
                continue  # 本程序自身（含看门狗/多实例）不清理（与 Layer2 同规则，2026-09-11 F48）
            if s.pid in layer2_pids:
                continue  # Already trimmed in Layer2, skip
            if self.game_mode and s.pid in getattr(self.judger, '_game_pid_set', set()):
                continue  # 游戏进程绝对保护，深度聚合同样不碰
            name_lower = s.name.lower()
            # 与 Layer2 同款硬守卫：系统核心/用户排除列表在深度聚合同样生效
            if is_protected_system(name_lower):
                continue
            if name_lower in never:
                continue
            # 系统目录进程额外 θ 底线（与 can_trim 同源，2026-11-08）：此前 L3 只查模式门槛，
            # 使 Program Files 应用在 L3 比 L2 更容易被清——梯度不一致，现统一走同一判定。
            _sysdir_path = getattr(s, "path", None)
            if _sysdir_path and self.judger._is_system_path(_sysdir_path):
                _theta_sys = learner.thompson_score(name_lower)
                if self.judger.is_system_dir_low_theta(_sysdir_path, _theta_sys, getattr(self.judger, "_mode_guard", "normal")):
                    self._cycle_reasons["系统目录进程(概率不足)"] = \
                        self._cycle_reasons.get("系统目录进程(概率不足)", 0) + 1
                    continue
            # 第八道门（绕行通道补齐 v2.2）：硬上限生效中的进程不再叠加清理——
            # 被 cap 的页回填即硬缺页，EWS 只会自造抖动（2026-10-15 改为统一判定方法）
            if self.judger.ws_cap_blocked(getattr(s, "path", None)):
                continue
            if s.pid in getattr(self.judger, "_auto_frozen_pids", set()):
                continue
            # 前台进程低压力不碰（与 can_trim 同规则——Layer2 有前台保护，深度聚合不得缺失）
            if ((getattr(s, 'fg', False) or s.pid in getattr(self.judger, "_fg_protect_pids", set()))
                    and (getattr(self.judger, '_protect_input', False) or getattr(self.judger, 'aggressiveness', 0.0) < 0.35)):
                continue
            # 深度聚合同样要求连续空闲确认（D 方案：与 Layer2 同口径按 PID 键，防深清活跃程序；
            # 确认轮数按模式梯度：normal 2 轮 / deep 1 轮 / full 跳过（2026-08-14 梯度修复）；
            # 手动优化跳过——用户主动深清）
            if not self.judger._manual_mode and (getattr(self.judger, "_mode_guard", "normal") != "full" or getattr(self.judger, "_protect_input", False)):
                _need = 2 if getattr(self.judger, "_mode_guard", "normal") == "normal" else 1
                _la = self.judger._low_activity.get(s.pid)
                if _la is None or _la[0] < _need:
                    continue
            # 深度聚合同样执行 IO 活跃门（与 Layer2 同口径——CPU 低但 IO 密集的下载/播放进程不清；
            # full 跳过——极限模式与 can_trim 同口径，量化拖累 4.9%）
            if (getattr(self.judger, "_mode_guard", "normal") != "full" or getattr(self.judger, "_protect_input", False)) and self.judger._io_active(s.pid):
                continue
            # P10：L3 决策时未检查 CPU/锚点/回弹，执行前补齐（full 自动跳过；活动/IO 已在上方）
            _okx, _whyx = self.judger.execution_allowed(
                s, check_activity=False, check_io=False)
            if not _okx:
                self._cycle_reasons[_whyx] = self._cycle_reasons.get(_whyx, 0) + 1
                continue
            # 收益闸（2026-09-26 实测数据）：回涨再清此前只看"WS ≥ 清后基线×2"，不看回涨的绝对量。
            # 在低压力机器上（实测两周：占用恒 20%、每轮清 246 进程、平均只释放 4.4MB、
            # 回涨 131~393%），毫厘之利的进程被"清完长回→再清"反复折腾，代价是持续的 CPU/IO/缺页。
            # 故：内存充裕时要求回涨量达到下限才算候选；内存吃紧（≥ L3_RETRIM_PRESSURE_PCT）时
            # 下限为 0，行为与旧版逐字一致。被拦下的计入拦截原因，日志可见。
            bl, _blt = self.judger.bl_get(name_lower, getattr(s, "create", None))   # 2026-11-11 按实例取基线
            if bl > 0 and s.ws >= bl * 2.0:
                if (s.ws - bl) >= growth_floor:
                    d_candidates.append(s)
                else:
                    self._cycle_reasons["回涨不足(收益闸)"] = \
                        self._cycle_reasons.get("回涨不足(收益闸)", 0) + 1
            elif bl == 0:
                theta = learner.thompson_score(name_lower)
                # 2026-12-17（第5段 D4-L1.1）：与 Layer2 can_trim 共用 theta_floor；
                # normal 无价值底线（0），不再沿用过时的 0.5。
                _theta_d = self.judger.theta_floor(getattr(self.judger, "_mode_guard", "normal"))
                if _theta_d <= 0 or theta > _theta_d:
                    d_candidates.append(s)
        # 5.1（2026-11-24）：预算内按 WS 降序，高价值候选先提交（原为快照顺序截断）
        d_candidates.sort(key=lambda x: x.ws, reverse=True)
        return d_candidates

    def _l3_submit(self, candidates, learner, deadline):
        """分批提交深度清理；超时/未完成记 partial，None 结果记失败冷却。"""
        fn = functools.partial(self._trim_process, learner=learner)
        # 并发平滑降级（与 Layer2 同规则）
        _agg = getattr(self.judger, 'aggressiveness', 0.5)
        max_inflight = int(self._max_workers * (1.5 + 0.5 * min(_agg / 0.6, 1.0)))
        _l3_out = self._bounded_submit(self._trim_executor, fn, candidates,
                                       max_inflight=max_inflight,
                                       per_task_timeout=8, deadline=deadline)
        self._last_partial_drop = max(self._last_partial_drop,
                                      len(candidates) - len(_l3_out))
        if len(_l3_out) < len(candidates) or (deadline is not None and time.time() >= deadline):
            self._trim_partial = True
        for _s, _r in _l3_out:
            if _r is None:
                # 2026-12-15（D5-L1.1）：与 Layer2 同口径——超时分支只记 timeout_count/skipped，
                # 真实成功/失败由 straggler 的 _trim_record 独占写入，避免冷却与学习信号矛盾。
                with self._lock:
                    self.stats["skipped"] += 1
                    _p = learner.get_profile(_s.name.lower())
                    _tc = getattr(_p, "timeout_count", 0) + 1 if _p else 1
                    if _p:
                        _p.timeout_count = _tc


    # ── 统一入口 ──

    # ── 进程执行（FW-2.0：只做进程，不做任何系统操作；系统操作由 core.ops 独占）──

    def _normal_tail_ok(self, deadline=None):
        # 不再按 idle 判定；只保留游戏豁免。
        if self.game_mode:
            return False
        return True

    def run_process(self, snaps, learner, mode="normal", operations=None, aggressiveness=None,
                    allow_layer3=True, deadline=None, internal_gap=False, set_mode=True):
        """执行一个纯进程主轮/gap 轮（L2→L3→回弹）；不执行 modified/standby/global/IO/Combine。

        守护路径由 engine 的 Process lane 调用；manual/CLI 由 optimize 或引擎手动编排调用。
        持有 Memory Gate（_exec_lock）；报告线程不等待本方法。
        """
        with self._exec_lock:
            try:
                return self._run_process_locked(snaps, learner, mode, operations, aggressiveness,
                                                allow_layer3, deadline, internal_gap, set_mode)
            finally:
                self.judger._manual_mode = False
                try:
                    # 守卫回落到本次执行模式（而非 cfg 的当前模式）：模式切换下回合生效期间，
                    # 窗口仍是旧模式，回落必须是旧模式，避免 gap 结束后短暂指向新模式。
                    self.judger._mode_guard = _guard_for_mode(mode)
                except Exception:
                    pass

    def _full_bg_sweep(self, snaps, learner, pipeline_ctx):
        """2026-12-19 用户批准：full 的『后台冷页定向 sweep』（6.0.138 调参：sweep 专用固定门 CPU<8 / IO<4MB/s）。
        补回 D4-L1.3 取消全局 EWS 的覆盖缺口，但不碰前台进程树；只选 CPU/IO 低于 sweep 专用门、
        已过 1 轮低活动确认、非保护/非游戏/非自/非硬上限，且本轮 L2/L3 尚未清过的后台进程；
        按 WS 降序，单窗预算 ≤2GB / ≤750ms；直接 EWS 并记 freed；写诊断行便于验证。"""
        try:
            if getattr(self, "_manual_run", False):
                return
            if getattr(self.judger, "_mode_guard", "normal") != "full":
                return
            if getattr(self, "_mode_actual", "") != "full" or getattr(self.judger, "_protect_input", False) is not True:
                return
            self._full_sweep_diag = {}
            try:
                from .adaptive import ADAPT as _ADAPT0
                if _ADAPT0.sweep_paused("full"):
                    return
            except Exception:
                pass
            try:
                from .procscore import PROCSCORE as _PS
            except Exception:
                _PS = None
            never = self.judger.cfg.get("never", []) or []
            game_pids = getattr(self.judger, "_game_pid_set", set()) if self.game_mode else set()
            fg_set = getattr(self.judger, "_fg_protect_pids", set()) or set()
            done = set(pipeline_ctx.get("layer2_trimmed") or ()) | set(getattr(self, "_last_l3_pids", set()) or ())
            try:  # 6.0.179：本机分位门（P90，下限 4.0）替代绝对 8%
                _cvs = sorted(float(getattr(x, "cpu", 0.0) or 0.0) for x in snaps)
                cpu_gate = max(4.0, _cvs[int(len(_cvs) * 0.9)]) if _cvs else 8.0
            except Exception:
                cpu_gate = 8.0
            _d = {"done": 0, "game": 0, "fg": 0, "core": 0, "cap": 0, "small": 0, "cpu": 0, "io": 0, "act": 0, "frozen": 0}
            cands = []
            for sn in snaps:
                pid = sn.pid
                if pid == os.getpid() or _is_self_process(sn):
                    continue
                if pid in done:
                    _d["done"] += 1; continue
                if pid in getattr(self.judger, "_auto_frozen_pids", set()):
                    _d["frozen"] += 1; continue
                if pid in game_pids:
                    _d["game"] += 1; continue
                if pid in fg_set or getattr(sn, "fg", False):
                    _d["fg"] += 1; continue
                nl = sn.name.lower()
                if is_protected_system(nl) or nl in never:
                    _d["core"] += 1; continue
                if self.judger.ws_cap_blocked(getattr(sn, "path", None)):
                    _d["cap"] += 1; continue
                if (getattr(sn, "ws", 0) or 0) < (1 << 20):
                    _d["small"] += 1; continue
                try:
                    if (getattr(sn, "cpu", 0.0) or 0.0) >= cpu_gate:
                        _d["cpu"] += 1; continue
                except Exception:
                    _d["cpu"] += 1; continue
                try:
                    if self.judger._io_active_relaxed(pid, 4.0):
                        _d["io"] += 1; continue
                except Exception:
                    _d["io"] += 1; continue
                _la = self.judger._low_activity.get(pid)
                if _la is None or _la[0] < 1:
                    _d["act"] += 1; continue
                cands.append(sn)
            try:
                if _PS is not None:
                    cands.sort(key=lambda x: -_PS.rank("full", getattr(x, "name", ""), int(getattr(x, "ws", 0) or 0)))
                else:
                    cands.sort(key=lambda x: x.ws, reverse=True)
            except Exception:
                cands.sort(key=lambda x: x.ws, reverse=True)
            picked = []; acc = 0
            try:  # 6.0.179：容量随可用内存（avail/8，夹 256MB..2GB）而非固定 2GB
                _av = int((winapi.get_memory_status() or {}).get("avail", 0) or 0)
                _capt = max(256 << 20, min(2048 << 20, _av // 8)) if _av else (2048 << 20)
            except Exception:
                _capt = 2048 << 20
            for sn in cands:
                if picked and acc + int(sn.ws) > _capt:
                    break
                picked.append(sn); acc += int(sn.ws)
            self._stats_inc("full_sweep_cand", len(cands))
            t0 = time.perf_counter(); hits = 0; freed = 0; tried = 0
            _sweep_s = 0.75
            try:
                from .adaptive import ADAPT as _ADAPT
                _sweep_s = _ADAPT.sweep_time_s("full")
            except Exception:
                pass
            for sn in picked:
                if time.perf_counter() - t0 > _sweep_s:
                    break
                try:
                    _pre_ws = int(getattr(sn, "ws", 0) or 0)
                    try:
                        _pre_pf = int((winapi.get_process_memory(sn.pid) or {}).get("pf", 0) or 0)
                    except Exception:
                        _pre_pf = 0
                    if _pre_ws and winapi.empty_ws(sn.pid):
                        _post = winapi.get_process_memory(sn.pid)
                        _f = max(0, _pre_ws - int((_post or {}).get("ws", 0) or 0)) if _post else 0
                        try:
                            if _PS is not None:
                                _post_pf = int((_post or {}).get("pf", 0) or 0)
                                _rb = 0.0
                                _base = None
                                try:
                                    from .pfcost import expected_cost as _pf_expected
                                    _prf = learner.get_profile(getattr(sn, "name", ""))
                                    _rb = float(getattr(_prf, "refill_ewma", 0.0) or 0.0)
                                    _base = _pf_expected(_prf, 1)
                                except Exception:
                                    pass
                                _PS.record("full", getattr(sn, "name", ""), _f, max(0, _post_pf - _pre_pf), True, _rb, base_pf=_base)
                        except Exception:
                            pass
                        tried += 1
                        self._auto_freeze_try(sn, _pre_ws, int((_post or {}).get("ws", 0) or 0))
                        if _f:
                            self._stats_inc("freed_bytes", _f)
                            freed += _f; hits += 1
                            self._cycle_any_trim = True
                except Exception:
                    pass
            self._stats_inc("full_sweep_hits", hits)
            self._stats_inc("full_sweep_bytes", freed)
            self._stats_inc("full_sweep_tried", tried)
            self._full_sweep_diag = {"cand": len(cands), "picked": len(picked), "tried": tried, "hits": hits, "freed": freed, "blocks": _d}
            try:
                from .engine import _diag_log
                _diag_log("full_sweep 候选=%d 选中=%d 尝试=%d 命中=%d 释放=%.1fMB 挡:fg=%d cpu=%d io=%d act=%d done=%d core=%d cap=%d small=%d frz=%d" % (
                    len(cands), len(picked), tried, hits, freed / (1 << 20), _d["fg"], _d["cpu"], _d["io"], _d["act"],
                    _d["done"], _d["core"], _d["cap"], _d["small"], _d.get("frozen", 0)))
            except Exception:
                pass
        except Exception:
            pass

    # ── 2026-12-20 6.0.153：WS-FREEZE（自动冷进程工作集硬上限）────────────────
    def _auto_freeze_try(self, snap, ws_before, ws_after):
        """EWS 成功后为冷后台进程设持久 working-set 硬上限（参数来自 modes.WS_FREEZE_POLICIES）。
        仅 cap<ws_before 才设；用户手动 ws_cap 优先（ws_cap_blocked 时跳过）；每窗配额由主轮重置。"""
        def _sk(_c):
            try:
                _d = getattr(self, "_auto_freeze_skip", None)
                if _d is None:
                    _d = self._auto_freeze_skip = {}
                _d[_c] = int(_d.get(_c, 0)) + 1
            except Exception:
                pass
        try:
            if getattr(self, "_manual_run", False):
                _sk("manual"); return
            from .modes import get_ws_freeze_policy
            mode = getattr(self, "_mode_actual", "normal")
            pol = get_ws_freeze_policy(mode)
            if not pol:
                _sk("modeoff"); return
            pid = int(snap.pid)
            if pid in getattr(self.judger, "_auto_frozen_pids", set()):
                _sk("already"); return
            now = time.time()
            if now < float(self._auto_freeze_block_until.get(pid, 0.0) or 0.0):
                _sk("block"); return
            if getattr(snap, "fg", False) or pid in getattr(self.judger, "_fg_protect_pids", set()):
                _sk("fg"); return
            if self.game_mode and pid in getattr(self.judger, "_game_pid_set", set()):
                _sk("game"); return
            if self.judger.ws_cap_blocked(getattr(snap, "path", None)):
                _sk("usercap"); return
            wsa = int(ws_after or 0); wsb = int(ws_before or 0)
            if wsa < 0 or wsa >= wsb:
                _sk("nowin"); return
            cap = max(int(pol["floor"]), int(wsa * float(pol["ratio"])))
            if cap >= wsb:
                _sk("capge"); return
            with self._lock:
                if self._auto_freeze_new_n >= int(pol["per_window"]):
                    _sk("quota"); return
            ok, _why, orig = winapi.set_ws_cap(pid, cap, int(pol["floor"]))
            if not ok:
                _sk("setfail"); return
            try:
                pm = winapi.get_process_memory(pid) or {}
            except Exception:
                pm = {}
            with self._lock:
                self._auto_freeze[pid] = {"cap": cap, "orig_max": int(orig or 0), "mode": mode,
                                           "pf": int(pm.get("pf", 0) or 0), "ts": now,
                                           "name": str(getattr(snap, "name", "?") or "?")[:24]}
                self._auto_freeze_new_n += 1
                _fs = set(getattr(self.judger, "_auto_frozen_pids", set())); _fs.add(pid)
                self.judger._auto_frozen_pids = _fs
            try:
                from .engine import _diag_log
                _diag_log("wsfrz set pid=%s name=%s cap=%.0fMB before=%.0f after=%.0fMB" % (pid, str(getattr(snap, "name", "?"))[:24], cap / (1 << 20), wsb / (1 << 20), wsa / (1 << 20)))
            except Exception:
                pass
        except Exception:
            pass

    def _auto_freeze_release(self, pid, set_block=False, reason="?"):
        """解除一个自动冻结（clear_ws_cap 还原原 max）；可置 300s 禁冻冷却（PF 超阈）。"""
        try:
            with self._lock:
                rec = self._auto_freeze.pop(int(pid), None)
            if rec is None:
                return
            try:
                winapi.clear_ws_cap(int(pid), int(rec.get("orig_max", 0) or 0))
            except Exception:
                pass
            _fs = set(getattr(self.judger, "_auto_frozen_pids", set())); _fs.discard(int(pid))
            self.judger._auto_frozen_pids = _fs
            if set_block:
                self._auto_freeze_block_until[int(pid)] = time.time() + 300.0
            self._auto_freeze_released_n = int(getattr(self, "_auto_freeze_released_n", 0)) + 1
            try:
                _rr = getattr(self, "_auto_freeze_rel", None)
                if _rr is None:
                    _rr = self._auto_freeze_rel = {}
                _rr[reason] = int(_rr.get(reason, 0)) + 1
                from .engine import _diag_log
                _diag_log("wsfrz rel pid=%s name=%s reason=%s cap=%.0fMB" % (pid, rec.get("name", "?"), reason, int(rec.get("cap", 0)) / (1 << 20)))
            except Exception:
                pass
        except Exception:
            pass

    def _auto_freeze_release_all(self):
        for _p in list(getattr(self, "_auto_freeze", {})):
            self._auto_freeze_release(_p)

    def _auto_freeze_tick(self, snaps):
        """每轮快照：解冻前台树/游戏/CPU·IO 活跃/用户 cap/模式变更/PF 超阈的进程（不在 gap 轮）。"""
        try:
            if getattr(self, "_in_internal_gap", False):
                return
            from .modes import get_ws_freeze_policy
            _cur = getattr(self, "_mode_actual", "normal")
            _pol = get_ws_freeze_policy(_cur)
            _by = {s.pid: s for s in snaps}
            _now = time.time()
            with self._lock:
                _items = list(self._auto_freeze.items())
            for _pid, _rec in _items:
                _s = _by.get(_pid)
                if _s is None:
                    with self._lock:
                        self._auto_freeze.pop(_pid, None)
                    _fs = set(getattr(self.judger, "_auto_frozen_pids", set())); _fs.discard(_pid)
                    self.judger._auto_frozen_pids = _fs
                    continue
                _rel = False
                try:
                    _why = ""
                    if (not _pol) or _rec.get("mode") != _cur:
                        _why = "mode"
                    elif getattr(_s, "fg", False) or _pid in getattr(self.judger, "_fg_protect_pids", set()):
                        _why = "fg"
                    elif self.game_mode and _pid in getattr(self.judger, "_game_pid_set", set()):
                        _why = "game"
                    elif float(getattr(_s, "cpu", 0.0) or 0.0) >= self.judger._gate("cpu_gate", 8.0):
                        _why = "cpu"
                    elif self.judger._io_active(_pid):
                        _why = "io"
                    elif self.judger.ws_cap_blocked(getattr(_s, "path", None)):
                        _why = "usercap"
                except Exception:
                    _rel = False
                if _why:
                    self._auto_freeze_release(_pid, reason=_why)
                    continue
                try:
                    _pm = winapi.get_process_memory(_pid) or {}
                    _pf = int(_pm.get("pf", 0) or 0)
                    _d = _pf - int(_rec.get("pf", _pf) or 0)
                    _dt = max(0.001, _now - float(_rec.get("ts", _now) or _now))
                    if _d > int((_pol or {}).get("pf_max", 300)) * max(1.0, _dt / 60.0):
                        self._auto_freeze_release(_pid, set_block=True, reason="pf")
                        continue
                    _rec["pf"] = _pf; _rec["ts"] = _now
                except Exception:
                    pass
        except Exception:
            pass

    def _run_process_locked(self, snaps, learner, mode="normal", operations=None, aggressiveness=None,
                            allow_layer3=True, deadline=None, internal_gap=False, set_mode=True):
        self._trim_partial = False
        self._last_partial_drop = 0
        self._cycle_reasons = {}
        _mode = mode if mode in CLEAN_MODES else "normal"
        self._mode_actual = _mode
        self._in_internal_gap = bool(internal_gap)
        if not internal_gap:
            self._auto_freeze_new_n = 0
            self._auto_freeze_rel = {}
            self._auto_freeze_skip = {}
        self.judger._mode_guard = _guard_for_mode(_mode)
        try:
            from .modes import get_policy as _gp
            self.judger._protect_input = bool(_gp(_mode).foreground_protect)  # D4-L1.3
        except Exception:
            pass
        if set_mode and not internal_gap:
            self._last_mode = _mode
        mem_before_opt = winapi.get_memory_used_bytes()
        if aggressiveness is None:
            mem = winapi.get_memory_status()
            agg = self.judger.update_pressure(mem["pct"]) if mem else 0.5
        else:
            agg = aggressiveness
        ops_filter = None if _mode == "extreme" else (set(operations) if operations is not None else None)
        run_ws = ops_filter is None or "ws" in ops_filter
        self._fast_track = {}
        self._last_layer2_results = []
        self._last_l3_pids = set()
        _freed0 = int(self.stats.get("freed_bytes", 0) or 0)
        pipeline_ctx = {"layer2_trimmed": set()}
        def _mk_result(l2, probe):
            mem_after = winapi.get_memory_used_bytes()
            return {"mode": _mode, "aggressiveness": agg, "layer2": l2, "probe": probe,
                    "net_freed": max(0, mem_before_opt - mem_after),
                    "freed_bytes": max(0, int(self.stats.get("freed_bytes", 0) or 0) - _freed0),
                    "trim_deferred": bool(getattr(self, "_trim_partial", False))}
        # P08：六项全关（且非 extreme）⇒ 进程域零动作。combine 独立，由系统层决定。
        if ops_filter is not None and not ops_filter:
            return _mk_result([], [])
        if _mode in ("full", "extreme"):
            agg = max(agg, FULL_AGG)
            self.judger.aggressiveness = max(self.judger.aggressiveness, agg)
        l2_results, probe_results = self._run_process_phases(snaps, learner, _mode, ops_filter, agg, run_ws,
                                                             allow_layer3, deadline, pipeline_ctx, internal_gap)
        return _mk_result(l2_results, probe_results)

    def _run_process_phases(self, snaps, learner, mode, ops_filter, agg, run_ws, allow_layer3,
                            deadline, pipeline_ctx, internal_gap):
        l2_results, probe_results = ([], [])
        if run_ws:
            l2_results, probe_results = self._layer2_process(snaps, learner, deadline=deadline)
            pipeline_ctx["layer2_trimmed"] = {r[0].pid for r in l2_results if r[1]}
            if pipeline_ctx["layer2_trimmed"]:
                self._cycle_any_trim = True
        if mode == "normal":
            if allow_layer3:
                _l3_done = False
                _l3_gate = self.judger.cfg.get("efis_params", {}).get("layer3_agg_gate", 0.3)
                _em_l3 = self.judger.cfg.get("emergency_threshold", 80)
                try:
                    _em_l3 = float(_em_l3)
                except (TypeError, ValueError):
                    _em_l3 = 80.0
                _mp_l3 = winapi.get_memory_status()
                _l3_usage = bool(_mp_l3 and _mp_l3["pct"] >= _em_l3 * 0.85)
                if agg >= _l3_gate or _l3_usage:
                    self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
                    _l3_done = True
                if (not _l3_done and getattr(self, "_cycle_any_trim", False)
                        and self._normal_tail_ok(deadline)):
                    try:
                        _target = float(self.judger.cfg.get("efis_params", {}).get("target_usage", 60))
                    except Exception:
                        _target = 45.0
                    if _mp_l3 and (_target + 8.0) <= _mp_l3["pct"] < _em_l3 * 0.85:
                        self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
        elif mode == "deep":
            if allow_layer3:
                self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
        elif mode in ("full", "extreme"):
            if allow_layer3:
                self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
            if mode == "full" and run_ws and allow_layer3 and not internal_gap:
                self._full_bg_sweep(snaps, learner, pipeline_ctx)
            # 回弹二轮：只做进程；与旧 full 同守卫（不依赖 L2 过滤时序）
            if pipeline_ctx["layer2_trimmed"]:
                _rb_hits = 0
                never = self.judger.cfg.get("never", []) or []
                game_pids = getattr(self.judger, "_game_pid_set", set()) if self.game_mode else set()
                _agg = agg
                _rb_list = []
                for s in snaps:
                    if s.pid == os.getpid() or _is_self_process(s) or s.pid in game_pids:
                        continue
                    name_l = s.name.lower()
                    if is_protected_system(name_l) or name_l in never:
                        continue
                    if self.judger.ws_cap_blocked(getattr(s, "path", None)):
                        continue
                    if ((getattr(s, "fg", False) or s.pid in getattr(self.judger, "_fg_protect_pids", set()))
                            and (getattr(self.judger, "_protect_input", False) or _agg < 0.35)):
                        continue
                    if s.pid in pipeline_ctx["layer2_trimmed"] and s.ws >= (10 << 20):
                        if not self.judger.execution_allowed(
                                s, check_io=False, check_anchor=False, check_rebound=False)[0]:
                            continue
                        _rb_list.append(s)
                _rb_list.sort(key=lambda x: x.ws, reverse=True)
                _rb_cand = min(len(_rb_list), 40)
                for s in _rb_list[:40]:
                    try:
                        _pre = winapi.get_process_memory(s.pid)
                        if _pre and winapi.empty_ws(s.pid):
                            _post = winapi.get_process_memory(s.pid)
                            if _post:
                                _f = max(0, _pre["ws"] - _post["ws"])
                                if _f:
                                    self._stats_inc("freed_bytes", _f)
                                _rb_hits += 1
                    except Exception:
                        pass
                self._stats_inc("full_rebound_cand", _rb_cand)
                self._stats_inc("full_rebound_hits", _rb_hits)
        return l2_results, probe_results

    def optimize(self, snaps, learner, mode="normal", operations=None, aggressiveness=None,
                 allow_layer3=True, deadline=None, internal_gap=False,
                 combine_enabled=True, return_system=False):
        """CLI/测试/单次手动同步入口：进程 + 系统事务一次；不是守护路径（守护走 lane）。

        - operations=[] 且非 extreme：六项零动作；combine 仍按 full/extreme 独立策略决定；
        - 进程只做 L2/L3/回弹；系统经 core.ops.manual_round 执行一次；
        - 返回的 trim_deferred 供调用方标记 pending；不生成假数据。
        """
        with self._exec_lock:
            _mode = mode if mode in CLEAN_MODES else "normal"
            self._last_mode = _mode
            r = self.run_process(snaps, learner, _mode, operations=operations, aggressiveness=aggressiveness,
                                 allow_layer3=allow_layer3, deadline=deadline,
                                 internal_gap=internal_gap, set_mode=True)
            sysr = system_ops.manual_round(self, _mode, operations, game=self.game_mode,
                                           combine_enabled=combine_enabled)
            r["system"] = sysr
            r["freed_bytes"] = int(r.get("freed_bytes") or 0) + int(sysr.get("freed") or 0)
            r["aux_freed"] = int(sysr.get("aux_freed") or 0)
            r["records"] = sysr.get("records") or []
            r["global_rounds"] = int(sysr.get("global_rounds") or 0)
            r["global_freed"] = int(sysr.get("global_freed") or 0)
            r["shell_rounds"] = int(sysr.get("shell_rounds") or 0)
            r["shell_freed"] = int(sysr.get("shell_freed") or 0)
            r["combine_pages"] = int(sysr.get("combine_pages") or 0)
            r["combine_ms"] = float(sysr.get("combine_ms") or 0.0)
            return r

    # ── 统计 ──

    def summary(self):
        s = self.stats.copy()
        s["freed_mb"] = round(s["freed_bytes"] / (1 << 20), 1)
        return s
