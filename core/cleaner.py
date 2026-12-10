"""
PARES Cleaner — 3 层清理引擎
Layer 1: 系统级 (Standby/Modified/FileCache)
Layer 2: 进程级 (EmptyWorkingSet with Thompson/ROI/Probe)
Layer 3: 深度聚合 (高压力时重复执行)
"""
import time, concurrent.futures, threading, os, functools
from collections import deque
from . import winapi
from .learner import _is_system_core, _is_self_process, _is_self_path
from .rebound import _key as _norm_ws_path
from .judger import MIN_WS_BYTES, FULL_AGG  # 工作集下限与 full agg 下限的单一来源

# 机器内存标度（2026-10-16 启用）：尺寸类阈值统一按 S 缩放（本机 S=1.0 ⇒ 逐位不变）
_S = winapi.memory_scale()

# ── 游戏进程名单（2026-08-11：默认不再内置，由用户自行配置——内置通用进程名
# （launcher/ac/ds/mc 等）会被常驻程序误匹配触发游戏模式；用户配置什么就识别什么，零误触发）──
GAME_PROCESSES = set()

# 深度模式受保护全量清扫的使用率门控（2026-08-14 梯度修复）：中高压（≥33%）执行深度清扫，
# 低压不打扰（full 无条件——极限模式随时全力，梯度差异）
DEEP_WSSWEEP_PCT_GATE = 33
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
# F1 压力自适应（2026-09-26 定稿，2026-10-20 修订）：**full 默认永不降级**；
# 旧规则（内存宽裕 <45% + 回涨快 → 轻量轮）会跳过 Layer3/回弹/final/combine，
# 与 full“允许负面作用、尽最大能力”的初衷冲突。仅 `MEMWISE_FULL_LITE=1` 保留旧路径
# ⚠ 仅排障/对照实验用，生产默认不生效（2026-11-20 审查 13.4：避免被误读为 full 有自适应降级）
# 用于对照/排障：每进程一趟、跳 Layer3/回弹、候选前 K。normal/deep/full 恒不降级。
LITE_TOP_K = 48            # 轻量轮候选上限（实测前 25%≈46 个进程占 96.7% 释放量）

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

# ── 重系统操作择时门（2026-11-11）──
# 目标：消除"清理瞬间卡顿"，同时不取消任何操作（有 defer 兜底，最多延迟数轮）。
# 三类操作的伤害机制不同，判据也不同：
#   ws_sweep = 受保护感知的全量逐进程工作集清扫；不再调用全局 MemoryEmptyWorkingSets；
#              耗时短(0.2s)但副作用长 ⇒ **只认"用户停手"，不吃"上次快"快路径**。
#   modified = 脏页写回磁盘 —— 磁盘 IO 饱和，与磁盘忙闲强相关 ⇒ 吃快路径。
#   filecache= 文件缓存钳制（固定 ~0.85s 驻留轮询）⇒ 同 modified。
# "上次快"是用实测耗时反推磁盘忙闲（零新增 API）：上次 ≤1s 说明这台机器此刻写得动。
_HEAVY_IDLE_FULL = 0.05     # full：基准停手 0.05s（2026-11-19 用户拍板）；实际门槛按操作实测耗时自适应上调
                            # 到最多 0.3s（见 _heavy_need）：快操作几乎不设门、慢操作等更久。
                            # 旧注释：停手 0.1s 即可做（只需保证"正在拖动"时不卡；
                            # 拖动中 idle≈0 必被跳过，松手 0.1s 即执行 ⇒ 兼顾"绝对高压缩"与拖窗流畅）
_HEAVY_IDLE_OTHER = 5.0     # 非 full：停手 5 秒
_HEAVY_FAST_MS = 1000.0     # 上次同类操作 ≤1s ⇒ 视为磁盘空闲，直接放行
_HEAVY_DEFER_FULL = 1       # full：最多跳 1 轮（≈1 分钟上限；放宽停手门后强制很少触发）
_HEAVY_DEFER_OTHER = 6      # 非 full：连续跳 6 轮强制（≈6 分钟上限）
_HEAVY_FAST_KINDS = ("modified", "filecache")
# 「小动静」分级（2026-11-19 按四模式义务重划）：light = 单次 <0.5s 且无持续副作用
# ⇒ full 的义务是"每轮都做"，不择时；heavy = 单次 ≥0.5s ⇒ full 也只择时。
_HEAVY_LIGHT_OPS = ("standby",)   # full/extreme 下不择时的轻操作（"上次快"快路径见 _HEAVY_FAST_KINDS）
# 每轮择时判定的操作全集：begin_cycle 与 _optimize_locked 共用，登记表只在此维护。
# ⚠ 未登记的 kind 一律不放行（_heavy_allowed fail-closed）——新增重操作必须显式登记。
_HEAVY_KINDS = ("modified", "filecache", "standby", "combine")
_HEAVY_TIME_KEY = {"flush_modified_pages": "modified"}
# 自适应门槛（2026-11-19）：full 下按"上次同类操作实测耗时"上调门槛——3s 的 flush 不该在
# 50ms 停顿里放行；快操作（filecache/combine）仍接近基准。上限 0.3s，避免门槛反而把 full 锁死。
_HEAVY_ADAPT_MAX = 0.3
_HEAVY_ADAPT_RATIO = 0.1



class PareCleaner:
    """PARES 清理器 — 3 层引擎 + 游戏模式 + 内存优先级"""

    def __init__(self, judger):
        self.judger = judger
        self.game_mode = False
        self._game_mode_manual = False  # 用户手动设置过模式开关后，自动检测不再覆盖（直到再次手动切换/重启）
        self._manual_run = False  # 手动优化标志（_opt_worker 设置）：跳过自动化保守门，保留实时安全门
        self._low_pri_pids = set()
        self._mem_pri_set = set()  # 已设 MemoryPriority 的 PID（Nt 42 一次性特性：防重复无效调用）
        self._pri_refresh_counter = 0
        self._fast_track = {}  # {pid: create} 高回填率进程，gap-fill 期间快速重清（create 供身份复检）
        self._game_tree_mem = {}  # {pid: (create, miss)} 游戏树两轮记忆（2026-11-08）
        self._heavy_defer = {}     # {op: 连续被跳过的轮数}（择时门，2026-11-11）
        self._heavy_last_ms = {}   # {op: 上次实测耗时 ms}（磁盘忙闲的代理信号）
        self._heavy_allow = {}     # {op: 本轮是否允许}（每轮判定一次，轮内复用——见 _decide_heavy）
        self._lock = threading.Lock()
        self._exec_lock = threading.RLock()  # 整轮优化互斥锁：手动优化与守护周期串行执行（防 _manual_run 标志污染/双份 trim）
        self._max_workers = min(os.cpu_count() or 2, 8)
        self._probe_executor = concurrent.futures.ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="memwise-probe")
        self._trim_executor = concurrent.futures.ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="memwise-trim")
        # P2/D5-L5.1：清扫池改为**惰性创建一次并复用**（原实现每轮 with 新建 8 线程，峰值叠加到 24+）
        self._sweep_executor = None
        self.stats = {
            "standby": 0, "modified": 0, "filecache": 0,
            "ws_trim": 0, "probe": 0,
            "skipped": 0, "failed_feedback": 0,
            "freed_bytes": 0,  # 新实例从 0 起（旧 prev_freed 依赖 hasattr(self,'stats') 恒 False，等价 0）
            "ws_sweep_rounds": 0,  # 全量受保护 WS 清扫阶段次数
            "ws_sweep_attempted": 0, "ws_sweep_ok": 0, "ws_sweep_no_effect": 0,
            "ws_sweep_unmeasured": 0, "ws_sweep_denied": 0, "ws_sweep_gone": 0, "ws_sweep_failed": 0,
            "ws_sweep_skipped": 0, "ws_sweep_skip_self": 0, "ws_sweep_skip_system": 0,
            "ws_sweep_skip_never": 0, "ws_sweep_skip_game": 0, "ws_sweep_skip_small": 0,
            "ws_sweep_skip_cap": 0,   # 工作集硬上限生效中（第八道门）
            "ws_sweep_ms": 0.0, "ws_sweep_freed": 0,
            "ws_global_rounds": 0, "ws_global_ms": 0.0, "ws_global_freed": 0,
            "deepen_cnt": 0, "deepen_extra": 0,
            "trim_rounds": 0,   # 进程实际执行轮数累加（5.2：区分"名义趟数"与"实际趟数"）
            "layer3_ran": 0, "layer3_extra": 0,
            # 仅 full 收尾：不进入 UI 播报，供诊断/后续基准使用
            "extra_harvests": 0, "final_sweep": 0, "full_rebound_cand": 0, "full_rebound_hits": 0, "combine_calls": 0, "combine_pages": 0, "combine_ms": 0,
            "deep_final_freed": 0, "deep_final_sweep": 0,
            "normal_final_sweep": 0, "normal_l3_extra": 0,
        }
        self._info_msgs = []
        self._last_mode = None   # 最近一次 optimize 的**真实模式**（ERIS 按模式分桶取真值）；None ⇒
                                 # 尚未清理，ERIS 回退取配置模式（固定 "normal" 会把实际模式错记成
                                 # 模式标签与对应有效维规则都会失真——日志实测）
        self._round_ops = {}        # 本轮各系统操作累计调用次数/释放量（P1-8 去重决策的数据来源）
        self._round_time = {}       # 本轮各系统操作累计耗时（秒，2026-11-10 卡顿排查埋点）
        self._lite = False          # F1 轻量轮（仅 _optimize_locked 内按本轮赋真；默认值兜底，
                                    # 防 _combine_eligible/_final_consolidation 在首轮前被调用时 AttributeError）
        self._trim_partial = False  # P25 预算截断标记（同上，默认值兜底）
        self._last_partial_drop = 0  # 本轮因预算/卡死未提交的候选数（诊断，5.1）
        self._cycle_reasons = {}   # 本轮 can_trim 拦截原因计数（日志诊断用）
        # ── D1–D6 只读诊断（2026-11-08）：只统计、不参与任何判定；输出受 log_to_file 门控 ──
        self._diag_cpu_hist = [0] * 7          # D1 **全体候选**的 cpu 桶（<3/3-6/6-8/8-12/12-16/16-25/≥25%）
        self._diag_cpu_rej = 0                  # D1 其中被 CPU 门拒绝的个数
        self._diag_tree = [[0] * 5 for _ in range(5)]   # D5 各树 -2..+2 计数
        self._diag_vote = [0, 0, 0]             # D5 [投票样本(通过+否决), 通过, 保留]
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
        对象，重新绑定会让那条消息永久丢失。"""
        game_msgs = [m for m in self._info_msgs if "🎮" in m]
        self._info_msgs[:] = [m for m in self._info_msgs if "🎮" not in m]
        return game_msgs

    def __del__(self):
        try:
            self._probe_executor.shutdown(wait=False)
            self._trim_executor.shutdown(wait=False)
        except Exception:
            pass

    def shutdown(self):
        """安全关闭线程池"""
        self._probe_executor.shutdown(wait=False)
        self._trim_executor.shutdown(wait=False)
        if getattr(self, "_sweep_executor", None) is not None:
            try:
                self._sweep_executor.shutdown(wait=False)
            except Exception:
                pass
            self._sweep_executor = None

    # ── Layer 1: 系统级清理 ──

    def clean_modified_pages(self):
        # 择时门（2026-11-11）：L3 深度预处理是独立通道，与 _layer1_memreduct 同款判定
        if not self._heavy_allowed("modified"):
            return False
        _t0 = time.perf_counter()
        ok = winapi.flush_modified_pages()
        self._heavy_last_ms["modified"] = (time.perf_counter() - _t0) * 1000.0
        if ok:
            self._stats_inc("modified")
        return ok

    def _flush_volume_cache(self):
        ok = winapi.flush_volume_cache()
        if ok:
            self._stats_inc("volume")
        return ok

    def clean_deep_standby(self):
        """深度多轮 Standby 清理 — 比单次释放更多"""
        ok = winapi.empty_standby_deep()
        if ok:
            self._stats_inc("standby", 2)  # 多轮，计数加2
        return ok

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
                if _is_self_path(path):
                    return 0
                _nl = path.rsplit("\\", 1)[-1].lower()
                if _is_system_core(_nl) or _nl in self.judger.cfg.get("never", []):
                    return 0
            else:
                # path 读不到（权限/长路径）：按快照名兜底；连快照都没有则 fail-safe 放弃
                # （2026-11-20 审查 9.2：此前该分支没有任何名单检查）
                if snap is None:
                    return 0
                _nl = str(getattr(snap, "name", "") or "").lower()
                if _is_self_process(snap) or _is_system_core(_nl) or _nl in self.judger.cfg.get("never", []):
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

    @staticmethod
    def _layer1_ops(ops_filter):
        """用户清理操作开关 → Layer1 内核操作集（键映射；None=全量）。
        开关优先：用户取消勾选的操作绝不执行；ws_sweep 由 deep/full 调用方执行。"""
        if ops_filter is None:
            return None
        use = set()
        if "ws" in ops_filter:
            use.add("ws_sweep")  # 全量受保护 WS 清扫（deep/full）
        if "standby" in ops_filter:
            use.add("standby"); use.add("standby_low")
        if "modified" in ops_filter:
            use.add("modified")
        if "filecache" in ops_filter:
            use.add("filecache"); use.add("filecache_ex")
        if "volume" in ops_filter:
            use.add("volume")
        if "registry" in ops_filter:
            use.add("registry")
        return use

    @staticmethod
    def _final_ops(ops_filter):
        """full 收尾的系统操作子集：只补低优先待机页。

        2026-11-23 实测：原实现把 ws_sweep/modified/standby 也带上，与同轮 L1 完全重复——
        O 行可见 ws:2、fmp:2（每次 8s，合计 16s/周期），而释放量仍为 0 量级。
        收尾的增量只剩下「进程动作结束后新产生的低优先待机页」，故只保留 standby_low。
        """
        m = PareCleaner._layer1_ops(ops_filter)
        if m is None:
            return {"standby_low"}
        return {"standby_low"} if "standby_low" in m else set()

    def _heavy_need(self, kind):
        """该操作当前需要的最短停手时长（秒）：full 按实测耗时自适应，非 full 固定 5s。"""
        mode = getattr(self, "_cur_mode", None) or getattr(self, "_last_mode", None) or "normal"
        if mode != "full":
            return _HEAVY_IDLE_OTHER
        last = self._heavy_last_ms.get(kind, 0.0)
        return max(_HEAVY_IDLE_FULL, min(_HEAVY_ADAPT_MAX, last / 1000.0 * _HEAVY_ADAPT_RATIO))

    def _gate_would_allow(self, kind):
        """只读预判：此刻是否已满足停手条件（不改变 defer/放行表）。"""
        if os.environ.get("MEMWISE_DISABLE_HEAVY_GATE") == "1":
            return True
        if self._manual_run or self.game_mode:
            return True
        if kind in _HEAVY_LIGHT_OPS and (getattr(self, "_cur_mode", None) or getattr(self, "_last_mode", None) or "normal") in ("full", "extreme"):
            return True
        last = self._heavy_last_ms.get(kind, 0.0)
        if kind in _HEAVY_FAST_KINDS and 0 < last <= _HEAVY_FAST_MS:
            return True
        return winapi.get_idle_seconds() >= self._heavy_need(kind)

    def refresh_cycle_gate(self):
        """周期内补判（2026-11-19）：开头因"那一刻在动"被否的重操作，若此刻已停手够久则放行。
        只做 False→True、不改 defer（否则按调用次数累加会折算轮次）。"""
        allow = getattr(self, "_heavy_allow", None)
        if not allow:
            return
        for _k, _v in list(allow.items()):
            if not _v and self._gate_would_allow(_k):
                allow[_k] = True

    def _decide_heavy(self, kind):
        """为本轮判定一次某重系统操作是否允许执行（2026-11-11；2026-11-19 起按实测耗时自适应）。

        ⚠ 必须每轮只调用一次：`_layer1_memreduct` 在一轮内会被 gap-fill 与 harvest 各调一次，
        若按调用次数累计 defer，"连续跳过 N 轮"会被折算成 N/2 轮。故 _optimize_locked 在
        每轮开头算好存入 _heavy_allow，轮内只读 _heavy_allowed。

        三个放行条件任一成立：① 用户停手够久（阈值见 _HEAVY_IDLE_FULL/_HEAVY_IDLE_OTHER，
        full 0.05s 起、按上次耗时自适应到 0.3s；非 full 5s）；
        ② 上次同类操作 ≤1s（磁盘证明自己此刻不忙，仅 modified/filecache 适用）；
        ③ 连续被跳过达到上限（_HEAVY_DEFER_FULL / _HEAVY_DEFER_OTHER：full 1 轮 / 其他 6 轮）
        ——兜底，防"一直活跃"导致永久不做。

        豁免：手动优化、游戏模式、环境变量 MEMWISE_DISABLE_HEAVY_GATE=1（排障/对照用）。
        只延后、不取消：放行时 defer 清零，因此功能零损失。
        """
        # 注：2026-11-19 曾加"脏页 <200MB 跳过"，实测误判（CcTotalDirtyPages 只覆盖缓存脏页：
        # dirty≈0 时 flush 仍释放 122MB；写 256MB 时读数 253MB）。该硬门已移除，只保留择时门。
        if self._gate_would_allow(kind):
            self._heavy_defer[kind] = 0
            return True
        mode = getattr(self, "_cur_mode", None) or getattr(self, "_last_mode", None) or "normal"
        limit = _HEAVY_DEFER_FULL if mode in ("full", "extreme") else _HEAVY_DEFER_OTHER
        defer = self._heavy_defer.get(kind, 0)
        if defer >= limit:
            self._heavy_defer[kind] = 0
            return True
        self._heavy_defer[kind] = defer + 1
        return False

    def _heavy_allowed(self, kind):
        """查询本轮是否允许（只读 _heavy_allow）。语义（2026-12-10 定稿）：
        未建表（旧直接调用/单元测试）沿用历史语义放行；已建表但 kind 未登记 ⇒ 不放行——
        新增重操作必须显式登记，防静默绕过择时门。"""
        if os.environ.get("MEMWISE_DISABLE_HEAVY_GATE") == "1":
            return True
        if self._manual_run or self.game_mode:
            return True
        # full 的"必须尽全力"：light（standby）不择时、每轮必做；与 _decide_heavy 同口径
        if kind in _HEAVY_LIGHT_OPS and (getattr(self, "_cur_mode", None) or getattr(self, "_last_mode", None) or "normal") in ("full", "extreme"):
            return True
        _allow = getattr(self, "_heavy_allow", None)
        if not _allow:
            # 未建表（直接调用 _layer1_memreduct 的旧路径/单元测试）→ 维持历史语义「放行」；
            # 已建表但 kind 未登记 → 一律不放行（新增重操作必须显式登记，防绕过择时门）。
            return True
        return bool(_allow.get(kind, False))

    def begin_cycle(self, mode):
        """守护周期开头判定一次重操作放行（gap 与 harvest 共用同一结果，见 9.1）。"""
        # 周期内是否发生过进程裁剪（gap/harvest 合并计），供 normal 尾段判定
        self._cycle_any_trim = False
        _mode = mode if mode in ("normal", "deep", "full", "extreme") else "normal"
        _prev = getattr(self, "_last_mode", None)
        self._last_mode = _mode
        self._cur_mode = _mode
        if _prev != _mode:
            self._heavy_defer.clear()
        self._heavy_allow = {_k: self._decide_heavy(_k)
                             for _k in _HEAVY_KINDS}
        self._in_cycle = True

    def end_cycle(self):
        """周期结束：清周期判定状态（下一周期由 begin_cycle 重新判定）。"""
        self._in_cycle = False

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
        if self.game_mode or self._lite:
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
                self._combine_skipped = getattr(self, "_combine_skipped", 0) + 1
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

    def _final_consolidation(self, ops_filter):
        """full 的最后压实：按勾选清掉进程回填的 WS/待机，再合并页。

        只在 full 分支、process 动作全部完成之后调用；normal/deep/gap/游戏不进入。
        combine 与六项开关解耦，默认五项（filecache 关闭）同样执行。
        不新增 UI/播报；仅累加内部统计。
        """
        if (self.game_mode and getattr(self, "_last_mode", None) != "extreme") or self._lite:
            return
        # 收尾跑在周期末段，deadline 通常已耗尽；旧实现在此直接 return，
        # 使收尾与 combine 实际从不执行（2026-11-23 实测）。改为按当前状态补判门控。
        self.refresh_cycle_gate()
        # combine 与六项开关解耦：full 即可；final 本身只执行用户授权的操作。
        use = self._final_ops(ops_filter)
        if use:
            self._layer1_memreduct(full=True, ops=use, clean_self=False)
            self._stats_inc("final_sweep")
        if getattr(self, "_last_mode", None) == "extreme":
            self._extreme_global_ws()
        if ((ops_filter is None or "combine" in ops_filter)
                and self._combine_eligible() and self._heavy_allowed("combine")):
            ok, pages, ms, _status = winapi.combine_physical_memory()
            self._stats_inc("combine_calls")
            if pages > 0:
                self._stats_inc("combine_pages", pages)
            self._stats_inc("combine_ms", ms)
            self._note_combine_result(ok, pages, ms)

    def _layer1_memreduct(self, full=True, game_mode=False, ops=None, clean_self=True):
        """系统级内核清理 — 无固定 sleep（filecache 驻留轮询 ≤0.8s 除外）
        
        full=True  : 全量系统级操作（不含全局 WS；Extreme 单独调用 empty_all_working_sets）
        full=False : 轻量（跳过 WS 全清）
        ops        : 启用的操作集合，None=全部。内核键: ws_sweep, filecache_ex, modified,
                     standby, standby_low, volume, registry（"filecache" 是用户键，
                     由 _layer1_ops 映射为 filecache_ex，本函数不直接消费）
        game_mode  : 游戏模式时跳过 WS全清+文件缓存+卷冲刷
        """
        use = ops if ops is not None else {"filecache_ex","modified","standby","standby_low","volume","registry"}
        # 逐操作测量释放量：每个系统操作前后各读一次，标量累加（>0 计入）——
        # filecache 用 SystemCache 字节差（直接反映文件缓存缩减，不受其他进程分配干扰）；
        # 其余操作无分项公开 API，沿用 avail 差（物理可用提升口径）
        freed_total = 0
        def _capture(fn, kind=None):
            nonlocal freed_total
            _ok, _f = self._capture_sys_op(fn, kind)
            if _ok:
                freed_total += _f
            else:
                # 失败必须留痕（2026-11-20 审查 4.2）：权限不足/接口不支持时开关看似有效
                self._op_fail_note(kind or getattr(fn, "__name__", "?"))
            return _ok
        try:
            if not game_mode and "filecache_ex" in use and self._heavy_allowed("filecache"):
                # filecache 统计口径（2026-08-14 审查）：有效实现 clear_system_file_cache_ex
                # （查询→PeakSize 强制→恢复；MAXSIZE 版 SetSystemFileCacheSize 返回 0xC000009A
                # 从未生效——原"filecache"分支调它导致开关有效但统计恒 0），统一在此带统计执行
                if _capture(winapi.clear_system_file_cache_ex, "filecache"):
                    if getattr(winapi, "LAST_FILE_CACHE_NOOP", False):
                        # 缓存本就 ≤32MB：未执行清理，不计成功（2026-11-20 审查 4.1）
                        self._op_fail_note("filecache（缓存≤32MB，无需清理）")
                    else:
                        self._stats_inc("filecache")
            # 统计按 API 真实成功计数（权限不足时不再虚增）
            # 游戏模式：只跳"会写盘/迫使重读盘"的操作（全量待机/脏页写回/文件缓存/卷冲刷/WS 全清），
            # 保留低优先待机（standby_low）与注册表——实测 standby_low 属低感知操作，
            # 游戏时清它只回收后台进程的低优先页，不会让游戏重新读盘（2026-11-09 复核）。
            # 顺序：先卷冲刷，再清 modified/standby——避免 FlushFileBuffers 产生的
            # 新脏页/待机页落在清扫之后（与 Mem Reduct 的系统级顺序对齐）。
            if not game_mode and "volume" in use:
                if _capture(winapi.flush_volume_cache):
                    self._stats_inc("volume")
                else:
                    self._op_fail_note("volume")
            if not game_mode and "modified" in use and self._heavy_allowed("modified") and _capture(winapi.flush_modified_pages):
                self._stats_inc("modified")
            if not game_mode and "standby" in use and self._heavy_allowed("standby") and _capture(winapi.empty_standby):
                self._stats_inc("standby")
            if "standby_low" in use and _capture(winapi.purge_low_priority_standby):
                self._stats_inc("standby")
            # registry **不**纳入择时门（2026-11-19 审核结论）：它是零磁盘的内核态操作，
            # 偶发 0.83s 只阻塞本程序线程、不产生 IO 也不清用户工作集；门控在用户活跃时
            # 会显著降低此类操作密度。
            if "registry" in use:
                if _capture(winapi.clear_registry_cache):
                    self._stats_inc("registry")
                else:
                    self._op_fail_note("registry")
            # 清自身工作集（~0.2s，释放 MemWise 自身占用的几十 MB；高频路径可传 clean_self=False 关闭）
            # P08：ops 为空（用户全部取消）时不得再做自清——“全部取消=什么都不做”是硬契约
            if clean_self and (use or ops is None):
                try: winapi.empty_ws(os.getpid())
                except Exception: pass
            if freed_total > 0:
                self._stats_inc("freed_bytes", freed_total)
            return True
        except Exception:
            return False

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
        # A3（2026-11-20）：full 的"必须尽全力"——大进程至少 6 趟（配置上限内），
        # 轻量轮仍单趟（_lite 路径在此之前已 return/分支）
        if getattr(self.judger, "_mode_guard", "normal") == "full" and not getattr(self, "_lite", False):
            max_p = max(max_p, 6)

        deepen = self.judger.cfg.get("efis_params", {}).get("deepen_theta", 0.6)
        theta = learner.thompson_score(name)
        if getattr(self, "_lite", False) and getattr(self.judger, "_mode_guard", "normal") == "full":
            # F1 轻量轮：每进程只清一趟（正常 full 为 4 趟——同一进程一轮反复清是 churn 主源）
            passes = 1; total_wait = 0.3
        elif getattr(self.judger, "_mode_guard", "normal") == "full":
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
                if _is_system_core(_rt_name):
                    return False, "系统核心进程"
                if _rt_name in self.judger.cfg.get("never", []):
                    return False, "用户黑名单"
            else:
                # path 读取失败（权限/长路径）时按快照名兜底：系统核心/黑名单/自身仍必须拦，
                # 防执行层在"决策→执行"间隔内失去全部纵深（2026-11-08 复核）。
                _nm = str(getattr(snap, "name", "") or "").lower()
                if _nm and _is_system_core(_nm):
                    return False, "系统核心进程"
                if _nm and _nm in self.judger.cfg.get("never", []):
                    return False, "用户黑名单"
                if pid == os.getpid() or pid in getattr(self.judger, "_self_pids", set()):
                    return False, "程序自身"
            if self.judger.aggressiveness < 0.35 and winapi.get_foreground_pid() == pid:
                return False, "执行前转前台"
            if self.game_mode and pid in self.judger._game_pid_set:
                return False, "执行前游戏启动"
            if getattr(self.judger, "_mode_guard", "normal") != "full" and self.judger._io_active(pid):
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
            pid, pf_after, ws_before, ws_after, passes
        )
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
        extra = set()
        for n in self.judger.cfg.get("game_processes", []):
            n = str(n).strip().lower()
            if n and not n.endswith(".exe"):
                n += ".exe"
            extra.add(n)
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
        p = learner.get_profile(name)
        if not p or not hasattr(p, 'kalman') or p.kalman.x_freed <= 0:
            return 0.3
        target = 0.1 * p.kalman.x_freed
        rate = max(getattr(p, 'refill_ewma', 0), 10 << 10)
        base = min(target / rate, 2.0)
        pressure = 1.0 - 0.3 * (mem_pct / 100.0)
        return max(0.3, base * pressure)

    def _composite_score_v2(self, s, learner):
        """多维复合评分（θ/预期释放/WS/回弹/预期PF代价）——替代单维 θ 排序"""
        name = s.name.lower()
        theta = learner.thompson_score(name)
        p = learner.get_profile(name)
        x_freed = (p.effective_freed if p and hasattr(p, 'effective_freed') else 0)   # 2026-11-11 可靠性加权
        x_cost = p.kalman.x_cost if p and hasattr(p.kalman, 'x_cost') else 0
        # ctx 修正层 2026-11-08 移除（实测负收益）：直接用 Kalman 原始预测，与 thompson_score 一致
        ws = s.ws
        bl, _blt = self.judger.bl_get(name, getattr(s, "create", None))   # 2026-11-11 按实例取基线
        regrowth = ws / max(bl, 1) if bl > 0 else 1.0
        kw = self.judger.cfg.get("efis_params", {}).get("composite_kalman_w", 0.3)
        tw = 0.6 - kw
        bonus = 0.0
        if ws > COMPOSITE_WS_SCALE:
            bonus += 0.15
        return (tw * min(theta, 1.0) +
                kw * min(x_freed / COMPOSITE_FREED_SCALE, 1.0) +
                0.2 * min(ws / COMPOSITE_WS_SCALE, 1.0) +
                0.2 * min(regrowth, 2.0) -
                0.15 * min(x_cost / 500.0, 1.0) +   # 预期 PF 代价惩罚：同等释放下低代价进程优先
                bonus)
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
            # 正常负载不会触达，只防大机器上的 harvest 链式超时。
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
        # ── 检测游戏模式 ──
        # Extreme 模式哲学：不避让游戏，也不允许游戏模式；此处强制归零。
        if getattr(self, "_last_mode", None) == "extreme":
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
            self.game_mode = True
            self.judger.game_mode = True
        elif not game_on and self.game_mode:
            # 实时退出（2026-09-06 用户定稿：实时监测，游戏模式随游戏启停即时生效，
            # 无确认周期——与 engine gap 快照检测同口径，消除双计数节奏差）
            self._info_msgs.append("游戏已退出 · 恢复正常模式")
            self.game_mode = False
            self.judger.game_mode = False
            self.judger._game_pid_set.clear()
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
                try:
                    self._diag_note_pass(s)     # D5 只读
                except Exception:
                    pass
            else:
                try:
                    self._diag_note_reject(s, reason)   # D1/D6 只读
                except Exception:
                    pass
                if getattr(self.judger, "_mode_guard", "normal") != "full" and self.judger.can_probe(s):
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
        # D5（2026-11-10）：投票分支的**否决者也计入样本**——旧口径只统计通过者，
        # 通过率恒 100%，真实否决率不可见（曾据此误判"投票恒真"）。
        _sc = getattr(s, "_tree_scores", None)
        if _sc and len(_sc) == 5:
            self._diag_note_vote_scores(_sc)
            self._diag_vote[0] += 1
        base = reason.split("(")[0]
        if base in ("稳态抑制", "回弹后退", "WS未填满"):
            slot = self._diag_supp.setdefault(base, [0, 0])
            # 7.1：诊断样本按实例（name,pid,create），与判定粒度一致；同名多实例不再互相覆盖
            prev = self._diag_supp_prev.get(self._diag_key(s))
            if prev and prev > 0:
                slot[0] += 1
                if (float(s.ws) - float(prev)) / float(prev) >= 0.6:
                    slot[1] += 1

    def _diag_note_vote_scores(self, scores):
        """D5：树贡献直方图（通过/否决共用；[0] 是样本，[1] 是通过）。"""
        for i, v in enumerate(scores):
            try:
                k = max(0, min(4, int(v) + 2))
            except Exception:
                continue
            self._diag_tree[i][k] += 1

    def _diag_note_pass(self, s):
        """D5：投票通过者（样本由 pass + reject 共同累加，真实通过率=通过/样本）。"""
        scores = getattr(s, "_tree_scores", None)
        if not scores or len(scores) != 5:
            return
        self._diag_note_vote_scores(scores)
        self._diag_vote[0] += 1
        self._diag_vote[1] += 1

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
            "tree": [list(x) for x in self._diag_tree],
            "vote": list(self._diag_vote),
            "supp": {k: list(v) for k, v in self._diag_supp.items()},
        }
        if reset:
            self._diag_cpu_hist = [0] * 7
            self._diag_cpu_rej = 0
            self._diag_tree = [[0] * 5 for _ in range(5)]
            self._diag_vote = [0, 0, 0]
            self._diag_supp = {}
        return out

    def _l2_priority(self, snaps, learner):
        """全局内存优先级 + EcoQoS（含游戏/前台恢复、30 tick 重评、退出 PID 清理）。"""
        # ── 全局内存优先级 + EcoQoS ──
        # 对高价值大进程（θ≥0.5 且 WS≥100MB）设 VERY_LOW 内存优先级 + EcoQoS——
        # 只是提示 Windows 优先回收其页面，比 EmptyWorkingSet 更温和。
        # 两类标记均"每进程仅设置一次不可恢复"（Nt 直通特性）：30 tick 重评清空
        # 集合后重设，已设进程返回 ALREADY（幂等视为成功重建集合），新进程/新转
        # 后台的进程借此获得首次设置机会
        self._pri_refresh_counter += 1
        if self._pri_refresh_counter >= 30:
            self._low_pri_pids.clear()
            self._mem_pri_set.clear()
            self._pri_refresh_counter = 0
        _all_games = self._get_user_game_procs()  # 循环外取一次（并集构建开销）
        for s in snaps:
            # 游戏进程（含此前被降级的）：恢复默认优先级/EcoQoS，确保不被 OS 优先回收
            # （双通道语义：K32 可用机器上恢复真实生效；K32 失效机器上 Nt 通道一次性，
            # 对已设进程无效无害，对未设进程（名单跳过者）首次设 4 = 锁定默认——同为恢复意图）
            if self.game_mode and hasattr(self.judger, '_game_pid_set') and s.pid in self.judger._game_pid_set:
                if s.pid in self._low_pri_pids:
                    try:
                        winapi.set_eco_qos(s.pid, False)
                        winapi.set_memory_priority(s.pid, 4)
                    except Exception as _e:
                        from core.engine import _swallow
                        _swallow("l2_priority.game_restore", _e)
                    self._low_pri_pids.discard(s.pid)
                continue
            if s.pid in self._low_pri_pids:
                # full 模式：恢复已设置的 EcoQoS（K32 可撤销；Nt 一次性机器无效无害）——
                # 存量压缩池解压释放，"使用中"进一步回落；恢复后不 continue，继续本轮回评
                if getattr(self.judger, "_mode_guard", "normal") == "full":
                    try:
                        winapi.set_eco_qos(s.pid, False)
                    except Exception as _e:
                        from core.engine import _swallow
                        _swallow("l2_priority.full_restore", _e)
                    self._low_pri_pids.discard(s.pid)
                else:
                    continue
            name = s.name.lower()
            if _is_system_core(name) or name in self.judger.cfg.get("never", []) or _is_self_process(s):
                continue
            # 游戏名单进程跳过 EcoQoS 降级：Nt PowerThrottling 实测每进程一经设置即不可撤销
            # （二次设置恒 ALREADY_COMPLETE）——游戏运行时需保持默认节能状态，从源头避免被降级
            if name in _all_games:
                continue
            # 前台进程: 保持默认节能状态（K32 可用机器上对"后台曾降级、现转前台"的进程立即
            # 恢复，不等 30 tick 重评；K32 失效机器上对未设置进程无效果、对已设进程返回
            # ALREADY 视为成功——跨机器语义均正确）；不入 _low_pri_pids——
            # 入集合会被误判"已降级"而跳过后续重评，转后台后降级滞后数分钟
            if getattr(s, "fg", False):
                winapi.set_eco_qos(s.pid, False)
                continue
            theta = learner.thompson_score(name)
            # EcoQoS + MemoryPriority 门槛梯度（A 方案，2026-08-14）：
            # normal/deep：θ≥0.5 且 WS≥100MB 才设（压缩池效应 + Nt 一次性权衡）
            # full：MemoryPriority 放宽到 θ≥0.3 且 WS≥50MB——低优先级页在系统压力下
            #    自动先回收，回填页被动压制（零 PF 代价，比主动高频重清更优）；
            #    EcoQoS 仍跳过（压缩池占"使用中"）且存量恢复见 _low_pri_pids 分支
            _is_full = getattr(self.judger, "_mode_guard", "normal") == "full"
            _mp_thr = 0.3 if _is_full else 0.5
            _mp_ws = MP_WS_FULL if _is_full else MP_WS_NORMAL
            if theta >= _mp_thr and s.ws >= _mp_ws:
                if not _is_full:
                    if winapi.set_eco_qos(s.pid, True):
                        self._low_pri_pids.add(s.pid)
                # 防重集合接线（2026-08-30 审查）：集合此前只写不读，full 模式每轮重复
                # 调用一次性/幂等 API；30 tick 重评清集合后仍可再评（新进程/转后台照常）
                if s.pid not in self._mem_pri_set and winapi.set_memory_priority(s.pid, 0):
                    self._mem_pri_set.add(s.pid)
        # 清除已退出的 PID
        alive = {s.pid for s in snaps}
        self._low_pri_pids &= alive
        self._mem_pri_set &= alive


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
        """增长/进程树加分 + Fast-track + 复合分排序 + 轻量轮截断；返回候选。"""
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
        _ft_thr = (350 << 10) if _ft_g == "deep" else ((200 << 10) if _ft_g == "full" else (500 << 10))
        for s in candidates:
            p = learner.get_profile(s.name)
            if p and (getattr(p, 'refill_ewma', 0) > _ft_thr or
                      (_ft_g == "full" and s.ws >= (300 << 20))):
                # 记录创建时间（2026-09-11 审查 F12）：重清前用它做身份复检，防 PID 复用误清
                self._fast_track[s.pid] = getattr(s, "create", None)
        candidates.sort(key=lambda s: -self._composite_score_v2(s, learner) - getattr(s, '_growth_bonus', 0))
        # F1 轻量轮：按收益分排序后只取前 K 项（实测前 25%≈46 个进程占 96.7% 释放量，
        # 丢掉约 3% 字节而省下约 3/4 逐进程开销）；被截掉的项计入拦截原因，日志可见
        if getattr(self, "_lite", False) and len(candidates) > LITE_TOP_K:
            self._cycle_reasons["轻量轮候选上限"] = len(candidates) - LITE_TOP_K
            candidates = candidates[:LITE_TOP_K]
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
                    # 执行超时（排队不计时）：递增冷却防重试（任务在池中继续执行，
                    # 其真实结果会自行反馈——不在此双重记录成功/失败，防 θ 被矛盾信号拉偏）
                    ok, freed, pf_delta, reason = False, 0, 0, "超时"
                    with self._lock:
                        self.stats["skipped"] += 1
                        p = learner.get_profile(s.name.lower())
                        tc = getattr(p, 'timeout_count', 0) + 1 if p else 1
                        if p:
                            p.timeout_count = tc
                        # 递增冷却：超时次数越多冷却越长，最多 4 倍
                        self.judger.mark_failed(s.name.lower(), fail_count=tc)
                else:
                    ok, freed, pf_delta, reason = r
                results.append((s, ok, freed, reason))

        return results


    # ── Layer 3: 深度聚合 ──

    def _layer3_deep(self, snaps, learner, ops_filter=None, deadline=None):
        # 入口判据必须覆盖 L3 实际会执行的全部系统操作（volume/filecache 在阶段 C 也会执行），
        # 否则"只勾文件缓存/卷缓存"的用户在 L3 的额外一次被静默取消（2026-11-08 复核）。
        # registry 不进 L3（L3 不实现 registry，由 L1/gap 负责）。
        if ops_filter is not None and not ({"ws", "standby", "modified", "volume", "filecache"} & set(ops_filter)):
            return
        
        mem_before_layer3 = winapi.get_memory_status()
        # 收益闸下限：内存充裕时用常量下限，占用达到阈值（高压/紧急/深度需求）时为 0 ⇒ 行为与旧版一致
        _mem_pct = int(getattr(self.judger, "_last_mem_pct", 50) or 50)
        _l3_floor = (2 << 20) if getattr(self.judger, "_mode_guard", "normal") == "full" else L3_RETRIM_GROWTH_FLOOR
        _l3_growth_floor = 0 if _mem_pct >= L3_RETRIM_PRESSURE_PCT else _l3_floor
        self._stats_inc("layer3_ran")
        self._l3_system_ops(ops_filter, mem_before_layer3)
        # 开关优先：用户取消 ws 勾选时阶段 D 不得清理进程（阶段 A-C 系统操作仍按开关执行）
        if ops_filter is not None and "ws" not in ops_filter:
            return
        # 复用滑动窗口分批提交（在途限制 + 总预算），防一次性 submit 堆积拖垮池
        _cands = self._l3_collect(snaps, learner, _l3_growth_floor)
        if _cands:
            self._l3_submit(_cands, learner, deadline)

    def _l3_system_ops(self, ops_filter, mem_before_layer3):
        """预处理 + 阶段 C 系统操作 + 释放/诊断统计（游戏模式整段跳过）。"""
        # 逐操作测量释放量（与 Layer1 同口径）：阶段 C 系统操作的释放量此前只进 layer3_extra，
        # 图表/统计栏的 freed_bytes 一直缺失这部分（每轮可能漏几百 MB）
        freed_l3 = 0
        def _capture(fn, kind=None):
            nonlocal freed_l3
            _ok, _f = self._capture_sys_op(fn, kind)
            if _ok:
                freed_l3 += _f
            return _ok
        # 预处理（游戏模式跳过：flush/purge 会打断游戏读盘）
        # 开关语义（2026-09-11 审查 F2）：融合函数 deep_compress / empty_standby_deep 会把多个内核
        # 操作一并执行，使"只勾 modified"也清待机列表、"只勾 standby"也写回脏页 —— 开关契约被穿透。
        # 现按 ops_filter 逐项调用（底层单一入口均已存在），仅在内部全量调用（None）时保留融合快路径。
        if not self.game_mode:
            if ops_filter is None:
                if self._heavy_allowed("modified"):   # 融合函数含 flush_modified，按最重的那个判
                    _capture(winapi.deep_compress)
                _capture(self.clean_modified_pages)
            else:
                if "modified" in ops_filter:
                    _capture(self.clean_modified_pages)
                if "standby" in ops_filter and self._heavy_allowed("standby"):
                    _capture(winapi.empty_standby)
        # 内核操作已同步完成，无需等待

        # 阶段 C: 收前（游戏模式跳过——standby/压缩/文件缓存会打断游戏读盘）
        if not self.game_mode:
            if ops_filter is None:
                # 单次深度清空（低优先+全量+脏页写回一次完成），保留内部全量快路径
                if self._heavy_allowed("standby"):
                    _capture(self.clean_deep_standby)
            elif "standby" in ops_filter:
                # 低优先回收（阶段 C 特有部分）；全量回收已在预处理按同一开关执行过一次
                # ——不再重复调用（原融合函数 deep_compress + empty_standby_deep 会把同一操作
                # 执行 2-3 次，见 2026-09-11 审查 F2/S3 说明）
                _capture(winapi.purge_low_priority_standby)
            if ops_filter is None or "volume" in ops_filter:
                _capture(self._flush_volume_cache)
            if (ops_filter is None or "filecache" in ops_filter) and self._heavy_allowed("filecache"):
                _capture(winapi.clear_system_file_cache_ex, "filecache")
        if freed_l3 > 0:
            self._stats_inc("freed_bytes", freed_l3)
        # Track Layer3 standby release（EFIS 诊断专用：Layer3 整体净增量）
        mem_after_standby = winapi.get_memory_status()
        if mem_before_layer3 and mem_after_standby:
            extra_mem = mem_after_standby["avail"] - mem_before_layer3["avail"]
            if extra_mem > 0:
                self._stats_inc("layer3_extra", extra_mem)  # bytes, consistent with deepen_extra

        # 阶段 D: WS 回弹率选进程 (skip already trimmed in Layer2)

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
            if _is_system_core(name_lower):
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
            # 前台进程低压力不碰（与 can_trim 同规则——Layer2 有前台保护，深度聚合不得缺失）
            if getattr(s, 'fg', False) and getattr(self.judger, 'aggressiveness', 0.0) < 0.35:
                continue
            # 深度聚合同样要求连续空闲确认（D 方案：与 Layer2 同口径按 PID 键，防深清活跃程序；
            # 确认轮数按模式梯度：normal 2 轮 / deep 1 轮 / full 跳过（2026-08-14 梯度修复）；
            # 手动优化跳过——用户主动深清）
            if not self.judger._manual_mode and getattr(self.judger, "_mode_guard", "normal") != "full":
                _need = 2 if getattr(self.judger, "_mode_guard", "normal") == "normal" else 1
                _la = self.judger._low_activity.get(s.pid)
                if _la is None or _la[0] < _need:
                    continue
            # 深度聚合同样执行 IO 活跃门（与 Layer2 同口径——CPU 低但 IO 密集的下载/播放进程不清；
            # full 跳过——极限模式与 can_trim 同口径，量化拖累 4.9%）
            if getattr(self.judger, "_mode_guard", "normal") != "full" and self.judger._io_active(s.pid):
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
                # θ 门槛模式化（与 Layer2 价值底线同构）：deep 0.12 / full 0.06 / 常规 0.5
                _theta_d = {"deep": 0.12, "full": 0.06}.get(getattr(self.judger, "_mode_guard", "normal"), 0.5)
                if theta > _theta_d:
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
                # P35：与 Layer2 同口径——L3 超时任务也要记失败/冷却，防反复重试
                with self._lock:
                    self.stats["skipped"] += 1
                    _p = learner.get_profile(_s.name.lower())
                    _tc = getattr(_p, "timeout_count", 0) + 1 if _p else 1
                    if _p:
                        _p.timeout_count = _tc
                    self.judger.mark_failed(_s.name.lower(), max(1, _tc))


    # ── F1 压力自适应 ──

    @staticmethod
    def is_lite_round(mode, mem_pct, refill_fast):
        """F1 轻量轮判据（纯函数，供引擎调用与回归直测）。

        2026-10-20 起 **full 默认永不降级**：full 的初衷是允许一定负面作用、尽最大能力
        持续压缩；旧的 `<45% + 回涨快 ⇒ 轻量轮` 会跳过 Layer3/回弹/final/combine，与初衷冲突。
        仅保留 `MEMWISE_FULL_LITE=1` 作为排障/对比实验的显式回退；normal/deep/full 恒 False。
        """
        if os.environ.get("MEMWISE_FULL_LITE") != "1":
            return False
        try:
            return (mode == "full" and float(mem_pct) < L3_RETRIM_PRESSURE_PCT
                    and bool(refill_fast))
        except (TypeError, ValueError):
            return False

    # ── 统一入口 ──

    def _capture_sys_op(self, fn, kind=None):
        """执行一次系统操作并记录释放量与诊断，返回 (成功, 释放字节)。

        Layer1 与 Layer3 原先各有一份逐字相同的闭包（2026-11-06 收敛）：
        - 文件缓存按 SystemCache 字节差计量，并额外记录成功次数与前值（是否已 ≤32MB 早退）；
        - 其余操作按可用内存差计量，_round_ops 记次数/合计/末次（P1-8 去重决策数据）。
        """
        if kind == "filecache":
            _t0 = time.perf_counter()
            pre = winapi.get_performance_info()
            ok = bool(fn())
            post = winapi.get_performance_info()
            _el = time.perf_counter() - _t0
            self._round_time["filecache"] = self._round_time.get("filecache", 0.0) + _el
            self._heavy_last_ms["filecache"] = _el * 1000.0   # 择时门的"上次耗时"信号
            f = max(0, pre["system_cache"] - post["system_cache"]) if (pre and post) else 0
            rec = self._round_ops.setdefault("filecache", [0, 0, 0, 0, 0])
            rec[0] += 1
            rec[1] += f
            rec[2] = f
            rec[3] += 1 if ok else 0
            if pre:
                rec[4] = round(pre["system_cache"] / (1 << 20), 1)
            return ok, f
        _nm = getattr(fn, "__name__", "?")
        _t0 = time.perf_counter()
        pre = winapi.get_memory_status()
        if not fn():
            return False, 0
        post = winapi.get_memory_status()
        _el = time.perf_counter() - _t0
        self._round_time[_nm] = self._round_time.get(_nm, 0.0) + _el
        _hk = _HEAVY_TIME_KEY.get(_nm)
        if _hk:
            self._heavy_last_ms[_hk] = _el * 1000.0   # 择时门的"上次耗时"信号
        f = 0
        if pre and post:
            f = max(0, post["avail"] - pre["avail"])
            rec = self._round_ops.setdefault(_nm, [0, 0, 0])
            rec[0] += 1; rec[1] += f; rec[2] = f
        return True, f

    def optimize(self, snaps, learner, mode="normal", operations=None, aggressiveness=None, allow_layer3=True, lite=False, deadline=None, force_gate=False, internal_gap=False):
        """
        统一优化入口 —— 四模式行为矩阵与参数契约（2026-09-11 审查 F40 重写为与实现一致）

        mode 行为（各层按 operations 逐项授权执行；安全门全模式生效）：
            normal = 进程清理 + 按勾选映射的系统级清理（不含全量 WS 清扫）
            normal = 系统级（按勾选映射，无全量清扫）+ 进程清理 + 深度聚合（agg ≥ EFIS 门控）
            deep   = 同上 + 全量受保护 WS 清扫（使用率 ≥ DEEP_WSSWEEP_PCT_GATE 时）+ 深度聚合恒触发
            full   = 同上 + 无条件受保护全量清扫 + agg 强制 ≥0.8 + 进程回弹二轮
                     （2026-10-20 起默认永不轻量降级；仅 MEMWISE_FULL_LITE=1 保留旧
                      LITE_TOP_K/is_lite_round 对比路径）

        operations: 用户清理操作集合（clean_operations 白名单键）
            None = 内部全量调用（保留融合快路径，供内部/测试使用）
            []   = 六项与 combine 全部关闭 ⇒ 不执行任何系统操作、不做进程清理（勾选即授权）
        aggressiveness: 预计算的 PID 攻性（daemon 传入避免 PID 双重更新）
        allow_layer3: 高频路径（gap-fill）传 False —— 深度操作只在 harvest 执行
        lite: F1 轻量轮（仅 MEMWISE_FULL_LITE=1 对比路径会传入 True；默认/手动/紧急恒 False）
        注: standby 开关同时覆盖低优先与全量两级待机页回收（与 _layer1_ops 映射同口径）
        """
        # 整轮互斥（RLock 可重入）：手动优化（_opt_worker 持锁期间设 _manual_run）与守护周期
        # 串行执行——守护的 optimize 等待手动完成，杜绝 _manual_run 被守护轮误读/双份 trim 叠加
        with self._exec_lock:
            try:
                return self._optimize_locked(snaps, learner, mode, operations, aggressiveness, allow_layer3, lite, deadline, force_gate, internal_gap)
            finally:
                # P1-8：full 轮留痕同轮重复系统操作的“末次释放量”，供后续判定是否去重
                try:
                    if mode in ("full", "extreme") and self._round_ops:
                        from core.engine import _log_write as _lw
                        _parts = []
                        _code = {"_flush_volume_cache": "fv", "flush_volume_cache": "fv2",
                                 "clean_modified_pages": "cmp", "clear_registry_cache": "crc",
                                 "ws_sweep": "ws", "empty_standby": "sb",
                                 "filecache": "fc", "flush_modified_pages": "fmp",
                                 "purge_low_priority_standby": "pls", "combine_physical_memory": "cb"}
                        for k, v in sorted(self._round_ops.items()):
                            _s = "%s:%d,%.1f,%.1f,%.2f" % (
                                _code.get(k, k[:4]), v[0], v[1] / (1 << 20),
                                v[2] / (1 << 20), self._round_time.get(k, 0.0))
                            if len(v) >= 5:
                                _s += ",%d,%.1f" % (v[3], v[4] / (1 << 20))
                            _parts.append(_s)
                        _lw("诊断", "O|" + "|".join(_parts), raw=True)
                except Exception:
                    pass
                # 防手动口径泄漏（2026-10-25 原理审查）：_layer2_process 开头把 judger._manual_mode
                # 同步为 _manual_run，但手动轮结束后无人复位——守护 fast_retrim/紧急检测在下一轮
                # optimize 之前会以手动口径（跳过活动确认/锚点/回弹）放行。收尾统一归位 False。
                self.judger._manual_mode = False

    def _optimize_locked(self, snaps, learner, mode="normal", operations=None, aggressiveness=None, allow_layer3=True, lite=False, deadline=None, force_gate=False, internal_gap=False):
        """optimize 加锁后的主体：准备轮次上下文 → 按模式分派到 _run_*（C12，2026-11-06）。

        拆分只移动代码、不改语义；四模式调用顺序由回归 J24a–d 表征锁定。
        """
        # F1 轻量轮（每轮显式赋值，不做残留：手动/紧急/gap-fill 路径默认 False）
        self._lite = bool(lite)
        self._trim_partial = False   # P25：预算截断标记（结果 _partial 供引擎诊断断档判断）
        self._last_partial_drop = 0  # 本轮未提交候选数（D7 诊断）
        self._round_ops = {}         # P1-8：本轮系统操作次数/释放量（供“同轮去重”决策采集数据）
        self._round_time = {}        # 本轮各系统操作耗时（卡顿排查，2026-11-10）
        self._cycle_reasons = {}     # 本轮拦截原因（轮次入口重置，与模式无关；2026-11-20 审查 2.3）
        # 模式严格度同步：normal 标准 / deep 减半 / full 跳过时间等待守卫（极限=不等、立即清）
        self.judger._mode_guard = "full" if mode == "extreme" else (mode if mode in ("normal", "deep", "full") else "normal")
        # ERIS 按模式分桶取真值（2026-09-11）：必须是用户实际选择的模式——
        # 旧写法取 _mode_guard 会把模式折成 normal（严格度归一是给判定用的，不该污染模式标签）
        _prev_mode = getattr(self, "_last_mode", None)
        # 2026-11-25 审查 D5-L4.3：gap 段（高频轻量）不得改写"用户当前模式"——原实现恒传 normal
        # 覆盖 _last_mode，导致随后 harvest 以真实模式进入时重判重操作门并二次累加 defer。
        self._cur_mode = mode if mode in ("normal", "deep", "full", "extreme") else "normal"
        if not internal_gap:
            self._last_mode = self._cur_mode
        if _prev_mode != self._last_mode and not getattr(self, "_in_cycle", False):
            self._heavy_defer.clear()   # 切模式后旧的"连续跳过"计数不再有意义
        # 重操作放行：守护周期开头 begin_cycle() 已判定则整周期复用（gap/harvest 同源）；
        # 手动优化（守护未运行）或紧急 full 独立判定，不沿用别的模式/上一周期的结论。
        # 紧急 full 由 engine 在调用前后备份/恢复本字典，不污染本周期余下阶段。
        if force_gate or (not getattr(self, "_in_cycle", False)) or (mode in ("full", "extreme") and _prev_mode != mode):
            self._heavy_allow = {_k: self._decide_heavy(_k)
                                 for _k in _HEAVY_KINDS}
        mem_before_opt = winapi.get_memory_used_bytes()
        if aggressiveness is None:
            mem = winapi.get_memory_status()
            agg = self.judger.update_pressure(mem["pct"]) if mem else 0.5
        else:
            agg = aggressiveness
        # 开关语义（2026-09-11 审查 F1）：None = 内部调用（全量）；[] = 六项与 combine 全部关闭（什么都不做）。
        # combine 独立授权（2026-11-06 决策 A）：_ops_with_combine 在六项之外追加它，故"六项全空"不等于 []。
        # 旧实现用真值判断，使"全部取消"被折叠成"全量 8 项 + 进程清理照跑"——语义完全反转。
        # Extreme：强制全操作，忽略用户勾选（UI 全灰）；其余模式保持原开关语义
        if mode == "extreme":
            ops_filter = None
        else:
            ops_filter = set(operations) if operations is not None else None
        run_ws = ops_filter is None or "ws" in ops_filter
        # 每轮入口状态归零（2026-09-11 审查 F11）：未走 _layer2_process 的模式（ws 未勾选）
        # 会让 _fast_track 与 _last_layer2_results 保留上一轮数据 ⇒ gap 重清陈旧 PID、
        # Layer3 误过滤本轮该清的进程。
        self._fast_track = {}
        self._last_layer2_results = []
        # 管线上下文：层间传递执行状态（局部变量；self._pipeline_ctx 只写不读已删，2026-08-30）
        pipeline_ctx = {"layer2_trimmed": set()}
        # Helper to build result with net_freed tracking
        def _mk_result(l2, probe):
            r = {"mode": mode, "aggressiveness": agg, "layer2": l2, "probe": probe}
            mem_after = winapi.get_memory_used_bytes()
            r["net_freed"] = max(0, mem_before_opt - mem_after)
            r["_partial"] = bool(getattr(self, "_trim_partial", False))
            return r
        # P08：六项与 combine 全关 ⇒ 零动作（连自身 WS 也不清）；必须在 _mk_result 定义之后
        if ops_filter is not None and not ops_filter:
            return _mk_result([], [])
        # full：agg 强制 ≥0.8 并同步 judger（提前到分派前；结果与回弹二轮同口径）
        if mode in ("full", "extreme"):
            agg = max(agg, 0.8)
            self.judger.aggressiveness = max(self.judger.aggressiveness, agg)
        if mode == "normal":
            l2_results, probe_results = self._run_normal(snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx)
        elif mode == "deep":
            l2_results, probe_results = self._run_deep(snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx)
        elif mode == "full":
            l2_results, probe_results = self._run_full(snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx)
        elif mode == "extreme":
            l2_results, probe_results = self._run_full(snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx, extreme=True)
        else:
            l2_results, probe_results = self._run_fallback(snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx)
        return _mk_result(l2_results, probe_results)

    def _run_normal(self, snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx):
        """normal 模式主体：进程 trim + 按开关映射的系统级清理 + EFIS 门控深度聚合。"""
        # 完整进程 trim + 系统级清理（按用户开关映射；无文件缓存），游戏横扫
        l2_results, probe_results = self._layer2_process(snaps, learner, deadline=deadline) if run_ws else ([], [])
        pipeline_ctx["layer2_trimmed"] = {r[0].pid for r in l2_results if r[1]}
        if pipeline_ctx["layer2_trimmed"]:
            self._cycle_any_trim = True
        # full=False：normal 不做全量 WS 清扫（ws_sweep 仅 deep/full 启用）
        l1_ops = self._layer1_ops(ops_filter)
        if l1_ops is not None and not allow_layer3:
            # P06：gap-fill 默认只 registry；仅高压（紧急阈值/agg≥0.8）才追加 standby/modified。
            # 理由与 filecache/volume 相同——standby 也是文件缓存主体，
            # 每 8-20s 清一次会让缓存永远建不起来；高压时仍保留持续压制能力。
            _gap_ops = {"registry"}
            try:
                if self.judger._high_pressure():
                    _gap_ops |= {"standby", "standby_low", "modified"}
            except Exception:
                pass
            l1_ops = l1_ops & _gap_ops
        if l1_ops is not None:
            l1_ops = l1_ops - {"ws_sweep"}
        self._layer1_memreduct(full=False, game_mode=self.game_mode,
                               ops=l1_ops, clean_self=allow_layer3)
        # Layer3 门槛由 EFIS layer3_agg_gate 自适应控制（0.3 兜底仅测试/旧状态用；
        # 正常路径 judger.cfg["efis_params"] 恒由 efis.get_params() 提供，含 0.6）；
        # 高频 gap-fill 路径传 allow_layer3=False，深度操作只在 harvest 执行
        _l3_done = False
        if allow_layer3:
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
            # N2 与 N1 同源：判定用周期级裁剪标记（gap 已消化裁剪时 harvest 的 L2 常为空集，
            # 以 pipeline_ctx 判定会让 N2 只在收割真裁到进程时才触发——实测 14 个合格窗口仅 6 次）
            if (not _l3_done and getattr(self, "_cycle_any_trim", False)
                    and self._normal_tail_ok(deadline)):
                try:
                    _target = float(self.judger.cfg.get("efis_params", {}).get("target_usage", 60))
                except Exception:
                    _target = 45.0
                if _mp_l3 and (_target + 8.0) <= _mp_l3["pct"] < _em_l3 * 0.85:
                    self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
                    _l3_done = True
                    self._stats_inc("normal_l3_extra")
        if allow_layer3 and getattr(self, "_cycle_any_trim", False) and self._normal_tail_ok(deadline):
            self._normal_final_consolidation(ops_filter)
        return l2_results, probe_results

    def _normal_tail_ok(self, deadline=None):
        if self.game_mode or getattr(self, "_lite", False):
            return False
        try:
            if winapi.get_idle_seconds() < _HEAVY_IDLE_OTHER:
                return False
        except Exception:
            return False
        # 收割 deadline 在收割开始时通常只剩数秒，而 L2/L3 往往超出它；
        # 若以 deadline 为闸，实测 87 轮 normal 中 36 个合格停手窗口只有 6 次触发。
        # 尾段仅做 standby/modified（低于 1 秒），改为只看停手与游戏/轻量，不再看 deadline。
        return True

    def _normal_final_consolidation(self, ops_filter):
        """normal 轻收尾：停手期做一次 standby/modified 压实。

        两处关键点（2026-11-22 实测后定稿）：
        1) 收尾跑在收割末段，deadline 早已耗尽——不再以 deadline 降级或早退，
           否则合格窗口被系统性浪费（修复前 35 个合格窗口仅触发 11 次）；
        2) 周期门控是「周期开头」的判定，结尾可能已停手：此处按当前状态补判一次，
           复用 refresh_cycle_gate（只 False→True、不动 defer），补上真实覆盖缺口。
        """
        self.refresh_cycle_gate()
        ops = self._layer1_ops(ops_filter)
        use = set(ops or set()) & {"standby", "standby_low", "modified"}
        if not use:
            return
        self._layer1_memreduct(full=False, game_mode=False, ops=use, clean_self=False)
        self._stats_inc("normal_final_sweep")

    def _deep_tail_gate(self):
        """deep 尾段闸门：仅「用户停手 ≥5s + 非游戏 + 非轻量轮」。
        不再依赖收割 deadline——实测 310 轮里 idle≥5 有 78 次、deadline 却恒已耗尽，
        以 deadline 为闸会让该能力永不触发（2026-11-22 修订）。"""
        if self.game_mode or getattr(self, "_lite", False):
            return False
        try:
            return winapi.get_idle_seconds() >= _HEAVY_IDLE_OTHER
        except Exception:
            return False

    def _deep_final_consolidation(self, ops_filter):
        """deep 有界收尾：停手期按勾选做一次系统级压实。

        与 normal 同理：deadline 在收尾时通常已耗尽，不再据此降级；
        改为按当前停手状态补判周期门控（refresh_cycle_gate），避免 deep 尾段
        因「周期开头活跃」而空转——实测中位释放仅 9.6MB 即有此成分。"""
        self.refresh_cycle_gate()
        ops = self._layer1_ops(ops_filter)
        use = set(ops or set()) & {"standby", "standby_low", "modified"}
        if not use:
            return
        _fb = int(self.stats.get("freed_bytes", 0) or 0)
        self._layer1_memreduct(full=False, game_mode=False, ops=use, clean_self=False)
        _fa = int(self.stats.get("freed_bytes", 0) or 0)
        self._stats_inc("deep_final_sweep")
        if _fa > _fb:
            self._stats_inc("deep_final_freed", _fa - _fb)

    def _extreme_global_ws(self):
        """Extreme 专用全局 WS：harvest/gap/final 共用；统计独立于 ws_sweep。
        freed 用 used 差（与 T1 netMB 同口径），不用 avail 差：全局 WS 的页大量进入
        standby，avail 不会同步上升，旧口径会系统性低估。
        """
        _b = int(winapi.get_memory_used_bytes() or 0)
        _t0 = time.perf_counter()
        _ok = winapi.empty_all_working_sets()
        _el = (time.perf_counter() - _t0) * 1000.0
        _a = int(winapi.get_memory_used_bytes() or 0)
        _freed = max(0, _b - _a)
        self._stats_inc("ws_global_rounds")
        self._stats_inc("ws_global_ms", _el)
        if _ok and _freed:
            self._stats_inc("ws_global_freed", _freed)
            self._stats_inc("freed_bytes", _freed)
        self._round_time["ws_global"] = self._round_time.get("ws_global", 0.0) + _el / 1000.0
        self._round_ops["ws_global"] = [1, _freed, _freed]
        return _ok, _freed

    def _sweep_all_unprotected(self, snaps, mode="full"):
        """受保护感知的全量工作集清扫（替代全局 MemoryEmptyWorkingSets）。
        只清硬保护之外（含工作集硬上限生效中）、WS>1MB 的进程；denied/gone 不计失败；sweep 统计与 ws_trim 分离。"""
        never = set(self.judger.cfg.get("never", []) or [])
        game_pids = getattr(self.judger, "_game_pid_set", set()) if self.game_mode else set()
        skip = {"self": 0, "system": 0, "never": 0, "game": 0, "small": 0, "cap": 0}
        targets = []
        for s in snaps:
            if s.pid == os.getpid() or _is_self_process(s):
                skip["self"] += 1; continue
            if s.pid in game_pids:
                skip["game"] += 1; continue
            _n = str(getattr(s, "name", "") or "").lower()
            if _n in never:
                skip["never"] += 1; continue
            if _is_system_core(_n):
                skip["system"] += 1; continue
            if int(getattr(s, "ws", 0) or 0) <= (1 << 20):
                skip["small"] += 1; continue
            # 第八道门（2026-12-10 补）：硬上限生效中的进程不做全量 WS 清扫——清后回填即硬缺页，
            # EWS 只会自造抖动。fast_retrim/_trim_process/L3/回弹二轮已接线，唯独本主通道遗漏；
            # 无规则时 ws_cap_blocked 短路 False（快照 path 缺失亦 False）⇒ 未设规则用户零变化。
            if self.judger.ws_cap_blocked(getattr(s, "path", None)):
                skip["cap"] += 1; continue
            targets.append(s)
        for _k, _v in skip.items():
            self._stats_inc("ws_sweep_skip_" + _k, _v)
        self._stats_inc("ws_sweep_skipped", sum(skip.values()))
        if not targets:
            return
        _t0 = time.perf_counter()
        counts = {"ok": 0, "no_effect": 0, "unmeasured": 0, "denied": 0, "gone": 0, "failed": 0}
        freed_total = 0
        def _one(s):
            try:
                _ct = winapi.get_process_times(s.pid)
                if not _ct:
                    return ("unmeasured", 0)
                if (getattr(s, "create", 0) and _ct.get("create")
                        and _ct["create"] != getattr(s, "create", 0)):
                    return ("gone", 0)
                _pre = winapi.get_process_memory(s.pid)
                if not _pre:
                    return ("unmeasured", 0)
                _st = winapi.empty_ws_ex(s.pid)[0]
                if _st != "ok":
                    return (_st, 0)
                _post = winapi.get_process_memory(s.pid)
                if not _post:
                    return ("unmeasured", 0)
                _f = max(0, int(_pre.get("ws", 0) or 0) - int(_post.get("ws", 0) or 0))
                return (("ok" if _f > 0 else "no_effect"), _f)
            except Exception:
                return ("failed", 0)
        if self._sweep_executor is None:
            self._sweep_executor = concurrent.futures.ThreadPoolExecutor(
                max_workers=self._max_workers, thread_name_prefix="memwise-sweep")
        for _st, _f in self._sweep_executor.map(_one, targets):
                if _st in counts:
                    counts[_st] += 1
                else:
                    counts["failed"] += 1
                freed_total += int(_f or 0)
        _el = (time.perf_counter() - _t0) * 1000.0
        _freed = max(0, freed_total)
        self._stats_inc("ws_sweep_rounds")
        self._stats_inc("ws_sweep_attempted", len(targets))
        for _k in ("ok", "no_effect", "unmeasured", "denied", "gone", "failed"):
            self._stats_inc("ws_sweep_" + _k, counts[_k])
        self._stats_inc("ws_sweep_ms", _el)
        if _freed:
            self._stats_inc("ws_sweep_freed", _freed)
            self._stats_inc("freed_bytes", _freed)
        self._round_time["ws_sweep"] = self._round_time.get("ws_sweep", 0.0) + _el / 1000.0
        self._round_ops["ws_sweep"] = [1, _freed, _freed]

    def _run_deep(self, snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx):
        """deep 模式主体：normal 基础 + 受保护全量清扫（使用率门控）+ 强制深度聚合。"""
        # normal 基础 + 受保护全量清扫 + 强制 Layer3（文件缓存/各操作按用户开关）
        l2_results, probe_results = self._layer2_process(snaps, learner, deadline=deadline) if run_ws else ([], [])
        pipeline_ctx["layer2_trimmed"] = {r[0].pid for r in l2_results if r[1]}
        if pipeline_ctx["layer2_trimmed"]:
            self._cycle_any_trim = True
        l1_ops = self._layer1_ops(ops_filter)
        _do_sweep = (l1_ops is None or "ws_sweep" in l1_ops) and not self.game_mode
        if _do_sweep and not self._manual_run:
            _mp = winapi.get_memory_status()
            if _mp and _mp["pct"] < DEEP_WSSWEEP_PCT_GATE:
                _do_sweep = False
        if _do_sweep:
            self._sweep_all_unprotected(snaps, "deep")
        if l1_ops is not None:
            l1_ops = l1_ops - {"ws_sweep"}
        self._layer1_memreduct(full=True, game_mode=self.game_mode,
                               ops=l1_ops)
        self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
        # deep 专项（2026-11-22 定稿）：停手期系统收尾。
        # 回弹通道已删除——实测 18 轮仅 47MB、与 L2 重复且受同一系统目录 θ 守卫，
        # 收益是噪音级；价值全部来自这里的 standby 压实（每轮 200~300MB）。
        if self._deep_tail_gate():
            self._deep_final_consolidation(ops_filter)
        return l2_results, probe_results

    def _run_full(self, snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx, extreme=False):
        """full/extreme 主体：deep 基础 + 回弹二轮 + 强制深度聚合 + 系统压实/combine 收尾。

        extreme=True 时唯一差异：用全局 MemoryEmptyWorkingSets 取代受保护 sweep。
        """
        # deep 基础 + 进程回弹二轮 + 强制高 agg Layer3（各操作按用户开关）
        # full 极限模式：agg 强制 ≥0.8 并同步 judger——自动闭环前台门/活动确认/稳态豁免
        # （PID 默认参数高压峰值仅 0.38，达不到豁免阈值 0.8，稳态锁曾全局锁死压缩能力）
        agg = max(agg, FULL_AGG)
        self.judger.aggressiveness = max(self.judger.aggressiveness, agg)
        l2_results, probe_results = self._layer2_process(snaps, learner, deadline=deadline) if run_ws else ([], [])
        pipeline_ctx["layer2_trimmed"] = {r[0].pid for r in l2_results if r[1]}
        if pipeline_ctx["layer2_trimmed"]:
            self._cycle_any_trim = True
        l1_ops = self._layer1_ops(ops_filter)
        if extreme:
            self._extreme_global_ws()
        else:
            _do_sweep = (l1_ops is None or "ws_sweep" in l1_ops) and not self.game_mode
            if _do_sweep:
                self._sweep_all_unprotected(snaps, "full")
        if l1_ops is not None:
            l1_ops = l1_ops - {"ws_sweep"}
        self._layer1_memreduct(full=True, game_mode=(self.game_mode and not extreme),
                               ops=l1_ops)
        if self._lite:
            # F1 轻量轮：跳过 Layer3 深度整理（实测 churn 主源之一），原因计入日志
            self._cycle_reasons["轻量轮(跳过深度整理)"] = 1
        else:
            self._layer3_deep(snaps, learner, ops_filter, deadline=deadline)
        # 回弹二轮：对已修剪进程追加 WS 清空（与 Layer3 阶段 D 同款硬守卫——
        # 游戏 PID 树/系统核心/黑名单/自身/前台(低压力) 一律跳过：防御纵深，
        # 不依赖 Layer2 过滤的时序正确性，防未来逻辑变化致保护界限被破解）
        if pipeline_ctx["layer2_trimmed"] and not self._lite:
            _rb_hits = 0
            never = self.judger.cfg.get("never", []) or []
            game_pids = getattr(self.judger, '_game_pid_set', set()) if self.game_mode else set()
            _agg = agg  # 局部 agg（daemon 传参模式下 judger.aggressiveness 是上一轮旧值）
            _rb_list = []
            for s in snaps:
                if s.pid == os.getpid() or _is_self_process(s) or s.pid in game_pids:
                    continue
                name_l = s.name.lower()
                if _is_system_core(name_l) or name_l in never:
                    continue
                # 第八道门（绕行通道补齐 v2.2）：硬上限生效中的进程不做回弹二轮（2026-10-15 统一判定）
                if self.judger.ws_cap_blocked(getattr(s, "path", None)):
                    continue
                if getattr(s, 'fg', False) and _agg < 0.35:
                    continue  # 前台进程低压力不碰（与 can_trim 同规则）
                if s.pid in pipeline_ctx["layer2_trimmed"] and s.ws >= (10 << 20):
                    # 9.1（2026-11-24）：回弹二轮也是执行通道，必须走统一执行复检——
                    # full 下 execution_allowed 只查失败冷却后放行，仍保留"刚失败别急着重试"。
                    if not self.judger.execution_allowed(
                            s, check_io=False, check_anchor=False, check_rebound=False)[0]:
                        continue
                    _rb_list.append(s)
            # 5.1（2026-11-24）：预算固定时按 WS 降序（收益最大优先），
            # 避免快照顺序把高价值进程截断在 40 之外。
            _rb_list.sort(key=lambda x: x.ws, reverse=True)
            _rb_cand = min(len(_rb_list), 40)
            for s in _rb_list[:40]:
                try:
                    # 二轮释放量计入统计（2026-08-14 审查：原裸清不计，full 模式"释放"低估）
                    _pre = winapi.get_process_memory(s.pid)
                    if _pre and winapi.empty_ws(s.pid):
                        _post = winapi.get_process_memory(s.pid)
                        if _post:
                            _f = max(0, _pre["ws"] - _post["ws"])
                            with self._lock:
                                self.stats["freed_bytes"] += _f
                            _rb_hits += 1
                except Exception:
                    pass
            self._stats_inc("full_rebound_cand", _rb_cand)
            self._stats_inc("full_rebound_hits", _rb_hits)
        # full + 六区全开：所有 process 动作结束后再系统压实 + 可选 combine
        if allow_layer3:
            try:
                self._final_consolidation(ops_filter)
            except Exception:
                pass  # 收尾失败不得中断已完成的清理/统计
        return l2_results, probe_results

    def _run_fallback(self, snaps, learner, ops_filter, agg, run_ws, allow_layer3, deadline, pipeline_ctx):
        """未知模式防御：回退 normal 语义（保持历史行为，不做全量 layer1）。"""
        # 未知模式防御：回退 normal 语义（原 else 无参全量 layer1 过激且名不副实）
        l2_results, probe_results = self._layer2_process(snaps, learner, deadline=deadline) if run_ws else ([], [])
        self._layer1_memreduct(full=False, game_mode=self.game_mode,
                               ops=self._layer1_ops(ops_filter))
        return l2_results, probe_results



    # ── 统计 ──

    def summary(self):
        s = self.stats.copy()
        s["freed_mb"] = round(s["freed_bytes"] / (1 << 20), 1)
        return s
