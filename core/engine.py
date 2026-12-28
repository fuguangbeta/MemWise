"""
MemWise 无 UI 引擎 —— 守护循环 / ERIS / 轮次数据 / 事件队列 / 看门狗
与展示层（tkinter GUI）解耦：GUI 只消费 events 与数据快照。
本文件为纯搬移（原 memwise_gui.py 内逻辑逐行迁移，不改行为），仅一处设计变更：
ERIS 计算时机从"图表渲染时"改为"轮次数据产生时"（消除渲染时序耦合，见 _push_round）。
"""

import os, sys, time, threading, queue, concurrent.futures, datetime, atexit, ctypes, subprocess, copy
from collections import deque
from core.config import CLEAN_MODES
from core.pressure import TargetController
from core.lanes import Lane, WindowLedger
from core.modes import get_policy
from core import ops as system_ops

# ── 数据/资源路径（与原 GUI 同规则：exe 旁；dist 目录特判上移）──
# 进程级副作用（DPI 感知 + 目录预建）改为显式调用 init_runtime()（2026-09-11 审查 F38）：
# 原先在 import 时执行 ⇒ 任何 `import core.engine`（例如 CLI 只想取守护互斥名/常量）都会
# 设置进程 DPI 并创建目录，使"库导入"变成有副作用的初始化。现在由入口显式触发。
def _sweep_probes(d):
    """清理历史可写性探针（2026-10-15 发布后补修）。

    探针名固定为 .write_test_<pid>；删除时若被杀软 / 搜索索引器短暂占用就会残留在数据目录
    （实测本机曾遗留 3 个）。模式锚定，只删本程序自己的探针名，不碰其它文件。
    """
    try:
        for n in os.listdir(d):
            if n.startswith(".write_test_") and n[12:].isdigit():
                try:
                    os.remove(os.path.join(d, n))
                except Exception:
                    pass
    except Exception:
        pass


def _check_writable():
    """数据/配置目录可写性哨兵（2026-10-15 新增；同日发布后修正判定口径）。

    实测背景：把 exe 放进只读目录（例如 Program Files）时 learner.save 返回 False、
    _config.save 只写 stderr（打包 windowed 下是 devnull）、目录创建与看门狗全部静默——
    用户看到「程序能用」，而学习数据 / 配置 / 日志 / 崩溃恢复全部失效且毫无提示。
    启动时做一次真实写入；失败经崩溃通道留痕并返回 False，由入口提示用户。

    ⛔ 判定口径：**能创建文件即视为可写**——删除探针只是收尾，其失败**不得**影响结论。
    原实现把 os.remove 的异常也算作失败：杀软 / 索引器短暂占用刚创建的探针时（Windows 上是
    ERROR_SHARING_VIOLATION），就会对用户**误弹**「程序所在目录不可写」——而同一进程此刻
    正把日志正常写在同一目录里（自相矛盾）。2026-10-15 实测：用户弹出该窗时 data/ 里遗留了
    3 个 .write_test_<pid>，而 ACL（Authenticated Users 可写）、提权状态、日志写入全部正常。

    另：文件名带 pid，避免「多进程同时启动」（提权重启的双进程）互相争抢；
    失败重试一次以吸收瞬时的创建失败；每次探测前顺手清理历史残留探针。
    """
    last_err = None
    for _attempt in (1, 2):
        try:
            for d in (os.path.join(base, "data"), os.path.join(base, "config")):
                os.makedirs(d, exist_ok=True)
                _sweep_probes(d)
                p = os.path.join(d, ".write_test_%d" % os.getpid())
                with open(p, "w", encoding="utf-8") as f:
                    f.write("ok")
                try:
                    os.remove(p)
                except Exception:
                    pass                  # 收尾失败（杀软占用）≠ 目录不可写
            return True
        except Exception as _e:
            last_err = _e
            if _attempt == 1:
                time.sleep(0.25)
    try:
        _event_log("数据目录不可写（配置与学习数据无法保存）：%r" % (last_err,))
    except Exception:
        pass
    return False


_CLI_MODE_OVERRIDE = None  # D2-L1.1：CLI --mode 的运行时覆盖（不改 CFG、不被 EFIS 调参写回）


def set_cli_mode_override(mode=None):
    global _CLI_MODE_OVERRIDE
    _CLI_MODE_OVERRIDE = mode if mode in CLEAN_MODES else None


def sweep_stale_mei_dirs(temp_dir=None, max_dirs=200, min_age_hours=24 * 7, count_bytes=True):
    """清扫 PyInstaller onefile 的解包残留目录（形如 _MEI<数字>）。

    背景：每次启动都会在 %TEMP% 解包一个 _MEI 目录，正常退出由引导器删除；
    **强制结束/崩溃会留下**（本机 2026-12-06 实测：770 个目录 / 389.6 MB，最老可追到 8 月）。

    安全约束（缺一不可）：
    1. 只处理 `%TEMP%` 下名字匹配 `_MEI` + 纯数字的**目录**，其它一概不碰；
    2. 只处理 mtime 早于 min_age_hours 的（默认 7 天）；
    3. **先做改名存活测试**：改名失败 ⇒ 仍有进程占用（正在运行的应用），跳过；
    4. 每次最多 max_dirs 个，由调用方放进 daemon 线程，不阻塞启动。
       （2026-12-15 D6-L3.1：默认 20→200；实测积压 770 个按 20/启动需约 39 次启动，
       200/启动约 4 次；仍由后台 daemon 执行、不改安全校验与年龄门槛。）
    返回 (已删个数, 跳过个数, 释放字节)。"""
    import re as _re, shutil as _sh, glob as _glob, time as _time
    base = temp_dir or os.environ.get("TEMP") or os.environ.get("TMP")
    if not base or not os.path.isdir(base):
        return 0, 0, 0
    # 2026-12-17（第5段 D6-L2.1）：覆盖改名存活测试失败后遗留的 _MEI<pid>.del.<pid> 目录。
    pat = _re.compile(r"^_MEI\d+(?:\.del\.\d+)?$")
    cutoff = _time.time() - max(1, int(min_age_hours)) * 3600
    removed = skipped = freed = 0
    _cands = _glob.glob(os.path.join(base, "_MEI*"))
    try:
        _cands.sort(key=os.path.getmtime)  # D6-L1.1：按年龄先到先清，避免新鲜项占满前 10×max_dirs 截断
    except Exception:
        pass
    for _d in _cands[:max_dirs * 10]:
        if removed >= max_dirs:
            break
        try:
            if not os.path.isdir(_d) or not pat.match(os.path.basename(_d)):
                continue
            if os.path.getmtime(_d) >= cutoff:
                continue
        except Exception:
            continue
        _tmp = _d + ".del.%d" % os.getpid()
        try:
            os.rename(_d, _tmp)      # 存活测试：用中的目录会被系统拒绝（共享冲突）
        except Exception:
            skipped += 1             # 正在运行的应用，原样保留
            continue
        try:
            # 2026-12-10：启动清扫不消费字节数（daemon 线程丢弃返回值），全树 getsize 纯属白付 IO；
            # 默认保留统计供测试/诊断，生产调用传 count_bytes=False。
            _sz = 0
            if count_bytes:
                for _root, _dirs, _files in os.walk(_tmp):
                    for _f in _files:
                        try:
                            _sz += os.path.getsize(os.path.join(_root, _f))
                        except Exception:
                            pass
            _sh.rmtree(_tmp, ignore_errors=True)
            removed += 1
            freed += _sz
        except Exception:
            try:
                os.rename(_tmp, _d)  # 删除失败则还原名字
            except Exception:
                pass
            skipped += 1
    return removed, skipped, freed


def init_runtime():
    """进程级初始化：DPI 感知 + 数据/配置目录预建 + 旧根目录数据一次性迁移 + 可写性哨兵。
    必须在任何状态文件读写之前调用（GUI __init__ 首行 / CLI main 首段）；幂等。
    返回 True = 目录可写；False = 不可写（入口据此提示，见 _check_writable）。"""
    try:
        # P36：shcore 按绝对路径加载，防便携目录 DLL 劫持
        _sys32 = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
        _shcore = ctypes.WinDLL(os.path.join(_sys32, "shcore.dll"))
        _shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        _shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        _hr = _shcore.SetProcessDpiAwareness(2)
        # 2026-12-17（第5段 D11-L5.1）：已由清单/宿主设置过 DPI 感知会返回 E_ACCESSDENIED，
        # 属预期；其他失败才回退 SetProcessDPIAware。
        if _hr != 0 and (_hr & 0xFFFFFFFF) != 0x80070005:
            raise RuntimeError("SetProcessDpiAwareness hr=%#x" % (_hr & 0xFFFFFFFF))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    _migrate_runtime_data()
    _migrate_state_location()   # 3.1：旧分叉位置 → <base>/data（失败自动回退旧目录）
    _quarantine_corrupt_state_files()   # 2026-12-15（D3-L4.3）：损坏状态先改名保留并告警
    _cleanup_stale_tmp()
    # onefile 解包残留清扫（2026-12-06）：daemon 线程，不阻塞启动；只删「改名测试通过」的 7 天以上目录
    try:
        threading.Thread(target=lambda: sweep_stale_mei_dirs(count_bytes=False), daemon=True).start()
    except Exception:
        pass
    # 2026-11-25 审查 D6-L4.1：上次清理若在"钳制全系统文件缓存上限"期间被杀，这里补救
    try:
        _fc_hit, _fc_ok = winapi.fix_file_cache_clamp_on_startup()
        if _fc_hit:
            _event_log("系统文件缓存上限残留已" + ("恢复" if _fc_ok else "发现但恢复失败"))
    except Exception:
        pass
    # P18：上次导入若在四文件落位途中中断，先恢复再继续（有 journal 才动作）
    try:
        from core import backup as _bk
        _rec_msg = _bk.recover_pending()
        if _rec_msg:
            _event_log(_rec_msg)
            # 恢复可能改写了 config.yaml：本进程已加载的 CFG 同步刷新（GUI 共享同一 dict）
            try:
                _fresh = _load_cfg()
                CFG.clear()
                CFG.update(_fresh)
            except Exception:
                pass
    except Exception:
        pass
    return _check_writable()


def _quarantine_corrupt_state_files():
    """2026-12-15（D3-L4.3）：加载前检查状态 JSON；损坏则改名保留并写入事件通道，
    防止“静默丢学习成果/校准/平滑窗”。仅处理解析失败，不碰版本/结构合法文件。"""
    try:
        import json as _json
        _dir = _runtime_data_dir()
        from core.config import MIGRATE_STATE_FILES as _qnames
    except Exception:
        return
    for _name in _qnames:
        if not _name.endswith(".json"):
            continue
        _p = os.path.join(_dir, _name)
        if not os.path.isfile(_p):
            continue
        try:
            with open(_p, "r", encoding="utf-8") as _f:
                _obj = _json.load(_f)
            if not isinstance(_obj, dict):
                raise ValueError("顶层不是对象")
        except Exception:
            try:
                _bak = "%s.corrupt.%s" % (_p, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
                if os.path.exists(_bak):
                    _bak += ".%d" % os.getpid()
                os.replace(_p, _bak)
                _event_log("状态文件损坏，已改名保留：%s" % os.path.basename(_bak))
            except Exception:
                _event_log("状态文件损坏且无法改名保留：%s" % _name)


def _cleanup_stale_tmp():
    """清掉数据/配置目录里中断的原子写残留（*.tmp 与旧版命名的 *.import-tmp）——
    2026-09-26 实测发现 `data/memwise_state.json.<pid>.tmp` 0 字节残留（写盘中断）。
    只删**超过 10 分钟**的残留（活跃进程自己的临时文件不可能这么久），逐个记诊断。"""
    try:
        import glob as _glob, time as _time
        # data/ 是状态文件原子写的落点；config/ 是导入配置包 tmp 的落点；
        # *.import-tmp 是旧版命名在升级用户机器上的残留——三者同属一份清理契约
        # 下载分段残留（2026-12-10）：update.download 在 %TEMP% 落 MemWise_<ver>.exe.pN/.part，
        # 进程被杀则永不清理（此前启动清扫只覆盖 base/data 与 config）。
        _tmpdir = os.environ.get("TEMP") or os.environ.get("TMP") or ""
        _dl = []
        if _tmpdir and os.path.isdir(_tmpdir):
            _dl = (_glob.glob(os.path.join(_tmpdir, "MemWise_*.exe.p[0-9]*"))
                   # 2026-12-15（D6-L1.1）：实际分段文件是 .exe.part.p0/.p1/.p2
                   + _glob.glob(os.path.join(_tmpdir, "MemWise_*.exe.part.p[0-9]*"))
                   + _glob.glob(os.path.join(_tmpdir, "MemWise_*.exe.part")))
        # 2026-12-15（D3-L4.1）：清理跟随真实运行时目录（迁移失败回退时也不落错处）；
        # 同时保留 base 指向的目录（测试/多 base 形态）——两处都是本程序约定目录。
        _dirs = []
        for _d in (_runtime_data_dir(), os.path.join(base, "data")):
            if _d and _d not in _dirs:
                _dirs.append(_d)
        _scan = []
        for _d in _dirs:
            for _pat in ("*.tmp", "*.import-tmp", "*.importing", "*.del.*"):
                _scan += _glob.glob(os.path.join(_d, _pat))
                _scan += _glob.glob(os.path.join(os.path.dirname(_d), "config", _pat))
        for f in dict.fromkeys(_scan + _dl):
            try:
                if _time.time() - os.path.getmtime(f) > 600:
                    os.remove(f)
                    _diag_log("清理中断写入残留: %s" % os.path.basename(f))
            except Exception:
                pass
    except Exception:
        pass

from core.config import resolve_base as _resolve_base   # 路径规则单一来源（见 config.resolve_base）
base = _resolve_base()
if base not in sys.path:
    sys.path.insert(0, base)

# ═══ 看门狗（进程级，UI 无关）：崩溃自动重启 + 守护状态记录 ═══
# 2026-12-10：看门狗自检的「检查-拉起」必须串行（GUI 与守护线程都会调用；
# 并发时两边都读到 wd_pid 已死 ⇒ 拉起两个看门狗、互相覆盖 wd_pid）。进程内锁足够——
# 跨进程只有单实例主程序。
_WD_CHECK_LOCK = threading.Lock()

DAEMON_MUTEX_NAME = "Global\\MemWise_Daemon"
SINGLE_MUTEX_NAME = "Global\\MemWise_SingleInstance"   # 单实例互斥（GUI 与看门狗共用）  # 守护本体互斥（2026-09-06 审查 F3：
# 防 CLI daemon 与 GUI 守护并发——双进程同时写同一状态文件，进程内锁不跨进程会交错
# 损坏画像唯一副本；GUI 查看与手动优化不受影响，mutex 仅在守护运行期间持有）


def _runtime_data_dir():
    """运行时数据目录（1.4）：状态路径的目录是唯一真源——迁移失败回退旧目录时，
    看门狗/日志必须跟随，不能一半旧一半新。"""
    try:
        from core.config import get_state_path as _gsp
        return os.path.dirname(_gsp())
    except Exception:
        return os.path.join(base, "data")


def _watchdog_path():
    """看门狗状态文件路径：运行时数据统一在 data/ 目录（base/data，dist 部署时在项目根 data/；
    主进程与 watchdog 子进程同 exe → 同路径）"""
    return os.path.join(_runtime_data_dir(), "watchdog.json")


def _clean_env():
    """P14：过滤 PyInstaller bootloader 的 _MEI*/_PYI* 环境变量。
    子进程继承会让新实例误用旧解包目录（历史上已由 restart_application 修复，
    看门狗/提权重启此前漏了同一过滤）。"""
    return {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}


def _migrate_runtime_data():
    """启动即预建数据/配置目录（新机器冷启动自动建目录）+ 一次性迁移旧根目录运行时数据 → data/。
    目录规划：config/ 配置、data/ 运行时数据（state×3/watchdog/日志）、core/ 引擎、scripts/ 工具"""
    try:
        os.makedirs(os.path.join(base, "data"), exist_ok=True)
        os.makedirs(os.path.join(base, "config"), exist_ok=True)
        # 配置包目录（2026-09-06 任务3）：导出/自动备份/待导入三合一，启动即预建
        # （曾另建空壳 data/import/——全仓零消费方，导入只扫 import_export，2026-09-10 移除）
        os.makedirs(os.path.join(base, "data", "import_export"), exist_ok=True)
        from core.config import RUNTIME_MIGRATE_FILES as _runtime_files
        for name in _runtime_files:
            src = os.path.join(base, name)
            dst = os.path.join(base, "data", name)
            if os.path.isfile(src) and not os.path.isfile(dst):
                # 2026-12-17（第5段 D6-L4.1）：单文件失败只跳过该文件并留痕，不中止整批。
                try:
                    os.replace(src, dst)
                except Exception as _e:
                    try:
                        _event_log("运行时文件迁移失败（跳过 %s）：%r" % (name, _e))
                    except Exception:
                        pass
    except Exception:
        pass


def _legacy_state_base():
    """旧 get_state_path 规则（仅用于分叉检测）：frozen 时目录名为 dist 即上移，源码态项目根。"""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        return os.path.dirname(exe_dir) if os.path.basename(exe_dir).lower() == "dist" else exe_dir
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# 2026-12-15（D3-L2.2）：与 config 唯一清单同源
from core.config import MIGRATE_STATE_FILES as _STATE_MIGRATE_NAMES
from core.config import RUNTIME_MIGRATE_FILES as _RUNTIME_MIGRATE_NAMES  # D3-L2.1：日志/watchdog 也随分叉迁移


def _migrate_state_location():
    """把旧分叉位置（<父级>/data）的状态类数据一次性搬到 <base>/data（修复 3.1）。

    只移动、不复制（复制会让 reset_factory 删除新文件后被旧副本“复活”）；
    目标已有同名文件时保留目标、源留原地（不覆盖、不删除）。
    任一移动失败 → 逆序回滚已移动项，并把本次进程回退到旧目录（config.set_state_base），
    保证“新路径空、旧数据没人读”的情况不会发生。幂等：目标齐全时无动作。"""
    old_base = None
    try:
        old_base = _legacy_state_base()
        if os.path.normcase(os.path.abspath(old_base)) == os.path.normcase(os.path.abspath(base)):
            return True
        old_dir = os.path.join(old_base, "data")
        new_dir = os.path.join(base, "data")
        if not os.path.isdir(old_dir):
            return True
        names = [n for n in dict.fromkeys(list(_STATE_MIGRATE_NAMES) + list(_RUNTIME_MIGRATE_NAMES)) if os.path.isfile(os.path.join(old_dir, n))]  # D3-L2.1
        old_pkg = os.path.join(old_dir, "import_export")
        if not names and not os.path.isdir(old_pkg):
            return True
        os.makedirs(new_dir, exist_ok=True)
        moved = []
        try:
            for n in names:
                src, dst = os.path.join(old_dir, n), os.path.join(new_dir, n)
                if os.path.exists(dst):
                    continue
                os.replace(src, dst)
                moved.append((src, dst))
            new_pkg = os.path.join(new_dir, "import_export")
            if os.path.isdir(old_pkg):
                if not os.path.exists(new_pkg):
                    os.replace(old_pkg, new_pkg)
                    moved.append((old_pkg, new_pkg))
                else:
                    for fn in os.listdir(old_pkg):
                        src, dst = os.path.join(old_pkg, fn), os.path.join(new_pkg, fn)
                        if os.path.isfile(src) and not os.path.exists(dst):
                            os.replace(src, dst)
                            moved.append((src, dst))
        except Exception:
            for src, dst in reversed(moved):
                try:
                    if os.path.exists(dst) and not os.path.exists(src):
                        os.replace(dst, src)
                except Exception:
                    pass
            try:
                from core.config import set_state_base as _ssb
                _ssb(old_base)
            except Exception:
                pass
            try:
                _event_log("数据目录迁移失败，本次回退旧目录：%s" % old_dir)
            except Exception:
                pass
            return False
        if moved:
            try:
                _diag_log("数据目录迁移: %d 项 → %s" % (len(moved), new_dir))
            except Exception:
                pass
        return True
    except Exception as _e:
        # 2026-12-17（第5段 D3-L4.3）：外层异常也不静默；能回退旧 base 就回退并留痕。
        try:
            if old_base:
                from core.config import set_state_base as _ssb
                _ssb(old_base)
            _event_log("数据目录迁移外层异常，已回退旧目录：%r" % (_e,))
        except Exception:
            pass
        return False


if "--watchdog" in sys.argv and os.environ.get("MEMWISE_WATCHDOG") == "1":
    wd_path = _watchdog_path()
    _ = __name__  # noqa
    def _watchdog_loop():
        import json
        exe = sys.executable
        crash_history = []  # [(timestamp, ...)]
        while True:
            time.sleep(5)
            # 系统正在关机？立即退出，不做任何重启尝试
            if ctypes.windll.user32.GetSystemMetrics(0x2000):  # SM_SHUTTINGDOWN
                break
            if not os.path.exists(wd_path):
                break
            try:
                with open(wd_path, "r", encoding="utf-8") as f:
                    d = json.load(f)
            except Exception:
                continue
            pid = d.get("pid", 0)
            if pid <= 0:
                continue
            # 检查父进程是否存活（OpenProcess 失败=进程对象已销毁=已死，走重启路径）
            h = ctypes.windll.kernel32.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
            if not h:
                alive = False
            else:
                alive = ctypes.windll.kernel32.WaitForSingleObject(h, 0) != 0  # WAIT_OBJECT_0=0
                ctypes.windll.kernel32.CloseHandle(h)
            if alive:
                continue
            # 父进程已死 → 检查崩溃计数
            now = time.time()
            crash_history = [t for t in crash_history if now - t < 180]
            crash_history.append(now)
            if len(crash_history) >= 3:
                try: os.remove(wd_path)
                except Exception: pass
                break
            # 重启前再次确认文件仍在（防止 wndproc 在检测死亡和重启之间删除）
            if not os.path.exists(wd_path):
                break
            # 重启前确认没有别的 GUI 实例在跑（2026-11-23 加固）：
            # 安装/更新脚本先 taskkill 再 Start-Process 时，旧看门狗可能与本机新实例竞态，
            # 双方各拉一个 GUI ⇒ 两套守护并行、T1 出现两套时间线、净释放一侧恒 0（实测）。
            try:
                _mx_probe = ctypes.windll.kernel32.CreateMutexW(None, False, SINGLE_MUTEX_NAME)
                _mx_err = ctypes.windll.kernel32.GetLastError()
                if _mx_probe:
                    ctypes.windll.kernel32.CloseHandle(_mx_probe)
                if _mx_err in (0xB7, 5):
                    break   # 已有实例持有单实例互斥 ⇒ 放弃重启，避免双守护
            except Exception:
                pass
            # 重启
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= 0x00000001  # STARTF_USESHOWWINDOW
                si.wShowWindow = 0        # SW_HIDE
                # DETACHED_PROCESS + 错误重定向：抑制关机时的 C 层错误弹窗
                if getattr(sys, "frozen", False):
                    _cmd = [exe, "--restored"]
                else:
                    # 非 frozen 必须指向 GUI 入口（engine.py 无主流程，重启即退=崩溃恢复失效）
                    _cmd = [exe, os.path.join(base, "memwise_gui.py"), "--restored"]
                if d.get("minimized"):
                    _cmd.append("--minimized")   # P33：崩溃恢复保留自启最小化形态
                p = subprocess.Popen(_cmd,
                    startupinfo=si, creationflags=0x08000008,  # CREATE_NO_WINDOW | DETACHED_PROCESS
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_clean_env())
                # 更新 watchdog.json 为新 PID（保留崩溃前的守护状态，供恢复分支判断）；tmp+replace 原子写，与主进程协议一致
                # tmp 附加进程号（2026-09-06 审查 F3）：主进程 _update_watchdog_daemon 与
                # 看门狗子进程可能并发更新此文件，各写各的 tmp 防交错损坏
                _wd_tmp = f"{wd_path}.{os.getpid()}.tmp"
                with open(_wd_tmp, "w", encoding="utf-8") as f:
                    json.dump({"pid": p.pid, "wd_pid": os.getpid(), "ts": now, "crash_count": len(crash_history),
                               "daemon": d.get("daemon", False),
                               "minimized": bool(d.get("minimized", False))}, f)
                os.replace(_wd_tmp, wd_path)
            except Exception:
                continue
    _watchdog_loop()
    sys.exit(0)


def _spawn_watchdog(daemon_flag=False):
    """启动看门狗子进程 — 监控主程序崩溃并自动重启（UI 无关；daemon_flag 为当前守护状态）"""
    wd_path = None
    _proc = None
    try:
        wd_path = _watchdog_path()
        import json
        # 原子写（2026-10-15 统一）：与 _update_watchdog_daemon、看门狗子进程同款 tmp+replace，
        # 防主进程与看门狗子进程并发写同一文件时交错损坏（原先此处是直接 open(w)）。
        _wd_tmp = f"{wd_path}.{os.getpid()}.tmp"
        with open(_wd_tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "ts": time.time(), "crash_count": 0,
                       "daemon": daemon_flag, "minimized": "--minimized" in sys.argv}, f)
        os.replace(_wd_tmp, wd_path)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= 0x00000001  # STARTF_USESHOWWINDOW
        si.wShowWindow = 0        # SW_HIDE
        if getattr(sys, "frozen", False):
            _cmd = [sys.executable, "--watchdog"]
        else:
            _cmd = [sys.executable, os.path.abspath(__file__), "--watchdog"]
        _wd_env = _clean_env()
        _wd_env["MEMWISE_WATCHDOG"] = "1"
        _proc = subprocess.Popen(_cmd,
            startupinfo=si, creationflags=0x08000000, env=_wd_env)  # CREATE_NO_WINDOW
        # 记录看门狗自身 pid（2026-11-06）：旧实现只写主程序 pid，无法自检“看门狗到底活没活”。
        # 写失败不影响看门狗运行，只是下次自检会再拉一个——为避免误判，这里失败也不抛。
        try:
            with open(_wd_tmp, "w", encoding="utf-8") as f:
                json.dump({"pid": os.getpid(), "wd_pid": _proc.pid, "ts": time.time(),
                           "crash_count": 0, "daemon": daemon_flag,
                           "minimized": "--minimized" in sys.argv}, f)
            os.replace(_wd_tmp, wd_path)
        except Exception:
            pass
        try:
            _event_log("看门狗已拉起 wd_pid=%d" % int(_proc.pid))
        except Exception:
            pass
        return True
    except Exception as _e:
        try:
            _event_log("看门狗拉起异常：%r" % (_e,))
        except Exception:
            pass
        # 2026-12-17（第5段 D5-L4.2）：Popen 失败时清掉“只写 pid、无 wd_pid”的中间态，
        # 否则下一次 ensure_watchdog 会把它当旧格式判 ok，本次会话不再重试。
        if _proc is None and wd_path:
            try:
                if os.path.isfile(wd_path):
                    with open(wd_path, "r", encoding="utf-8") as _f:
                        _d = json.load(_f) or {}
                    if not _d.get("wd_pid") and int(_d.get("pid", 0) or 0) == os.getpid():
                        os.remove(wd_path)
            except Exception:
                pass
        return False


def _update_watchdog_daemon(flag):
    """同步 watchdog.json 的守护标志（守护启动/停止时更新，崩溃恢复据此判断）。
    os.replace 偶发被杀软瞬时锁文件：重试 3 次，仍失败则清理 tmp 放弃（不影响主功能）"""
    try:
        import json
        p = _watchdog_path()
        if not os.path.isfile(p):
            return
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        d["daemon"] = flag
        # tmp 附加进程号（2026-09-06 审查 F3）：与看门狗子进程的写入互不交错
        tmp = f"{p}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        for _ in range(3):
            try:
                os.replace(tmp, p)
                return
            except OSError:
                time.sleep(0.2)
        try:
            os.remove(tmp)
        except Exception:
            pass
    except Exception:
        pass


def read_watchdog_daemon():
    """读 watchdog.json 的守护标志（崩溃恢复判断）"""
    try:
        import json
        with open(_watchdog_path(), "r", encoding="utf-8") as f:
            return bool(json.load(f).get("daemon", False))
    except Exception:
        return False


def remove_watchdog():
    """正常退出时删除 watchdog.json（通知看门狗停止监视）"""
    try:
        p = _watchdog_path()
        if os.path.exists(p):
            os.remove(p)
    except Exception:
        pass


from core import winapi
from core.i18n import set_language, tr  # 界面语言（tr 多数由各算法模块独立导入，引擎自用同为 tr）
from core.config import load as _load_cfg
from core.config import get_state_path
import core.config as _config
from core.learner import _is_self_path
from core.judger import PareJudger as _JudgerCls  # 仅用于静态守卫方法（_is_cap_protected）

# ── 统一运行日志：单一时间线、线程安全、2MB×2 轮转 ──
# 记录运行期间全部有价值信息（生命周期/清理/决策/调参/配置/异常/系统/诊断）
# 看门狗（--watchdog）为独立进程，不混入主程序日志
_LOG_LOCK = threading.Lock()
_LOG_FD = None
_LOG_DIR = None
_LOG_MAX = 2 * 1024 * 1024  # 2MB/份
# frozen windowed（console=False）下 sys.stderr 为 None，print(file=_ERR) 自身抛 AttributeError
# （曾致 _opt_worker 异常路径崩溃、opt_done 不入队、优化按钮永久禁用）——统一兜底到 devnull
_ERR = sys.stderr or open(os.devnull, "w", encoding="utf-8")

# 常驻崩溃现场 fd（_install_crash_sink 接管；None=未安装，统一日志兜底 faulthandler）
_CRASH_FD = None
# 2026-12-15（D14-L2.1）：init_runtime 早于 _install_crash_sink，期间的迁移/恢复告警
# 先入此缓冲，待崩溃通道建立后回放，避免最需要诊断的启动失败场景零留痕。
_EARLY_EVENTS = []

# atexit 一次性注册标志（2026-09-11 审查 F27）：日志开关反复"关→开"时原先每次都注册一个
# 退出钩子（实测 1→2→3→4 累积）；同一幂等函数多注册无功能害处但属无界累积，故只注册一次
_ATEXIT_REGISTERED = False


def _log_ts():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _migrate_old_logs(path):
    """首启迁移：旧崩溃日志并入统一日志（幂等；含 2MB 轮转出的 .1）。

    2026-12-17（第5段 D14-L2.1）：原先只看 memwise_crash.log，崩溃日志轮转到 .1 后不再被并入、
    且下次轮转会被删；现在按 .1 → 当前 顺序处理，各自带 .imported 进度标记。"""
    for _p in (os.path.join(_LOG_DIR, "memwise_crash.log.1"),
               os.path.join(_LOG_DIR, "memwise_crash.log")):
        try:
            if not (os.path.exists(_p) and os.path.getsize(_p) > 0):
                continue
            with open(_p, "r", encoding="utf-8", errors="ignore") as f:
                data = f.read()
            if not data.strip():
                continue
            m = _p + ".imported"
            done = ""
            try:
                if os.path.exists(m):
                    with open(m, "r", encoding="utf-8", errors="ignore") as f:
                        done = f.read()
            except Exception:
                done = ""
            delta = data if (not done or len(data) < len(done)) else data[len(done):]
            if delta.strip():
                with open(path, "a", encoding="utf-8") as f:
                    f.write("\n──── 迁移自 %s ────\n%s\n" % (os.path.basename(_p), delta.rstrip()))
            try:
                if done != data:
                    with open(m, "w", encoding="utf-8") as f:
                        f.write(data)
                    if os.path.exists(_p):
                        os.replace(_p, m)
            except Exception:
                pass
        except Exception:
            continue


_LOG_ROTATE_FAIL_UNTIL = 0.0  # D6-L4.1：轮转失败后退避，防每条日志重试轮转


def _log_rotate():
    """锁内调用：memwise.log → memwise.log.1（删除最旧），重开 fd 并重绑 faulthandler"""
    global _LOG_FD, _LOG_ROTATE_FAIL_UNTIL
    p0 = os.path.join(_LOG_DIR, "memwise.log")
    p1 = os.path.join(_LOG_DIR, "memwise.log.1")
    try:
        if _LOG_FD is not None:
            try:
                _LOG_FD.close()
            except Exception:
                pass
        if os.path.exists(p1):
            os.remove(p1)
        os.replace(p0, p1)
        _LOG_FD = open(p0, "a", encoding="utf-8", buffering=1)
        _LOG_ROTATE_FAIL_UNTIL = 0.0
        import faulthandler
        try:
            if _CRASH_FD is None:  # 崩溃现场 fd 优先（_install_crash_sink 已接管时不重绑）
                faulthandler.enable(_LOG_FD, all_threads=True)
        except Exception:
            pass
    except Exception as e:
        _LOG_ROTATE_FAIL_UNTIL = time.time() + 60.0
        # 2026-12-10 B4-2：轮转失败不得让日志永久静默——重开原文件并写崩溃通道留痕。
        # 原实现异常吞掉后 _LOG_FD 停在已关闭对象，此后所有写盘静默失败。
        try:
            _LOG_FD = open(p0, "a", encoding="utf-8", buffering=1)
        except Exception:
            _LOG_FD = None
        try:
            _write_crash_text("[日志] 轮转失败：%r（已尝试重开）" % (e,))
        except Exception:
            pass


def _log_write(cat, msg, raw=False):
    """线程安全写入一行；raw=True 时不写时间/类别前缀（高频 T1/C/O/S 自带编码）。"""
    cfg = globals().get('CFG')
    if cfg is None or not cfg.get('log_to_file') or _LOG_FD is None:
        return
    try:
        with _LOG_LOCK:
            try:
                if _LOG_FD.tell() > _LOG_MAX and time.time() >= _LOG_ROTATE_FAIL_UNTIL:
                    _log_rotate()
            except Exception:
                pass
            _LOG_FD.write((msg if raw else f"[{_log_ts()}][{cat}] {msg}") + "\n")
            _LOG_FD.flush()
    except Exception:
        pass


def _log_close():
    """退出时关闭日志 fd（atexit 兜底）"""
    global _LOG_FD
    with _LOG_LOCK:
        if _LOG_FD is not None:
            try:
                _LOG_FD.close()
            except Exception:
                pass
            _LOG_FD = None


def _log_open(announce=True):
    """按开关打开统一日志（幂等；主进程；看门狗跳过）；关闭状态不调用"""
    global _LOG_FD, _LOG_DIR, _ATEXIT_REGISTERED
    if _LOG_FD is not None or "--watchdog" in sys.argv:
        return
    _LOG_DIR = os.environ.get("MEMWISE_LOG_DIR") or _runtime_data_dir()
    path = os.path.join(_LOG_DIR, "memwise.log")
    try:
        _migrate_old_logs(path)  # 旧 crash log 并入（若存在），旧 memwise.log 继续 append
        # 重试打开（2026-09-11 实测两次"开启失败 ⇒ 整场无文件日志"）：杀软在进程更替瞬间
        # 会短暂占用文件（本仓库环境注意项里就有"瞬时 Access denied"），单次 open 失败就放弃
        # 代价太大 ⇒ 退避重试 3 次
        _LOG_FD = None
        for _try in range(3):
            try:
                _LOG_FD = open(path, "a", encoding="utf-8", buffering=1)
                break
            except Exception:
                if _try == 2:
                    raise
                time.sleep(0.25)
        import faulthandler
        if _CRASH_FD is None:  # 崩溃现场 fd 优先（_install_crash_sink 已接管时不重绑）
            try:
                faulthandler.enable(_LOG_FD, all_threads=True)
            except Exception:
                pass
        # 未捕获异常钩子由 _install_crash_sink 统一安装（写 memwise_crash.log + 此处统一日志）
        if not _ATEXIT_REGISTERED:   # 只注册一次（2026-09-11 审查 F27）
            atexit.register(_log_close)
            _ATEXIT_REGISTERED = True
        if announce:
            from core.backup import display_version as _dv   # 运行时显示号（含 .beta）
            _log_write("启动", f"MemWise v{_dv()} 启动 · PID {os.getpid()} · 参数:{' '.join(sys.argv[1:]) or '无'}")
            try:
                _ops = ",".join(CFG.get("clean_operations") or []) or "(空)"
                _log_write("启动", "S|%s|%s|%s|%s|%s|%s|%d|%s|%d|%d" % (
                    CFG.get("clean_mode", "normal"), CFG.get("interval", 60),
                    CFG.get("gap_seconds", 12), CFG.get("emergency_threshold", 80),
                    CFG.get("clean_passes", 4), _ops, 1 if CFG.get("log_to_file") else 0,
                    CFG.get("language", "zh_CN"), len(CFG.get("never") or []),
                    len(CFG.get("game_processes") or [])))
            except Exception:
                pass
            # 环境画像（跨机器归因第一手证据）：仅在日志开启路径执行 ⇒ 关日志用户零开销；
            # K32 通道态决定运行期回收行为语义（可用=可反复设置/恢复；失效=Nt 一次性直通）
            try:
                _mp_ok, _eco_ok = winapi.probe_k32_channels()
                _log_write("启动", "环境: Windows build %d · K32 内存优先级通道 %s · K32 节能标记通道 %s"
                           % (winapi.get_os_build(),
                              "可用" if _mp_ok else "回退Nt直通",
                              "可用" if _eco_ok else "回退Nt直通"))
            except Exception:
                pass
    except Exception as _e:
        _LOG_FD = None
        # 开启失败必须留痕（2026-09-11 实测：某次启动统一日志未开成 ⇒ 整场无文件日志，
        # 而"日志开关"本身就是写日志的闸门 ⇒ 失败后再无任何线索；当晚真机再次复现）。
        # 走崩溃通道（不受开关控制），并带上异常原文，便于下一次一眼定位。
        try:
            _event_log("统一日志开启失败（本次运行不会写 memwise.log，请重启程序）：%r" % (_e,))
        except Exception:
            pass


# ── 常驻崩溃现场（2026-08-30 审查）：独立于「记录运行日志到文件」开关 ──
# GitHub 单 exe 分发用户默认关日志，此前崩溃后零现场无法报障。faulthandler 与
# 未捕获异常始终写入 data/memwise_crash.log（2MB×1 轮转；下次启动经 _migrate_old_logs
# 并入统一日志后改名 .imported，不残留）。看门狗子进程与回归测试不调用本函数。
def _install_crash_sink():
    global _CRASH_FD, _EARLY_EVENTS
    if _CRASH_FD is not None or "--watchdog" in sys.argv:
        return
    try:
        # 2026-12-15（D3-L4.1）：崩溃现场跟随真实运行时目录（迁移回退时不能写新目录）
        # 2026-12-15：以运行时数据目录为准（_LOG_DIR 可能仍指向迁移前的旧 base；
        # 崩溃现场必须跟状态/日志同目录）。显式 MEMWISE_LOG_DIR 仍优先。
        d = os.environ.get("MEMWISE_LOG_DIR") or _runtime_data_dir()
        path = os.path.join(d, "memwise_crash.log")
        try:
            if os.path.exists(path) and os.path.getsize(path) > _LOG_MAX:
                old = path + ".1"
                if os.path.exists(old):
                    os.remove(old)
                os.replace(path, old)
        except Exception:
            pass
        _CRASH_FD = open(path, "a", encoding="utf-8", buffering=1)
        if _EARLY_EVENTS:
            try:
                for _line in _EARLY_EVENTS:
                    _CRASH_FD.write(_line)
                _CRASH_FD.flush()
            finally:
                _EARLY_EVENTS.clear()
        import faulthandler
        try:
            faulthandler.enable(_CRASH_FD, all_threads=True)
        except Exception:
            pass

        def _crash_hook(et, ev, tb):
            import traceback
            try:
                _CRASH_FD.write("未捕获异常\n" + "".join(traceback.format_exception(et, ev, tb)) + "\n")
                _CRASH_FD.flush()
            except Exception:
                pass
            _log_write("异常", "未捕获异常（现场已写入 memwise_crash.log）")
            try:
                sys.__excepthook__(et, ev, tb)
            except Exception:
                pass
        sys.excepthook = _crash_hook
        _install_thread_hook()
        atexit.register(_close_crash_sink)
    except Exception:
        _CRASH_FD = None


def _write_crash_text(text):
    """P13：把任意异常现场写入崩溃通道（独立于日志开关）。Tk 回调/线程钩子共用。
    返回 True = 已落 crash 文件；False = 仅尽力写统一日志。
    2026-12-19（D6-L4.1）：运行期也按 2MB 轮转（旧实现只在启动时轮转，异常风暴可撑大 crash 日志）。"""
    global _CRASH_FD
    try:
        if _CRASH_FD is not None:
            try:
                if _CRASH_FD.tell() > _LOG_MAX:
                    _cp = getattr(_CRASH_FD, "name", None)
                    _CRASH_FD.close()
                    _CRASH_FD = None
                    if _cp:
                        try:
                            if os.path.exists(_cp + ".1"):
                                os.remove(_cp + ".1")
                            os.replace(_cp, _cp + ".1")
                        except Exception:
                            pass
                        _CRASH_FD = open(_cp, "a", encoding="utf-8", buffering=1)
            except Exception:
                pass
            if _CRASH_FD is not None:
                _CRASH_FD.write(str(text).rstrip() + "\n")
                _CRASH_FD.flush()
                return True
    except Exception:
        pass
    try:
        _log_write("异常", str(text).strip().splitlines()[0][:200])
    except Exception:
        pass
    return False


_THREAD_HOOK_INSTALLED = False


def _install_thread_hook():
    """P13：threading.excepthook 默认写 stderr（windowed 下为 devnull）⇒ 线程异常零现场。
    包装原钩子：先落 crash 文件，再调用原钩子（保持默认行为）。"""
    global _THREAD_HOOK_INSTALLED
    if _THREAD_HOOK_INSTALLED:
        return
    _orig = threading.excepthook

    def _hook(args):
        try:
            import traceback
            _name = getattr(getattr(args, "thread", None), "name", "?")
            _write_crash_text("未捕获线程异常（%s）\n%s" % (
                _name, "".join(traceback.format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback))))
        except Exception:
            pass
        try:
            _orig(args)
        except Exception:
            pass

    threading.excepthook = _hook
    _THREAD_HOOK_INSTALLED = True


def _close_crash_sink():
    global _CRASH_FD
    if _CRASH_FD is not None:
        try:
            _CRASH_FD.close()
        except Exception:
            pass
        _CRASH_FD = None



def _diag_log(msg):
    """诊断日志：写入统一运行日志"""
    _log_write("诊断", msg)


def _event_log(msg):
    """重启/退出类事件的持久痕迹（2026-09-06 任务3）：写入崩溃现场通道——
    不受「记录运行日志到文件」开关控制，保证 os._exit 类主动退出在任何
    设置下都留有记录；下次启动经 _migrate_old_logs 并入统一日志。"""
    global _CRASH_FD, _EARLY_EVENTS
    try:
        if _CRASH_FD is not None:
            _CRASH_FD.write(f"[{_log_ts()}][系统] {msg}\n")
            _CRASH_FD.flush()
        else:
            _line = f"[{_log_ts()}][系统] {msg}\n"
            if len(_EARLY_EVENTS) < 200:
                _EARLY_EVENTS.append(_line)
    except Exception:
        pass


# ── 配置/状态路径（CFG 为进程级单例；状态路径必须经 state_file() 在 init_runtime 之后取，
#    否则迁移/回退的结果不会生效）──
def state_file():
    """运行时状态文件路径（迁移/回退后由 get_state_path 决定；入口在 init_runtime 之后调用）。"""
    return get_state_path()


CFG = _load_cfg()
set_language(CFG.get("language", "zh_CN"))  # 界面语言加载（设置面板可即时切换）
_CFG_SNAPSHOT = dict(CFG)  # 配置变更日志基线（_save_cfg 输出 旧→新 diff）
# 谨慎：这些键的"值"可能含凭据/隐私，日志只写"已更新"不写旧→新（2026-11-20 审查 10.1）
_SENSITIVE_CFG_KEYS = frozenset({"update_proxy"})

RUNTIME_CFG_KEYS = ("never", "game_processes", "clean_passes", "emergency_threshold", "clean_mode")


def _push_runtime_cfg(judger, cfg=None):
    """把 CFG 的运行期副本同步进 judger.cfg（never / game_processes / clean_passes / emergency_threshold）。

    为什么需要：GUI 只在两处直接写 judger.cfg（efis_params / game_processes），其余三键靠
    守护线程每 5s 的热加载追平；**守护未运行时的手动优化没有热加载** ⇒ 改排除/改深度/改紧急
    阈值后立即点优化，仍用旧值（2026-11-06 行为实验实证：CFG.never 含目标仍被清 2 次、
    CFG=6 只跑 4 趟、CFG=70 而 judger 仍读 80）。
    efis_params 不在此处：它是 EFIS 状态文件的投影，由调用点用 efis.get_params(mode) 单独同步。
    """
    cfg = CFG if cfg is None else cfg
    try:
        for _k in RUNTIME_CFG_KEYS:
            _v = cfg.get(_k)
            judger.cfg[_k] = list(_v) if isinstance(_v, list) else _v
    except Exception:
        pass


def _save_cfg():
    """保存配置并记录变更（[配置] 类别：逐键 旧→新；供只凭日志定位设置问题）"""
    global _CFG_SNAPSHOT
    try:
        changed = []
        for k, v in CFG.items():
            if k not in _CFG_SNAPSHOT:
                changed.append(f"{k}=新增")
            elif _CFG_SNAPSHOT[k] != v:
                _ov, _nv = _CFG_SNAPSHOT[k], v
                if isinstance(_nv, (dict, list)) or isinstance(_ov, (dict, list)):
                    changed.append(f"{k} 已更新")     # 大结构不倾倒（2026-09-11：曾整段打印 efis_params）
                else:
                    changed.append(f"{k}=已更新" if k in _SENSITIVE_CFG_KEYS else f"{k} {_ov}→{_nv}")
        for k in _CFG_SNAPSHOT:
            if k not in CFG:
                changed.append(f"{k}=移除")
        if changed:
            _log_write("配置", "; ".join(changed)[:400])
        _CFG_SNAPSHOT = dict(CFG)
    except Exception:
        pass
    _config.save(CFG)


# ── 数值格式化（展示层与引擎日志共用；单一来源，逐字对齐原 GUI）──
def fmt_label(v):
    if abs(v) >= 1000:
        return f"{v/1024.0:.1f}GB"
    return f"{v:.1f}MB"


def fmt_count(n):
    if n >= 1000:
        return f"{n/1000.0:.1f}k"
    return str(n)


# ── ERIS/守护辅助（纯函数，逐字对齐原 GUI 实现）──
def _prof_theta_stats(learner):
    """画像 θ 的 (均值, >0.6 占比)，一次遍历同时给出（2026-11-08 合并原两趟遍历：
    EFIS 每轮都要这两个字段，两次独立遍历会重复采样 θ —— θ 含 betavariate）。
    快照迭代防并发增键（2026-08-30 同款防护）。无样本时返回 (0.3, 0.0) 与旧行为一致。"""
    ps = [p for p in dict(learner.profiles).values() if p.total_samples >= 2]
    if not ps:
        return 0.3, 0.0
    vals = [p.thompson_theta for p in ps]
    return sum(vals) / len(vals), sum(1 for v in vals if v > 0.6) / len(vals)


def _drain_pf_delta(judger):
    """清零并返回本轮 PF 增量（跨周期清零，防污染诊断窗口）。
    与 check_feedback 的锁内累加同锁：无锁读-清会与 trim 池并发交错丢更新（2026-08-15 审查）"""
    with judger._lock:
        v = getattr(judger, "pf_delta_total", 0)
        judger.pf_delta_total = 0
        return v


def _emergency_active(m):
    """紧急触发判定：使用率≥阈值，或可用百分比≤绝对阈值（emergency_abs_pct，默认 0=禁用——
    配置弹性：用户把使用率阈值调高时，可用内存过低仍兜底触发）"""
    if not m:
        return False
    if m.get("pct", 0) >= CFG.get("emergency_threshold", 80):
        return True
    ap = CFG.get("emergency_abs_pct", 0) or 0
    # 防御性自检（2026-09-11 审查 F3）：ap ≥ 100 时"可用率 ≤ ap"恒真 ⇒ 每周期恒紧急 full。
    # 配置层已钳制到 0-50（config.load），这里再兜一层：即便配置被绕过也绝不进入恒触发。
    if 0 < ap <= 99 and m.get("total") and m.get("avail"):
        return m["avail"] / m["total"] * 100 <= ap
    return False


# ════════════════════════════════════════════════════════════════
# MemWiseEngine —— 无 UI 引擎
# ════════════════════════════════════════════════════════════════
class MemWiseEngine:
    """守护循环 / ERIS / 轮次数据 / 事件队列——不依赖任何 UI 框架。

    事件队列 events（queue.Queue）：动作元组与原 GUI 消息队列格式一致——
    ('log', msg) / ('display_groups', [组, …]) / ('log_batch', [lines]) /
    ('chart', None) / ('upd_ui', (s, m, txt)) / ('opt_done', result) / ('dae_stopped', None)
    ——展示层消费端零改动复用。
    """

    def __init__(self, learner, judger, cleaner, efis, sniffer, state_file):
        self.learner = learner
        self.judger = judger
        self.cleaner = cleaner
        self.efis = efis
        self.sniffer = sniffer
        self._state_file = state_file

        # 事件队列（展示层消费）
        self.events = queue.Queue()

        # 守护状态
        self._running = False
        self._thread = None
        self._dae_error = None
        self._target_controller = None
        self._lanes = None
        # 守护互斥 mutex 句柄（Global\MemWise_Daemon，守护运行期间持有；
        # _daemon_busy_cli 供展示层区分"CLI 占用"与"旧线程收尾中"两种启动失败）
        self._daemon_mutex = None
        self._daemon_busy_cli = False
        # 柱图状态
        self._chart_data = deque(maxlen=60)
        # ── D1–D6 只读诊断（2026-11-08）：仅统计与日志，不参与任何判定 ──
        self._snap_dts = deque(maxlen=200)   # D4 快照间隔（秒）
        self._fg_pid = None                  # 前台进程跟踪（C 方案量化：前台未变时长）
        self._fg_since = 0.0
        self._fg_name = ""
        self._last_snap_t = 0.0
        self._snap_n = 0
        self._chart_rev = 0  # 图表快照修订号：每次轮次/清空递增，供 UI 判断“新柱”
        self._eff_data = deque(maxlen=60)          # 效率折线数据
        self._eff_factors = deque(maxlen=60)       # 效率主导因子
        self._chart_lock = threading.Lock()

        # ERIS 状态（分位数窗/平滑/趋势/防振荡）
        self._eris_lock = threading.Lock()
        self._eris_save_lock = threading.Lock()    # ERIS 状态持久化互斥锁（守护线程与退出线程可能并发写）
        # ── ERIS 状态（当前口径 v9：冻结基线 + 分位映射——同一表现永远同一分；平滑窗按模式分桶）──
        from core.eris import SMOOTH_N as _SN
        from core.eris import new_calib as _new_calib
        self._eris_calib = _new_calib()  # ② 自校准状态（独立文件持久化，缺文件=冷启动）
        # 平滑窗**按清理模式分桶**（2026-09-11，用户要求四模式互不污染）：各模式维度量级不同，
        # 混用一个窗会把上一模式的原始值带进新模式的中位数；分桶后切回原模式还能接上原有窗口。
        self._eris_hist_by_mode = {}     # {模式: [每维 deque]}
        self._eris_hist_mode = None      # 上一轮 ERIS 所用的模式（切换即重置"上一轮"基线）
        # （系统级释放量基准由 ERIS v9 自标定基线取代，旧 deque 字段随之移除）
        self._eris_prev_scores = None    # 上轮五维分（词条同向判定）
        self._eris_last_word = None   # 上轮词条 (维度, 方向)：相邻两轮同维正负不复读（2026-09-26 用户规定）
        self._eris_prev_eff = None       # 上轮效率（平稳/趋势判定）
        self._eris_trend = []            # 方向序列（含 <2 的轮次，±1/0；极性轮 99/-99 打断）
        self._cycle_pf = 0               # 本周期 PF 增量（副作用维）
        self._cycle_probe = (0, 0)       # 本周期 试探(成功, 总数)（试探维）
        self._load_eris_state()  # 在 daemon 首次调用 _compute_eris 前完成加载

        # 周期基线/去重状态
        self._cycle_trimmed = 0
        self._cycle_failed = 0
        self._cfg_mtime = 0
        self._last_agg_peak = None
        self._last_pressure_mem = ''
        self._last_pressure_chg = ''
        self._last_deep_triggered = False
        self._emergency_done_cycle = False
        # 共享最近快照（2026-08-15 审查）：进程排行窗口在守护运行中零额外采集直接读取
        self._last_snaps = []
        self._self_pids = {os.getpid()}   # 自身实例 PID 集（主进程 + 看门狗；9.2）
        # ── FW-2.0 固定报告窗口 / 异步 lane / 源账本 ──
        self._win_lock = threading.RLock()
        self._ledger = WindowLedger()
        self._window_id = 0
        self._window_start_mono = 0.0
        self._next_tick_mono = 0.0
        self._target_quiet_s = 9.0
        self._window_avail_start = 0.0
        self._window_mode = "normal"
        self._window_ops_key = None
        self._window_ops = []
        self._window_start_wall = 0.0
        self._window_game_seen = False
        self._window_emergency_seen = False
        self._window_trim_deferred = False
        self._window_fault = None
        self._main_future = None
        self._main_pending = False
        self._main_done = False
        self._main_window = 0
        self._base_pending = False
        self._base_done = False
        self._base_window = 0
        self._base_mem_future = None
        self._io_future = None
        self._io_done = True
        self._io_window = 0
        self._combine_future = None
        self._combine_done = True
        self._combine_window = 0
        self._emergency_future = None
        self._emergency_pending = False
        self._target_pending = False
        self._emergency_done_cycle = False
        self._manual_active = False
        self._prev_stats = {}
        self._last_process_freed = 0
        self._last_process_ws = None
        self._last_shell_end = 0.0
        self._gap_next_mono = 0.0
        self._gap_rounds = 0        # 诊断计数：gap 进程轮提交数（累计）
        self._fast_trims = 0        # 诊断计数：fast retrim 成功次数（累计）
        self._fast_track_tries = 0  # 6.0.186 诊断：fast_retrim 实际调用次数（累计）
        self._target_tx_n = 0       # 诊断计数：目标事务提交数（累计）
        self._tx_win_n = 0          # 6.0.145：本窗目标事务完成数/释放（D 行 tx=）
        self._tx_win_gain = 0
        self._gap_mode = 'normal'   # 最近一次 gap 轮的模式（extreme 用于 B 优先间隔策略）
        self._gap_seconds_eff = 12.0
        self._gap_prev_per_proc = 0.0
        self._snap_skip = 0
        self._config_checked = 0.0
        self._last_save_t = 0.0
        self._last_l_line_t = 0.0
        self._cycle_l2 = []
        self._cycle_log_groups = []
        self._cycle_summary_extra = []
        self._cycle_eris_result = {}
        self._interval = 60.0
        self._last_eris_result = {}
        self._window_agg_max = 0.0
        self._cycle_proc_mb = 0.0
        self._cycle_trimmed = 0
        self._cycle_failed = 0
        self._cycle_probe = (0, 0)
        self._cycle_pf = 0.0
        self._cycle_freed_mb = 0.0
        self._cycle_net_drop_mb = 0.0
        self._cycle_theta_mean, self._cycle_theta_above = 0.3, 0.0
        # 净留存反馈（2026-11-23）：按压后记录 gross，5 秒后回采净留存，防 churn
        self._refill_hot = False   # 跨周期：是否处于回涨快状态（状态翻转去重，2026-08-14）
        self._refill_cycle = False # 本周期是否触发过回涨快（周期末判定）
        # GUI 播报闸（2026-11-20）：动作仍按单轮判定，播报需持续/冷却，抖动期静默
        self._refill_hot_streak = 0
        self._refill_cool_streak = 0
        self._refill_msg_ts = 0.0
        self._refill_announced = False
        self._refill_log_state = None
        self._refill_total = 0     # 最新回涨量（进入回涨快时展示）
        # ── 工作集硬上限（高级选项，设计 v2.1-v2.5）：簿记与锁 ──
        self._ws_cap_lock = threading.RLock()   # P11：_apply_ws_caps 内需调用 ws_cap_rule_removed（同锁）
        self._ws_cap_applied = {}   # {规范化路径: {pid: orig_max}}（解除凭它；跨重启丢失即回退规则存储值）
        self._ws_cap_fail = {}      # {规范化路径: 连续失败次数（≥3 降频至每 10 周期）}
        self._ws_cap_announced = set()  # 已播报过的路径（每规则仅首条）

    # ── 守护生命周期 ──
    @property
    def daemon_running(self):
        return self._running

    def start_daemon(self):
        """启动守护（含周期基线/图表/ERIS 状态重置；防双守护）"""
        if self._running:
            return False
        # 防双守护：旧线程若仍存活（停止后短暂收尾），等待其退出
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=1.5)
            if self._thread.is_alive():
                return False
        # 命令行守护互斥（2026-09-06 审查 F3）：CLI daemon（service/手动）运行中拒绝开启；
        # GUI 不开守护时不占坑——mutex 仅在守护运行期间持有（_dae_worker finally 释放）
        if self._daemon_mutex is None:
            self._daemon_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, DAEMON_MUTEX_NAME)
            if ctypes.windll.kernel32.GetLastError() in (0xB7, 5):
                self._daemon_mutex = None
                self._daemon_busy_cli = True
                return False
        self._daemon_busy_cli = False
        s = self.cleaner.summary()
        self._prev_stats = dict(s)
        with self._chart_lock:
            self._chart_data.clear()
            self._eff_data.clear()
            self._eff_factors.clear()
            self._chart_rev += 1
        self._load_eris_state()  # 恢复 ERIS 状态
        self._cycle_trimmed = 0
        self._cycle_failed = 0
        self._cycle_freed_mb = 0.0
        self._cycle_net_drop_mb = 0.0
        self._last_process_ws = None
        self._last_process_freed = 0
        # 回弹/回涨状态跨周期字段一并重置（避免只重置部分字段造成节拍漂移；
        # _refill_hot 残留会致新守护首周期误报"↻ 内存回涨已放缓"）
        self._refill_hot = False
        self._refill_cycle = False
        self._refill_hot_streak = 0
        self._refill_cool_streak = 0
        self._refill_msg_ts = 0.0
        self._refill_announced = False
        self._refill_log_state = None
        self._refill_total = 0
        self._last_snaps = []  # 新守护周期从空开始（排行窗口按 daemon_running 切换数据源）
        self._running = True
        self._main_pending = False
        self._base_pending = False
        self._emergency_pending = False
        self._target_pending = False
        if self._lanes is None:
            self._lanes = {
                'process': Lane('memwise-process'),
                'memory': Lane('memwise-memory'),
                'reclaim': Lane('memwise-reclaim'),
                'io': Lane('memwise-io'),
                'combine': Lane('memwise-combine'),
                'emergency': Lane('memwise-emergency'),
            }
        self._target_controller = TargetController(self.cleaner, self.judger, self.efis, CFG,
                                                   engine=self)
        self._target_controller.start()
        self._thread = threading.Thread(target=self._dae_supervised, daemon=True)
        self._thread.start()
        return True

    def stop_daemon(self):
        """请求停止（分段睡眠使守护即时生效）"""
        self._running = False
        if self._target_controller is not None:
            self._target_controller.stop()

    def join_daemon(self, timeout=2.0):
        if self._target_controller is not None:
            self._target_controller.stop()
            self._target_controller.join(timeout=min(1.0, timeout))
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def _dae_supervised(self):
        """守护线程外层监督（2026-11-20 审查 11.1）：单次异常自动重启（最多 2 次），
        仍失败才真正停止。与看门狗分工：看门狗管进程存活，本层管守护线程存活。"""
        attempts = 0
        while True:
            self._dae_abnormal = False
            self._dae_error = None
            try:
                self._dae_worker()
            except Exception as e:
                self._dae_abnormal = True
                self._dae_error = "%r" % (e,)
            if not (self._running and getattr(self, "_dae_abnormal", False) and attempts < 2):
                if self._running and getattr(self, "_dae_abnormal", False):
                    self._running = False   # 重试耗尽：必须明确停止（否则 UI 误以为仍在守护）
                break
            attempts += 1
            try:
                _event_log("守护线程异常（第 %d/2 次），5 秒后自动重启：%s"
                           % (attempts, (getattr(self, "_dae_error", "") or "").splitlines()[0][:160]))
            except Exception:
                pass
            try:
                time.sleep(5)
            except Exception:
                pass
            if not self._running:
                break
            # _dae_worker 的 finally 已释放互斥；重启前重新持有（被 CLI 占用则放弃）
            try:
                _m = ctypes.windll.kernel32.CreateMutexW(None, False, DAEMON_MUTEX_NAME)
                if ctypes.windll.kernel32.GetLastError() in (0xB7, 5):
                    self._daemon_busy_cli = True
                    self._running = False
                    break
                self._daemon_mutex = _m
            except Exception:
                self._running = False
                break
        try:
            self.events.put(('dae_stopped', None))
        except Exception:
            pass

    # ── 数据快照（展示层读取）──
    def chart_snapshot(self):
        """图表数据快照：(data, eff_data, eff_factors) 锁内拷贝"""
        with self._chart_lock:
            return (list(self._chart_data), list(self._eff_data), list(self._eff_factors))

    def chart_revision(self):
        """当前图表快照修订号；每次新轮次/清空递增，UI 用它区分“同一快照重绘”与“新柱”。"""
        with self._chart_lock:
            return self._chart_rev

    def _snap(self):
        """快照 + 喂学习器 + 缓存共享快照（守护/手动路径统一入口；
        进程排行窗口守护运行中直接读 _last_snaps，零额外采集）"""
        # D4 只读诊断：记录快照间隔（不改变采集与喂料逻辑）
        try:
            _now = time.time()
            _dt = _now - getattr(self, "_last_snap_t", 0.0)
            if 0 < _dt < 600:
                self._snap_dts.append(_dt)
            self._last_snap_t = _now
        except Exception:
            pass
        snaps = self.sniffer.snapshot()
        self._snap_n = len(snaps)
        self.learner.feed(snaps)
        self._last_snaps = snaps
        return snaps

    def save_state(self):
        try:
            self._save_learner()
        except Exception:
            pass
        self._save_eris_state()

    def _save_learner(self):
        """保存学习状态；失败时（目录运行中变只读/磁盘满等）每进程只提示一次（见 3.3）。"""
        ok = False
        try:
            ok = bool(self.learner.save(self._state_file))
            if not ok:
                # 2026-12-19（D14-L4.4）：瞬时占用（杀软/并发）重试一次，不把一次失败误报为目录不可写
                time.sleep(0.2)
                ok = bool(self.learner.save(self._state_file))
        except Exception:
            ok = False
        if ok:
            self._save_warned = False  # 成功即清除警示，后续失败可再提示
            return True
        if not getattr(self, "_save_warned", False):
            self._save_warned = True
            try:
                _diag_log("学习数据保存失败：%r" % (getattr(self.learner, "_last_save_error", None),))
            except Exception:
                pass
            try:
                self.events.put(('log', "学习数据保存失败（可能被短暂占用或程序目录不可写），稍后会自动重试"))
            except Exception:
                pass
        return False

    def ensure_watchdog(self, daemon_flag=False):
        """看门狗存活自检/自愈（2026-11-06）。

        背景：旧实现只在启动时 Popen 一次，既不记录看门狗自身 pid，也不验证它是否活着；
        实测运行中的实例只剩 2 个进程、watchdog.json 仍指向已死的主程序 pid ⇒ 崩溃自动恢复
        已静默失效而无人知晓。这里以 wd_pid + 进程存活判定做自检，缺失/死亡时补拉一次。
        返回 "ok" / "restarted" / "failed"。
        2026-12-10：整段持 _WD_CHECK_LOCK 串行——防并发「检查-拉起」双 spawn。
        """
        with _WD_CHECK_LOCK:
            return self._ensure_watchdog_locked(daemon_flag)

    def _ensure_watchdog_locked(self, daemon_flag=False):
        try:
            import json
            wd_pid = 0
            _d = {}
            p = _watchdog_path()
            if os.path.isfile(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        _d = json.load(f) or {}
                    wd_pid = int(_d.get("wd_pid", 0) or 0)
                except Exception:
                    wd_pid = 0
            if wd_pid and winapi.pid_alive(wd_pid):
                return "ok"
            # 旧版 watchdog.json（无 wd_pid 且 pid 就是本进程）：说明本次启动已 spawn 过，
            # 只是旧格式没记录看门狗 pid——不要再拉第二个（升级用户首启的兼容保护）。
            if not wd_pid and int(_d.get("pid", 0) or 0) == os.getpid():
                # 2026-12-10：不再完全静默——旧格式下无法确认看门狗存活，留痕便于排障
                try:
                    _event_log("看门狗自检：watchdog.json 为旧格式（无 wd_pid），无法确认存活；本次不重复拉起")
                except Exception:
                    pass
                return "ok"
            if _spawn_watchdog(daemon_flag):
                try:
                    _event_log("看门狗自检：未运行（wd_pid=%s），已重新拉起" % (wd_pid,))
                except Exception:
                    pass
                return "restarted"
            try:
                _event_log("看门狗自检：拉起失败（wd_pid=%s）" % (wd_pid,))
            except Exception:
                pass
            return "failed"
        except Exception:
            return "failed"

    def shutdown(self):
        """停止守护并释放资源（退出流程用）"""
        self._running = False
        self.join_daemon(timeout=2)
        try:
            if self._lanes:
                for _ln in self._lanes.values():
                    _ln.stop()
                for _ln in self._lanes.values():
                    _ln.join(timeout=0.5)
                self._lanes = None
        except Exception:
            pass
        try:
            self.cleaner.shutdown()
        except Exception:
            pass

    # ── 手动优化（数据产生属引擎；展示层只做按钮编排）──
    def _start_opt_thread(self, target, mode, ops):
        """P35：线程创建失败必须复位 UI 状态（否则按钮/即时优化永久卡死）。"""
        try:
            threading.Thread(target=target, args=(mode, ops), daemon=True).start()
            return True
        except Exception:
            self.events.put(('log', "无法启动优化线程，请稍后重试"))
            self.events.put(('opt_done', {"mode": mode, "layer2": [], "probe": [],
                                          "released": 0.0, "net": 0, "pct0": None, "pct1": None}))
            return False

    def optimize_manual_async(self, mode, ops):
        self._start_opt_thread(self._opt_worker, mode, ops)

    def optimize_manual_once(self, mode, ops):
        """守护运行中的手动即时优化：按当前模式执行单轮手动优化。
        与守护周期经 cleaner._exec_lock 串行（持锁期间设 _manual_run，
        守护周期 optimize 等待锁后 _manual_run 已复位，互不污染）"""
        self._start_opt_thread(self._opt_worker_once, mode, ops)

    def _manual_lanes_idle(self):
        if self._lanes:
            for _ln in self._lanes.values():
                if _ln.busy:
                    return False
        return not (self._main_pending or self._base_pending or self._emergency_pending
                    or self._target_pending)

    def _opt_worker(self, mode, ops):
        self._manual_run(mode, ops, rounds=3)

    def _opt_worker_once(self, mode, ops):
        self._manual_run(mode, ops, rounds=1)

    def _manual_run(self, mode, ops, rounds=3):
        """手动即时优化：暂停守护调度与报告；独占 Memory Gate；进程 1/3 轮 + 系统事务一次。
        """
        mode = mode if mode in CLEAN_MODES else "normal"
        try:
            self._manual_active = True
            all_l2 = []; all_probe = []; m0 = None; freed0 = 0.0; _man_led_before = 0
            try:
                ops = list(ops) if ops is not None else None
            except Exception:
                import traceback; traceback.print_exc(file=_ERR)
                self.events.put(('log', "手动优化异常，已自动恢复"))
                self.events.put(('opt_done', {"mode": mode, "layer2": [], "probe": [],
                                              "released": 0.0, "net": 0, "pct0": None, "pct1": None}))
                return
            # 等调度器/在途 lane 收敛，manual 才独占 Gate（不取消内核调用、无超时）。
            while self._lanes is not None and not self._manual_lanes_idle():
                time.sleep(0.1)
            with self.cleaner._exec_lock:
                try:
                    # 在途主轮/目标已全部收敛后才切手动标志与模式参数，避免污染它们。
                    self.cleaner._manual_run = True
                    _push_runtime_cfg(self.judger)
                    self.judger.cfg["efis_params"] = self.efis.get_params(mode)
                    self.judger.sync_pid_from_cfg()
                    snaps = self._snap()
                    start_lines = [f"观察到 {len(snaps)} 个进程"]
                    try:
                        preview = [s.name for s in snaps if self.judger.can_trim(s, manual=True, guard=mode)[0]]
                        if preview:
                            shown = '、'.join(preview[:5]) + ('…' if len(preview) > 5 else '')
                            start_lines.append(f"本次将评估 {len(preview)} 个进程：{shown}")
                    except Exception:
                        pass
                    self.events.put(('log_batch', start_lines))
                    m0 = winapi.get_memory_status()
                    all_l2 = []; all_probe = []
                    freed0 = self.cleaner.summary()['freed_mb']
                    _man_led_before = int(self._ledger.snapshot().get('freed') or 0) if self._running else 0
                    for round_idx in range(rounds):
                        if round_idx > 0:
                            snaps = self._snap()
                        m0 = m0 or winapi.get_memory_status()
                        r = self.cleaner.run_process(snaps, self.learner, mode, operations=ops,
                                                     deadline=time.time() + 30, set_mode=True)
                        all_l2.extend(r.get("layer2", []))
                        all_probe.extend(r.get("probe", []))
                        if self._running:
                            self._ledger.add_freed('proc', r.get('freed_bytes', r.get('net_freed', 0)))
                        if round_idx < rounds - 1:
                            time.sleep(2)
                    # 系统事务一次（不随进程轮重复）；full/extreme 走配对 reclaim；IO/Combine 同步。
                    self.cleaner._last_mode = mode
                    sysr = system_ops.manual_round(self.cleaner, mode, ops,
                                                   game=self.cleaner.game_mode,
                                                   combine_enabled=CFG.get("combine_enabled", True))
                    if self._running:
                        self._ledger.add(sysr)
                        with self._win_lock:
                            self._cycle_l2.extend(all_l2)
                    self._save_learner()
                    m1 = winapi.get_memory_status()
                    freed1 = self.cleaner.summary()['freed_mb']
                    if self._running:
                        _man_led_after = int(self._ledger.snapshot().get('freed') or 0)
                        released = max(0.0, (_man_led_after - _man_led_before) / float(1 << 20))
                    else:
                        released = max(0.0, freed1 - freed0)
                    net = 0
                    try:
                        if m0 and m1:
                            net = max(0, (m0['total'] - m0['avail']) - (m1['total'] - m1['avail']))
                    except Exception:
                        net = 0
                    self.events.put(('opt_done', {
                        "mode": mode, "layer2": all_l2, "probe": all_probe,
                        "released": released, "net": net,
                        "pct0": m0['pct'] if m0 else None, "pct1": m1['pct'] if m1 else None}))
                except Exception:
                    import traceback; traceback.print_exc(file=_ERR)
                    # 已完成的轮次/系统事务仍在ledger里；回执必须沿同一账本口径，
                    # 否则完成卡显示0而下一轮周期实际已有该部分释放。
                    try:
                        m1 = winapi.get_memory_status()
                    except Exception:
                        m1 = None
                    try:
                        if self._running:
                            _man_led_after = int(self._ledger.snapshot().get('freed') or 0)
                            released = max(0.0, (_man_led_after - _man_led_before) / float(1 << 20))
                        else:
                            freed1 = self.cleaner.summary()['freed_mb']
                            released = max(0.0, freed1 - freed0)
                    except Exception:
                        released = 0.0
                    net = 0
                    try:
                        if m0 and m1:
                            net = max(0, (m0['total'] - m0['avail']) - (m1['total'] - m1['avail']))
                    except Exception:
                        net = 0
                    self.events.put(('log', "手动优化异常，已自动恢复"))
                    self.events.put(('opt_done', {
                        "mode": mode, "layer2": all_l2, "probe": all_probe,
                        "released": released, "net": net,
                        "pct0": m0['pct'] if m0 else None, "pct1": m1['pct'] if m1 else None}))
        finally:
            self.cleaner._manual_run = False
            self._manual_active = False

    # ── 最早报告时点 / 异步 lane / 结算轮与内部学习资格 ──

    def _ensure_workers(self):
        if self._lanes is None:
            self._lanes = {
                'process': Lane('memwise-process'),
                'memory': Lane('memwise-memory'),
                'reclaim': Lane('memwise-reclaim'),
                'io': Lane('memwise-io'),
                'combine': Lane('memwise-combine'),
                'emergency': Lane('memwise-emergency'),
            }
        if self._target_controller is None:
            self._target_controller = TargetController(self.cleaner, self.judger, self.efis, CFG, engine=self)
            self._target_controller.start()

    def _mode_now(self):
        if _CLI_MODE_OVERRIDE in CLEAN_MODES:  # D2-L1.1：运行时覆盖优先，不改用户配置
            return _CLI_MODE_OVERRIDE
        m = CFG.get('clean_mode', 'normal')
        return m if m in CLEAN_MODES else 'normal'

    def _ops_now(self):
        ops = CFG.get('clean_operations', [])
        return list(ops) if isinstance(ops, list) else []

    def _ops_key_now(self):
        return (tuple(sorted(self._ops_now())), bool(CFG.get('combine_enabled', True)))

    def _rotate_window(self, mono, reset_ledger=True):
        with self._win_lock:
            self._window_id += 1
            if reset_ledger:
                self._ledger.reset()
            self._window_start_mono = mono
            self._window_avail_start = 0.0
            self._window_mode = 'normal'
            self._window_ops = []
            self._window_ops_key = None
            self._window_game_seen = False
            self._window_emergency_seen = False
            self._window_trim_deferred = False
            self._window_fault = None
            self._main_done = False
            self._base_done = False
            self._base_mem_future = None
            self._io_done = True
            self._combine_done = True
            self._emergency_done_cycle = False
            self._refill_cycle = False
            self._cycle_l2 = []
            self._cycle_eris_result = {}
            self._window_agg_max = 0.0
            self._cycle_log_groups = []
            self._cycle_summary_extra = []

    def _start_window(self, mono, wall):
        self._interval = self._effective_interval(CFG.get('interval', 60))
        self._target_quiet_s = min(10.0, max(2.0, self._interval * 0.15))
        mode = self._mode_now()
        ops = self._ops_now()
        with self._win_lock:
            self._next_tick_mono = mono + self._interval
            self._window_start_mono = mono
            self._window_start_wall = wall
            self._window_mode = mode
            self._window_ops = list(ops)
            self._window_ops_key = self._ops_key_now()
            can_main = not self._main_pending
            if can_main:
                # 窗口起点先占住 main，防 TargetController 在 snap/提交前抢跑
                self._main_pending = True
        self._refresh_self_pids()
        try:
            if self._target_controller is not None:
                self._target_controller.window_stats(reset=True)
        except Exception:
            pass
        try:
            self._gap_seconds_eff = max(8.0, min(20.0, int(CFG.get('gap_seconds', 12) or 12)))
        except Exception:
            self._gap_seconds_eff = 12.0
        self._gap_next_mono = mono + self._gap_seconds_eff
        self._gap_prev_per_proc = 0.0
        try:
            _push_runtime_cfg(self.judger)
            self.efis.set_mode(mode)
            self.judger.cfg['efis_params'] = self.efis.get_params()
            self.judger.sync_pid_from_cfg()
            self.cleaner.begin_cycle(mode)
            # 2026-12-19（D4-L5.1）：切模式同步 kalman_r 到学习器与既有画像（启动/换模式同源）
            from core.modes import get_policy as _gp_k
            _kr_k = float(_gp_k(mode).kalman_r)
            self.learner._kalman_r = _kr_k
            for _p_k in list(getattr(self.learner, "profiles", {}).values()):
                try:
                    _p_k.kalman.r = _kr_k
                except Exception:
                    pass
        except Exception:
            pass
        try:
            m = winapi.get_memory_status()
        except Exception:
            m = {}
        with self._win_lock:
            self._window_avail_start = float((m or {}).get('avail') or 0)
        try:
            snaps = self._snap()
        except Exception:
            # 启动/快照失败不得把 main 预留闩锁留成永久 True（否则手动/目标/重试全卡死）
            with self._win_lock:
                if can_main:
                    self._main_pending = False
            raise
        self._sync_game_from_snaps(snaps, mode)
        try:
            self._apply_ws_caps(snaps)
        except Exception:
            pass
        # 紧急在周期起点触发：本窗不做常规 main/IO/combine，避免重复进程轮。
        if m and _emergency_active(m) and not self.cleaner._manual_run:
            self._emergency_done_cycle = True
            self._launch_emergency(snaps, mode, ops)
            with self._win_lock:
                if can_main:
                    self._main_pending = False
            return
        if can_main:
            self._submit_main(mode, ops, snaps, m, reserved=True)
        self._submit_io(mode, ops)
        self._submit_combine(mode, ops)

    def _sync_game_from_snaps(self, snaps, mode):
        try:
            self.cleaner.sync_game_mode(snaps, mode)
        except Exception:
            pass
        if self.cleaner.game_mode:
            with self._win_lock:
                self._window_game_seen = True

    def _submit_main(self, mode, ops, snaps, m, reserved=False):
        with self._win_lock:
            if self._manual_active and not reserved:
                self._main_pending = False
                return False
            if self._main_pending and not reserved:
                return False
            self._main_pending = True
            self._main_done = False
            self._main_window = self._window_id
            win = self._window_id
        agg = self.judger.aggressiveness
        try:
            if m:
                agg = self.judger.update_pressure(m.get('pct', 0.0))
        except Exception:
            pass
        deadline = time.time() + max(6.0, min(25.0, self._interval - 5.0))
        fut = self._lanes['process'].submit(self._main_job, win, snaps, mode, ops, agg, deadline)
        if fut is None:
            with self._win_lock:
                self._main_pending = False
            return False
        with self._win_lock:
            self._main_future = fut
        fut.add_done_callback(lambda f, w=win: self._on_main_done(w, f))
        return True

    def _main_job(self, win, snaps, mode, ops, agg, deadline):
        return self.cleaner.run_process(snaps, self.learner, mode, operations=ops,
                                        aggressiveness=agg, allow_layer3=True,
                                        deadline=deadline, set_mode=True)

    def _on_main_done(self, win, fut):
        res = None
        err = None
        try:
            res = fut.result()
        except Exception as e:
            err = e
        with self._win_lock:
            current = (win == self._window_id)
            if res:
                self._ledger.add_freed('proc', res.get('freed_bytes', res.get('net_freed', 0)))
                if current:
                    self._cycle_l2 = list(res.get('layer2', []) or [])
                    self._last_process_freed = int(res.get('net_freed', 0) or 0)
                    self._last_process_ws = None
                    if res.get('trim_deferred'):
                        self._window_trim_deferred = True
                    try:
                        self._window_agg_max = max(self._window_agg_max, float(res.get('aggressiveness') or 0.0))
                    except Exception:
                        pass
                    self._main_done = True
                else:
                    # 2026-12-19（D5-L2.1）：旧窗主轮跨报告边界后完成——结果按完成时间已入本账本；
                    # 本窗视为主轮已覆盖，避免「不补交 + _main_done 恒 False」→ main/base 恒 pending。
                    self._main_done = True
            else:
                if current:
                    self._window_fault = 'main:%r' % (err,)
                else:
                    self._window_fault = 'main_carry:%r' % (err,)
        if res is not None:
            # 先占住 base，再放行 target；跨窗时把 base 提交给当前窗（结果按完成时间归属本账本）
            self._submit_base(self._window_id)
            with self._win_lock:
                self._main_pending = False
        else:
            with self._win_lock:
                self._main_pending = False
            if current:
                with self._win_lock:
                    self._base_pending = False
                    self._base_done = False

    def _submit_base(self, win):
        with self._win_lock:
            if self._base_pending:
                return
            self._base_pending = True
            self._base_done = False
            self._base_window = win
            mode = self._window_mode
            ops = list(self._window_ops)
        game = self.cleaner.game_mode
        fut = self._lanes['memory'].submit(self._base_mem_job, mode, ops, game)
        if fut is None:
            with self._win_lock:
                self._base_pending = False
            return
        with self._win_lock:
            self._base_mem_future = fut
        fut.add_done_callback(lambda f, w=win: self._on_base_mem_done(w, f))

    def _base_mem_job(self, mode, ops, game):
        with self.cleaner._exec_lock:
            return system_ops.memory_base(self.cleaner, mode, ops, game=game)

    def _base_reclaim_job(self, mode, ops, game):
        with self.cleaner._exec_lock:
            return system_ops.reclaim_base(self.cleaner, mode, ops, game=game)

    def _on_base_mem_done(self, win, fut):
        res = None
        try:
            res = fut.result()
        except Exception as e:
            with self._win_lock:
                if win == self._window_id:
                    self._window_fault = 'base_mem:%r' % (e,)
        if res:
            self._ledger.add(res)
        with self._win_lock:
            current = (win == self._window_id)
            mode = self._window_mode
            ops = list(self._window_ops)
        if res is not None and mode in ('full', 'extreme') and current:
            game = self.cleaner.game_mode
            f2 = self._lanes['reclaim'].submit(self._base_reclaim_job, mode, ops, game)
            if f2 is not None:
                f2.add_done_callback(lambda f, w=win: self._on_base_reclaim_done(w, f))
                return
            with self._win_lock:
                self._window_fault = 'base_reclaim_submit'
        self._finish_base(win, ok=(res is not None))

    def _on_base_reclaim_done(self, win, fut):
        try:
            res = fut.result()
            self._ledger.add(res)
        except Exception as e:
            with self._win_lock:
                if win == self._window_id:
                    self._window_fault = 'base_reclaim:%r' % (e,)
        self._finish_base(win, ok=("res" in locals() and res is not None))

    def _finish_base(self, win, ok=True):
        with self._win_lock:
            if win == self._window_id:
                self._base_pending = False
                self._base_done = True
            elif self._base_pending and self._base_window == win:
                # 2026-12-19（D5-L2.1）：旧窗基础跨边界完成——成功则视本窗基础已完成（防 base 恒 pending）；
                # 失败则记 fault（不学习但不留永久 pending）。
                self._base_pending = False
                if ok:
                    self._base_done = True
                else:
                    self._window_fault = 'base_carry'

    def _submit_io(self, mode, ops):
        auth = system_ops.auth_ops(mode, ops)
        game = self.cleaner.game_mode
        if game or not (auth & {'volume', 'filecache'}):
            with self._win_lock:
                self._io_done = True
                self._io_future = None
            return
        if self._lanes['io'].busy:
            with self._win_lock:
                # 旧窗 IO 在途：本窗不再提交，避免旧回调清不掉新窗 done 闩锁。
                # lane 仍 busy 时 pending 会标 io，闭合自然延后。
                self._io_done = True
                self._io_future = None
            return
        with self._win_lock:
            self._io_done = False
            self._io_window = self._window_id
        fut = self._lanes['io'].submit(self._io_job, mode, ops, game)
        if fut is None:
            with self._win_lock:
                self._io_done = True
            return
        with self._win_lock:
            self._io_future = fut
        fut.add_done_callback(lambda f, w=self._window_id: self._on_io_done(w, f))

    def _io_job(self, mode, ops, game):
        return system_ops.io_round(self.cleaner, mode, ops, game=game)

    def _on_io_done(self, win, fut):
        try:
            res = fut.result()
            self._ledger.add(res)
        except Exception as e:
            with self._win_lock:
                if win == self._window_id:
                    self._window_fault = 'io:%r' % (e,)
        with self._win_lock:
            if win == self._window_id:
                self._io_done = True
                self._io_future = None

    def _submit_combine(self, mode, ops):
        if mode not in ('full', 'extreme') or self.cleaner.game_mode or not system_ops.combine_allowed(mode, CFG.get('combine_enabled', True)):
            with self._win_lock:
                self._combine_done = True
                return
        try:
            _ok = self.cleaner._combine_eligible()
        except Exception:
            _ok = False
        if not _ok:
            with self._win_lock:
                self._combine_done = True
                return
        if self._lanes['combine'].busy:
            with self._win_lock:
                self._combine_done = True
                return
        with self._win_lock:
            self._combine_done = False
            self._combine_window = self._window_id
        fut = self._lanes['combine'].submit(self._combine_job)
        if fut is None:
            with self._win_lock:
                self._combine_done = True
            return
        with self._win_lock:
            self._combine_future = fut
        fut.add_done_callback(lambda f, w=self._window_id: self._on_combine_done(w, f))

    def _combine_job(self):
        r = system_ops._new('combine')
        system_ops.run_combine(self.cleaner, r)
        return r

    def _on_combine_done(self, win, fut):
        try:
            res = fut.result()
            self._ledger.add(res)
        except Exception as e:
            with self._win_lock:
                if win == self._window_id:
                    self._window_fault = 'combine:%r' % (e,)
        with self._win_lock:
            if win == self._window_id:
                self._combine_done = True
                self._combine_future = None

    # ── TargetController 决策入口（不直接执行内核操作）──

    def _target_quiet(self, now_mono=None):
        now_mono = time.monotonic() if now_mono is None else now_mono
        with self._win_lock:
            left = float(self._next_tick_mono) - now_mono
        return left < self._target_quiet_s

    def _target_legal(self, mode, ops):
        auth = system_ops.auth_ops(mode, ops)
        # 目标 EWS（global/shell）必须与 modified 配对；无 modified 时只允许 modified/standby
        return bool(('modified' in auth) or ('standby' in auth))

    def _target_priority_now(self, mode, pct, now_wall=None):
        try:
            from core.modes import get_policy as _get_policy, effective_target as _et
            policy = _get_policy(mode)
        except Exception:
            return False
        try:
            tgt = self._target_controller._target_for(mode) if self._target_controller else _et(mode)
        except Exception:
            tgt = _et(mode)
        _mg = policy.trigger_margin
        try:
            from core.adaptive import ADAPT as _ADMD
            _mg = _ADMD.margin_for(mode, _mg)
        except Exception:
            pass
        trigger = max(0.0, tgt - _mg)
        if pct <= trigger:
            return False
        if self.cleaner.game_mode or self.cleaner._manual_run:
            return False
        with self._win_lock:
            if self._main_pending or self._base_pending or self._emergency_pending:
                return False
            if self._target_pending:
                return False
            if self._window_emergency_seen:
                return False
        if self._target_quiet():
            return False
        if self._target_controller is None or not self._target_controller.can_start(mode):
            return False
        ops = self._ops_now()
        if not self._target_legal(mode, ops):
            return False
        lane = self._lanes['reclaim'] if mode in ('full', 'extreme') else self._lanes['memory']
        return not lane.busy

    def _tgt_note_block(self, code):
        """6.0.151：统计目标事务被挡原因（每 tick 一次，D 行 tb=）。"""
        try:
            d = getattr(self, "_tgt_block", None)
            if d is None:
                d = self._tgt_block = {}
            d[code] = int(d.get(code, 0)) + 1
        except Exception:
            pass

    def request_target(self, mode, pct, now):
        """TargetController 调用：满足全部边界时提交单飞目标事务；不排队。"""
        if not self._running or self.cleaner._manual_run or self._manual_active or self.cleaner.game_mode:
            self._tgt_note_block("run/game/manual")
            return False
        if mode not in ('normal', 'deep', 'full', 'extreme'):
            self._tgt_note_block("mode")
            return False
        with self._win_lock:
            if self._main_pending or self._base_pending or self._emergency_pending:
                self._tgt_note_block("main")
                return False
            if self._target_pending:
                self._tgt_note_block("tgtpend")
                return False
            if self._window_emergency_seen:
                self._tgt_note_block("emerg")
                return False
            win = self._window_id
        if self._target_quiet():
            self._tgt_note_block("quiet")
            return False
        if self._target_controller is None or not self._target_controller.can_start(mode, now):
            self._tgt_note_block("cd")
            return False
        with self._win_lock:
            if mode != self._window_mode:
                self._tgt_note_block("mode")
                return False
            ops = list(self._window_ops)
        if not self._target_legal(mode, ops):
            self._tgt_note_block("ops")
            return False
        from core.modes import get_policy as _get_policy
        policy = _get_policy(mode)
        if mode == 'extreme':  # D4-L1.3：仅 extreme 走全局回收；full 改走保护前台的 memory_target
            lane = self._lanes['reclaim']
            if lane.busy:
                self._tgt_note_block("lane")
                return False
            with self._win_lock:
                self._window_agg_max = max(self._window_agg_max, 0.8)
            fn = lambda: system_ops.reclaim_transaction(self.cleaner, mode, ops, base=False, game=False)
        else:
            lane = self._lanes['memory']
            if lane.busy:
                self._tgt_note_block("lane")
                return False
            shell_due = False
            if mode in ('deep', 'full'):  # D4-L1.3：full 也走保护前台的壳层（间隔 2s）
                _sival = float(policy.shell_interval_s)
                try:
                    from .adaptive import ADAPT as _AD7
                    _sival = _sival * float(_AD7.cooldown_mul(mode))
                except Exception:
                    pass
                shell_due = (time.time() - float(getattr(self, '_last_shell_end', 0.0) or 0.0)) >= max(1.0, _sival)
            fn = lambda: system_ops.memory_target(self.cleaner, mode, ops, game=False, shell_due=shell_due)
        def _job():
            with self.cleaner._exec_lock:
                return fn()
        with self._win_lock:
            self._target_pending = True
        fut = lane.submit(_job)
        if fut is None:
            with self._win_lock:
                self._target_pending = False
            self._tgt_note_block("submit")
            return False
        self._target_tx_n += 1
        fut.add_done_callback(lambda f, m=mode, w=win: self._on_target_done(m, w, f))
        return True

    def _on_target_done(self, mode, win, fut):
        try:
            res = fut.result()
        except Exception as e:
            res = None
            with self._win_lock:
                if win == self._window_id:
                    self._window_fault = 'target:%r' % (e,)
        if res:
            self._ledger.add(res)
            if int(res.get('shell_rounds') or 0) > 0:
                self._last_shell_end = time.time()
            gain = int(res.get('freed') or 0)
        else:
            gain = 0
        try:
            if self._target_controller is not None:
                self._target_controller.note_target_result(mode, gain)
        except Exception:
            pass
        try:
            self._tx_win_n = int(getattr(self, "_tx_win_n", 0) or 0) + 1
            self._tx_win_gain = int(getattr(self, "_tx_win_gain", 0) or 0) + int(gain or 0)
        except Exception:
            pass
        with self._win_lock:
            self._target_pending = False

    # ── 紧急 / gap / 配置 / 周期 ──

    def _launch_emergency(self, snaps=None, mode=None, ops=None):
        if self._emergency_pending or self.cleaner._manual_run:
            return False
        with self._win_lock:
            self._window_emergency_seen = True
            self._emergency_pending = True
            self._emergency_done_cycle = True
        if snaps is None:
            snaps = self._snap()
        if mode is None:
            with self._win_lock:
                mode = self._window_mode
        if ops is None:
            with self._win_lock:
                ops = list(self._window_ops)
        fut = self._lanes['emergency'].submit(self._emergency_job, snaps, mode, list(ops))
        if fut is None:
            with self._win_lock:
                self._emergency_pending = False
            return False
        with self._win_lock:
            self._emergency_future = fut
        fut.add_done_callback(lambda f: self._on_emergency_done(f))
        return True

    def _emergency_job(self, snaps, mode, ops):
        with self.cleaner._exec_lock:
            # extreme 的紧急清理同样遵守“忽略勾选/强制全开”的模式哲学
            _ops_use = None if mode == 'extreme' else ops
            _saved = self.judger.cfg.get('efis_params')
            try:
                self.judger.cfg['efis_params'] = self.efis.get_params('full')
                try:
                    _m = winapi.get_memory_status() or {}
                    agg = self.judger.update_pressure(_m.get('pct', 0.0))
                except Exception:
                    agg = 0.8
                r = self.cleaner.run_process(snaps, self.learner, 'full', operations=_ops_use,
                                             aggressiveness=agg, allow_layer3=True,
                                             deadline=time.time() + 25, set_mode=False)
                sysr = system_ops.emergency_round(self.cleaner, _ops_use, game=self.cleaner.game_mode)
                return {'proc': r, 'system': sysr}
            finally:
                if _saved is not None:
                    self.judger.cfg['efis_params'] = _saved

    def _on_emergency_done(self, fut):
        try:
            res = fut.result()
            if res:
                self._ledger.add_freed('proc', (res.get('proc') or {}).get('freed_bytes', 0))
                self._ledger.add(res.get('system') or {})
        except Exception as e:
            with self._win_lock:
                self._window_fault = 'emergency:%r' % (e,)
        with self._win_lock:
            self._emergency_pending = False
            self._emergency_future = None
            self._cycle_log_groups.append(['紧急触发清理(full模式)'])

    def _fast_trim_tick(self, snaps, mode, m):
        with self._win_lock:
            if float(self._next_tick_mono) - time.monotonic() < 2.0:
                return
        if self.cleaner._manual_run or self._target_priority_now(mode, float((m or {}).get('pct', 0.0))):
            return
        with self._win_lock:
            if self._main_pending or self._base_pending or self._emergency_pending:
                return
        gate = self.cleaner._exec_lock
        if not gate.acquire(blocking=False):
            return
        try:
            _f0 = int(self.cleaner.stats.get('freed_bytes', 0) or 0)
            _ft_hits = 0
            _ft_tries = 0
            for ft_pid in list(self.cleaner._fast_track)[:5]:
                if ft_pid in self.cleaner.judger._game_pid_set:
                    self.cleaner._fast_track.pop(ft_pid, None)
                    continue
                _ft_snap = next((s for s in snaps if s.pid == ft_pid), None)
                if _ft_snap is None:
                    self.cleaner._fast_track.pop(ft_pid, None)
                    continue
                _ft_tries += 1
                if not self.cleaner.fast_retrim(ft_pid, self.cleaner._fast_track.get(ft_pid), snap=_ft_snap):
                    self.cleaner._fast_track.pop(ft_pid, None)
                else:
                    _ft_hits += 1
                    _ft_map = self.cleaner._fast_track
                    if ft_pid in _ft_map:
                        _ft_map[ft_pid] = _ft_map.pop(ft_pid)
            _df = max(0, int(self.cleaner.stats.get('freed_bytes', 0) or 0) - _f0)
            if _df:
                self._ledger.add_freed('proc', _df)
            self._fast_trims += _ft_hits
            self._fast_track_tries += _ft_tries
        finally:
            gate.release()

    def _submit_gap(self, snaps, mode, ops):
        with self._win_lock:
            if float(self._next_tick_mono) - time.monotonic() < 6.0:  # D4-L1.1：gap deadline 5s+1s 余量，防跨报告边界
                return
        if self._lanes['process'].busy or self._target_priority_now(mode, float((winapi.get_memory_status() or {}).get('pct', 0.0))):
            return
        with self._win_lock:
            if self._main_pending or self._base_pending or self._emergency_pending:
                return
            win = self._window_id
        deadline = time.time() + 5.0
        self._gap_mode = mode
        fut = self._lanes['process'].submit(self._gap_job, snaps, ops, deadline, mode)
        if fut is None:
            return
        self._gap_rounds += 1
        fut.add_done_callback(lambda f: self._on_gap_done(f))

    def _gap_job(self, snaps, ops, deadline, mode='normal'):
        # extreme 的 gap 轮也走 extreme 守卫（full 守卫、忽略勾选、满强度）；normal/deep/full 保持轻量 normal 守卫。
        _gap_mode = 'extreme' if mode == 'extreme' else 'normal'
        return self.cleaner.run_process(snaps, self.learner, _gap_mode, operations=ops,
                                        allow_layer3=False, deadline=deadline,
                                        set_mode=False, internal_gap=True)

    def _on_gap_done(self, fut):
        try:
            res = fut.result()
            self._ledger.add_freed('proc', res.get('freed_bytes', res.get('net_freed', 0)))
            _l2 = res.get('layer2', []) or []
            trimmed_n = len([t for t in _l2 if t[1]])
            release = sum(t[2] for t in _l2 if len(t) >= 3 and t[1])
            per_proc = release / max(trimmed_n, 1)
            prev = float(getattr(self, '_gap_prev_per_proc', 0.0) or 0.0)
            gap = float(getattr(self, '_gap_seconds_eff', 12.0) or 12.0)
            if prev > 0 and trimmed_n > 0:
                if per_proc > prev * 1.3:
                    gap = max(8.0, gap - 2)
                elif per_proc < prev * 0.7 and not get_policy(getattr(self, '_gap_mode', 'normal')).target_b_first:
                    gap = min(20.0, gap + 3)
            self._gap_prev_per_proc = per_proc
            self._gap_seconds_eff = gap
        except Exception:
            pass

    def _sync_runtime_cfg(self, now):
        if now - float(getattr(self, '_config_checked', 0.0) or 0.0) < 5.0:
            return
        self._config_checked = now
        try:
            mtime = os.path.getmtime(_config.CONFIG_PATH)
            if mtime == self._cfg_mtime:
                return
            self._cfg_mtime = mtime
            fresh = _config.load()
            _log_old = bool(CFG.get('log_to_file'))
            CFG.update(fresh)
            _log_new = bool(CFG.get('log_to_file'))
            if _log_new != _log_old:
                (_log_open if _log_new else _log_close)()
            for _k in RUNTIME_CFG_KEYS:
                _v = CFG.get(_k)
                self.judger.cfg[_k] = list(_v) if isinstance(_v, list) else _v
            self.judger.cfg['efis_params'] = self.efis.get_params()
            self.judger.sync_pid_from_cfg()
        except Exception as e:
            import sys; print(f"[MemWise] 配置加载异常: {e}", file=_ERR)

    def _gap_tick(self, snaps, m):
        with self._win_lock:
            mode = self._window_mode
            ops = list(self._window_ops)
        self._sync_game_from_snaps(snaps, mode)
        if self.cleaner.game_mode:
            with self._win_lock:
                self._window_game_seen = True
        if m and _emergency_active(m) and not self._emergency_done_cycle and not self.cleaner._manual_run:
            self._launch_emergency(snaps, mode, ops)
        self._fast_trim_tick(snaps, mode, m)
        now_mono = time.monotonic()
        if now_mono >= float(getattr(self, '_gap_next_mono', 0.0) or 0.0):
            self._submit_gap(snaps, mode, ops)
            self._gap_next_mono = now_mono + max(1.0, float(getattr(self, '_gap_seconds_eff', 12.0) or 12.0))

    def _pending_flags(self):
        p = []
        with self._win_lock:
            if not self._main_done or self._main_pending:
                p.append('main')
            if not self._base_done or self._base_pending:
                p.append('base')
            if self._window_game_seen:
                p.append('game')
            if self._window_emergency_seen or self._emergency_pending:
                p.append('emergency')
            if self._window_trim_deferred:
                p.append('deferred')
            if self._window_fault:
                p.append('fault')
            if self._manual_active:
                p.append('manual')
            if self._target_pending:
                p.append('target')
            if not self._io_done:
                p.append('io')
            if not self._combine_done:
                p.append('comb')
        if self._lanes:
            if self._lanes['reclaim'].busy:
                p.append('reclaim')
            if self._lanes['memory'].busy:
                p.append('mem')
            if self._lanes['process'].busy:
                p.append('proc')
            if self._lanes['io'].busy:
                p.append('io')
            if self._lanes['combine'].busy:
                p.append('comb')
            if self._lanes['emergency'].busy:
                p.append('emergency')
        out = []
        for x in p:
            if x not in out:
                out.append(x)
        return out

    def _is_closed(self):
        # 单一权威：pending 为空 ⇔ 闭合（报告与 T1 末列同源，避免两锁两快照错位）。
        return not self._pending_flags()

    def _build_o(self, ledger):
        agg = {}
        for rec in ledger.get('records') or []:
            src = rec.get('source') or '?'
            op = rec.get('op') or '?'
            key = (src, op)
            a = agg.setdefault(key, {'count': 0, 'total': 0, 'last': 0, 'time': 0.0,
                                     'success': 0, 'pre': None, 'pages': 0, 'combine_ms': 0.0})
            a['count'] += int(rec.get('count') or 0)
            a['total'] += int(rec.get('total') or 0)
            a['last'] = int(rec.get('last') or 0)
            a['time'] += float(rec.get('time') or 0.0)
            a['success'] += int(rec.get('success') if rec.get('success') is not None else (rec.get('count') or 0))
            if rec.get('pre_mb') is not None:
                a['pre'] = rec.get('pre_mb')
            if rec.get('pages') is not None:
                a['pages'] += int(rec.get('pages') or 0)
            if rec.get('combine_ms') is not None:
                a['combine_ms'] += float(rec.get('combine_ms') or 0.0)
        parts = []
        for (src, op), a in sorted(agg.items()):
            code = 'cb' if src == 'combine' else op
            s = '%s.%s:%d,%.1f,%.1f,%.2f,%d' % (
                src, code, a['count'], a['total'] / (1 << 20), a['last'] / (1 << 20),
                a['time'], a['success'])
            if a['pre'] is not None:
                s += ',%.1f' % a['pre']
            if src == 'combine':
                s += ',%d,%.0f' % (a['pages'], a['combine_ms'])
            parts.append(s)
        return 'O|' + ('|'.join(parts) if parts else '-')

    def _log_c_line(self, mode, freed_mb, net_mb, cycle_standby, delta, m, closed, ledger):
        try:
            s = self.cleaner.summary()
            _top = sorted([t for t in (self._cycle_l2 or []) if len(t) >= 3 and t[1]],
                          key=lambda t: -t[2])[:3]
            _top_s = ','.join('%s:%.0f' % (str(getattr(t[0], 'name', '?'))[:10], t[2] / (1 << 20)) for t in _top) or '-'
            _rs = getattr(self.cleaner, '_cycle_reasons', {}) or {}
            _rs_s = ','.join('%s:%d' % (self._reason_code(k), v) for k, v in sorted(_rs.items(), key=lambda kv: -kv[1])[:8]) or '-'
            _e = self._cycle_eris_result or {}
            _scores = ','.join('%.0f' % x for x in (_e.get('scores') or [])) or '-'
            _raws = ','.join(('-' if x is None else '%.4g' % x) for x in (_e.get('raws') or [])) or '-'
            _valid = ','.join(str(j) for j in (_e.get('valid') or [])) or '-'
            _cal = self._eris_calib.get('modes', {}).get(mode, {}).get('n', '?')
            _ops = delta.get('ops5', {})
            _probe = self._cycle_probe or (0, 0)
            _avg = (delta.get('trim_rounds', 0) / float(self._cycle_trimmed)) if self._cycle_trimmed else 0.0
            _line = 'C|%d|%.1f|%d|%d|%d/%d|%.1f|%s|%s|%s|%d|%.1f|%.0f|%s|%s|%s|%.0f|%s' % (
                int(round(freed_mb)), float(net_mb), int(cycle_standby), int(self._cycle_trimmed),
                _probe[0], _probe[1], _avg,
                '%d,%d,%d,%d,%d' % (_ops.get('standby', 0), _ops.get('modified', 0),
                                    _ops.get('filecache', 0), _ops.get('volume', 0), _ops.get('registry', 0)),
                _top_s, _rs_s, (m or {}).get('pct', 0),
                ((m or {}).get('avail', 0) or 0) / (1 << 30),
                float(_e.get('total', 0.0)) if closed else 0.0,
                _scores if closed else '-', _raws if closed else '-', _valid if closed else '-',
                float(_e.get('k', 0.0)) if closed else 0.0, _cal if closed else '-')
            _log_write('清理', _line, raw=True)
        except Exception:
            pass

    def _log_b_line(self, mode, ledger, tgt):
        try:
            _t = dict(tgt or {})
            _bl = 'B|%s|%.0f|%.1f|%.1f|%.1f|%d/%d|%d/%d|%d|%.2f' % (
                mode, float(_t.get('target', 0.0)), float(_t.get('avg', 0.0)),
                float(_t.get('min', 0.0)), float(_t.get('max', 0.0)),
                int(_t.get('above', 0)), int(_t.get('ticks', 0)),
                int(ledger.get('global_rounds', 0)), int(ledger.get('shell_rounds', 0)),
                int(_t.get('guard_skips', 0)), float(_t.get('cpu', 0.0)))
            _log_write('清理', _bl, raw=True)
        except Exception:
            pass

    def _log_win_diag(self, mode, closed, pending_text, delta, stats, tgt, snap, m, freed_mb, net_mb):
        """2026-12-19 6.0.142：四模式每窗诊断行 D（可机读；不改 T1/C/B/O 列）。"""
        try:
            _sw = (getattr(self.cleaner, "_full_sweep_diag", None) or {}) if mode == "full" else {}
            _src = snap.get("sources") or {}
            _srcs = ",".join("%s:%.0f" % (k, float(v) / (1 << 20)) for k, v in sorted(_src.items(), key=lambda kv: -kv[1]) if v) or "-"
            _rs = getattr(self.cleaner, "_cycle_reasons", {}) or {}
            _rs_s = ",".join("%s:%d" % (self._reason_code(k), v) for k, v in sorted(_rs.items(), key=lambda kv: -kv[1])[:8]) or "-"
            _tc = getattr(self, "_target_controller", None)
            _ls = 0; _cd = 0.0
            try:
                _ls = int((_tc._low_streak or {}).get(mode, 0) or 0)
                _cd = float(_tc.cooldown_for(mode))
            except Exception:
                pass
            _t = tgt or {}
            _pr = self._cycle_probe or (0, 0)
            _bl = _sw.get("blocks") or {}
            _pfb = getattr(self.cleaner, "_prio_fail_by_name", {}) or {}
            _tbd = getattr(self, "_tgt_block", {}) or {}
            _tb_s = ",".join("%s:%d" % (k, v) for k, v in sorted(_tbd.items(), key=lambda kv: -kv[1])[:6]) or "-"
            _pf_s = ",".join("%s:%d" % (k, v) for k, v in sorted(_pfb.items(), key=lambda kv: -kv[1])[:5]) or "-"
            try:
                _sns = getattr(self, "_last_snaps", []) or []
                _fgp = getattr(self.judger, "_fg_protect_pids", set()) or set()
                _fgw = sum(int(getattr(x, "ws", 0) or 0) for x in _sns if x.pid in _fgp) / (1 << 20)
                _allw = sum(int(getattr(x, "ws", 0) or 0) for x in _sns) / (1 << 20)
            except Exception:
                _fgw = _allw = 0.0
            _ui25 = 0
            _ui150 = 0
            _uiw = "-"
            try:
                from . import latency as _lat
                _ui_s, _ui25, _ui150, _uiw = _lat.take_fields()
            except Exception:
                _ui_s = "-"
            _d = "D|mode=%s|closed=%d|pending=%s|pct=%.1f|avail=%.2f|agg=%.2f|dur=%.0f|"                  "b=%.1f/%.1f/%.1f|over=%d/%d|target=%.0f|freed=%.0f|net=%.0f|src=%s|"                  "l2=%d|fail=%d|probe=%d/%d|rounds=%d|l3=%d|deepen=%d|rb=%d/%d|"                  "sweep=%d/%d/%d/%d/%.0f|block=%s|skip=%s|"                  "ops=%d,%d,%d,%d,%d|sys=%d/%d/%d|low=%d|cd=%.0f|theta=%.2f/%.2f|pf=%.0f|prio=%d/%d/%d|tx=%d/%.0f|priof=%s|tb=%s" % (
                mode, 1 if closed else 0, pending_text or "-",
                float(stats.get("mem_pct", 0)), float(stats.get("avail", 0)) / (1 << 30), float(stats.get("agg", 0)),
                float(stats.get("cycle_duration", 0)), float(_t.get("avg", 0)), float(_t.get("min", 0)), float(_t.get("max", 0)),
                int(_t.get("above", 0)), int(_t.get("ticks", 0)), float(_t.get("target", 0)),
                float(freed_mb), float(net_mb), _srcs,
                int(delta.get("ws_trim", 0)), int(delta.get("failed_feedback", 0)),
                int(_pr[0]), int(_pr[1]), int(delta.get("trim_rounds", 0)), int(delta.get("layer3_ran", 0)),
                int(delta.get("deepen_cnt", 0)), int(delta.get("full_rebound_cand", 0)), int(delta.get("full_rebound_hits", 0)),
                int(_sw.get("cand", 0)), int(_sw.get("picked", 0)), int(_sw.get("tried", 0)), int(_sw.get("hits", 0)),
                float(_sw.get("freed", 0)) / (1 << 20),
                "fg%d,cpu%d,io%d,act%d,done%d,core%d,cap%d,sm%d" % (int(_bl.get("fg", 0)), int(_bl.get("cpu", 0)), int(_bl.get("io", 0)), int(_bl.get("act", 0)), int(_bl.get("done", 0)), int(_bl.get("core", 0)), int(_bl.get("cap", 0)), int(_bl.get("small", 0))) if _bl else "-",
                _rs_s,
                int(delta.get("standby", 0)), int(delta.get("modified", 0)), int(delta.get("filecache", 0)),
                int(delta.get("volume", 0)), int(delta.get("registry", 0)),
                int(snap.get("global_rounds", 0)), int(snap.get("shell_rounds", 0)), int(snap.get("combine_pages", 0)),
                _ls, _cd, float(stats.get("theta_mean", 0)), float(stats.get("theta_above_06", 0)),
                float(getattr(self, "_cycle_pf", 0.0)),
                int(getattr(self.cleaner, "_prio_set_n", 0) or 0), int(getattr(self.cleaner, "_prio_restored_n", 0) or 0),
                int(getattr(self.cleaner, "_prio_fail_n", 0) or 0),
                int(getattr(self, "_tx_win_n", 0) or 0), float(getattr(self, "_tx_win_gain", 0) or 0) / (1 << 20), _pf_s, _tb_s)
            _d = _d + "|ws=%.0f/%.0f|ui=%s|ui25=%d|ui150=%d|uiw=%s" % (_fgw, _allw, _ui_s, _ui25, _ui150, _uiw)
            try:
                from .adaptive import ADAPT as _ADP
                _d = _d + "|ai=%s" % _ADP.stat_str(mode)
                try:
                    from core.modes import get_policy as _gpz
                    _d = _d + "|mg=%.1f" % _ADP.margin_for(mode, _gpz(mode).trigger_margin)
                except Exception:
                    pass
                try:
                    _ivh = getattr(self.cleaner, "_iv_hist", None)
                    if _ivh:
                        _d = _d + "|iv=%.2f" % float(sorted(_ivh)[len(_ivh)//2])
                        _ivh.clear()
                    _ad5 = getattr(_ADP, "_st", {}).get(mode) or {}
                    _d = _d + "|cq=%d/%d" % (int(_ad5.get("cq_left", 0) or 0), int(_ad5.get("cq_tries", 0) or 0))
                except Exception:
                    pass
                from .procscore import PROCSCORE as _PSC
                _d = _d + "|ps=%s" % _PSC.stat_str(mode)
                try:
                    _psxf = _PSC.flow(mode)
                    _psxmap = getattr(self, "_psx_prev_diag", None)
                    if not isinstance(_psxmap, dict):
                        _psxmap = {}
                    _psxp = _psxmap.get(mode, (0, 0, 0))
                    _d = _d + "|psx=%d/%d/%d" % tuple(int(_psxf[i]) - int(_psxp[i]) for i in range(3))
                    _psxmap[mode] = _psxf
                    self._psx_prev_diag = _psxmap
                except Exception:
                    pass
                try:
                    from .scoreweights import SORTW as _SORTW
                    _d = _d + "|sw=%s" % _SORTW.stat_str()
                    _ftnow = int(getattr(self, "_fast_trims", 0) or 0)
                    _ftprev = int(getattr(self, "_ft_prev_diag", 0) or 0)
                    _fttrynow = int(getattr(self, "_fast_track_tries", 0) or 0)
                    _fttryprev = int(getattr(self, "_ft_try_prev_diag", 0) or 0)
                    _ftaddnow = int(getattr(self.cleaner, "_ft_added_n", 0) or 0)
                    _ftaddprev = int(getattr(self, "_ft_add_prev_diag", 0) or 0)
                    _d = _d + "|ft=%d/%d/%d" % (max(0, _ftnow - _ftprev), max(0, _fttrynow - _fttryprev), max(0, _ftaddnow - _ftaddprev))
                    self._ft_prev_diag = _ftnow
                    self._ft_try_prev_diag = _fttrynow
                    self._ft_add_prev_diag = _ftaddnow
                except Exception:
                    pass
                try:
                    _tcl = getattr(self, "_target_controller", None)
                    if _tcl is not None:
                        _d = _d + "|ly=%.1f" % (float(_tcl.low_yield_bytes(mode)) / (1 << 20))
                except Exception:
                    pass
            except Exception:
                pass
            _log_write("诊断", _d, raw=True)
            try:
                from . import uxprobe as _uxp
                if _uxp.mark_once("first_window"):
                    _diag_log("UX|first_window|at=%.0fms" % _uxp.elapsed_ms())
            except Exception:
                pass
        except Exception:
            pass

    def _report_cycle(self, now_mono, now_wall):
        # 先对配置快照，保证 pending/closed 同源；防 GUI 直接改 CFG 或热加载漏判。
        with self._win_lock:
            mode = self._window_mode
            win = self._window_id
            snap = self._ledger.snapshot()
            # D5-L4.1：同锁取快照并换新账本——报告收口期间完成的量归下一窗，不再被 2650 的 reset 吞掉
            self._ledger = WindowLedger()
            win_start = self._window_avail_start
            game_seen = self._window_game_seen
            emergency_seen = self._window_emergency_seen
            deferred = self._window_trim_deferred
            fault = self._window_fault
        try:
            m = winapi.get_memory_status() or {}
        except Exception:
            m = {}
        try:
            tgt = self._target_controller.window_stats(reset=True) if self._target_controller else {}
        except Exception:
            tgt = {}
        pending = self._pending_flags()
        closed = (not pending)
        pending_text = ','.join(pending) if pending else '-'
        # 模式/操作切换从下一窗口生效；本窗仍按旧模式完成并正常计算效率，只提示变化。
        mode_switch_note = ''
        try:
            if self._mode_now() != mode:
                mode_switch_note = ' · 下回合清理模式：%s→%s' % (mode, self._mode_now())
            if self._ops_key_now() != (self._window_ops_key or ()):
                mode_switch_note += ' · 下回合清理操作已变更'
        except Exception:
            mode_switch_note = ''
        freed_b = int(snap.get('freed') or 0)
        freed_mb = freed_b / (1 << 20)
        net_mb = max(0.0, (float(m.get('avail') or 0) - float(win_start)) / (1 << 20))
        s = self.cleaner.summary()
        prev = self._prev_stats or {}
        keys = ('ws_trim', 'failed_feedback', 'layer3_ran', 'deepen_cnt', 'deepen_extra',
                'trim_rounds', 'probe', 'probe_pf_fail', 'probe_incomplete',
                'standby', 'modified', 'filecache', 'volume', 'registry',
                'full_rebound_cand', 'full_rebound_hits',
                'full_sweep_cand', 'full_sweep_hits', 'full_sweep_bytes', 'full_sweep_tried')
        delta = {k: max(0, int(s.get(k, 0) or 0) - int(prev.get(k, 0) or 0)) for k in keys}
        self._prev_stats = dict(s)
        probe_ok = delta['probe']
        probe_total = probe_ok + delta['probe_pf_fail'] + delta['probe_incomplete']
        self._cycle_trimmed = delta['ws_trim']
        self._cycle_failed = delta['failed_feedback']
        self._cycle_probe = (probe_ok, probe_total)
        self._cycle_freed_mb = freed_mb
        self._cycle_net_drop_mb = net_mb
        self._cycle_proc_mb = float(snap.get('sources', {}).get('proc', 0) or 0) / (1 << 20)
        try:
            self._cycle_pf = float(_drain_pf_delta(self.judger) or 0)
        except Exception:
            self._cycle_pf = 0.0
        try:
            self._cycle_theta_mean, self._cycle_theta_above = _prof_theta_stats(self.learner)
        except Exception:
            self._cycle_theta_mean, self._cycle_theta_above = 0.3, 0.0
        agg = max(float(getattr(self, '_window_agg_max', 0.0) or 0.0), self.judger.aggressiveness)
        cycle_dur = max(1.0, now_wall - float(getattr(self, '_window_start_wall', now_wall) or now_wall))
        stats = {
            'mem_pct': m.get('pct', 0), 'avail': m.get('avail', 0), 'mode': mode,
            'game': bool(game_seen), 'trimmed_cnt': self._cycle_trimmed,
            'failed_cnt': self._cycle_failed, 'total_attempts': self._cycle_trimmed + self._cycle_failed,
            'cycle_freed': freed_mb, 'theta_mean': self._cycle_theta_mean,
            'theta_above_06': self._cycle_theta_above, 'agg': agg,
            'pf_delta': self._cycle_pf, 'cycle_duration': cycle_dur,
            'deepen_cnt': delta['deepen_cnt'], 'deepen_extra': delta['deepen_extra'],
            'layer3_ran': delta['layer3_ran'],
            'trim_rounds': delta['trim_rounds'],
            'rebound_cand': delta['full_rebound_cand'],
            'rebound_hits': delta['full_rebound_hits'],
            'cooldown_cnt': sum(1 for t in list(self.judger.cooldown.values()) if t > time.time()),
            'repeat_fail': self._cycle_failed,
            'suppress_cnt': self.judger.suppress_cnt,
            'b_avg': tgt.get('avg', m.get('pct', 0)),
            'b_min': tgt.get('min', m.get('pct', 0)),
            'b_max': tgt.get('max', m.get('pct', 0)),
            'b_over': tgt.get('above', 0),
            'b_ticks': tgt.get('ticks', 0),
            'b_target': tgt.get('target', 0.0),
        }
        self._cycle_stats = stats
        self.cleaner._last_mode = mode
        efis_msg = ''
        if closed and not game_seen:
            try:
                efis_msg = self.efis.tick(stats)
            except Exception as e:
                _log_write('异常', 'EFIS 调参异常: %r' % (e,))
                efis_msg = None
            if efis_msg:
                try:
                    params = self.efis.get_params()
                    CFG['efis_params'] = params
                    self.judger.cfg['efis_params'] = params
                    self.judger.sync_pid_from_cfg()
                    self.judger.cfg['clean_passes'] = CFG.get('clean_passes', 4)
                    _save_cfg()
                    _log_write('调参', efis_msg)
                    _kr = params.get('kalman_r', 5.0)
                    self.learner._kalman_r = _kr
                    for _p in list(self.learner.profiles.values()):
                        _p.kalman.r = _kr
                except Exception:
                    pass
        elif game_seen:
            try:
                self.efis.tick({'game': True})
            except Exception:
                pass
        # 图表/ERIS：展示与学习资格分离；非学习终态只做无副作用展示计算
        self._push_round(freed_mb, bool(game_seen), closed)
        # T1/C/B/O（恒写；log_to_file 关闭时 _log_write 自行不落盘）
        self._log_diag_round(game=bool(game_seen), pending=pending_text,
                             mode=mode, ledger=snap)
        self._log_partial_drop(game=bool(game_seen))
        self._log_c_line(mode, freed_mb, net_mb,
                         int(sum(delta[k] for k in ('standby', 'modified', 'filecache', 'volume', 'registry'))),
                         {'ops5': {k: delta[k] for k in ('standby', 'modified', 'filecache', 'volume', 'registry')},
                          'trim_rounds': delta['trim_rounds']}, m, closed, snap)
        self._log_b_line(mode, snap, tgt)
        self._log_win_diag(mode, closed, pending_text, delta, stats, tgt, snap, m, freed_mb, net_mb)
        try:
            from . import latency as _lat
            from .adaptive import ADAPT
            _uis = _lat.last_taken()
            _uim = float(_uis.split("/")[0]) if _uis else -1.0
            _avgp = float((tgt or {}).get("avg", 0) or 0)
            ADAPT.update(mode, _uim, _avgp, freed_mb, float(getattr(self, "_cycle_pf", 0) or 0))
        except Exception:
            pass
        try:
            from . import winapi as _wa
            _fgpid = _wa.get_foreground_pid()
            _fgn = ""
            for _ss in (getattr(self, "_last_snaps", []) or []):
                if _ss.pid == _fgpid:
                    _fgn = getattr(_ss, "name", "") or ""
                    break
            if _fgn and "memwise" not in _fgn.lower():
                ADAPT.note_context(mode, _fgn)
        except Exception:
            pass
        self._tx_win_n = 0
        self._tx_win_gain = 0
        self._tgt_block = {}
        _log_write('诊断', self._build_o(snap), raw=True)
        # 汇总与事件（保持原有四段结构；pending/闭合按真值展示）
        probe_ok, probe_total = self._cycle_probe
        _ret_pct = int(round(net_mb / freed_mb * 100)) if (closed and freed_mb > 0) else 0
        _ret = (' (%d%%)' % _ret_pct) if (closed and freed_mb > 0) else ''
        summary_line = (f"本轮优化 {fmt_label(freed_mb)} · 净下降 {fmt_label(net_mb)}{_ret} · "
                        f"硬缺页 {fmt_count(int(self._cycle_pf or 0))} · "
                        f"试探 {probe_total} ({probe_ok}成功)")
        summary_line += mode_switch_note
        # 回涨状态机（与旧版同口径；无额外收割）
        if self._refill_cycle:
            self._refill_hot_streak += 1
            self._refill_cool_streak = 0
        else:
            self._refill_cool_streak += 1
            self._refill_hot_streak = 0
        _rnow = time.time()
        try:
            _rate = int(round(int(self._refill_total) / max(int(self._last_process_freed), 1) * 100))
        except Exception:
            _rate = 0
        if self._refill_cycle and not self._refill_hot:
            if self._refill_hot_streak >= 3 and _rnow - self._refill_msg_ts >= 600:
                self._cycle_log_groups.append([f"↻ 内存回涨较快，仅上轮清理后即回涨{_rate}% · 将持续收紧清理节奏直到放缓"])
                self._refill_msg_ts = _rnow
                self._refill_announced = True
        if (not self._refill_cycle) and self._refill_hot:
            if self._refill_announced and self._refill_cool_streak >= 10 and _rnow - self._refill_msg_ts >= 600:
                self._cycle_log_groups.append(["内存回涨已放缓，试探性恢复正常清理节奏"])
                self._refill_msg_ts = _rnow
                self._refill_announced = False
        self._refill_hot = self._refill_cycle
        if self._refill_hot != self._refill_log_state:
            self._refill_log_state = self._refill_hot
            try:
                _log_write('诊断', 'R|%d|%d|%d' % (1 if self._refill_hot else 0,
                                                   int(self._refill_total) >> 20,
                                                   int(self._last_process_freed) >> 20), raw=True)
            except Exception:
                pass
        for msg in self.cleaner.pop_game_msgs():
            self._cycle_log_groups.append([msg])
        for msg in self.learner.pop_info():
            self._cycle_summary_extra.append(msg)
        for msg in self.cleaner.pop_info():
            self._cycle_summary_extra.append(msg)
        try:
            meta = self.learner.meta.tick() if closed else []
            for finding in (meta or []):
                self._cycle_summary_extra.append(finding)
        except Exception:
            pass
        # 压力轨迹（保留原 UI 提示；仅变化时输出）
        try:
            if m:
                mem_str = self.judger._mem_label(m.get('pct', 0))
                a_cur = self.judger._agg_label(agg)
                last_mem = self._last_pressure_mem
                last_peak = self._last_agg_peak
                if last_peak is None:
                    change_str = a_cur
                elif a_cur == self.judger._agg_label(last_peak):
                    change_str = f"维持{a_cur}"
                else:
                    change_str = f"{self.judger._agg_label(last_peak)}→{a_cur}"
                deep = bool(delta['layer3_ran'])
                deep_changed = deep != self._last_deep_triggered
                if last_mem != mem_str or change_str != self._last_pressure_chg or deep_changed:
                    self._cycle_log_groups.append(
                        [f"📈 内存 {m.get('pct', 0):.0f}%（{mem_str}）· 清理强度：{change_str}" + (" · 已触发深度清理" if deep else "")])
                    self._last_pressure_mem = mem_str
                    self._last_pressure_chg = change_str
                    self._last_agg_peak = agg
                    self._last_deep_triggered = deep
        except Exception:
            pass
        cycle_groups = [[summary_line] + list(self._cycle_summary_extra)]
        if efis_msg:
            cycle_groups.append(['[EFIS] ' + efis_msg])
        cycle_groups += self._cycle_log_groups
        self.events.put(('display_groups', cycle_groups))
        if CFG.get('log_to_file'):
            for _g in cycle_groups[1:]:
                try:
                    _log_write('周期', ' · '.join(str(_x) for _x in _g))
                except Exception:
                    pass
        self.events.put(('upd_ui', (s, m, '🟢 守护中')))
        self.events.put(('chart', None))
        self._cycle_log_groups = []
        self._cycle_summary_extra = []

    def _dae_worker(self):
        self._ensure_workers()
        self._running = True
        self._interval = self._effective_interval(CFG.get('interval', 60))
        self._target_quiet_s = min(10.0, max(2.0, self._interval * 0.15))
        self._gap_seconds_eff = max(8.0, min(20.0, int(CFG.get('gap_seconds', 12) or 12)))
        self._gap_next_mono = time.monotonic() + self._gap_seconds_eff
        self._gap_prev_per_proc = 0.0
        self._snap_skip = 0
        self._config_checked = 0.0
        self._last_save_t = time.time()
        self._last_l_line_t = 0.0
        self._rotate_window(time.monotonic())
        try:
            self._start_window(time.monotonic(), time.time())
        except Exception:
            with self._win_lock:
                self._main_pending = False
                self._base_pending = False
                self._emergency_pending = False
                self._target_pending = False
            raise
        try:
            while self._running:
                now_mono = time.monotonic()
                now_wall = time.time()
                if self._manual_active:
                    time.sleep(0.2)
                    continue
                if now_mono >= float(self._next_tick_mono):
                    if not self._manual_lanes_idle():
                        # 2026-12-27 用户定稿：周期只决定最早播报时刻；在途清理收齐后再播报，
                        # 不切窗、不发布未完成柱，也不在等待时追加 gap 清理。
                        for _ in range(5):
                            if not self._running:
                                break
                            time.sleep(0.1)
                        continue
                    self._report_cycle(now_mono, now_wall)
                    self._rotate_window(now_mono, reset_ledger=False)
                    self._start_window(time.monotonic(), time.time())
                    continue
                self._sync_runtime_cfg(now_wall)
                # 快照节拍（full/extreme 2s，其余 3s）与环境/游戏/紧急
                if self._snap_skip <= 0:
                    snaps = self._snap()
                    try:
                        _fpid = winapi.get_foreground_pid()
                        if _fpid != self._fg_pid:
                            self._fg_pid = _fpid
                            self._fg_since = time.time()
                            self._fg_name = next((s.name for s in snaps if s.pid == _fpid), '')
                    except Exception:
                        pass
                    self._snap_skip = 4 if self._mode_now() in ('full', 'extreme') else 6
                    try:
                        self._apply_ws_caps(snaps)
                    except Exception:
                        pass
                    try:
                        m = winapi.get_memory_status() or {}
                    except Exception:
                        m = {}
                    if m:
                        try:
                            self.judger.update_pressure(m.get('pct', 0.0))
                        except Exception:
                            pass
                    # 回弹驱动/回涨监测（gap 收紧；无额外收割）
                    try:
                        if self._last_process_ws is None and self._main_done:
                            self._last_process_ws = sum(getattr(s, 'ws', 0) for s in snaps)
                        elif self._last_process_freed > (32 << 20) and self._last_process_ws is not None:
                            _ws_now = sum(getattr(s, 'ws', 0) for s in snaps)
                            _refill = max(0, _ws_now - self._last_process_ws)
                            try:
                                _tier = self._pressure_tier()
                            except Exception:
                                _tier = 0
                            _rthr = 0.35 if _tier >= 1 else 0.6
                            if _refill > self._last_process_freed * _rthr:
                                self._gap_seconds_eff = max(8.0, self._gap_seconds_eff - 4)
                                self._refill_cycle = True
                                self._refill_total = _refill
                    except Exception:
                        pass
                    self._gap_tick(snaps, m)
                self._snap_skip -= 1
                # 周期落盘/诊断行（节流）
                if now_wall - self._last_save_t > 120:
                    self._last_save_t = now_wall
                    try:
                        self.judger.purge_expired()
                        self._save_learner()
                        if now_wall - self._last_l_line_t > 120:
                            self._last_l_line_t = now_wall
                            self._write_aux_diag()
                    except Exception:
                        pass
                    try:
                        if now_wall - float(getattr(self, '_last_eris_save', 0.0) or 0.0) > 360:
                            self._save_eris_state()
                            self._last_eris_save = now_wall
                    except Exception:
                        pass
                # 固定 0.5s 节拍（分段等待停止）
                for _ in range(5):
                    if not self._running:
                        break
                    time.sleep(0.1)
        except Exception as e:
            import traceback
            self._dae_abnormal = True
            self._dae_error = f"{e}\n{traceback.format_exc()}"
        finally:
            try:
                if self._target_controller is not None:
                    self._target_controller.stop()
                    self._target_controller.join(timeout=1.0)
            except Exception:
                pass
            try:
                if self._lanes:
                    for _ln in self._lanes.values():
                        _ln.stop()
                    for _ln in self._lanes.values():
                        _ln.join(timeout=0.5)
                    self._lanes = None
            except Exception:
                pass
            self._target_controller = None
            with self._win_lock:
                self._main_pending = False
                self._base_pending = False
                self._emergency_pending = False
                self._target_pending = False
            try:
                self.cleaner._manual_run = False
            except Exception:
                pass
            # 释放守护互斥 mutex（守护线程结束即放行 CLI daemon）
            if self._daemon_mutex is not None:
                try:
                    ctypes.windll.kernel32.CloseHandle(self._daemon_mutex)
                except Exception:
                    pass
                self._daemon_mutex = None

    def _write_aux_diag(self):
        try:
            _lr = self.learner
            _wm = getattr(self, '_window_mode', None) or CFG.get('clean_mode', 'normal')  # D10-L1.2：L 行模式/参数取当前窗口状态，不取下一窗
            _prof = len(_lr.profiles)
            _anch = len(getattr(_lr.stable_anchors, 'anchors', {}) or {})
            _back = len(getattr(_lr.rebound, 'ewma', {}) or {})
            _sup = getattr(self.judger, 'suppress_cnt', 0)
            _ep = {}
            try:
                _ep = self.efis.get_params(_wm) or {}
            except Exception:
                pass
            _key = ('target_usage', 'kalman_r', 'pid_kp', 'pid_kd', 'learning_rate', 'anchor_margin',
                    'cpu_gate', 'io_gate', 'deepen_theta', 'cooloff_base')
            _ps = ' '.join('%s=%s' % (k, _ep.get(k)) for k in _key if k in _ep)
            _eb = '?'
            try:
                from core import eris as _E9
                _m9 = _wm
                if _E9.calibrated(self._eris_calib, _m9):
                    _eb = '已标定 K=%.0f' % _E9.k_value(self._eris_calib, _m9)
                    if _E9.recalib_count(self._eris_calib, _m9):
                        _eb += ' 重标%d' % _E9.recalib_count(self._eris_calib, _m9)
                else:
                    _n9 = _E9.bucket_n(self._eris_calib, _m9)
                    _eb = '预热 %d/%d · 标定 %d/%d' % (min(_n9, _E9.CALIB_SKIP), _E9.CALIB_SKIP,
                                                       min(max(0, _n9 - _E9.CALIB_SKIP), _E9.CALIB_N), _E9.CALIB_N)
            except Exception:
                _eb = '?'
            _log_write('诊断', 'L|%d|%d|%d|%d|%s|%s|%s|%d|%d|%d|%d|%d|%d|%d|%d|%d' % (
                _prof, _anch, _back, _sup, _wm, _eb, _ps,
                getattr(self.efis, '_dwell_skipped', 0), getattr(self.efis, '_freeze_count', 0),
                int(getattr(self.cleaner, '_prio_set_n', 0) or 0),
                int(getattr(self.cleaner, '_prio_restored_n', 0) or 0),
                int(getattr(self.cleaner, '_prio_fail_n', 0) or 0),
                int(getattr(self, '_gap_rounds', 0) or 0),
                int(getattr(self, '_fast_trims', 0) or 0),
                int(getattr(self, '_target_tx_n', 0) or 0),
                int(getattr(getattr(self, '_target_controller', None), '_low_events', 0) or 0)), raw=True)
            _st = getattr(self.cleaner, 'stats', {}) or {}
            _pt = int(_st.get('probe', 0) or 0)
            _pf = int(_st.get('probe_pf_fail', 0) or 0)
            _pi = int(_st.get('probe_incomplete', 0) or 0)
            _log_write('诊断', 'P|%d|%d|%d|%d' % (_pt + _pf + _pi, _pt, _pf, _pi), raw=True)
        except Exception:
            pass

    # ── 工作集硬上限（高级选项，设计 v2.1-v2.5）──

    def _apply_ws_caps(self, snaps):
        """对 Active 规则的活 PID 施加/维持工作集硬上限（幂等 syscall）。

        五守卫：本程序自身 / 系统核心 / 游戏 PID 树 / 系统目录 / 规则数（config 层）。
        连续失败 ≥3 次的规则降频至每 10 周期重试一次（v2.3 重试风暴防护）。
        全程持 _ws_cap_lock：与 GUI 增删串行（v2.1 R1/R2）；判定层读无锁 frozenset。
        cap 一经设置即持续到解除或目标退出（配额属目标进程），无需每轮重设——
        簿记只记未施加的新 PID。"""
        rules = CFG.get("ws_caps") or {}
        if not isinstance(rules, dict):
            rules = {}
        by_path = {}
        for s in snaps:
            p = getattr(s, "path", None)
            if p:
                by_path.setdefault(p.lower().replace("/", "\\"), []).append(
                    (s.pid, getattr(s, "create", None)))
        self._ws_cap_tick = getattr(self, "_ws_cap_tick", 0) + 1
        game_pids = getattr(self.judger, "_game_pid_set", set()) or set()
        with self._ws_cap_lock:
            # P11：规则被手改配置/CLI 删除时，必须在下一周期解除已施加的 cap——
            # 否则进程仍被钉住，而判定层已解除 blocked ⇒ 既卡顿又允许清理（硬缺页自造抖动）
            for _stale in [p for p in list(self._ws_cap_applied) if p not in rules]:
                self.ws_cap_rule_removed(_stale)
            self.judger.set_capped_paths(rules.keys())
            # 2026-11-24 审查 15.1：退出 PID 的簿记必须回收（快照为全量进程表，
            # 不在其中即已退出）；否则 _ws_cap_applied 随重启次数无限增长。
            for _path, _applied in list(self._ws_cap_applied.items()):
                _live = {_pid for _pid, _c in (by_path.get(_path) or [])}
                for _pid in [_p for _p in _applied if _p not in _live]:
                    _applied.pop(_pid, None)
                if not _applied:
                    self._ws_cap_applied.pop(_path, None)
            for path, rule in rules.items():
                pids = by_path.get(path) or []
                if not pids:
                    continue
                if _is_self_path(path) or _JudgerCls._is_cap_protected(path):
                    continue  # 自身/系统目录（B1 守卫；手改配置也拦在这里）
                fail = self._ws_cap_fail.get(path, 0)
                if fail >= 3 and self._ws_cap_tick % 10 != 0:
                    continue  # 重试风暴降频（v2.3）
                applied = self._ws_cap_applied.setdefault(path, {})
                for pid, create in pids:
                    if pid in game_pids:
                        continue  # 游戏 PID 树守卫
                    _rec = applied.get(pid)
                    if _rec is not None and not isinstance(_rec, tuple):
                        _rec = (None, _rec)   # 兼容旧内存簿记（测试/旧调用）
                    if _rec is not None:
                        # P11：PID 复用（create 变）⇒ 旧簿记不代表新实例，解除后重新施加
                        if _rec[0] == create or _rec[0] is None:
                            continue
                        try:
                            winapi.clear_ws_cap(pid, _rec[1])
                        except Exception:
                            pass
                        applied.pop(pid, None)
                    ok, reason, orig_max = winapi.set_ws_cap(pid, int(rule.get("mb", 0)) << 20)
                    if ok:
                        applied[pid] = (create, orig_max)
                        fail = 0
                        self._ws_cap_fail.pop(path, None)
                        if path not in self._ws_cap_announced:
                            self._ws_cap_announced.add(path)
                            _bname = path.rsplit("\\", 1)[-1]
                            self._cycle_log_groups.append(
                                [f"⛨ 已设置工作集硬上限（{rule.get('mb')}MB）：{_bname}"])
                    else:
                        # 2026-11-24 审查 1.2：按实际失败次数累加（同周期多 PID 失败不能只记 1 次）
                        fail += 1
                        self._ws_cap_fail[path] = fail
                        if fail == 3 and path not in self._ws_cap_announced:
                            self._ws_cap_announced.add(path)
                            _bname = path.rsplit("\\", 1)[-1]
                            self._cycle_log_groups.append(
                                [f"⛨ 工作集硬上限设置失败（{reason}）：{_bname}"])

    def ws_cap_rule_added(self, path, orig_max, pid=None, create=None):
        """GUI 设置成功后的接线：判定快照与簿记刷新（锁内；配置由调用方先写好）。
        P11：簿记为 (create, orig_max)；create 未知时从进程时间取（取不到记 None）。"""
        with self._ws_cap_lock:
            self.judger.set_capped_paths((CFG.get("ws_caps") or {}).keys())
            if pid is not None and orig_max:
                if create is None:
                    try:
                        _t = winapi.get_process_times(int(pid))
                        create = _t.get("create") if _t else None
                    except Exception:
                        create = None
                self._ws_cap_applied.setdefault(path, {})[pid] = (create, orig_max)

    def _effective_interval(self, base):
        """周期值：报告的最早播报间隔，恒为设定值；回涨不缩短周期、不追加收割。"""
        try:
            b = max(10, min(3600, int(base or 60)))
        except Exception:
            b = 60
        # 到点后等实际在途清理收齐再结算；pending 只用于内部学习资格与诊断。
        return b

    def _pressure_tier(self):
        """压力分级（2026-11-23）：0=充裕 1=偏紧 2=短缺。

        avail 含待机页，单看它会把可复用缓存误判为宽松；因此叠加提交压力：
        commit/limit >0.85 视为短缺，>0.72 视为偏紧。
        """
        try:
            m = winapi.get_memory_status() or {}
            total = float(m.get("total") or 0)
            avail = float(m.get("avail") or 0)
            frac = (avail / total) if total > 0 else 0.5
        except Exception:
            frac = 0.5
        ratio = 0.0
        try:
            ci = winapi.get_commit_info() or {}
            ratio = float(ci.get("ratio") or 0.0)
        except Exception:
            ratio = 0.0
        if frac < 0.12 or ratio > 0.85:
            return 2
        if frac < 0.22 or ratio > 0.72:
            return 1
        return 0

    def _refresh_self_pids(self):
        """自身实例 PID 集（主进程 + 看门狗）：路径不可读时按 PID 精确排除自身（9.2）。"""
        pids = {os.getpid()}
        try:
            import json
            with open(_watchdog_path(), "r", encoding="utf-8") as f:
                _wd = int((json.load(f) or {}).get("wd_pid", 0) or 0)
            if _wd > 0:
                pids.add(_wd)
        except Exception:
            pass
        self._self_pids = pids
        try:
            self.judger.set_self_pids(pids)
        except Exception:
            pass

    def ws_cap_rule_removed(self, path):
        """GUI 删除规则：先对簿记内活 PID 解除（disable+还原 per-pid orig_max），
        再清簿记/失败计数/锚点/回弹（B5：cap 期间学到的假稳态不可留），最后刷新判定快照。"""
        with self._ws_cap_lock:
            applied = self._ws_cap_applied.pop(path, {})
            for pid, _rec in applied.items():
                try:
                    winapi.clear_ws_cap(pid, _rec[1] if isinstance(_rec, tuple) else _rec)
                except Exception:
                    pass
            self._ws_cap_fail.pop(path, None)
            self._ws_cap_announced.discard(path)
            self.judger.set_capped_paths((CFG.get("ws_caps") or {}).keys())
            self.learner.stable_anchors.anchors.pop(path, None)
            for _d in (self.learner.rebound.ewma, self.learner.rebound.count,
                       self.learner.rebound.backoff_until, self.learner.rebound.last_record):
                _d.pop(path, None)

    # ── 轮次推送（图表数据产生时即算 ERIS——原渲染时计算，消除渲染时序耦合）──
    # ── D1–D6 只读诊断（2026-11-08）：只统计与落日志，不参与任何判定 ──

    _REASON_CODE = {
        "系统核心进程": "core", "系统目录进程(概率不足)": "dir", "工作集太小": "small",
        "刚切走": "fg", "失败冷却中": "cool", "IO活跃": "io", "价值不足": "low",
        "回涨不足(收益闸)": "rb",
        # 2026-12-15（D10-L1.3）：补齐 can_trim / 执行前复检的全部原因，K 只写稳定 ASCII 码
        "游戏进程(保护)": "game", "程序自身": "self", "用户黑名单": "black",
        "已设硬上限": "cap", "前台窗口": "fgw", "CPU活跃": "cpu",
        "活动确认中": "act", "稳态抑制": "anchor", "回弹后退": "rebound",
        "锚点判定异常": "anchor_err", "回弹判定异常": "rebound_err",
        "转前台": "fgw", "WS太小": "small", "超时": "timeout",
        "游戏启动": "game", "复检异常": "err",
        "API失败": "api", "进程已退出·内存随之释放": "gone",
    }
    @classmethod
    def _reason_code(cls, k):
        k = str(k)
        if k in cls._REASON_CODE:
            return cls._REASON_CODE[k]
        if k.startswith("失败冷却中("):
            return "cool" + k[len("失败冷却中("):-1]
        if k.startswith("WS未填满("):
            return "ws"
        if k.startswith("执行前"):
            _sub = k[len("执行前"):]
            if _sub in cls._REASON_CODE:
                return "pre_" + cls._REASON_CODE[_sub]
            if _sub.startswith("WS未填满("):
                return "pre_ws"
            return "pre_" + cls._reason_code(_sub)
        return k[:6]

    def _log_diag_round(self, game=False, pending='-', mode=None, ledger=None):
        """T1：固定窗口遥测；字段见 docs/log-schema.md（FW-2.0 版）。"""
        try:
            _mode = mode or self._window_mode or getattr(self.cleaner, '_last_mode', None) or CFG.get('clean_mode', 'normal')
            _tag = 'G' if game else '-'
            _d = {}
            try:
                _d = self.cleaner.diag_snapshot() or {}
            except Exception:
                pass
            _cs = getattr(self, '_cycle_stats', {}) or {}
            _win = ledger if ledger is not None else {}
            _tr = int(_cs.get('trimmed_cnt') or 0)
            _freed = float(_cs.get('cycle_freed') or 0)
            _dur = float(_cs.get('cycle_duration') or 0)
            _agg = _cs.get('agg')
            _probe = getattr(self, '_cycle_probe', (0, 0))
            _dts = list(getattr(self, '_snap_dts', []) or [])
            _s = sorted(_dts) if _dts else []
            _hist = _d.get('cpu_hist') or [0] * 7
            _supp = _d.get('supp') or {}
            _parts = [
                'T1', str(int(time.time())), _mode, _tag,
                str(_cs.get('mem_pct', '')), str(round(_cs.get('avail', 0) / (1 << 20), 1) if _cs.get('avail') else ''),
                ('%.1f' % _dur), str(_tr), str(int(_cs.get('failed_cnt') or 0)),
                '%d/%d' % (_probe[0], _probe[1]),
                ('%.1f' % _freed),
                ('%.2f' % float(_agg)) if isinstance(_agg, (int, float)) else '',
                str(_cs.get('layer3_ran', 0)), str(_cs.get('deepen_cnt', 0)),
                ('%.1f' % (_cs.get('deepen_extra', 0) / (1 << 20))),
                str(_win.get('global_rounds', 0)), str(_cs.get('trim_rounds', 0)),
                ('%.2f' % (_cs.get('trim_rounds', 0) / float(_tr))) if _tr else '0',
            ]
            _parts.append('%d/%d/%s' % (sum(_hist), int(_d.get('cpu_rej', 0)), ','.join(str(x) for x in _hist)))
            if _s:
                _parts.append('%d/%.1f/%.1f/%d' % (len(_s), _s[len(_s)//2], _s[-1], int(getattr(self, '_snap_n', 0))))
            else:
                _parts.append('S:0')
            _bs = []
            for _k in ('稳态抑制', '回弹后退', 'WS未填满'):
                _n, _r = _supp.get(_k, [0, 0])
                _bs.append('%d/%d' % (_r, _n))
            _parts.append(','.join(_bs))
            if _mode in ('full', 'extreme'):
                _mseg = 'G%d/%.1f' % (int(_win.get('global_rounds', 0)),
                                      int(_win.get('global_freed', 0)) / (1 << 20))
                _cp = int(_win.get('combine_pages', 0) or 0)
                if _cp > 0:
                    _mseg += '_c%d' % _cp
                _pf_n = int(getattr(self, '_cycle_pf', 0) or 0)
                if _pf_n > 0:
                    _mseg += '_f%d' % _pf_n
                _rb_c = int(_cs.get('rebound_cand', 0) or 0)
                if _rb_c > 0:
                    _mseg += '_r%dh%d' % (_rb_c, int(_cs.get('rebound_hits', 0) or 0))
                _parts.append(_mseg)
            else:
                _parts.append('-')
            try:
                _reasons = getattr(self.cleaner, '_cycle_reasons', {}) or {}
                _top = sorted(_reasons.items(), key=lambda kv: kv[1], reverse=True)[:5]
                _parts.append(','.join('%s:%d' % (self._reason_code(k), v) for k, v in _top))
            except Exception:
                _parts.append('K:')
            try:
                _ef = self.judger.cfg.get('efis_params', {}) or {}
                _parts.append('%s/%s/%s/%s' % (
                    _ef.get('target_usage', ''), CFG.get('emergency_threshold', ''),
                    _ef.get('cpu_gate', ''), _ef.get('io_gate', '')))
            except Exception:
                _parts.append('P:')
            try:
                _age = int(max(0.0, time.time() - float(getattr(self, '_fg_since', 0.0) or 0.0)))
                _parts.append('F:%s/%d' % ((getattr(self, '_fg_name', '') or '-')[:12], _age))
            except Exception:
                _parts.append('F:-/-')
            _parts.append(pending or '-')
            _log_write('诊断', '|'.join(_parts), raw=True)
            if _s:
                self._snap_dts.clear()
        except Exception as e:
            try:
                _log_write('诊断', 'T1ERR|%r' % (e,))
            except Exception:
                pass

    def _log_partial_drop(self, game=False):
        """D7：本轮因预算/卡死未提交的候选数（5.1 的量化入口；无丢弃时不输出）。"""
        _drop = int(getattr(self.cleaner, "_last_partial_drop", 0) or 0)
        if _drop <= 0:
            return
        _mode = getattr(self.cleaner, "_last_mode", None) or CFG.get("clean_mode", "normal")
        try:
            _log_write("诊断", "模式 %s%s · D7 截断: 本轮未提交候选 %d"
                       % (_mode, "·游戏" if game else "", _drop))
        except Exception:
            pass

    def _push_round(self, chart_accum, game_seen=None, closed=True):
        """发布已结算清理周期的图表点。

        2026-12-27 用户定稿：图表只展示正常清理结果，周期 tick 等待在途工作收齐；
        closed=False 的非游戏轮只做无副作用的展示计算，学习状态完整回滚。
        """
        _mode = getattr(self.cleaner, "_last_mode", None) or CFG.get("clean_mode", "normal")
        with self._chart_lock:
            self._chart_data.append(chart_accum)
            self._chart_rev += 1
        if game_seen:
            with self._chart_lock:
                self._eff_data.append(None)
                self._eff_factors.append(["游戏窗"])
            self._last_eris_result = {}
            self._cycle_eris_result = {}
            return
        _saved = None
        if not closed:
            # _compute_eris(update_state=False) 仍会触碰平滑窗等字段；显式恢复，保证学习零副作用。
            _saved = (copy.deepcopy(self._eris_calib), copy.deepcopy(self._eris_hist_by_mode),
                      self._eris_hist_mode, self._eris_prev_scores, self._eris_last_word,
                      self._eris_prev_eff, list(self._eris_trend))
        try:
            _pk, _pt = getattr(self, "_cycle_probe", (0, 0))
            result = self._compute_eris(list(self._chart_data), self._cycle_trimmed,
                                        self._cycle_failed,
                                        probe_ok=_pk, probe_total=_pt, update_state=closed,
                                        game_run=game_seen)
            if _saved is not None:
                with self._eris_lock:
                    (self._eris_calib, self._eris_hist_by_mode, self._eris_hist_mode,
                     self._eris_prev_scores, self._eris_last_word, self._eris_prev_eff,
                     self._eris_trend) = _saved
            with self._chart_lock:
                self._eff_data.append(result["total"])
                self._eff_factors.append(result.get("factors", ["冷启动"]))
            self._last_eris_result = result
            self._cycle_eris_result = result if closed else {}
        except Exception:
            if _saved is not None:
                with self._eris_lock:
                    (self._eris_calib, self._eris_hist_by_mode, self._eris_hist_mode,
                     self._eris_prev_scores, self._eris_last_word, self._eris_prev_eff,
                     self._eris_trend) = _saved
            with self._chart_lock:
                self._eff_data.append(None)
                self._eff_factors.append(["计算异常"])
            self._last_eris_result = {}
            self._cycle_eris_result = {}

    # ── ERIS 当前口径 = v9（冻结基线 + 分位映射）；纯函数核心在 core/eris.py，状态由本文件持有 ──
    # 历史层 v6/v7/v8 的演进与否决方案见记忆 learning-engine-specs §B5——代码里不复述旧口径，
    # 以免"注释讲 v7、实现是 v9"这类名不副实再次出现（2026-10-15 订正）。
    def _eris_hist_for(self, mode):
        """取该模式的平滑窗（按需创建）：四模式各持一份，互不带偏。
        调用方持 `_eris_lock`（`_compute_eris` 内）或处于单线程初始化期（`_load_eris_state`）——
        本方法自身不加锁（`threading.Lock` 不可重入，重复加锁会死锁）。"""
        from core.eris import new_hist as _new_hist
        h = self._eris_hist_by_mode.get(mode)
        if h is None:
            h = _new_hist()
            self._eris_hist_by_mode[mode] = h
        return h

    def _compute_eris(self, data, trimmed_cnt, failed_cnt,
                      probe_ok=0, probe_total=0, update_state=True, game_run=None):
        """返回 {"total": 效率%, "factors": [...]}（接口与 v6 一致，展示层无需改动）。
        词条：效率升 → "本轮分数上升"的维中取最高分者报正面；降 → "本轮分数下降"的维中取最低分者报负面；
        |Δ效率| < 1 → 相对平稳（趋势仍按真实方向记录，不再打断连续链）；同一维正负两面不作相邻两轮重复（词条层抑制，2026-09-26 用户规定）。"""
        from core import eris as E
        # 实际生效模式（优先取本轮 optimize 的真实模式：紧急轮等会走 full，必须让分桶学真值）
        _mode = getattr(self.cleaner, "_last_mode", None) or CFG.get("clean_mode", "normal")
        if not data:
            return {"total": 0.0, "factors": ["冷启动"]}
        # ── 五维原始量（v9：全部有界比值、越大越好；无数据一律 None ⇒ 记中性 50）──
        _proc_mb = float(getattr(self, "_cycle_proc_mb", 0.0) or 0.0)        # 本周期**进程清理**释放量（优化代价维分子）
        _net_mb = float(getattr(self, "_cycle_net_drop_mb", 0.0) or 0.0)     # 本周期净下降（周期末可用 − 周期初可用）
        _freed_mb = float(getattr(self, "_cycle_freed_mb", 0.0) or 0.0)      # 本周期总释放（全部通道）
        # ① 净优化量 = 净下降 ÷ 总释放：释放量里净留存下来的比例（2026-09-27 重定义：
        #    旧口径"进程释放÷(进程释放+全机回涨)"分子分母世界不同 ⇒ 恒贴 0，实机日志实证）
        #    净下降 ≤ 0（外部需求吞没释放，不可归因）⇒ 记无数据，该轮由其余四维归一承担
        raw1 = (_net_mb / _freed_mb) if (_freed_mb > 0 and _net_mb > 0) else None
        # ② 优化代价 = 进程释放 MB ÷ 缺页代价（每单位代价换回多少）
        _pf = float(getattr(self, "_cycle_pf", 0) or 0)
        raw2 = (_proc_mb / _pf) if (_pf > 0 and _proc_mb > 0) else None
        # ③ 优化通畅 = 成功 ÷（成功 + 失败）：无任何尝试 ⇒ 无数据
        _att = int(trimmed_cnt) + int(failed_cnt)
        raw3 = (float(trimmed_cnt) / _att) if _att > 0 else None
        # ④ 试探命中 = 试探合格 ÷ 试探总数
        raw4 = (float(probe_ok) / float(probe_total)) if probe_total else None
        # ⑤ 优化量 = 本轮释放 MB（与周期总释放同口径；基线换算在 ERIS 内按冻结基线完成）
        raw5 = float(getattr(self, "_cycle_freed_mb", 0.0) or 0.0) or None
        raws = [raw1, raw2, raw3, raw4, raw5]
        _nodata = [r is None for r in raws]
        # 跟踪器只学"该模式参与合成的维"（其余维不喂，避免用不到的数据把分位带偏）；
        # 游戏轮次照常算分但不喂（游戏态清理行为与常态不同，混入会拉偏分位）
        _decl = E.MODE_VALID_DIMS.get(_mode, E.MODE_VALID_DIMS["normal"])
        _skip_track = [(_nodata[j] or (j not in _decl)) for j in range(5)]
        # 游戏轮判定按"整周期 game_seen"（2026-09-28 审查）：周期内游戏任意时刻开启即整轮
        # 不喂标定（与 EFIS 的 game_seen 口径一致）——原用 push 时刻的瞬时 game_mode，
        # 游戏"周期内开过又退出"的轮次会漏判进标定窗口；game_run=None（直接调用/测试）回退瞬时值
        _game = bool(getattr(self.cleaner, "game_mode", False)) if game_run is None else bool(game_run)
        # ── 平滑 → 赋分 → 效率 → 词条/趋势 ──
        with self._eris_lock:
            # 模式切换 ⇒ 先重置"上一轮"基线（分数/效率/趋势序列都是按模式尺度比较的，
            # 跨模式比较会冒出虚假的升降/持续改善）：切换后的**第一个周期**回归"分析中"，
            # 下一轮起用新模式自己的数据比较。平滑窗与冻结基线都按模式分桶，不受切换影响。
            if self._eris_hist_mode is not None and self._eris_hist_mode != _mode:
                self._eris_prev_scores = None
                self._eris_last_word = None   # 上轮词条 (维度, 方向)：相邻两轮同维正负不复读（2026-09-26 用户规定）
                self._eris_prev_eff = None
                self._eris_trend = []
            self._eris_hist_mode = _mode
            _hist = self._eris_hist_for(_mode)
            sm = [(None if _nodata[j] else E.smooth3_append(_hist[j], raws[j]))
                  for j in range(5)]
            scores, self._eris_calib = E.calibrate_and_score(sm, self._eris_calib,
                                                              update=update_state, skip=_skip_track,
                                                              mode=_mode, game=_game)
            _valid = E.valid_dims(_mode, _nodata)
            _k = E.k_value(self._eris_calib, _mode)                    # 冻结基线 K（自标定期总分 p92）
            # 公式单源走 E.efficiency（纯函数层）；K=0 时 efficiency 会回退种子而非 0.0，
            # 外层判 _k>0 保持与原内联逐字一致
            eff = E.efficiency(scores, K=_k, valid=_valid, mode=_mode) if _k > 0 else 0.0
            prev_scores, prev_eff = self._eris_prev_scores, self._eris_prev_eff
            _avoid = getattr(self, "_eris_last_word", None)   # 相邻抑制：上轮 (维度, 方向)
            trend_val = 0
            if prev_eff is None or len(data) <= 3:
                factors = ["影响因素分析中…"]
                self._eris_last_word = None
            elif round(eff) >= E.SUPER_TH:   # 与显示值一致（用户看到 ≥100% 才判超常）
                j = E.pick_factor(scores, prev_scores, True, avoid=_avoid)
                if j is None:
                    j = max(range(5), key=lambda i: scores[i])
                factors = [E.DIM_WORDS[j][0], "🚀效率超常"]
                self._eris_last_word = (j, True)
                trend_val = 99
            elif round(eff) <= E.WARN_TH:    # 与显示值一致（用户看到 ≤50% 才判异常）
                j = E.pick_factor(scores, prev_scores, False, avoid=_avoid)
                if j is None:
                    j = min(range(5), key=lambda i: scores[i])
                factors = [E.DIM_WORDS[j][1], "⚠效率较低"]   # 2026-12-05：仅改表述（原「效率异常」），评分口径不动
                self._eris_last_word = (j, False)
                trend_val = -99
            else:
                delta = eff - prev_eff
                trend_val = 1 if delta > 0 else (-1 if delta < 0 else 0)
                if abs(delta) < 1.0:
                    factors = ["相对平稳"]
                    self._eris_last_word = None   # 本轮未报维度 ⇒ 抑制链断开
                else:
                    up = delta > 0
                    j = E.pick_factor(scores, prev_scores, up, avoid=_avoid)
                    if j is None:
                        diffs = [scores[i] - (prev_scores[i] if prev_scores else 0.0) for i in range(5)]
                        j = max(range(5), key=lambda i: abs(diffs[i]))
                        up = diffs[j] >= 0
                    factors = [E.DIM_WORDS[j][0] if up else E.DIM_WORDS[j][1]]
                    self._eris_last_word = (j, up)
                    if len(self._eris_trend) >= 2 and self._eris_trend[-1] == self._eris_trend[-2] == trend_val:
                        factors.append("🔥持续改善" if trend_val > 0 else "⚠持续下滑")
            if update_state:
                self._eris_trend.append(trend_val)
                if len(self._eris_trend) > 10:
                    self._eris_trend = self._eris_trend[-10:]
                self._eris_prev_scores = scores
                self._eris_prev_eff = eff
        return {"total": eff, "factors": factors, "scores": scores, "raws": sm,
                "valid": list(_valid), "k": _k}
    def _save_eris_state(self):
        with self._eris_save_lock:
            try:
                import json, os
                from core.eris import ERIS_STATE_V as _SV
                # 2026-11-25 审查 D3-L4.1：迭代共享 dict 必须在内存锁内取快照（守护线程可能新增模式桶，
                # 跨锁迭代会抛 "dict changed size" 并被外层吞掉 ⇒ 整轮 ERIS 不落盘）
                # D3-L2.2：落盘只保留四种现行模式——已删模式的"幽灵桶"在此被清除（旧文件下次保存即收敛）
                _valid_modes = CLEAN_MODES
                with self._eris_lock:
                    _hist_snap = {m: [list(h) for h in hs]
                                  for m, hs in getattr(self, "_eris_hist_by_mode", {}).items()
                                  if m in _valid_modes}
                payload = {"v": _SV,
                           # 平滑窗按清理模式分桶（v8）：模式间量级不同，混窗会互相带偏
                           # 2026-12-15（D3-L1.1）：prev_scores/prev_eff/trend 每次加载都丢弃，
                           # 不再写进文件（写读契约一致；旧文件多余字段被忽略）。
                           "hist_by_mode": _hist_snap}
                root = os.path.dirname(self._state_file)
                path = os.path.join(root, "memwise_eris_ewma.json")
                tmp = f"{path}.{os.getpid()}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(payload, f)
                    f.flush()
                    os.fsync(f.fileno())   # 2026-11-25 审查 D3-L4.2：与 learner/efis 落盘同口径
                os.replace(tmp, path)
                # ② 校准数据独立成文件（不进配置包、恢复默认单独清除，见记忆 §B5）
                try:
                    cpath = os.path.join(root, "memwise_eris_calib.json")
                    ctmp = f"{cpath}.{os.getpid()}.tmp"
                    import copy as _copy
                    with self._eris_lock:
                        _cal_out = _copy.deepcopy(getattr(self, "_eris_calib", {}) or {})  # 2026-12-19 D3-L4.2：与报告线程同锁取快照
                    try:
                        # D3-L2.2：同样清掉已删模式的桶，避免旧标定数据长期滞留
                        _cal_out["modes"] = {k: v for k, v in (_cal_out.get("modes") or {}).items()
                                             if k in _valid_modes}
                    except Exception:
                        pass
                    with open(ctmp, "w", encoding="utf-8") as f:
                        json.dump(_cal_out, f)
                        f.flush()
                        os.fsync(f.fileno())   # 2026-11-25 审查 D3-L4.2
                    os.replace(ctmp, cpath)
                except Exception:
                    pass
            except Exception:
                pass

    def _load_eris_state(self):
        """加载 ERIS 状态（v9/calib v6；旧文件先备份再重标，不删除用户旧数据）。
        会话隔离：prev_scores/prev_eff/trend 每次 daemon 启动重置，仅平滑窗跨重启保留。
        """
        from core.eris import SMOOTH_N as _SN, ERIS_STATE_V as _SV
        try:
            if getattr(self, "_eris_hist_by_mode", None) and any(
                    any(h) for h in self._eris_hist_by_mode.values()):
                self._eris_prev_scores = None
                self._eris_last_word = None
                self._eris_prev_eff = None
                self._eris_trend = []
                self._eris_hist_mode = None
                return
        except Exception:
            pass
        self._eris_hist_by_mode = {}

        def _pull(seq, hist):
            for v in list(seq)[-_SN:]:
                if isinstance(v, (int, float)):
                    hist.append(float(v))

        def _backup(path, suffix):
            try:
                import shutil, os as _os
                if not _os.path.exists(path):
                    return
                dst = path + suffix
                if not _os.path.exists(dst):
                    shutil.copy2(path, dst)
            except Exception:
                pass

        try:
            import json, os
            path = os.path.join(os.path.dirname(self._state_file), "memwise_eris_ewma.json")
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                if isinstance(payload, dict) and payload.get("v") == _SV:
                    for m, hs in (payload.get("hist_by_mode") or {}).items():
                        if not isinstance(m, str) or not isinstance(hs, list) or len(hs) != 5:
                            continue
                        hist = self._eris_hist_for(m)
                        for j, one in enumerate(hs):
                            if isinstance(one, list):
                                _pull(one, hist[j])
                elif isinstance(payload, dict):
                    _oldv = payload.get("v")
                    _backup(path, ".v%s.bak" % _oldv if _oldv is not None else ".old.bak")
                    _event_log("效率平滑窗旧版(v%s)已备份并忽略重建（FW-2.0 口径）" % _oldv)
        except Exception:
            pass
        self._eris_prev_scores = None
        self._eris_last_word = None
        self._eris_prev_eff = None
        self._eris_trend = []
        self._eris_hist_mode = None
        try:
            import json as _json, os as _os
            from core.eris import new_calib as _new_calib, calib_valid as _calib_valid
            _cpath = _os.path.join(_os.path.dirname(self._state_file), "memwise_eris_calib.json")
            _cal = None
            _cv = None
            if _os.path.exists(_cpath):
                try:
                    with open(_cpath, "r", encoding="utf-8") as _f:
                        _cal = _json.load(_f)
                    _cv = _cal.get("v") if isinstance(_cal, dict) else None
                except Exception:
                    _cal = None
            _valid_cal = bool(_cal and _calib_valid(_cal))
            if _os.path.exists(_cpath) and not _valid_cal:
                _backup(_cpath, ".v%s.bak" % _cv if _cv is not None else ".old.bak")
                _event_log("效率校准文件不可用或旧版，已备份为 .bak 并重置为冷启动标定")
            self._eris_calib = _cal if _valid_cal else _new_calib()
            _flag = _os.path.join(_os.path.dirname(self._state_file), "memwise_eris_recalib.flag")
            if _os.path.isfile(_flag):
                _backup(_cpath, ".recalib.bak")
                self._eris_calib = _new_calib()
                try:
                    _os.remove(_flag)
                except Exception:
                    pass
                _event_log("导入后效率基线将重新标定")
        except Exception:
            from core.eris import new_calib as _new_calib
            self._eris_calib = _new_calib()
