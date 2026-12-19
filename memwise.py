"""
MemWise PARES —— 智能内存看护
进阶算法: 上下文增强 Thompson + PID 控制 + 3层清理
不杀进程、不挂起、不注入；默认不联网（仅在你开启「检查更新」后访问官方发布渠道，不发送任何设备信息）；仅在按设置写入状态与日志文件。
"""

import ctypes, json, os, queue, sys, time

from core.learner import PareLearner as Learner
from core.judger import PareJudger as Judger
from core.cleaner import PareCleaner as Cleaner
from core.sniffer import Sniffer
from core import winapi
from core.config import load as _load_cfg
from core.config import get_state_path
from core.config import CLEAN_MODES, MODE_ABBR as _MODE_ABBR
from core.i18n import tr, tr_msg, set_language  # 界面语言（跟随 GUI 设置）
from core.i18n import tr_fmt
import core.config as _config

SEP = "─" * 50
STATE_PATH = get_state_path()

CFG = _load_cfg()
set_language(CFG.get("language", "zh_CN"))

_CLI_GUARD_HANDLE = None

def _mutex_busy(name):
    """只查占用，创建后立即关闭句柄（避免检查本身泄漏句柄）。2026-12-19 D14-L4.2：显式 HANDLE/last_error。"""
    try:
        _k = ctypes.WinDLL("kernel32", use_last_error=True)
        _k.CreateMutexW.restype = ctypes.c_void_p
        _k.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        _k.CloseHandle.argtypes = [ctypes.c_void_p]
        _k.CloseHandle.restype = ctypes.c_bool
        h = _k.CreateMutexW(None, False, name)
        _err = ctypes.get_last_error()
        busy = _err in (0xB7, 5)
        if h:
            _k.CloseHandle(h)
        return busy
    except Exception:
        return False

def _acquire_cli_guard(label):
    """2026-12-17（第5段 D15-L2.1）：CLI 写路径（daemon/optimize/learn）与 GUI/其它实例互斥。"""
    global _CLI_GUARD_HANDLE
    from core.engine import DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME
    if _CLI_GUARD_HANDLE is None:
        h = ctypes.windll.kernel32.CreateMutexW(None, False, SINGLE_MUTEX_NAME)
        if ctypes.windll.kernel32.GetLastError() in (0xB7, 5):
            print(tr_msg("图形界面或另一实例运行中，无法执行该命令"))
            return False
        _CLI_GUARD_HANDLE = h
    if _mutex_busy(DAEMON_MUTEX_NAME):
        print(tr_msg("守护模式运行中，无法执行该命令"))
        return False
    return True

def _gb(b): return b / (1 << 30)
def _mb(b): return b / (1 << 20)

def _mem_or_none():
    m = winapi.get_memory_status()
    if not m: print(tr("无法获取内存状态"))
    return m

def _build_pipeline():
    learner = Learner.load(STATE_PATH)
    jcfg = {"kp": CFG.get("kp", 1.0), "ki": CFG.get("ki", 0.15),
            "kd": CFG.get("kd", 0.1), "target_usage": 60,
            "never": CFG.get("never",[]),
            "game_processes": CFG.get("game_processes",[]),
            "clean_mode": CFG.get("clean_mode", "normal"),
            "clean_passes": CFG.get("clean_passes", 4),
            "emergency_threshold": CFG.get("emergency_threshold", 80),  # 高压让路/树阈值同口径（2026-09-11 S5）
            "efis_params": CFG.get("efis_params",{})}
    # 与 GUI 同权威源（2026-08-15 审查）：EFIS 调参状态以 efis_state.json 为准，
    # config.yaml 可能滞后——CLI 与 GUI 优化参数一致；按当前清理模式取对应参数组
    try:
        from core.efis import EfisController
        _efis = EfisController(STATE_PATH)
        _efis.set_mode(CFG.get("clean_mode", "normal"))
        jcfg["efis_params"] = _efis.get_params()
    except Exception:
        pass
    judger = Judger(learner, jcfg)
    # Kalman 观测噪声同步（与 GUI 启动同款）：新画像与已有画像一并生效
    try:
        _kr = jcfg["efis_params"].get("kalman_r", 5.0)
        learner._kalman_r = _kr
        for _p in learner.profiles.values():
            _p.kalman.r = _kr
    except Exception:
        pass
    return learner, judger, Cleaner(judger)

def cmd_status(_):
    m = _mem_or_none()
    if not m: return
    print(tr(" 总内存: ") + f"{_gb(m['total']):.1f} GB")
    print(tr(" 已用:   ") + f"{_gb(m['used']):.1f} GB ({m['pct']}%)")
    print(tr(" 可用:   ") + f"{_gb(m['avail']):.1f} GB")
    print(tr(" 权限:   ") + (tr("管理员") if winapi.is_admin() else tr("普通用户")))
    if os.path.isfile(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                meta = json.load(f)
            print(tr(" 画像:   ") + f"{len(meta.get('profiles',{}))} " + tr("个进程已学习"))
        except Exception:
            pass

def cmd_learn(args):
    if not _acquire_cli_guard("learn"):
        return 1
    minutes = int(args[0]) if args and args[0].isdigit() else 10
    print(tr_msg(f"学习模式 ({minutes} 分钟) — 仅观察不动手"))
    # 学习模式不需要进程路径（cleaner 决策才用）——关掉路径采集省快照开销
    sniffer = Sniffer(collect_path=False); learner = Learner.load(STATE_PATH)
    try:
        for i in range(minutes * 12):
            snaps = sniffer.snapshot(); learner.feed(snaps)
            sampled = sum(getattr(p, "samples_total", p.total_samples) for p in learner.profiles.values())
            sys.stdout.write(tr_msg(f"\r⏳ {i*5}s | 进程 {len(snaps)} | 画像 {len(learner.profiles)} | 样本 {sampled}"))
            sys.stdout.flush(); time.sleep(5)
    except KeyboardInterrupt: print("\n" + tr("中断"))
    finally: learner.save(STATE_PATH); print(f"\n{tr('学习数据已保存')}")
    print(f"\n{SEP}")
    print(f"{tr('进程名'):<24} {'θ':>4} {'WS':>8} {tr('样本'):>5} {'ROI(MB/PF)':>10}")
    print(SEP)
    for name, roi, theta, p in learner.top(25):
        ws = _mb(p.ws_deque[-1]) if p.ws_deque else 0
        print(f"{name:<24} {theta:>4.2f} {ws:>6.0f}MB {getattr(p, 'samples_total', p.total_samples):>5} {roi:>6.1f}")

def _norm_mode(m):
    """2026-11-25 审查 D2-L1.1：帮助里的缩写 n|d|f|e 与全名都要认（此前缩写静默落回 normal）。"""
    m = str(m or "").strip().lower()
    return _MODE_ABBR.get(m, m)


def cmd_optimize(args):
    if not _acquire_cli_guard("optimize"):
        return 1
    mode = CFG.get("clean_mode", "normal")
    i = 0
    unknown = []
    while i < len(args):
        if args[i] == "--extreme":
            mode = "extreme"
        elif args[i].startswith("--mode="):
            mode = _norm_mode(args[i].split("=", 1)[1])
        elif args[i] == "--mode":
            if i + 1 >= len(args) or args[i + 1].startswith("--"):
                print(tr_msg("参数缺少值: --mode"))
                sys.exit(2)
            mode = _norm_mode(args[i+1]); i += 1
        else:
            unknown.append(args[i])
        i += 1
    if unknown:
        print(tr_msg("未知参数: ") + " ".join(unknown))
        sys.exit(2)
    if mode not in CLEAN_MODES:
        print(tr_msg(f"未知模式 {mode}，回退 normal"))
        mode = "normal"
    if mode == "extreme":
        print("Warning: Extreme mode trims system working sets and may cause stutter.", file=sys.stderr)
    print(f"{mode.title()}{tr(' 优化模式')}")
    m0 = _mem_or_none()
    if not m0: return 1
    print(tr_msg(f"优化前: {_gb(m0['avail']):.1f}GB 可用 ({m0['pct']}%)"))
    learner, judger, cleaner = _build_pipeline()
    # 命令行模式与参数组对齐（2026-08-16 模式参数组，审查 P7）：
    # --mode 覆盖 CFG 时按命令行模式取对应参数组，否则 CLI 用 CFG 模式参数
    if mode != CFG.get("clean_mode", "normal"):
        try:
            from core.efis import EfisController
            _e = EfisController(STATE_PATH)
            _e.set_mode(mode)
            judger.cfg["efis_params"] = _e.get_params()
            judger.sync_pid_from_cfg()
        except Exception:
            pass
    sniffer = Sniffer()
    print(tr("  ─ 采集进程基线..."))
    snaps = []
    for i in range(3):
        snaps = sniffer.snapshot(); learner.feed(snaps)
        if i < 2: time.sleep(2)
    print(tr_msg(f"  ─ 观察到 {len(snaps)} 个进程"))
    print(tr("  ─ 执行清理..."))
    cleaner._manual_run = True  # 手动优化：跳过自动化保守门，保留实时安全门（CPU/IO 活跃）
    try:
        freed0 = cleaner.summary()['freed_mb']  # 释放量基线（标量总和口径）
        result = cleaner.optimize(snaps, learner, mode, operations=CFG.get("clean_operations"),
                                  combine_enabled=CFG.get("combine_enabled", True))
    finally:
        cleaner._manual_run = False
    stats = cleaner.summary()
    trimmed = [t for t in result.get("layer2", []) if t[1]]
    net = result.get("net_freed", 0)
    released = max(0.0, stats['freed_mb'] - freed0)
    print(tr_fmt("\n本次释放: %.0f MB · 内存净下降: %.0f MB | 累计释放: %.1f MB",
                  released, _mb(net), float(stats['freed_mb'])))
    print(tr_msg(f"待机缓存={stats['standby']} 已修改页={stats['modified']} "
          f"文件缓存={stats['filecache']} | "
          f"整理={stats['ws_trim']} | Probe={stats['probe']} | 反馈异常={stats['failed_feedback']}"))
    if trimmed:
        for snap, ok, freed, reason in trimmed[:20]:
            # reason 经 tr_msg 翻译（can_trim 理由串键全覆盖；f-string 变量插值是
            # [26] 字面量静态扫描的盲区，2026-09-06 审查 F7 补包裹）
            print(f"  ✓ {snap.name} (PID={snap.pid}) {_mb(freed):.0f}MB — {tr_msg(reason)}")
        if len(trimmed) > 20: print(tr_msg(f"  ... 还有 {len(trimmed)-20} 个进程"))
    probe_n = len(result.get("probe", []))
    if probe_n:
        print(tr_msg(f"  Probe: {probe_n} 个进程微型试探完成"))
    winapi.report_event("MemWise", tr_msg(f"优化完成: {stats['freed_mb']}MB 释放, {len(trimmed)} 进程"))
    learner.save(STATE_PATH)

# ── CLI 服务模式计划任务（2026-10-16 改走 /Create /XML；任务名与动作构造只此一份，防两处漂移）──
_SERVICE_TASK = "MemWiseDaemon"


def _service_action():
    """服务任务的参数部分：本脚本 + daemon --minimized（脚本路径含空格时保留引号）。"""
    return '"%s" daemon --minimized' % os.path.abspath(__file__)


def cmd_daemon(args):
    if not _acquire_cli_guard("daemon"):
        return
    # 任务自愈（2026-10-16）：旧命令行方式创建的任务带电池/时限 schema 默认值，SYSTEM 身份
    # 允许改写自身任务 ⇒ 幂等重建一次；失败静默、不影响守护。
    try:
        if winapi.service_task_needs_fix(_SERVICE_TASK):
            winapi.set_service_task(_SERVICE_TASK, sys.executable, _service_action())
    except Exception:
        pass
    print(tr("MemWise PARES 守护 (Ctrl+C 停止)"))
    learner, judger, cleaner = _build_pipeline()
    try:
        from core.efis import EfisController
        _efis = EfisController(STATE_PATH)
        _efis.set_mode(CFG.get("clean_mode", "normal"))
    except Exception:
        _efis = None
    sniffer = Sniffer()
    # P22：CLI 守护复用无 UI 引擎——EFIS/ERIS/紧急 full/ws_caps/gap/fast-track 与 GUI 完全同源，
    # 不再维护第二套循环（旧循环缺 EFIS tick/ERIS/硬上限/紧急，长期漂移）。
    from core.engine import MemWiseEngine
    import core.engine as _eng
    mode = CFG.get("clean_mode", "normal")
    i = 0
    unknown = []
    while i < len(args):
        if args[i].startswith("--mode="):
            mode = _norm_mode(args[i].split("=", 1)[1])
        elif args[i] == "--mode":
            if i + 1 >= len(args) or args[i + 1].startswith("--"):
                print(tr_msg("参数缺少值: --mode"))
                sys.exit(2)
            mode = _norm_mode(args[i + 1]); i += 1
        elif args[i] == "--minimized":
            pass  # 自启兼容参数（CLI 无窗口，忽略）
        else:
            unknown.append(args[i])
        i += 1
    if unknown:
        print(tr_msg("未知参数: ") + " ".join(unknown))
        sys.exit(2)
    # 2026-11-25 审查 D2-L1.1：daemon 的 --mode 也必须过白名单（原实现不校验，
    # 非法值会直接写进 _eng.CFG["clean_mode"] 并被引擎每周期读走）
    if mode not in CLEAN_MODES:
        print(tr_msg(f"未知模式 {mode}，回退 normal"))
        mode = "normal"
    _cli_mode_override = mode != CFG.get("clean_mode", "normal")
    if _cli_mode_override:
        # 2026-12-19（D2-L1.1）：--mode 只设运行时覆盖，不改用户配置（防 EFIS 调参把覆盖写回 config）
        _eng.set_cli_mode_override(mode)
        if _efis is not None:
            _efis.set_mode(mode)
            judger.cfg["efis_params"] = _efis.get_params()
            judger.sync_pid_from_cfg()
    engine = MemWiseEngine(learner, judger, cleaner, _efis, sniffer, STATE_PATH)
    if not engine.start_daemon():
        print(tr("守护已在运行（或互斥被占用），本实例退出"))
        engine.shutdown()
        return
    try:
        while engine.daemon_running:
            # --mode 显式覆盖优先于配置热加载（引擎每周期从 CFG 取模式）
            if _cli_mode_override:
                _eng.set_cli_mode_override(mode)  # D2-L1.1：仅运行时覆盖，不写用户配置
                if _efis is not None:
                    _efis.set_mode(mode)
                    judger.cfg["efis_params"] = _efis.get_params()
                    judger.sync_pid_from_cfg()
            try:
                action, data = engine.events.get(timeout=1.0)
            except queue.Empty:
                continue
            if action == "log":
                print(tr_msg(str(data)))
            elif action == "log_batch":
                for _m in data or []:
                    print(tr_msg(str(_m)))
            elif action == "display_groups":
                for _g in data or []:
                    for _m in _g:
                        print(tr_msg(str(_m)))
            elif action == "upd_ui":
                try:
                    _s, _m, _txt = data
                    _status = tr_fmt("%s 内存 %d%% | 可用 %.1fGB | 释放 %.1fMB | 整理 %d",
                                    tr_msg(str(_txt)), _m["pct"], _m["avail"] / (1 << 30),
                                    _s["freed_mb"], _s["ws_trim"])
                    print(_status)
                except Exception:
                    pass
            elif action == "opt_done":
                try:
                    # 2026-12-10：先按模板翻译再格式化（原实现先拼中文再 tr_msg，英文态半中半英）
                    print(tr_fmt("即时优化完成：释放 %.1f MB", data.get("released", 0.0)))
                except Exception:
                    pass
            elif action == "dae_stopped":
                break
    except KeyboardInterrupt:
        pass
    finally:
        engine.stop_daemon()
        try:
            engine.join_daemon(5.0)
        except Exception:
            pass
        try:
            engine.save_state()
        except Exception:
            pass
        try:
            engine.shutdown()
        except Exception:
            pass
        _s = cleaner.summary()
        print(tr_fmt("守护已停止 | 累计释放 %.1f MB | 整理 %d", _s["freed_mb"], _s["ws_trim"]))

def cmd_reset(_):
    print(tr("恢复出厂设置..."))
    # 守护互斥（2026-09-06 任务3）：CLI daemon 运行中拒绝（防写回竞态，与 GUI 同语义）
    # 2026-12-15（D14-L4.1）：同时检查 GUI 单实例互斥，防止界面打开时被 CLI 改写状态
    from core.engine import DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME
    for _nm in (DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME):
        if _mutex_busy(_nm):
            print(tr("守护模式运行中，无法恢复默认——请先停止守护") if _nm == DAEMON_MUTEX_NAME
                  else tr("图形界面运行中，无法恢复默认——请先关闭界面"))
            return 1
    if not _acquire_cli_guard("reset"):
        return 1  # 2026-12-19 D14-L4.1：探测后持有互斥，消除 TOCTOU
    from core import backup as _backup
    # 恢复出厂=全量状态复位（2026-09-06 任务3：共用 backup.reset_factory，
    # 备份形态从散落 .bak 文件升级为标准配置包——可经导入完整复刻）
    ok, bak = _backup.reset_factory(backup=True)
    if bak:
        print(tr_msg(f"已备份: {os.path.basename(bak)}"))
    if not ok:
        print(tr("重置失败：部分文件无法删除（可能被占用），请关闭占用程序后重试"))
        return 1
    print(tr("完成。下次启动使用默认配置。"))
    winapi.report_event("MemWise", tr_msg("已恢复出厂设置"))


def cmd_export(args):
    from core import backup as _backup
    _args = list(args or [])
    _unknown = [a for a in _args if a != "--config-only"]
    if _unknown:
        print(tr_msg("未知参数: ") + " ".join(_unknown))
        return 2  # 2026-12-19 D14-L1.2：拼错参数必须拒绝，不能静默全量导出
    include_learning = "--config-only" not in _args
    # 2026-12-19 D14-L2.1：守护/界面运行中拒绝导出（四文件非原子快照）
    from core.engine import DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME
    for _nm in (DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME):
        if _mutex_busy(_nm):
            print(tr("守护模式运行中，无法导出配置——请先停止守护") if _nm == DAEMON_MUTEX_NAME
                  else tr("图形界面运行中，无法导出配置——请先关闭界面"))
            return 1
    try:
        p, missing = _backup.export_state("export", include_learning=include_learning)
    except _backup.ExportBlocked as _ex:
        print(tr_msg(str(_ex)))
        return 1
    if p is None:
        print(tr("无法导出：程序尚未生成任何状态文件"))
        return 1
    print(tr_msg(f"配置包已导出: {p}"))
    if missing:
        print(tr("缺少：") + "、".join(missing))
    if not include_learning:
        print(tr("（仅配置与调参：不含学习数据）"))


def cmd_import(args):
    # 2026-12-15（D14-L4.1）：同时检查 GUI 单实例互斥
    from core.engine import DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME
    for _nm in (DAEMON_MUTEX_NAME, SINGLE_MUTEX_NAME):
        if _mutex_busy(_nm):
            print(tr("守护模式运行中，无法导入配置——请先停止守护") if _nm == DAEMON_MUTEX_NAME
                  else tr("图形界面运行中，无法导入配置——请先关闭界面"))
            return 1
    if not _acquire_cli_guard("import"):
        return 1  # 2026-12-19 D14-L4.1：探测后持有互斥，消除 TOCTOU
    from core import backup as _backup
    idir = _backup.import_export_dir()
    if not args:
        # 候选 = import_export 目录全部 zip（与 GUI 同口径）
        candidates = sorted(f for f in (os.listdir(idir) if os.path.isdir(idir) else [])
                            if f.lower().endswith(".zip"))
        if not candidates:
            print(tr_msg(f"导入文件夹中没有配置包，请先将 .zip 配置包放入：\n{idir}"))
            return 1
        print(tr("导入文件夹中的配置包："))
        for c in candidates:
            print(f"  {c}")
        print(tr("用法: memwise.py import <文件名>"))
        return
    pkg = os.path.join(idir, args[0])
    if not os.path.isfile(pkg):
        if os.path.isfile(args[0]):  # 允许直接给完整路径（脚本场景）
            pkg = args[0]
        else:
            print(tr("配置包不存在"))
            return 1
    # 2026-12-15（D12-L5.1）：导入前展示跨版本/文件删除提示（CLI 无需交互确认，但必须可见）
    _mf, _merrs = _backup.validate_package(pkg)
    if _mf is not None and not _merrs:
        for _w in _backup.import_warnings(_mf):
            print("⚠ " + tr_msg(_w))
    ok, err = _backup.import_state(pkg, backup=True)
    if not ok:
        # 错误串在 backup 内已翻译（显示层零残留由 [26] 扫描保证）
        print(err)
        return 1
    print(tr("配置已导入，重启程序后生效"))

def cmd_install_service(args):
    task_name = _SERVICE_TASK
    if args and args[0] == "remove":
        import subprocess
        # shell=False：列表直接传 schtasks，不经过 cmd.exe 二次解析（引号错乱隐患源）
        _sr = subprocess.run(["schtasks", "/delete", "/tn", task_name, "/f"],
                             capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        if _sr.returncode == 0:
            print(tr("Scheduled Task 已移除"))
            return 0
        _se = (_sr.stderr or b"").decode("utf-8", "ignore").strip() or (_sr.stdout or b"").decode("utf-8", "ignore").strip()
        print(tr("移除失败") + (("：" + _se[:160]) if _se else ""))  # 2026-12-19 D14-L1.3：不把失败报成成功
        return 1
    ok = winapi.set_service_task(task_name, sys.executable, _service_action())
    if ok:
        print(tr("✓ Scheduled Task 已安装 (系统启动时自动运行)"))
        winapi.report_event("MemWise", tr_msg("服务模式已安装 (Scheduled Task)"))
        return 0
    else:
        _d = winapi.last_task_detail()
        print(tr("✗ 安装失败 (需管理员权限)") + (("：" + _d) if _d else ""))
        return 1

def cmd_profile(args):
    if not args: print(tr("用法: memwise profile <pid>")); return
    try: pid = int(args[0])
    except: print(tr("PID 必须是数字")); return
    mem = winapi.get_process_memory(pid)
    if not mem: print(tr_msg(f"PID {pid} 不存在")); return
    name = next((n for p,n,_ in winapi.enum_processes() if p==pid), "?")
    path = winapi.get_process_path(pid)
    p = Learner.load(STATE_PATH).get_profile(name)
    print(f"PID {pid} — {name}")
    if path: print(tr("  路径:        ") + f"{path}")
    print(tr("  工作集:      ") + f"{_mb(mem['ws']):.1f} MB")
    print(tr("  页面错误:    ") + f"{mem['pf']}")
    if p:
        print(tr("  Thompson θ:  ") + f"{p.thompson_theta:.2f}")
        print(tr("  ROI:         ") + f"{p.roi:.2f} MB/PF")
        print(tr("  Z-score:     ") + f"{p.z_score:.2f}")
        print(tr("  趋势:        ") + f"{p.slope:.1f}" + tr(" bytes/tick"))
        print(tr("  泄漏:        ") + (tr("⚠ 疑似") if p.leak_suspect else tr("正常")))
        print(tr("  清理:        ") + f"{p.clean_count}" + tr(" 次 | Probe: ") + f"{p.probe_ok}/{p.probe_ok+p.probe_fail}")

def main():
    global STATE_PATH   # init_runtime 的迁移/回退结果需要覆盖模块级常量
    # GBK 控制台/重定向时 emoji 输出不崩溃（替换为 ? 而非抛 UnicodeEncodeError）
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    # 进程级初始化（2026-09-11 审查 F38/F11 统一入口）：DPI + 数据/配置目录预建 + 旧根目录
    # 数据一次性迁移。CLI 是独立进程，不初始化则全新环境下 learner.save 静默失败、学习与
    # 优化结果不持久化（2026-08-14 审查结论保留为兜底分支）。
    try:
        from core.engine import init_runtime
        if not init_runtime():
            # 只读目录下配置/状态/日志全部静默失效（2026-10-15）——CLI 侧至少给一行可见提示
            print(tr("[MemWise] ⚠ 程序所在目录不可写：配置与学习数据将无法保存，请移动到有写入权限的位置"))
    except Exception:
        try:
            os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
            os.makedirs(os.path.dirname(_config.CONFIG_PATH), exist_ok=True)
        except Exception:
            pass
    # 迁移/回退后重新解析状态路径（模块级 STATE_PATH 在 import 时已求值）
    try:
        STATE_PATH = get_state_path()
    except Exception:
        pass
    # P18：若 init_runtime 恢复了未完成的导入，config.yaml 可能已变——CLI 本地 CFG 同步
    try:
        CFG.clear()
        CFG.update(_load_cfg())
    except Exception:
        pass
    # 常驻崩溃现场（P35 顺序修正）：必须先于日志打开——日志开失败时异常原因只能走 crash 通道
    try:
        from core.engine import _install_crash_sink
        _install_crash_sink()
    except Exception:
        pass
    # 统一日志（2026-09-11 审查 F39）：CLI 原先完全不写日志文件，使 log_to_file 在命令行
    # 路径下形同虚设；现与界面模式同口径按开关开启（写入内容由同一开关总控）
    if CFG.get("log_to_file"):
        try:
            from core.engine import _log_open
            _log_open()
        except Exception:
            pass
    # 启用清理所需权限（2026-08-15 审查）：GUI 启动即启用，CLI 缺失致 deep/full 的
    # 全局工作集/系统级内存操作所需权限；管理员下 SeProfileSingleProcessPrivilege 必须
    # 运行时启用，非管理员 AdjustTokenPrivileges 失败无害
    winapi.enable_reduct_privileges()
    if len(sys.argv) < 2:
        from core.backup import display_version as _dv   # 运行时显示号（含本地 .beta）
        print("MemWise v%s" % _dv() + tr(" PARES —— 智能内存看护"))
        print(tr("用法: py memwise.py <命令> [参数]"))
        print(tr("  status                    内存状态"))
        print(tr("  learn [分钟]              学习进程行为 (默认10分钟)"))
        print(tr("  optimize [--mode n|d|f|e] [--extreme] 执行优化"))
        print(tr("  daemon [--mode n|d|f|e] [--minimized] 守护模式"))
        print(tr("  profile <pid>             进程详情 (含 PARES 指标)"))
        print(tr("  export [--config-only]    导出配置包（可选不含学习数据）"))
        print(tr("  import <文件名>            从导入文件夹导入配置包"))
        print(tr("  service [remove]          安装/移除 Scheduled Task 服务"))
        print(tr("  reset                     恢复出厂设置"))
        return
    cmd = sys.argv[1]; args = sys.argv[2:]
    cmds = {"status":cmd_status,"learn":cmd_learn,"optimize":cmd_optimize,
            "daemon":cmd_daemon,"profile":cmd_profile,
            "export":cmd_export,"import":cmd_import,
            "reset":cmd_reset,"service":cmd_install_service}
    fn = cmds.get(cmd)
    if fn:
        _rc = fn(args)  # 2026-12-19 D14-L1.1：业务失败用非零退出码
        if isinstance(_rc, int) and _rc:
            sys.exit(_rc)
    else:
        # 2026-12-10（D15-L1.1）：未知命令原先打印后仍以 0 退出，任务计划/外部脚本无法判失败
        print(tr_msg(f"未知命令: {cmd}"))
        sys.exit(2)

if __name__ == "__main__":
    main()
