"""
MemWise 无 UI 引擎 —— 守护循环 / ERIS / 轮次数据 / 事件队列 / 看门狗
与展示层（tkinter GUI）解耦：GUI 只消费 events 与数据快照。
本文件为纯搬移（原 memwise_gui.py 内逻辑逐行迁移，不改行为），仅一处设计变更：
ERIS 计算时机从"图表渲染时"改为"轮次数据产生时"（消除渲染时序耦合，见 _push_round）。
"""

import os, sys, time, threading, queue, concurrent.futures, datetime, atexit, ctypes, subprocess
from collections import deque
from core.config import CLEAN_MODES
from core.pressure import MemoryPressureController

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
    for _d in _glob.glob(os.path.join(base, "_MEI*"))[:max_dirs * 10]:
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
        names = [n for n in _STATE_MIGRATE_NAMES if os.path.isfile(os.path.join(old_dir, n))]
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
        return True
    except Exception:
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


def _log_rotate():
    """锁内调用：memwise.log → memwise.log.1（删除最旧），重开 fd 并重绑 faulthandler"""
    global _LOG_FD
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
        import faulthandler
        try:
            if _CRASH_FD is None:  # 崩溃现场 fd 优先（_install_crash_sink 已接管时不重绑）
                faulthandler.enable(_LOG_FD, all_threads=True)
        except Exception:
            pass
    except Exception as e:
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
                if _LOG_FD.tell() > _LOG_MAX:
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
    返回 True = 已落 crash 文件；False = 仅尽力写统一日志。"""
    try:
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


_SWALLOW_COUNT = {}


def _swallow(where, exc=None):
    """静默失败的最小留痕（2026-11-20 审查 11.2）：首次与每 100 次写一条诊断，带位置。
    控制流不变（仍吞异常），只补可诊断性并限流防刷屏。"""
    try:
        n = _SWALLOW_COUNT.get(where, 0) + 1
        _SWALLOW_COUNT[where] = n
        if n == 1 or n % 100 == 0:
            _diag_log("吞掉异常 @%s（第 %d 次）：%r" % (where, n, exc))
    except Exception:
        pass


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

def _ops_with_combine(ops):
    """把独立的 combine 授权并入 operations（combine 不是系统级六项之一）。

    六项全空但 combine 开关仍开时，full 收尾仍会执行页合并——这是独立开关的授权语义
    （2026-11-06 决策 A）；只有六项与 combine 全关才得到真正的 []（零动作）。"""
    out = list(ops or [])
    if CFG.get("combine_enabled", True) and "combine" not in out:
        out.append("combine")
    return out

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
        self._pending_harvest = None
        self._pressure = None
        # 守护互斥 mutex 句柄（Global\MemWise_Daemon，守护运行期间持有；
        # _daemon_busy_cli 供展示层区分"CLI 占用"与"旧线程收尾中"两种启动失败）
        self._daemon_mutex = None
        self._daemon_busy_cli = False
        # harvest 专用独立线程池（与 trim 池彻底隔离——防池内嵌套死锁，见 _dae_worker）
        self._harvest_executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="memwise-harvest")

        # 柱图状态
        self._chart_data = deque(maxlen=60)
        # ── D1–D6 只读诊断（2026-11-08）：仅统计与日志，不参与任何判定 ──
        self._snap_dts = deque(maxlen=200)   # D4 快照间隔（秒）
        self._fg_pid = None                  # 前台进程跟踪（C 方案量化：前台未变时长）
        self._fg_since = 0.0
        self._fg_name = ""
        self._last_snap_t = 0.0
        self._snap_n = 0
        self._chart_last_freed = 0.0
        self._chart_rev = 0  # 图表快照修订号：每次轮次/清空递增，供 UI 判断“新柱”
        self._prev_trim_count = 0
        self._prev_fail_count = 0
        self._eff_data = deque(maxlen=60)          # 效率折线数据
        self._eff_factors = deque(maxlen=60)       # 效率主导因子
        self._chart_lock = threading.Lock()
        self._chart_cycle_meta = deque(maxlen=60)  # 每轮收割是否未完成（与柱一一对应，供悬浮提示）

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
        self._last_eris_game_mode = None
        self._load_eris_state()  # 在 daemon 首次调用 _compute_eris 前完成加载

        # 周期基线/去重状态
        self._cycle_trimmed = 0
        self._cycle_failed = 0
        self._last_sys_ops = 0
        self._last_l3_ran = 0
        self._last_l3_extra = 0
        self._prev_deepen_cnt = 0    # deepen 计数上一周期值（周期增量基准，2026-09-28 审查）
        self._prev_deepen_extra = 0
        self._cfg_mtime = 0
        self._last_agg_peak = None
        self._last_pressure_mem = ''
        self._last_pressure_chg = ''
        self._last_deep_triggered = False
        self._emergency_done_cycle = False
        # 回弹驱动（C 方案，2026-08-14）：harvest 后 WS 基线 + 释放量，供 full 模式 gap 回填率判断
        self._last_harvest_ws = None
        self._last_harvest_freed = 0
        # 共享最近快照（2026-08-15 审查）：进程排行窗口在守护运行中零额外采集直接读取
        self._last_snaps = []
        self._self_pids = {os.getpid()}   # 自身实例 PID 集（主进程 + 看门狗；9.2）
        self._gap_cheap_ts = 0.0           # gap 段廉价压缩上次执行时间（6s 节拍）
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
        self._chart_last_freed = float(s['freed_mb'])
        self._prev_trim_count = s['ws_trim']
        self._prev_fail_count = s.get('failed_feedback', 0)
        self._prev_trim_rounds = s.get('trim_rounds', 0)
        self._prev_sys_detail = None      # 新守护=新基线（2026-11-20 审查 2.4）
        self._last_logged_mode = None
        with self._chart_lock:
            self._chart_data.clear()
            self._eff_data.clear()
            self._eff_factors.clear()
            self._chart_cycle_meta.clear()
            self._chart_rev += 1
        self._load_eris_state()  # 恢复 ERIS 状态
        # 系统操作计数基线：与 trim/fail 两行同口径（2026-10-15 订正）——原先置 0，使启动守护后的
        # 首个周期把「进程启动以来（含此前手动优化）」的累计系统操作全算进本轮，播报虚高。
        self._last_sys_ops = (s.get("standby", 0) + s.get("modified", 0) + s.get("filecache", 0)
                              + s.get("registry", 0) + s.get("volume", 0))
        self._prev_deepen_cnt = 0
        self._prev_deepen_extra = 0
        self._cycle_trimmed = 0
        self._cycle_failed = 0
        self._cycle_freed_mb = 0.0       # 本周期净释放（MB；系统级释放由此扣掉进程部分）
        self._cycle_avail_start = 0.0    # 本周期起点可用内存（净留存率维的分子基准）
        self._cycle_net_drop_mb = 0.0    # 本周期净下降（收割后定稿，v9「净优化量」维读取）
        self._last_harvest_ws = None
        self._last_harvest_freed = 0
        # 回弹状态机跨周期字段一并重置（2026-08-14 审查：仅重置 harvest 两字段时，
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
        self._pressure = MemoryPressureController(self.cleaner, self.judger, self.efis, CFG)
        self._pressure.start()
        self._thread = threading.Thread(target=self._dae_supervised, daemon=True)
        self._thread.start()
        return True

    def stop_daemon(self):
        """请求停止（分段睡眠使守护即时生效）"""
        self._running = False
        if self._pressure is not None:
            self._pressure.stop()

    def join_daemon(self, timeout=2.0):
        if self._pressure is not None:
            self._pressure.stop()
            self._pressure.join(timeout=min(1.0, timeout))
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
        """图表数据快照：(data, meta, eff_data, eff_factors) 锁内拷贝"""
        with self._chart_lock:
            return (list(self._chart_data), list(self._chart_cycle_meta),
                    list(self._eff_data), list(self._eff_factors))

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
        except Exception:
            ok = False
        if not ok and not getattr(self, "_save_warned", False):
            self._save_warned = True
            try:
                self.events.put(('log', "数据无法保存（程序所在目录可能不可写），本次运行的学习与设置不会落盘"))
            except Exception:
                pass
        return ok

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
            self.cleaner.shutdown()
        except Exception:
            pass
        try:
            self._harvest_executor.shutdown(wait=False)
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
        """守护运行中的手动即时优化：按当前模式执行单轮完整优化。
        与守护周期经 cleaner._exec_lock 串行（持锁期间设 _manual_run，
        守护周期 optimize 等待锁后 _manual_run 已复位，互不污染）"""
        self._start_opt_thread(self._opt_worker_once, mode, ops)

    def _opt_worker(self, mode, ops):
        with self.cleaner._exec_lock:
            try:
                ops = _ops_with_combine(ops)
                _push_runtime_cfg(self.judger)   # 手动路径没有 5s 热加载：入口必推（never/深度/紧急阈值）
                # 按调用时模式取参（2026-08-16 模式参数组）：手动优化用该模式自己的参数，
                # 不受守护周期末同步的"当前模式"影响（审查 P6）
                self.judger.cfg["efis_params"] = self.efis.get_params(mode)
                self.judger.sync_pid_from_cfg()  # 手动优化按本次模式参数驱动 PID
            except Exception:
                # 2026-12-17（第5段 D5-L5.1）：try 前异常也必须发 opt_done，防 GUI 永久卡“优化中”。
                import traceback; traceback.print_exc(file=_ERR)
                self.events.put(('log', "手动优化异常，已自动恢复"))
                self.events.put(('opt_done', {"mode": mode, "layer2": [], "probe": [],
                                              "released": 0.0, "net": 0, "pct0": None, "pct1": None}))
                return
            try:
                # 2026-11-25 审查 D5-L1.1：标志置真必须在 try 内（原在 try 外，前几步抛错则永不复位）
                self.cleaner._manual_run = True  # 手动优化：跳过自动化保守门（前台冷却/连续确认/锚点抑制），保留实时安全门（CPU/IO 活跃）
                snaps = []
                for i in range(3):
                    snaps = self._snap()
                    if i < 2: time.sleep(2)
                # 启动信息打包（2026-08-30 分组语义）：观察到+候选预览同批原子输出
                start_lines = [f"观察到 {len(snaps)} 个进程"]
                try:
                    # 候选预览按手动优化口径评估（manual + 本次模式）：与随后实际执行同口径，
                    # 否则会沿用守护周期遗留的保守门（刚切走/活动确认/稳态抑制/回弹后退 + 旧模式门），
                    # 出现"有清理却没有候选行"或候选与实际名单对不上的混乱（2026-09-11 F53）
                    preview = [s.name for s in snaps if self.judger.can_trim(s, manual=True, guard=mode)[0]]
                    if preview:
                        shown = '、'.join(preview[:5]) + ('…' if len(preview) > 5 else '')
                        start_lines.append(f"本次将评估 {len(preview)} 个进程：{shown}")
                except Exception:
                    pass
                self.events.put(('log_batch', start_lines))
                m0 = winapi.get_memory_status()
                all_l2 = []; all_probe = []
                total_net = 0
                freed0 = self.cleaner.summary()['freed_mb']  # 释放量基线（标量总和口径）
                for round_idx in range(3):
                    if round_idx == 0:
                        r = self.cleaner.optimize(snaps, self.learner, mode, operations=ops, deadline=time.time() + 30)
                    else:
                        snaps = self._snap()
                        r = self.cleaner.optimize(snaps, self.learner, mode, operations=ops, deadline=time.time() + 30)
                    all_l2.extend(r.get("layer2", []))
                    all_probe.extend(r.get("probe", []))
                    total_net += r.get("net_freed", 0)
                    # 过程节拍（2026-08-30）：长清理拆为可见节拍，消灭轮间静默
                    self.events.put(('log', f"第 {round_idx + 1}/3 轮完成 · 本轮释放 {r.get('net_freed', 0) / (1 << 20):.0f} MB"))
                    if round_idx < 2:
                        time.sleep(2)
                self._save_learner()
                m1 = winapi.get_memory_status()
                freed1 = self.cleaner.summary()['freed_mb']
                released = max(0.0, freed1 - freed0)  # 三轮释放量标量总和
                # 结果卡由展示层 _opt_done 单批次整卡输出（唯一摘要源，面板/文件零重复）
                self.events.put(('opt_done', {
                    "mode": mode, "layer2": all_l2, "probe": all_probe,
                    "released": released, "net": total_net,
                    "pct0": m0['pct'] if m0 else None, "pct1": m1['pct'] if m1 else None}))
            except Exception:
                import traceback; traceback.print_exc(file=_ERR)
                self.events.put(('log', "手动优化异常，已自动恢复"))
                self.events.put(('opt_done', {
                    "mode": mode, "layer2": [], "probe": [],
                    "released": 0.0, "net": 0, "pct0": None, "pct1": None}))
            finally:
                self.cleaner._manual_run = False

    def _opt_worker_once(self, mode, ops):
        """守护运行中即时优化的执行体：单轮快照+单轮 optimize（守护周期互斥见调用方注释）"""
        with self.cleaner._exec_lock:
            try:
                ops = _ops_with_combine(ops)
                _push_runtime_cfg(self.judger)   # 手动路径没有 5s 热加载：入口必推（never/深度/紧急阈值）
                self.judger.cfg["efis_params"] = self.efis.get_params(mode)  # 按调用时模式取参
                self.judger.sync_pid_from_cfg()  # 手动优化按本次模式参数驱动 PID
            except Exception:
                import traceback; traceback.print_exc(file=_ERR)
                self.events.put(('log', "手动优化异常，已自动恢复"))
                self.events.put(('opt_done', {"mode": mode, "layer2": [], "probe": [],
                                              "released": 0.0, "net": 0, "pct0": None, "pct1": None}))
                return
            try:
                # 2026-11-25 审查 D5-L1.1：同 _opt_worker（标志置真移入 try）
                self.cleaner._manual_run = True
                snaps = self._snap()
                # 候选预览（2026-08-30 与三轮版对齐）：点击后告知将清理范围
                try:
                    # 候选预览按手动优化口径评估（manual + 本次模式）：与随后实际执行同口径，
                    # 否则会沿用守护周期遗留的保守门（刚切走/活动确认/稳态抑制/回弹后退 + 旧模式门），
                    # 出现"有清理却没有候选行"或候选与实际名单对不上的混乱（2026-09-11 F53）
                    preview = [s.name for s in snaps if self.judger.can_trim(s, manual=True, guard=mode)[0]]
                    if preview:
                        shown = '、'.join(preview[:5]) + ('…' if len(preview) > 5 else '')
                        self.events.put(('log', f"本次将评估 {len(preview)} 个进程：{shown}"))
                except Exception:
                    pass
                m0 = winapi.get_memory_status()
                freed0 = self.cleaner.summary()['freed_mb']
                r = self.cleaner.optimize(snaps, self.learner, mode, operations=ops, deadline=time.time() + 30)
                self._save_learner()
                m1 = winapi.get_memory_status()
                freed1 = self.cleaner.summary()['freed_mb']
                released = max(0.0, freed1 - freed0)
                # 结果卡由展示层 _opt_done 单批次整卡输出（唯一摘要源，面板/文件零重复）
                self.events.put(('opt_done', {
                    "mode": mode, "layer2": r.get("layer2", []), "probe": r.get("probe", []),
                    "released": released, "net": r.get("net_freed", 0),
                    "pct0": m0['pct'] if m0 else None, "pct1": m1['pct'] if m1 else None}))
            except Exception:
                import traceback; traceback.print_exc(file=_ERR)
                self.events.put(('log', "即时优化异常，已自动恢复"))
                self.events.put(('opt_done', {
                    "mode": mode, "layer2": [], "probe": [],
                    "released": 0.0, "net": 0, "pct0": None, "pct1": None}))
            finally:
                self.cleaner._manual_run = False

    # ── 守护线程（逐行搬移自原 GUI，行为不变）──
    def _dae_worker(self):
        h_low = None
        try:
            # 创建内存通知对象（事件驱动取代轮询；HIGH 通知无消费方——只 wait LOW，不创建浪费句柄）
            h_low = winapi.create_memory_resource_notification(
                winapi.MEMORY_RESOURCE_NOTIFICATION_TYPE_LOW)
            use_event_driver = h_low is not None
            if not use_event_driver:
                # 机器级永久特征（通知对象不可用 ⇒ 守护改轮询等待）⇒ crash 通道一次性留痕
                try:
                    _event_log("系统环境: 内存资源通知对象不可用，守护改用轮询等待（功能不受影响，等待粒度退化为 1 秒）")
                except Exception:
                    pass

            interval = CFG.get("interval", 60)  # 与 DEFAULT_CFG 一致（原 30 系历史默认值残留）
            last_cfg_check = 0
            last_save = 0
            startup_logged = False
            overtime_debt = 0  # 累计超时债务（秒），下一轮 deadline 中扣除

            while self._running:
                tick_start = time.time()
                # 60s 完整周期从等待开始计（pre_wait 计入周期，防长期漂移）
                cycle_start = tick_start

                # 收尾上一轮超时的 harvest（尽力等待，避免双份 trim 叠加）
                ph = self._pending_harvest
                if ph is not None:
                    try:
                        if not ph.done():
                            ph.result(timeout=5)
                    except Exception:
                        pass
                    if ph.done():
                        self._pending_harvest = None   # 未完成则保留；下轮由 _pending_busy 跳过新收割（P25）

                # 事件驱动等待：内存变化或超时（仅短等待，由 deadline 控制总周期）
                pre_wait = max(3, interval // 15)
                if use_event_driver:
                    for _ in range(pre_wait):
                        if not self._running:
                            return
                        ret = winapi.wait_for_object(h_low, 1000)
                        if ret == "signaled":
                            break
                else:
                    for _ in range(pre_wait):
                        if not self._running:
                            return
                        time.sleep(1)

                # 60s 周期从工作阶段继续计算（等待已计入 cycle_start）
                m = winapi.get_memory_status()
                if not m:
                    # 2026-12-10：不可中断的 sleep(interval)（最长 3600s）会让「停守护/退出」长阻塞；
                    # 改为 1 秒切片并持续检查停止标志。
                    for _ in range(max(1, int(interval))):
                        if not self._running:
                            return
                        time.sleep(1)
                    continue
                self._cycle_avail_start = m["avail"]   # 周期起点可用内存（净留存率维分子基准）
                snaps = self._snap()

                learned = len(self.learner.profiles)

                self._cycle_log_groups = []  # 本周期末分组输出缓存（每项一个逻辑组，2026-08-30）
                self._cycle_summary_extra = []   # 并入「周期汇总」组的附加行（元认知/泄漏提示，2026-11-22）
                # 工作集硬上限施加（幂等 syscall；五守卫+降频见方法体；播报入周期批）
                self._apply_ws_caps(snaps)
                efis_msg = None  # 本周期 EFIS 调参消息（并入周期批输出）
                # 启动观察消息即时输出（用户定稿：及时反馈，不打包延迟）
                if not startup_logged:
                    self.events.put(('log', f"观察到 {len(snaps)} 个进程 · 已有 {learned} 个画像"))
                    startup_logged = True
                self._refill_cycle = False  # 周期内触发标记（周期末状态机判定）
                agg_first = self.judger.aggressiveness
                agg_max = agg_first  # 本轮峰值
                layer3_ran_start = self.cleaner.summary().get("layer3_ran", 0)
                deep_triggered = False  # 本轮是否触发过深度清理
                self._emergency_done_cycle = False  # 本轮是否已触发紧急清理（周期内去重）
                # 游戏态冻结判定（2026-08-30）：本周期内游戏任意时刻开启 → 本周期统计
                # 不进入 EFIS 评估（翻转周期整周期隔离，防游戏期统计污染参数组）
                game_seen = self.cleaner.game_mode

                # 清理
                mode = CFG.get("clean_mode", "normal")  # 读 CFG 镜像：tk 变量非线程安全，daemon 线程不触碰 Tk 对象
                # 模式参数组同步（2026-08-16）：EFIS 调参按模式隔离，周期开始即对齐
                self.efis.set_mode(mode)
                # 消费源即时同步（审查 P4）：模式切换后首个周期即用新模式参数，
                # 不等周期末调参（原实现首周期沿用上一模式参数）
                self.judger.cfg["efis_params"] = self.efis.get_params()
                self.judger.sync_pid_from_cfg()  # 响应类参数随模式组切换即时进 PID
                agg = self.judger.update_pressure(m['pct'])
                ops = _ops_with_combine(CFG.get("clean_operations"))
                # 连续优化循环：deadline + 多次 optimize + gap fill + blitz
                m_emerg = winapi.get_memory_status()
                if m_emerg and _emergency_active(m_emerg):
                    _saved_efis = self.judger.cfg.get("efis_params")
                    self.judger.cfg["efis_params"] = self.efis.get_params("full")  # 紧急 full 用 full 组参数（审查 P5）
                    agg_emerg = self.judger.update_pressure(m_emerg["pct"])
                    self.cleaner.optimize(snaps, self.learner, "full", operations=ops, aggressiveness=agg_emerg,
                                           deadline=time.time() + 25)
                    if _saved_efis is not None:
                        self.judger.cfg["efis_params"] = _saved_efis
                    self._cycle_log_groups.append(["紧急触发清理(full模式)"])
                    self._emergency_done_cycle = True
                # 周期级择时判定（2026-11-19 决策 B）：gap 与 harvest 共用同一次判定
                self.cleaner.begin_cycle(mode)
                self._refresh_self_pids()
                interval = self._effective_interval(CFG.get("interval", 60))  # 周期恒为设定值（2026-11-23 定稿；回涨靠周期内追加收割）
                deadline = time.time() + interval - 3 - overtime_debt
                # P26：债务不得把本周期压到“连一次 gap 都没有”；至少保留 0.5s 轻量压制段
                if deadline - 6 <= time.time():
                    # 2026-12-10：下限提到 7.5s——gap 循环入口是 `now < deadline-6`，6.5 时
                    # interval 较小（如 10s）会一次 gap 都不跑。
                    deadline = time.time() + 7.5
                l2_all = []; probe_all = []
                gap_base = max(8, min(20, CFG.get("gap_seconds", 12)))
                gap = gap_base
                if self.cleaner.game_mode:
                    gap = gap_base * 1.5  # 游戏模式：降低操作密度，减少对磁盘I/O的竞争
                prev_per_proc = 0.0
                while time.time() < deadline - 6 and self._running:
                    gap_end = min(time.time() + gap, deadline - 6)
                    snap_skip = 0
                    while time.time() < gap_end and self._running:
                        # 快照降频：每3s采集一次（节省~20% CPU/功耗，进程列表在gap期间变化极小）
                        if snap_skip <= 0:
                            snaps = self._snap()
                            try:
                                _fpid = winapi.get_foreground_pid()
                                if _fpid != self._fg_pid:
                                    self._fg_pid = _fpid
                                    self._fg_since = time.time()
                                    self._fg_name = next((s.name for s in snaps if s.pid == _fpid), "")
                            except Exception:
                                pass
                            # D4 专项（2026-11-21）：full 模式快照 3s→2s，把每周期快照
                            # 从 ~11 提到 ~16；其他模式保持 3s，避免无谓开销。
                            snap_skip = 4 if mode in ("full", "extreme") else 6
                            # 回弹驱动（C 方案，2026-08-14；2026-11-23 叠 A 方案）：
                            # 回填量超过上轮释放的一定比例 → gap 收紧、提前进入收割。
                            # 比例按压力分档：偏紧/短缺放宽到 35%（用尽手段），充裕维持 60%
                            # （充裕时长回来的多是系统缓存，压得太密只会 churn）。
                            if mode in ("full", "extreme") and self._last_harvest_freed > (32 << 20) \
                                    and self._last_harvest_ws is not None:
                                _ws_now = sum(getattr(s, 'ws', 0) for s in snaps)
                                _refill = max(0, _ws_now - self._last_harvest_ws)
                                try:
                                    _tier_r = self._pressure_tier()
                                except Exception:
                                    _tier_r = 0
                                _rthr = 0.35 if _tier_r >= 1 else 0.6
                                if _refill > self._last_harvest_freed * _rthr:
                                    gap = max(8.0, gap - 4)
                                    self._refill_cycle = True  # 周期内触发标记
                                    self._refill_total = _refill  # 最新回涨量
                            # 游戏模式：快照后实时检测启动/退出（检测零开销），
                            # 周期内启动又退出时，两条日志按序进入周期末打包通道
                            if mode == "extreme":
                                game_now = False
                                if self.cleaner.game_mode:
                                    self.cleaner.game_mode = False
                                    self.cleaner.judger.game_mode = False
                                    self.cleaner.judger._game_pid_set.clear()
                                    self.cleaner._game_mode_manual = False
                            else:
                                game_now = self.cleaner._is_user_game_running(snaps)
                            if game_now:
                                game_seen = True  # 本周期游戏曾开启（冻结判定）
                            if self.cleaner._game_mode_manual:
                                # 手动模式：实时刷新 PID 保护集（含子进程树），不自动切换模式；
                                # 游戏退出同样清空失效 PID（与 _layer2_process 同口径防 PID 复用误
                                # 保护——该分支不进入 L2，此处是唯一清空点，2026-10-25 补）
                                if game_now:
                                    self.cleaner.judger._game_pid_set = self.cleaner._build_game_pid_set(snaps)
                                elif self.cleaner.judger._game_pid_set:
                                    self.cleaner.judger._game_pid_set.clear()
                                    self.cleaner._game_tree_mem = {}
                            elif not self.cleaner.game_mode and game_now:
                                # 2026-12-17（第5段 D5-L1.1）：先刷新保护集再置开启，避免
                                # “已开启但保护集还是空”的窗口。
                                self.cleaner.judger._game_pid_set = self.cleaner._build_game_pid_set(snaps)
                                self.cleaner.judger.game_mode = True
                                self.cleaner.game_mode = True
                                self._cycle_log_groups.append(["检测到游戏运行 · 启用 游戏模式"])
                            elif self.cleaner.game_mode and not game_now:
                                # 实时退出（2026-09-06 用户定稿：实时监测，游戏模式随游戏
                                # 启停即时生效，无确认周期；原"连续 2 周期确认"在 gap 快照
                                # 节奏下实为 2×3s，与本意不符）
                                self.cleaner.judger.game_mode = False
                                self.cleaner.judger._game_pid_set.clear()
                                self.cleaner.game_mode = False
                                self.cleaner._game_tree_mem = {}
                                self._cycle_log_groups.append(["游戏已退出 · 恢复正常模式"])
                            # 高频压制梯度：registry 零磁盘干扰，游戏模式同样执行（游戏流畅只禁磁盘类操作）；
                            # deep/full 追加系统级持续清（standby/脏页零 PF 成本——缓存重建后立即回收，
                            # 可用内存持续高位，抑制"压缩后回弹"）；游戏模式恒 registry（流畅优先）
                            if self.cleaner.game_mode:
                                ops_gap = {"registry"}
                            elif mode in ("full", "extreme"):
                                _now_gap = time.time()
                                ops_gap = set()
                                # 廉价压缩节拍（2026-11-23）：全清未到期时也保持每 6 秒
                                # 一次 registry + standby_low——两项合计 <0.1s、无 PF 代价，
                                # 保证 full 在 gap 段不出现"大段什么都不做"。
                                if _now_gap - getattr(self, "_gap_cheap_ts", 0.0) >= 6.0:
                                    ops_gap |= {"registry", "standby_low"}
                                    self._gap_cheap_ts = _now_gap
                                if not ops_gap:
                                    ops_gap = {"registry"}
                            elif mode == "deep":
                                ops_gap = {"registry", "standby", "modified"}
                            else:
                                ops_gap = {"registry"}
                                    # 2026-12-10 B3-4：gap 段的系统级操作此前在 _exec_lock 之外执行，
                            # 与手动优化并发时会互相污染 _round_ops/_round_time 与释放量测量；
                            # 改为非阻塞取锁：手动轮正在跑就跳过本 tick（下个 gap 再试），
                            # 不改变执行顺序、不新增锁、不阻塞守护线程。
                            if self.cleaner._exec_lock.acquire(blocking=False):
                                try:
                                    self.cleaner._layer1_memreduct(full=(mode in ("full", "extreme")), ops=ops_gap, clean_self=False)
                                finally:
                                    self.cleaner._exec_lock.release()
                            if mode in CLEAN_MODES:
                                # fast_track 重清限流：每循环最多 5 个（0.1s 测速 × 5 ≈ 循环间隔；
                                # 成功者移队尾轮转覆盖全池）——full 池扩大后防循环拖慢。
                                # ⛔ 执行域隔离（2026-10-25 原理审查）：手动优化持 exec_lock 期间
                                # 本段不得执行——fast retrim 与手动 trim 并发交错会令双方 pre/post
                                # 测量互相污染（释放统计失真）。非阻塞获取，拿不到跳过本轮（下轮再试）
                                if self.cleaner._exec_lock.acquire(blocking=False):
                                    try:
                                        for ft_pid in list(self.cleaner._fast_track)[:5]:
                                            if ft_pid in self.cleaner.judger._game_pid_set:
                                                self.cleaner._fast_track.pop(ft_pid, None)
                                                continue
                                            # 带回记录时的创建时间做身份复检（PID 复用防护，2026-09-11 审查 F12）
                                            _ft_snap = next((s for s in snaps if s.pid == ft_pid), None)
                                            if _ft_snap is None:
                                                # 快照里没有它（已退出/PID 复用）：无法确认身份，不重清
                                                self.cleaner._fast_track.pop(ft_pid, None)
                                                continue
                                            if not self.cleaner.fast_retrim(ft_pid, self.cleaner._fast_track.get(ft_pid),
                                                                            snap=_ft_snap):
                                                self.cleaner._fast_track.pop(ft_pid, None)
                                            else:
                                                # 成功者移到队尾：下轮轮转后续成员，全池覆盖（2026-09-26 审查
                                                # F3：dict 插入序稳定，恒成功的高回填进程原会永久占住前 5 位，
                                                # 池尾成员整轮不被覆盖）；取局部引用防与手动优化每轮重建的重绑竞态
                                                _ft_map = self.cleaner._fast_track
                                                if ft_pid in _ft_map:
                                                    _ft_map[ft_pid] = _ft_map.pop(ft_pid)
                                    finally:
                                        self.cleaner._exec_lock.release()
                        snap_skip -= 1
                        m2 = winapi.get_memory_status()
                        if m2:
                            agg = self.judger.update_pressure(m2["pct"]); m = m2
                            agg_max = max(agg_max, agg)
                            # 周期内紧急即时响应：内存飙到阈值立即 full 清理（不等下一周期），每周期至多一次
                            if _emergency_active(m2) and not self._emergency_done_cycle:
                                self._emergency_done_cycle = True
                                self._cycle_log_groups.append(["周期内紧急触发清理(full模式)"])
                                _saved_efis = self.judger.cfg.get("efis_params")
                                self.judger.cfg["efis_params"] = self.efis.get_params("full")  # 紧急 full 用 full 组参数（审查 P5）
                                self.cleaner.optimize(snaps, self.learner, "full",
                                                      operations=ops, aggressiveness=agg,
                                                      deadline=time.time() + 25)
                                if _saved_efis is not None:
                                    self.judger.cfg["efis_params"] = _saved_efis
                                m2 = winapi.get_memory_status()
                                if m2:
                                    m = m2
                                    agg = self.judger.update_pressure(m2["pct"])
                                    agg_max = max(agg_max, agg)
                        # 节奏控制：0.5s 间隔保持高频温和压制，杜绝忙循环空转烧 CPU
                        time.sleep(0.5)
                    # gap-fill 天花板：统一用 normal（deep/full/extreme 的重操作留给 harvest）
                    gap_fill_mode = "normal"
                    # 游戏模式同样执行：optimize 内部对游戏进程树绝对保护、跳过磁盘干扰系统操作，
                    # 非游戏进程持续积极清理为游戏腾出内存（游戏流畅只依赖 PID 保护与磁盘操作跳过）
                    result = self.cleaner.optimize(snaps, self.learner, gap_fill_mode, operations=ops, aggressiveness=agg, internal_gap=True,
                                                   allow_layer3=False, deadline=time.time() + 5)
                    agg = result.get("aggressiveness", agg)
                    l2_all.extend(result.get("layer2", []))
                    probe_all.extend(result.get("probe", []))
                    trimmed_n = len([t for t in result.get("layer2", []) if t[1]])
                    # gap 自适应：纯进程释放口径（系统级释放不稀释每进程收益）
                    release = sum(t[2] for t in result.get("layer2", []) if t[1])
                    per_proc = release / max(trimmed_n, 1)
                    if prev_per_proc > 0 and trimmed_n > 0:
                        if per_proc > prev_per_proc * 1.3:
                            gap = max(8.0, gap - 2)
                        elif per_proc < prev_per_proc * 0.7:
                            # 上界收敛到配置文档区间 8-20（2026-09-11 审查 F10）：原 25 会越出
                            # 用户可设范围（UI 明示 8~20 秒），设 20 的用户被意外改成 25
                            gap = min(20.0, gap + 3)
                    prev_per_proc = per_proc
                while time.time() < deadline - 4 and self._running:
                    if mode in CLEAN_MODES:
                        # 尾段轻压制同 gap 梯度：full 含 standby/脏页持续清，deep 含 standby/脏页
                        if self.cleaner.game_mode:
                            ops_tail = {"registry"}
                        elif mode in ("full", "extreme"):
                            ops_tail = {"registry", "standby", "standby_low", "modified"}
                        elif mode == "deep":
                            ops_tail = {"registry", "standby", "modified"}
                        else:
                            ops_tail = {"registry"}
                                # 2026-12-10 B3-4 尾段：与 gap 段同口径——非阻塞取锁，避免尾段系统操作
                        # 与手动优化并发污染 _round_ops/_round_time/_heavy_last_ms。
                        if self.cleaner._exec_lock.acquire(blocking=False):
                            try:
                                self.cleaner._layer1_memreduct(full=False, ops=ops_tail, clean_self=False)
                            finally:
                                self.cleaner._exec_lock.release()
                    time.sleep(1.5)
                # harvest：每轮完整收割（游戏进程由 PID 保护、系统缓存由 game_mode 跳过，
                # 非游戏进程清理不影响游戏流畅；图表每轮保持真实数据）
                if not self._running:
                    break
                # harvest 独立 1 线程池执行：与 trim 池彻底隔离——
                # 原提交到 _trim_executor 池内嵌套（harvest 占线程 + 内部 _bounded_submit 再向同池提交）：
                # 1 核机器 max_workers=1 死锁致 harvest 永久超时；多核时排队时间计入 30s 超时误判 partial
                # 回涨状态机（2026-08-14 定稿，2026-09-26 前移）：进入回涨快提示一次 → 持续静默 →
                # 回落提示恢复。判据（_refill_cycle/_refill_total）在本周期轮询阶段即已定稿，故这里
                # 先于本轮强度决策求值——F1 与播报读同一次判定，且回涨量配的除数是上一轮释放量。
                # 动作状态仍按单轮判定（收紧/lite 语义不变）；GUI 播报加闸（2026-11-20）：
                # 进入需连续 3 轮、恢复需连续 10 轮，且两条之间 ≥600s；抖动期全程静默。
                # 文件侧每次状态翻转仍留一行诊断（可追溯，不打扰界面）。
                if self._refill_cycle:
                    self._refill_hot_streak += 1
                    self._refill_cool_streak = 0
                else:
                    self._refill_cool_streak += 1
                    self._refill_hot_streak = 0
                _rnow = time.time()
                _rate = int(round(self._refill_total / max(self._last_harvest_freed, 1) * 100))
                if self._refill_cycle and not self._refill_hot:
                    if self._refill_hot_streak >= 3 and _rnow - self._refill_msg_ts >= 600:
                        self._cycle_log_groups.append(
                            [f"↻ 内存回涨较快，仅上轮收割后即回涨{_rate}% · 将持续收紧收割节奏直到放缓"])
                        self._refill_msg_ts = _rnow
                        self._refill_announced = True
                if (not self._refill_cycle) and self._refill_hot:
                    if self._refill_announced and self._refill_cool_streak >= 10 and _rnow - self._refill_msg_ts >= 600:
                        self._cycle_log_groups.append(["内存回涨已放缓，试探性恢复正常收割节奏"])
                        self._refill_msg_ts = _rnow
                        self._refill_announced = False
                self._refill_hot = self._refill_cycle
                if self._refill_hot != self._refill_log_state:
                    self._refill_log_state = self._refill_hot
                    try:
                        _log_write("诊断", "R|%d|%d|%d" % (
                            1 if self._refill_hot else 0,
                            int(self._refill_total) >> 20, int(self._last_harvest_freed) >> 20), raw=True)
                    except Exception:
                        pass
                # F1 压力自适应（2026-09-26 用户定稿）：内存宽裕 + 上轮回涨快 ⇒ full 模式轻量轮。
                # 占用回升到阈值或回涨放缓立即恢复全强度；手动优化与紧急 full 不走此路径（各自全强度）。
                # 本轮是否轻量不单独播报——回涨快慢由上面状态机统一播报，同一信号不两个时点各说一次
                _lite = self.cleaner.is_lite_round(mode, getattr(self.judger, "_last_mem_pct", 100),
                                                   self._refill_hot)
                _pending_busy = (self._pending_harvest is not None
                                 and not self._pending_harvest.done())
                if _pending_busy:
                    self._harvest_stuck = getattr(self, "_harvest_stuck", 0) + 1
                    if self._harvest_stuck == 2:
                        try:
                            _event_log("harvest 连续两轮未完成（可能卡在内核调用）；清理暂缓，等待其自然结束")
                        except Exception:
                            pass
                else:
                    self._harvest_stuck = 0
                if _pending_busy:
                    # P25：上一轮 harvest 仍在跑 ⇒ 本轮不再排队（单线程池排队会连锁超时）
                    result = {"mode": mode, "aggressiveness": agg, "layer2": [], "probe": [],
                              "net_freed": 0, "_partial": True}
                    self._cycle_log_groups.append(["上轮 harvest 未完成 · 本轮跳过收割"])
                    try:
                        _m = winapi.get_memory_status() or {}
                        _log_write("诊断", "T1P|%d|%s|%d|1|1" % (int(time.time()), mode, _m.get("pct", 0)), raw=True)
                    except Exception:
                        pass
                else:
                    self._pending_harvest = None
                            # A1（2026-11-20）：收割预算随周期收缩（固定 25s 会让 interval=10 名不副实）
                    _harvest_budget = max(6, min(25, int(interval) - 5))
                    harvest_future = self._harvest_executor.submit(
                        self.cleaner.optimize, snaps, self.learner, mode,
                        operations=ops, aggressiveness=agg, lite=_lite,
                        deadline=time.time() + _harvest_budget)
                    result = None
                    # 2026-12-17（第5段 D5-L3.1）：手动三轮优化可持锁 ~90s；其期间守护
                    # harvest 等锁不应按 30s 误判超时（用户主动优化优先，等它释放）。
                    _h_timeout = 120 if getattr(self.cleaner, "_manual_run", False) else 30
                    try:
                        result = harvest_future.result(timeout=_h_timeout)
                        self._harvest_timeouts = 0   # 成功即清零（P2/D5-L4.1）
                    except concurrent.futures.TimeoutError:
                        # P2/D5-L4.1：连续 2 次超时 ⇒ 丢弃挂起任务并明确记录，避免永久半卡、轮轮跳过收割
                        _to_n = int(getattr(self, "_harvest_timeouts", 0)) + 1
                        self._harvest_timeouts = _to_n
                        if _to_n >= 2:
                            # 2026-12-17（第5段 D5-L2.1）：旧任务无法 cancel；未完成就保留 pending，
                            # 不再清引用后向同一单 worker 追加排队（会持续超时/跳过）。
                            if harvest_future.done():
                                self._pending_harvest = None
                                self._cycle_log_groups.append(["harvest 连续 2 次超时 · 已放弃挂起任务并重置"])
                                try:
                                    _event_log("harvest 连续 2 次超时，已丢弃挂起任务；下一轮恢复完整收割")
                                except Exception:
                                    pass
                            else:
                                self._pending_harvest = harvest_future
                                self._cycle_log_groups.append(["harvest 连续 2 次超时 · 旧任务仍在运行，本轮跳过"])
                                try:
                                    _event_log("harvest 连续 2 次超时，旧任务仍在运行；保留 pending，不追加排队")
                                except Exception:
                                    pass
                        else:
                            self._pending_harvest = harvest_future  # 下轮开头继续等，不叠加
                        result = {"mode": mode, "aggressiveness": agg, "layer2": [], "probe": [],
                                  "net_freed": 0, "_partial": True}
                        self._cycle_log_groups.append([f"harvest 超时({_h_timeout}s)·跳过本轮诊断"])
                        try:
                            _m = winapi.get_memory_status() or {}
                            _log_write("诊断", "T1P|%d|%s|%d|1|2" % (int(time.time()), mode, _m.get("pct", 0)), raw=True)
                        except Exception:
                            pass
                    except Exception:
                        self._pending_harvest = harvest_future
                        result = {"mode": mode, "aggressiveness": agg, "layer2": [], "probe": [],
                                  "net_freed": 0, "_partial": True}
                    if result is None:
                        result = {"mode": mode, "aggressiveness": agg, "layer2": [], "probe": [],
                                  "net_freed": 0, "_partial": True}
                harvest_partial = result.get("_partial", False)
                if harvest_partial:
                    # 2026-12-17（第5段 D10-L4.1）：未完成周期不执行清理，旧原因码不得带入下一轮 C 行。
                    try:
                        self.cleaner._cycle_reasons = {}
                    except Exception:
                        pass
                agg = result.get("aggressiveness", agg)
                # 周期内追加收割（2026-11-23 用户定稿）：用户层周期恒为设定值，
                # 回涨连续 2 轮时在**同一周期内**再跑一次完整收割（真正多干活，
                # 不是改配置——full 的每进程轮数本就恒为 6，见 cleaner 的 max_p 硬化）。
                # 触发判据（2026-11-23 用户定稿 B 方案）：full 用尽手段——
                # 只要「距周期结束 ≥20 秒」且「内存比周期初上涨（avail 下降）」，
                # 就在同一周期内追加一次完整收割；回涨连续 2 轮作为备用判据。
                _remain2 = 0.0
                try:
                    _remain2 = interval - (time.time() - cycle_start)
                except Exception:
                    _remain2 = 0.0
                _avail_now = None
                try:
                    _avail_now = float((winapi.get_memory_status() or {}).get("avail") or 0)
                except Exception:
                    _avail_now = None
                _rose = bool(_avail_now is not None and self._cycle_avail_start is not None
                             and _avail_now < float(self._cycle_avail_start))
                if (mode in ("full", "extreme") and not harvest_partial and _remain2 >= 20.0
                        and (_rose or getattr(self, "_refill_hot_streak", 0) >= 2)):
                    try:
                        time.sleep(min(4.0, max(1.5, _remain2 * 0.15)))
                        _fut2 = self._harvest_executor.submit(
                            self.cleaner.optimize, self._snap(), self.learner, mode,
                            operations=ops, aggressiveness=agg, lite=_lite,
                            deadline=time.time() + max(6.0, _remain2 - 8.0))
                        _r2 = _fut2.result(timeout=max(8.0, _remain2 - 4.0))
                        if _r2 and not _r2.get("_partial"):
                            l2_all.extend(_r2.get("layer2", []))
                            probe_all.extend(_r2.get("probe", []))
                            try:
                                self.cleaner._stats_inc("extra_harvests")
                            except Exception:
                                pass
                    except Exception as _e2:
                        # 2026-12-10 B3-4b：追加收割超时/异常不再静默——登记待收尾并留痕，
                        # 避免僵尸任务占住单 worker（此前 deadline 过期后可能轮轮 partial）。
                        try:
                            _f2 = locals().get("_fut2")
                            if _f2 is not None and not _f2.done():
                                self._pending_harvest = _f2
                            _event_log("追加收割未完成（%r），已登记待下轮收尾" % (_e2,))
                        except Exception:
                            pass
                self.judger.aggressiveness = agg  # 同步入 judger，下一周期 agg_first 正确
                if self.cleaner.game_mode:
                    game_seen = True  # 收割期 _layer2_process 可能翻转游戏态（冻结判定覆盖）
                agg_max = max(agg_max, agg)  # 捕获全量模式强制的 agg 峰值
                # 回弹驱动基线（C 方案）：记录 harvest 后总 WS 与释放量，供下一周期 gap 回填率判断
                self._last_harvest_freed = max(result.get("net_freed", 0), 0)
                try:
                    _hs = self._snap()
                    self._last_harvest_ws = sum(getattr(s, 'ws', 0) for s in _hs)
                except Exception:
                    self._last_harvest_ws = None
                # harvest 后刷新内存状态：日志/图表/EFIS 输入用最新值（harvest 最长 30s，旧值会滞后一轮）
                m_fresh = winapi.get_memory_status()
                if m_fresh:
                    m = m_fresh
                # 净留存率维分子（v9 dim0）：本轮净留存 = 周期末可用 − 周期初可用（可用增加即留存；
                # 文档旧称"净下降"是历史用词，勿据此取反）
                # （总释放由 _cycle_freed_mb 承载；两侧同为全局口径，比值 = 释放量里净留存的比例）
                self._cycle_net_drop_mb = max(0.0, float(m["avail"] - self._cycle_avail_start)) / (1 << 20)
                l2_all.extend(result.get("layer2", []))
                probe_all.extend(result.get("probe", []))
                l2_results = l2_all
                probe_results = probe_all
                # 进程清理释放量（MB）：ERIS「优化代价」维的分子
                try:
                    _det = []
                    for _t in (l2_results or []):
                        if len(_t) >= 4 and _t[1] and _t[2]:
                            _pr = self.learner.get_profile(getattr(_t[0], "name", ""))
                            _g = float(getattr(_pr, "gain_ewma", 0) or 0)
                            if _g > 0:
                                _det.append(float(_t[2]))
                    self._cycle_proc_mb = sum(_det) / (1 << 20)   # 进程清理释放量（MB）
                except Exception:
                    pass
                s = self.cleaner.summary()
                # 计算本周期 delta
                cur_trim = s['ws_trim']
                cur_fail = s.get('failed_feedback', 0)
                self._cycle_trimmed = cur_trim - self._prev_trim_count
                self._cycle_failed = cur_fail - self._prev_fail_count
                cycle_standby = (s.get("standby",0) + s.get("modified",0) + s.get("filecache",0)
                                 + s.get("registry",0) + s.get("volume",0)) - self._last_sys_ops
                self._last_sys_ops = (s.get("standby",0) + s.get("modified",0) + s.get("filecache",0)
                                     + s.get("registry",0) + s.get("volume",0))
                self._prev_trim_count = cur_trim
                self._prev_fail_count = cur_fail
                now = time.time()
                # 配置热加载：每 5 秒检查一次 config.yaml 是否变更
                if now - last_cfg_check > 5:
                    last_cfg_check = now
                    try:
                        mtime = os.path.getmtime(_config.CONFIG_PATH)
                        if mtime != self._cfg_mtime:
                            self._cfg_mtime = mtime
                            fresh = _config.load()  # 单次读取复用（原连续两次读盘，2026-08-30）
                            _log_old = bool(CFG.get("log_to_file"))
                            CFG.update(fresh)
                            # 日志开关 fd 同步（与 CLI F16 同语义）：_log_write 受开关与句柄
                            # 双闸，手改 config.yaml 的开关在守护运行中也要即时开/关文件
                            _log_new = bool(CFG.get("log_to_file"))
                            if _log_new != _log_old:
                                (_log_open if _log_new else _log_close)()
                            # 同步 judger 运行配置（排除列表/游戏名单/清理深度/EFIS 参数守护期间即时生效）
                            for _k in RUNTIME_CFG_KEYS:   # 单一键表（2026-11-20 审查 7.2）
                                _v = CFG.get(_k)
                                self.judger.cfg[_k] = list(_v) if isinstance(_v, list) else _v
                            # EFIS 参数以状态文件为权威（审查 P3）：config.yaml 的 efis_params 是
                            # 上次调参的模式快照,热加载回灌会覆盖当前模式组——改为直接从 EFIS 取
                            self.judger.cfg["efis_params"] = self.efis.get_params()
                            self.judger.sync_pid_from_cfg()
                    except Exception as e:
                        import sys; print(f"[MemWise] 配置加载异常: {e}", file=_ERR)
                # 落盘节流：30s → 120s（2026-11-06 实测 533KB/21.6ms，约 1.5GB/天）。
                # 学习数据是统计量，崩溃最多丢 2 分钟；退出/停守护/手动优化收尾仍会立即写盘。
                if now - last_save > 120:
                    last_save = now
                    # 学习状态摘要（2026-09-11）：画像/锚点/回退/抑制/探索 + 当前 EFIS 参数与分组
                    try:
                        _lr = self.learner
                        _prof = len(_lr.profiles)
                        _anch = len(getattr(_lr.stable_anchors, "anchors", {}) or {})
                        _back = len(getattr(_lr.rebound, "ewma", {}) or {})
                        _sup = getattr(self.judger, "suppress_cnt", 0)
                        _lb = getattr(self.judger, "learner", None)
                        _ep = {}
                        try:
                            _ep = self.efis.get_params(CFG.get("clean_mode", "normal")) or {}
                        except Exception:
                            pass
                        _key = ("target_usage", "pid_kp", "pid_kd", "learning_rate", "anchor_margin",
                                "cpu_gate", "io_gate", "deepen_theta", "cooloff_base")
                        _ps = " ".join("%s=%s" % (k, _ep.get(k)) for k in _key if k in _ep)
                        try:
                            from core import eris as _E9
                            _m9 = CFG.get("clean_mode", "normal")
                            if _E9.calibrated(self._eris_calib, _m9):
                                _eb = "已标定 K=%.0f" % _E9.k_value(self._eris_calib, _m9)
                                if _E9.recalib_count(self._eris_calib, _m9):
                                    _eb += " 重标%d" % _E9.recalib_count(self._eris_calib, _m9)
                            else:
                                # 两段显示：bucket_n 含 200 轮预热（预热期同样递增）——
                                # 旧实现直接对 300 取 min，第 300~500 轮恒显「300/300」
                                _n9 = _E9.bucket_n(self._eris_calib, _m9)
                                _warm9 = min(_n9, _E9.CALIB_SKIP)
                                _cal9 = min(max(0, _n9 - _E9.CALIB_SKIP), _E9.CALIB_N)
                                _eb = "预热 %d/%d · 标定 %d/%d" % (_warm9, _E9.CALIB_SKIP,
                                                                   _cal9, _E9.CALIB_N)
                        except Exception:
                            _eb = "?"
                        _log_write("诊断", "L|%d|%d|%d|%d|%s|%s|%s|%d|%d" % (
                            _prof, _anch, _back, _sup, CFG.get("clean_mode", "normal"),
                            _eb, _ps, getattr(self.efis, "_dwell_skipped", 0),
                            getattr(self.efis, "_freeze_count", 0)), raw=True)
                        # 试探结果构成（2026-09-26 实测缺口：日志侧成功率与画像侧口径不同，
                        # 分不清"缺页超预算"与"未完成/超时"）⇒ 分桶累计，便于据此定策
                        try:
                            _st = getattr(self.cleaner, "stats", {}) or {}
                            # 口径修正（2026-11-10）：stats["probe"] 只在成功时 +1（见 _probe_process），
                            # 旧实现把它当"尝试总数"再减失败数 ⇒ 恒为 0/负数，日志显示"合格 0"造成
                            # "试探全废"的误判。实际：累计 = 成功 + 缺页超预算 + 未完成，合格 = 成功。
                            _pt = int(_st.get("probe", 0) or 0)
                            _pf = int(_st.get("probe_pf_fail", 0) or 0)
                            _pi = int(_st.get("probe_incomplete", 0) or 0)
                            _log_write("诊断", "P|%d|%d|%d|%d" % (_pt + _pf + _pi, _pt, _pf, _pi), raw=True)
                        except Exception:
                            pass
                    except Exception:
                        pass
                    self.judger.purge_expired()
                    self._save_learner()
                    # P2/D3-L3.1（2026-12-05 用户裁定：保留最有价值的算法）：超过上限时由 learner 按
                    # 价值分层裁剪（有收益且有样本 > 有样本/收益 > 少量样本 > 几乎无数据；同层先淘汰
                    # 反馈少、最近未见者）。此处只留痕，不在引擎侧删数据。
                    try:
                        _pr = int(getattr(self.learner, "last_prune_dropped", 0) or 0)
                        if _pr:
                            _log_write("诊断", "画像超上限：按价值裁剪 %d 个（保留有收益/有样本者，余 %d）"
                                       % (_pr, len(self.learner.profiles)))
                    except Exception:
                        pass
                    # 2026-12-17（第5段 D3-L3.1）：ERIS/校准是展示用慢变化数据，写盘从 120s
                    # 降到 360s，与高频学习状态分频；退出/停守护仍走 save_state 立即写。
                    if now - float(getattr(self, "_last_eris_save", 0.0) or 0.0) > 360:
                        self._save_eris_state()
                        self._last_eris_save = now
                trimmed = [(snap, ok, freed, reason) for snap, ok, freed, reason in l2_results if ok]
                failed = [r for r in l2_results if not r[1]]
                probe_ok = sum(1 for _, ok, _ in probe_results if ok)
                self._cycle_probe = (probe_ok, len(probe_results or []))

                # 累计图表数据 — 完整轮才推送；partial 不生成假零柱/假 ERIS
                if not harvest_partial:
                    cur_freed = float(s['freed_mb'])
                    cycle_freed = cur_freed - self._chart_last_freed
                    self._chart_last_freed = cur_freed
                    chart_accum = max(0.0, cycle_freed)
                    self._cycle_freed_mb = chart_accum
                    pf_delta_cycle = _drain_pf_delta(self.judger)
                    self._cycle_pf = float(pf_delta_cycle or 0)
                    self._push_round(chart_accum, False, game_seen)
                else:
                    cycle_freed = 0.0
                    chart_accum = 0.0
                    self._cycle_freed_mb = 0.0
                    self._cycle_pf = 0.0
                # Layer3 周期增量基线（累计口径会让诊断误判"持续触发"，导致 gate 持续爬升）
                l3_ran_cur = s.get('layer3_ran', 0)
                l3_extra_cur = s.get('layer3_extra', 0)
                l3_ran_delta = max(0, l3_ran_cur - self._last_l3_ran)
                l3_extra_delta = max(0, l3_extra_cur - self._last_l3_extra)
                self._last_l3_ran = l3_ran_cur
                self._last_l3_extra = l3_extra_cur
                # deepen 周期增量（2026-09-28 审查）：cleaner.stats 的 deepen 计数永不重置，
                # 原样传入会让 EFIS 的 waste 判定退化为终身均值——与 layer3 同口径按周期增量
                _dp_cnt_cur = s.get('deepen_cnt', 0)
                _dp_extra_cur = s.get('deepen_extra', 0)
                deepen_cnt_delta = max(0, _dp_cnt_cur - self._prev_deepen_cnt)
                deepen_extra_delta = max(0, _dp_extra_cur - self._prev_deepen_extra)
                self._prev_deepen_cnt = _dp_cnt_cur
                self._prev_deepen_extra = _dp_extra_cur
                if not harvest_partial:
                    # θ 统计一次遍历取两个字段（2026-11-08：原为两次独立遍历，重复采样 θ）
                    self._cycle_theta_mean, self._cycle_theta_above = _prof_theta_stats(self.learner)
                    stats = {
                        'mem_pct': m['pct'],
                        'avail': m['avail'],
                        'mode': mode,
                        'game': game_seen,  # 游戏态冻结判定（efis.tick 据此清窗并跳过调参）
                        'trimmed_cnt': self._cycle_trimmed,
                        'failed_cnt': self._cycle_failed,
                        'total_attempts': self._cycle_trimmed + self._cycle_failed,
                        'cycle_freed': cycle_freed,
                        # ── EFIS 诊断输入全量补齐（11 字段，调参分支获得真实数据）──
                        'theta_mean': self._cycle_theta_mean,
                        'theta_above_06': self._cycle_theta_above,
                        'agg': agg,
                        'pf_delta': pf_delta_cycle,
                        'cycle_duration': max(1.0, time.time() - cycle_start),
                        'deepen_cnt': deepen_cnt_delta,
                        'deepen_extra': deepen_extra_delta,
                        'layer3_ran': l3_ran_delta,
                        'layer3_extra': l3_extra_delta,
                        # list() 快照迭代（2026-09-28 审查）：straggler trim 线程（_bounded_submit
                        # 超时任务自然跑完）可能并发 mark_failed 增键，裸迭代会 RuntimeError 击落守护线程
                        'cooldown_cnt': sum(1 for t in list(self.judger.cooldown.values()) if t > time.time()),
                        'repeat_fail': len(failed),
                        'suppress_cnt': self.judger.suppress_cnt,  # 锚点抑制拦截数（EFIS 自平衡诊断；每轮由 update_activity 重置）
                    }
                    self._cycle_stats = stats
                    self._log_diag_round(game_seen)   # D1–D6 只读诊断
                    self._log_partial_drop(game_seen)  # D7 截断计量（5.1）（2026-11-08；不参与判定；游戏轮单独标记）
                    try:
                        efis_msg = self.efis.tick(stats)
                    except Exception as e:
                        _log_write("异常", f"EFIS 调参异常: {e!r}")
                        efis_msg = None
                    if efis_msg:
                        params = self.efis.get_params()
                        # 同步 EFIS 参数到 CFG 和 judger.cfg
                        # judger.cfg 才是 cleaner/judger 读取 efis_params 的来源
                        CFG['efis_params'] = params
                        self.judger.cfg['efis_params'] = params
                        self.judger.sync_pid_from_cfg()  # 调参成果即时进 PID（此前延迟到重启）
                        self.judger.cfg['clean_passes'] = CFG.get('clean_passes', 4)
                        _save_cfg()  # EFIS 调参落盘：重启后消费方与引擎参数一致
                        _log_write("调参", efis_msg)  # 调参决策入统一日志
                        # 同步 Kalman 超参数到 learner（2026-08-14 审查：新画像 + 已有画像
                        # 一并更新——参数"配置可调"对全体生效，防名不副实）
                        _kr = params.get('kalman_r', 5.0)
                        self.learner._kalman_r = _kr
                        # list() 快照迭代（2026-09-06 审查 F2）：手动优化线程可并发增键，
                        # 直接迭代会 RuntimeError 击落守护线程（无局部兜底）
                        for _p in list(self.learner.profiles.values()):
                            _p.kalman.r = _kr
                    # 调参消息显示并入周期末分组批（cycle_groups 组装处），不再独立推送

                # 元认知（harvest 超时时跳过，避免零数据污染诊断）
                if not harvest_partial:
                    meta_findings = []
                    try:
                        meta_findings = self.learner.meta.tick()
                    except Exception as e:
                        _log_write("异常", f"元认知异常: {e!r}")
                    if meta_findings:
                        for finding in meta_findings:
                            self._cycle_summary_extra.append(finding)

                # ── 收集并显示算法日志消息 ──
                # 游戏检测消息改走批量通道，防被 _log_batch 清屏擦除
                for msg in self.cleaner.pop_game_msgs():
                    # 文件侧由周期末 [界面] 兜底循环单写（2026-09-28 审查：此处再写 [决策]
                    # 会同条双行——同一条游戏启停消息在 memwise.log 出现两次）
                    self._cycle_log_groups.append([msg])
                for msg in self.learner.pop_info():
                    self._cycle_summary_extra.append(msg)
                for msg in self.cleaner.pop_info():
                    self._cycle_summary_extra.append(msg)

                deep_triggered = self.cleaner.summary().get("layer3_ran", 0) > layer3_ran_start
                # 合并压力+深度清理日志（与上一周期峰值比较，仅变化时输出）
                agg_peak = agg_max
                mem_str = self.judger._mem_label(m['pct'])
                a_cur_raw = self.judger._agg_label(agg_peak)
                # 原文直接进入消息（F51）：**引擎不得翻译**——2026-09-26 曾在此 `tr()` 绕过
                # "单字标签片段替换门槛 2 字"的问题，结果日志历史被固定成生成时的语言，
                # 切换语言无法还原（2026-10-17 用户报告）。单字强度词改由显示层规则处理
                # （core/i18n.py 的 _tr_strength），引擎只产中文原文。
                a_cur = a_cur_raw
                last_peak = self._last_agg_peak
                last_mem = self._last_pressure_mem
                if last_peak is None:
                    change_str = a_cur  # 首轮直接显示
                elif a_cur_raw == self.judger._agg_label(last_peak):
                    change_str = f"维持{a_cur_raw}"
                else:
                    change_str = f"{self.judger._agg_label(last_peak)}→{a_cur}"
                deep_changed = deep_triggered != self._last_deep_triggered
                if last_mem != mem_str or change_str != self._last_pressure_chg or deep_changed:
                    deep_str = " · 已触发深度清理" if deep_triggered else ""
                    self._cycle_log_groups.append(
                        [f"📈 内存 {m['pct']:.0f}%（{mem_str}）· 清理强度：{change_str}{deep_str}"])
                    self._last_pressure_mem = mem_str
                    self._last_pressure_chg = change_str
                    self._last_agg_peak = agg_peak
                    self._last_deep_triggered = deep_triggered
                # 周期汇总：文件侧由 [清理] 直写（毫秒时间戳+独立类别）；GUI 仅显示不重复落盘
                # 2026-12-06 用户定稿：只留「优化量 / 净下降(占比) / 硬缺页 / 试探」四项；
                # 系统杂项与整理进程数移出面板（统计面板与文件日志仍有）。占比 = 净释放 ÷ 本轮优化。
                _net_mb = float(getattr(self, "_cycle_net_drop_mb", 0.0) or 0.0)
                _ret_pct = int(round(_net_mb / cycle_freed * 100)) if cycle_freed > 0 else 0
                summary_line = (f"本轮优化 {fmt_label(cycle_freed)} · 净下降 {fmt_label(_net_mb)} ({_ret_pct}%) · "
                                f"硬缺页 {fmt_count(int(getattr(self, "_cycle_pf", 0) or 0))} · "
                                f"试探 {len(probe_results)} ({probe_ok}成功)")
                # 模式切换标注（2026-09-11 用户定稿 + 当晚措辞修正）：只在与上一周期模式不同时，把
                # 「 · 后续模式：xx→xx」追加到**当行**日常字段末尾——用"后续模式"明确表示**下一周期起**
                # 生效（本轮实际执行仍是旧模式），避免被误读为"本轮已切换"；未切换则只输出日常字段
                _cur_mode = getattr(self.cleaner, "_last_mode", None) or CFG.get("clean_mode", "normal")
                if getattr(self, "_last_logged_mode", None) not in (None, _cur_mode):
                    summary_line += " · 后续模式：%s→%s" % (self._last_logged_mode, _cur_mode)
                self._last_logged_mode = _cur_mode
                # 游戏轮不再追加额外状态标注（2026-11-11 用户裁定）：该标注把本就较长的
                # 汇总行推过日志面板宽度、强行折成两排，可读性反而变差。游戏轮的清理量差异
                # 已由「模式」字段与「操作」快照体现，无需额外行内解释。
                _ps = {}
                try:
                    if self._pressure is not None:
                        _ps = self._pressure.window_stats(reset=True)
                except Exception:
                    _ps = {}
                if CFG.get("log_to_file") and not harvest_partial:
                    try:
                        _keys = ("standby", "modified", "filecache", "volume", "registry")
                        _prev = getattr(self, "_prev_sys_detail", None) or {}
                        _det = ({k: max(0, int(s.get(k, 0)) - int(_prev.get(k, 0))) for k in _keys}
                                if _prev else {k: int(s.get(k, 0)) for k in _keys})
                        self._prev_sys_detail = {k: int(s.get(k, 0)) for k in _keys}
                        _tr_now = int(s.get("trim_rounds", 0) or 0)
                        _tr_delta = max(0, _tr_now - int(getattr(self, "_prev_trim_rounds", 0) or 0))
                        self._prev_trim_rounds = _tr_now
                        _avg_passes = (_tr_delta / float(self._cycle_trimmed)) if self._cycle_trimmed else 0.0
                        _top = sorted([t for t in (l2_results or []) if len(t) >= 3 and t[1]],
                                      key=lambda t: -t[2])[:3]
                        _top_s = ",".join("%s:%.0f" % (str(getattr(t[0], "name", "?"))[:10], t[2] / (1 << 20))
                                          for t in _top) or "-"
                        _rs = getattr(self.cleaner, "_cycle_reasons", {}) or {}
                        _rs_s = ",".join("%s:%d" % (self._reason_code(k), v) for k, v in
                                         sorted(_rs.items(), key=lambda kv: -kv[1])[:8]) or "-"
                        _e = getattr(self, "_last_eris_result", {}) or {}
                        _scores = ",".join("%.0f" % x for x in (_e.get("scores") or [])) or "-"
                        _raws = ",".join(("-" if x is None else "%.4g" % x) for x in (_e.get("raws") or [])) or "-"
                        _valid = ",".join(str(j) for j in (_e.get("valid") or [])) or "-"
                        _cal = self._eris_calib.get("modes", {}).get(_cur_mode, {}).get("n", "?")
                        _line = "C|%d|%.1f|%d|%d|%d/%d|%.1f|%s|%s|%s|%d|%.1f|%.0f|%s|%s|%s|%.0f|%s" % (
                            cycle_freed, float(getattr(self, "_cycle_net_drop_mb", 0.0)),
                            cycle_standby, self._cycle_trimmed, (self._cycle_probe or (0, 0))[0],
                            (self._cycle_probe or (0, 0))[1], _avg_passes,
                            "%d,%d,%d,%d,%d" % (_det["standby"], _det["modified"], _det["filecache"],
                                                 _det["volume"], _det["registry"]),
                            _top_s, _rs_s, (m or {}).get("pct", 0),
                            ((m or {}).get("avail", 0) or 0) / (1 << 30),
                            float(_e.get("total", 0.0)), _scores, _raws, _valid,
                            float(_e.get("k", 0.0)), _cal)
                        _log_write("清理", _line, raw=True)
                        # 60s 忙时成绩单（文件日志；不新增 6s 播报/图表；T1/C/T1P 原字段保持）
                        if _ps:
                            try:
                                _bl = "B|%s|%.0f|%.1f|%.1f|%.1f|%d/%d|%d/%d|%d|%.2f" % (
                                    _cur_mode, float(_ps.get("target", 0.0)), float(_ps.get("avg", 0.0)),
                                    float(_ps.get("min", 0.0)), float(_ps.get("max", 0.0)),
                                    int(_ps.get("above", 0)), int(_ps.get("ticks", 0)),
                                    int(_ps.get("global_rounds", 0)), int(_ps.get("shell_rounds", 0)),
                                    int(_ps.get("guard_skips", 0)), float(_ps.get("cpu", 0.0)))
                                _log_write("清理", _bl, raw=True)
                            except Exception:
                                pass
                    except Exception:
                        pass
                # 回涨状态机已前移到本轮强度决策之前（2026-09-26）——此处不再重复判定/播报
                # 周期末分组输出（2026-08-30）：汇总/调参/压力/游戏/紧急等各自成组，
                # 展示层逐组原子写入（组间 ≤7 接续 / >7 清屏；组内可超 7 完整呈现）。
                # 曾见 summary 先入队、log_batch 后入队时被后者的清屏抹掉——分组化后同批
                # 各组在同一事件内顺序写入，队列竞争不再可能
                # 汇总组：汇总行 + 元认知/泄漏提示同组（组内可 >7，整组完整显示；
                # 分组判定只在「组间」发生，这样提示不会把汇总挤掉）
                cycle_groups = [[summary_line] + list(self._cycle_summary_extra)]
                if efis_msg:
                    cycle_groups.append(["[EFIS] " + efis_msg])  # 周期成果同批（[调参] 已直写文件）
                cycle_groups += self._cycle_log_groups
                self.events.put(('display_groups', cycle_groups))
                if CFG.get("log_to_file"):
                    # 2026-12-10（D5-L2.1）：事故现场类分组（紧急/游戏切换/回涨/收割未完成…）
                    # 此前只进面板、文件侧 0 命中，事后无法追溯。改为**除汇总组外**逐组落盘，
                    # 例行汇总仍由 T1/C 覆盖（避免高频噪声重复）。
                    for _g in cycle_groups[1:]:
                        try:
                            _log_write("周期", " · ".join(str(_x) for _x in _g))
                        except Exception:
                            pass
                # 状态栏（累计数据）
                self.events.put(('upd_ui', (s, m, "🟢 守护中")))
                self.events.put(('chart', None))
                elapsed = time.time() - cycle_start
                # 周期补偿：超时累积债务，下一轮 deadline 中扣除；提前完成则还债
                if elapsed > interval:
                    overtime_debt = min(8.0, overtime_debt + (elapsed - interval))
                else:
                    overtime_debt = max(0, overtime_debt - (interval - elapsed))
                # 分段睡眠：停止守护即时生效（不阻塞最长一个周期）
                remaining = max(0.5, interval - elapsed)
                while remaining > 0 and self._running:
                    time.sleep(min(0.5, remaining))
                    remaining -= 0.5
                if not self._running:
                    return  # 停止守护后立即退出，不提交多余回调
        except Exception as e:
            import traceback
            self._dae_abnormal = True
            self._dae_error = f"{e}\n{traceback.format_exc()}"
        finally:
            try:
                if self._pressure is not None:
                    self._pressure.stop()
            except Exception:
                pass
            try:
                self.cleaner.end_cycle()
            except Exception:
                pass
            try:
                if h_low:
                    winapi.close_handle(h_low)
            except Exception:
                pass
            # 释放守护互斥 mutex（守护线程结束即放行 CLI daemon）
            if self._daemon_mutex is not None:
                try:
                    ctypes.windll.kernel32.CloseHandle(self._daemon_mutex)
                except Exception:
                    pass
                self._daemon_mutex = None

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
        """周期长度（2026-11-23 定稿：恒为设定值，不随回涨缩短）。
        回涨快改为"同一周期内追加收割"，用户层节拍保持稳定。


        2026-11-23 定稿：周期恒为设定值；回涨靠同一周期内追加收割消化，不缩短周期。
        """
        try:
            b = max(10, min(3600, int(base or 60)))
        except Exception:
            b = 60
        # 2026-11-23 用户定稿：**用户层周期恒为设定值**（日志、图表、统计都按这个节拍输出），
        # 回涨快时改为"同一周期内多轮收割"，不再缩短周期——否则用户看到的节奏会漂移。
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
        "回涨不足(收益闸)": "rb", "轻量轮候选上限": "lite", "轻量轮(跳过深度整理)": "liteL3",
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

    def _log_diag_round(self, game=False):
        """T1：每周期单行高密度遥测（替代 D1/D4/D5/D6/M9 多行；只读，不参与判定）。
        字段以 | 分隔；数组以逗号分隔；时间戳为 YYYYMMDDTHHMMSS。"""
        try:
            _mode = getattr(self.cleaner, "_last_mode", None) or CFG.get("clean_mode", "normal")
            _tag = "G" if game else "-"
            _d = {}
            try:
                _d = self.cleaner.diag_snapshot() or {}
            except Exception:
                pass
            _cs = getattr(self, "_cycle_stats", {}) or {}
            _st = getattr(self.cleaner, "stats", {}) or {}
            _prev = getattr(self, "_t1_prev", {}) or {}
            _keys = ("layer3_ran", "layer3_extra", "deepen_cnt", "deepen_extra",
                     "ws_global_rounds", "ws_global_freed", "ws_global_ms", "trim_rounds",
                     "shell_reclaim_rounds", "shell_reclaim_ok",
                     "normal_final_sweep", "normal_l3_extra", "deep_final_sweep",
                     "final_sweep", "combine_calls", "combine_pages", "standby", "modified",
                     "full_rebound_cand", "full_rebound_hits", "extra_harvests",
                              "deep_final_freed")
            _cur = {k: _st.get(k, 0) for k in _keys}
            _dl = {k: max(0, _cur.get(k, 0) - _prev.get(k, 0)) for k in _keys}
            _tr = int(_cs.get("trimmed_cnt") or 0)
            _freed = float(_cs.get("cycle_freed") or 0)   # stats 里已是 MB，勿再除 1<<20
            _dur = float(_cs.get("cycle_duration") or 0)
            _agg = _cs.get("agg")
            _probe = getattr(self, "_cycle_probe", (0, 0))
            _dts = list(getattr(self, "_snap_dts", []) or [])
            _s = sorted(_dts) if _dts else []
            _hist = _d.get("cpu_hist") or [0] * 7
            _supp = _d.get("supp") or {}
            _parts = [
                "T1", str(int(time.time())), _mode, _tag,
                str(_cs.get("mem_pct", "")), str(round(_cs.get("avail", 0) / (1 << 20), 1) if _cs.get("avail") else ""),
                ("%.1f" % _dur), str(_tr), str(int(_cs.get("failed_cnt") or 0)),
                "%d/%d" % (_probe[0], _probe[1]),
                ("%.1f" % _freed),
                ("%.2f" % float(_agg)) if isinstance(_agg, (int, float)) else "",
                str(_dl["layer3_ran"]), ("%.1f" % (_dl["layer3_extra"]/(1<<20))),
                str(_dl["deepen_cnt"]), ("%.1f" % (_dl["deepen_extra"]/(1<<20))),
                str(_dl.get("ws_global_rounds", 0)), str(_dl["trim_rounds"]),
                ("%.2f" % (_dl["trim_rounds"] / float(_tr))) if _tr else "0",
            ]
            _parts.append("%d/%d/%s" % (sum(_hist), int(_d.get("cpu_rej", 0)), ",".join(str(x) for x in _hist)))
            if _s:
                _parts.append("%d/%.1f/%.1f/%d" % (len(_s), _s[len(_s)//2], _s[-1], int(getattr(self, "_snap_n", 0))))
            else:
                _parts.append("S:0")
            _bs = []
            for _k in ("稳态抑制", "回弹后退", "WS未填满"):
                _n, _r = _supp.get(_k, [0, 0])
                _bs.append("%d/%d" % (_r, _n))
            _parts.append(",".join(_bs))
            if _mode == "deep":
                # 收尾次数/收尾释放MB（回弹通道已删，见 cleaner 注释）
                _parts.append("%d/%.1f" % (_dl["deep_final_sweep"], _dl["deep_final_freed"]/(1<<20)))
            elif _mode == "normal":
                _parts.append("%d/%d" % (_dl["normal_final_sweep"], _dl["normal_l3_extra"]))
            elif _mode in ("full", "extreme"):
                # full/extreme 自 2026-12-17 起均由压力控制器做全局 WS；T1 用 G 段表示：
                # 全局轮数 / 全局释放 MB（60s 窗口内快速动作累计）。
                _mseg = "G%d/%.1f" % (int(_dl.get("ws_global_rounds", 0)),
                                      _dl.get("ws_global_freed", 0) / (1 << 20))
                if _dl["combine_pages"] > 0:
                    _mseg += "_c%d" % _dl["combine_pages"]
                # 2026-12-07：硬缺页写进文件日志（用户要求；高压缩：只在 >0 时追加 8 字符内短标签）
                _pf_n = int(getattr(self, "_cycle_pf", 0) or 0)
                if _pf_n > 0:
                    _mseg += "_f%d" % _pf_n
                if _dl["full_rebound_cand"] > 0:
                    _mseg += "_r%dh%d" % (_dl["full_rebound_cand"], _dl["full_rebound_hits"])
                if _dl["extra_harvests"] > 0:
                    _mseg += "_e%d" % _dl["extra_harvests"]
                if _dl["final_sweep"] == 0:
                    _mseg += "_s0"
                _parts.append(_mseg)
            else:
                _parts.append("M:%d/%d" % (_dl["standby"], _dl["modified"]))
            try:
                _reasons = getattr(self.cleaner, "_cycle_reasons", {}) or {}
                _top = sorted(_reasons.items(), key=lambda kv: kv[1], reverse=True)[:5]
                _parts.append(",".join("%s:%d" % (self._reason_code(k), v) for k, v in _top))
            except Exception:
                _parts.append("K:")
            try:
                _ef = self.judger.cfg.get("efis_params", {}) or {}
                _parts.append("%s/%s/%s/%s" % (
                    _ef.get("target_usage", ""), CFG.get("emergency_threshold", ""),
                    _ef.get("cpu_gate", ""), _ef.get("io_gate", "")))
            except Exception:
                _parts.append("P:")
            try:
                _age = int(max(0.0, time.time() - float(getattr(self, "_fg_since", 0.0) or 0.0)))
                _parts.append("F:%s/%d" % ((getattr(self, "_fg_name", "") or "-")[:12], _age))
            except Exception:
                _parts.append("F:-/-")
            _log_write("诊断", "|".join(_parts), raw=True)
            if _s:
                self._snap_dts.clear()
            self._t1_prev = _cur
        except Exception as e:
            try:
                _log_write("诊断", "T1ERR|%r" % (e,))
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

    def _push_round(self, chart_accum, harvest_partial, game_seen=None):
        # 本轮真实清理模式（未清理过则取配置模式）——分桶/锚点/K 全按它取
        _mode = getattr(self.cleaner, "_last_mode", None) or CFG.get("clean_mode", "normal")
        with self._chart_lock:
            self._chart_data.append(chart_accum)
            self._chart_cycle_meta.append(bool(harvest_partial))
            self._chart_rev += 1
        # ERIS：数据产生时逐点计算（原逻辑在图表渲染时按 seq 增量处理——等价：每轮一点一次计算）
        try:
            _pk, _pt = getattr(self, "_cycle_probe", (0, 0))
            result = self._compute_eris(list(self._chart_data), self._cycle_trimmed,
                                        self._cycle_failed,
                                        probe_ok=_pk, probe_total=_pt, update_state=True,
                                        game_run=game_seen)
            with self._chart_lock:
                self._eff_data.append(result["total"])
                self._eff_factors.append(result.get("factors", ["冷启动"]))
            # T2/清理行统一携带 ERIS 结果，避免单独 [效率] 行
            self._last_eris_result = result
        except Exception:
            # 计算异常 ≠ 效率 80%：不再伪造中间值（2026-11-06）。记 None 让图表断口、
            # 平均效率排除该轮、悬浮显示“未计算”；因子仍写“计算异常”，两边长度保持对齐。
            self._eff_data.append(None)
            self._eff_factors.append(["计算异常"])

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
        # ⑤ 优化量 = 本轮释放 MB（与日志「本轮释放」同口径；基线换算在 ERIS 内按冻结基线完成）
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
        self._last_eris_game_mode = _game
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
                    _cal_out = getattr(self, "_eris_calib", {}) or {}
                    try:
                        # D3-L2.2：同样清掉已删模式的桶，避免旧标定数据长期滞留
                        _cal_out = dict(_cal_out)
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
        """加载 ERIS 状态（当前 schema 见 `core.eris.ERIS_STATE_V`）。
        · v8：平滑窗按清理模式分桶（`hist_by_mode`）——逐桶读取，坏桶跳过
        · v7：单桶扁平 `hist` 迁移进**当前配置模式**的桶（最多 3 个样本，取近值即可，不重要的取舍）
        · v6 及更早（分位数窗）：忽略并重建（文件保留不删）
        会话隔离：prev_scores/prev_eff/trend 每次 daemon 启动重置，仅平滑窗跨重启保留。"""
        from core.eris import SMOOTH_N as _SN, ERIS_STATE_V as _SV
        try:
            if getattr(self, "_eris_hist_by_mode", None) and any(
                    any(h) for h in self._eris_hist_by_mode.values()):        # 热重启：窗内数据保留
                self._eris_prev_scores = None
                self._eris_last_word = None   # 上轮词条 (维度, 方向)：相邻两轮同维正负不复读（2026-09-26 用户规定）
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
                elif isinstance(payload, dict) and payload.get("v") == 7:
                    # v7 单桶 ⇒ 迁入当前模式（读引擎模块级 CFG；未被 init_runtime 注入时按 normal）
                    h = payload.get("hist")
                    if isinstance(h, list) and len(h) == 5:
                        _m = (globals().get("CFG") or {}).get("clean_mode", "normal")
                        if _m not in CLEAN_MODES:
                            _m = "normal"
                        hist = self._eris_hist_for(_m)
                        for j, one in enumerate(h):
                            if isinstance(one, list):
                                _pull(one, hist[j])
                        _event_log("效率平滑窗旧版(v7)已迁移入当前模式")
                elif isinstance(payload, dict):
                    _event_log("效率平滑窗旧版本(v%s)已按当前规则忽略重建" % payload.get("v"))
        except Exception:
            pass
        self._eris_prev_scores = None
        self._eris_last_word = None   # 上轮词条 (维度, 方向)：相邻两轮同维正负不复读（2026-09-26 用户规定）
        self._eris_prev_eff = None
        self._eris_trend = []
        self._eris_hist_mode = None      # 首轮建立基线，不算"切换"（不触发基线重置）
        # ② 自校准状态（独立文件；缺失/损坏/版本不符 ⇒ 冷启动，恢复默认后即此状态）
        try:
            import json as _json, os as _os
            from core.eris import new_calib as _new_calib, calib_valid as _calib_valid
            _cpath = _os.path.join(_os.path.dirname(self._state_file), "memwise_eris_calib.json")
            _cal = None
            if _os.path.exists(_cpath):
                with open(_cpath, "r", encoding="utf-8") as _f:
                    _cal = _json.load(_f)
            self._eris_calib = _cal if (_cal and _calib_valid(_cal)) else _new_calib()
            _flag = _os.path.join(_os.path.dirname(self._state_file), "memwise_eris_recalib.flag")
            if _os.path.isfile(_flag):
                # 2026-12-15（D3-L2.1）：共享导出包带平滑窗不带校准；下次启动重标定
                self._eris_calib = _new_calib()
                try:
                    _os.remove(_flag)
                except Exception:
                    pass
                _event_log("导入后效率基线将重新标定")
            elif _os.path.exists(_cpath) and not (_cal and _calib_valid(_cal)):
                _event_log("效率校准文件不可用，已重置为冷启动标定")
        except Exception:
            from core.eris import new_calib as _new_calib
            self._eris_calib = _new_calib()
