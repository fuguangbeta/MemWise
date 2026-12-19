"""共享配置 — 加载/保存 config.yaml，统一双方 CFG"""
import os, sys, threading, time
from core.modes import MODE_NAMES, MODE_ABBR

# frozen windowed 下 sys.stderr 为 None，统一兜底（防 print(file=sys.stderr) 自身崩溃）
_ERR = sys.stderr or open(os.devnull, "w", encoding="utf-8")

try:
    import yaml
except ImportError:
    yaml = None

def resolve_base():
    """统一 base（配置 / 状态 / 引擎日志同一来源）。

    · frozen：exe 所在目录；仅当目录名为 dist 且父级存在 MemWise.spec（开发态）时上移到父级；
    · 源码态：项目根。
    P33：用户把 exe 放进名为 dist 的文件夹时，数据仍在 exe 旁（有 spec 才是开发态）。"""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        if (os.path.basename(exe_dir).lower() == "dist"
                and os.path.isfile(os.path.join(os.path.dirname(exe_dir), "MemWise.spec"))):
            return os.path.dirname(exe_dir)
        return exe_dir
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


BASE_DIR = resolve_base()
CONFIG_PATH = os.path.join(BASE_DIR, "config", "config.yaml")

# ⛔ 冷启动契约（2026-10-15 实测订正）：发布形态 MemWise.spec 为 datas=[]，exe 内不存在
# config/config.yaml（解析 dist/MemWise.exe 的 CArchive：995 个条目零含 config），故旧版
# 「打包内初始模板（_MEIPASS）」分支永不成立、已删除——首次运行一律回退 DEFAULT_CFG。
_warned = set()


def _warn_once(key, msg):
    """一次性留痕：配置加载/保存的静默失败必须可见。

    2026-10-15 实测：环境缺 PyYAML 时 .yaml 被整体忽略、save() 直接不写盘，且返回字典一度
    缺 efis_params 键（回归当场 KeyError）——静默即事故。主通道 stderr（打包 windowed 下为
    devnull，由 GUI 启动提示兜底），旁路再写一次统一日志（延迟导入避免 import 循环）。
    """
    if key in _warned:
        return
    _warned.add(key)
    try:
        print(f"[MemWise] {msg}", file=_ERR)
    except Exception:
        pass
    try:
        from core.engine import _diag_log
        _diag_log(msg)
    except Exception:
        pass

DEFAULT_CFG = {
    "kp": 1.0, "ki": 0.15, "kd": 0.1,
    "interval": 60, "never": [], "clean_mode": "normal",
    "extreme_warning_ack": False,
    # auto_start（普通权限快捷方式自启）已于 2026-08-15 移除，仅保留管理员权限自启
    "auto_start_daemon": False,
    # 更新检查（2026-10-16）：**默认不联网**——update_check 关闭时一行网络代码都不执行；
    # 开启后每次启动自动检查（无节流，2026-10-16 定稿），update_auto_apply 决定是否自动下载并替换重启，
    # update_proxy 留空 = 自动使用系统代理。
    "update_check": False,
    "update_auto_apply": True,
    "update_proxy": "",
    "auto_start_admin": False, "auto_start_minimize": False,
    "gap_seconds": 12, "clean_passes": 4,
    "hotkey": "ctrl+shift+m", "game_hotkey": "ctrl+shift+g", "game_processes": [],
    "clean_operations": ["ws", "standby", "modified", "volume", "registry"],
    "combine_enabled": True,
    "emergency_threshold": 80, "log_to_file": False,
    "close_action": "ask", "tray_left_action": "show",
    "emergency_abs_pct": 0,  # 紧急触发兜底：可用内存百分比阈值（0=禁用；使用率阈值调高时的保险）
    "language": "zh_CN",  # 界面语言（zh_CN=简体中文 / en=English）
    "ui_animation": True,  # 界面动效（默认开；关闭或系统“减少动画”时全部立即到位）
    "elevate_declined": False,  # 用户曾取消过 UAC 提权 ⇒ 不再自动请求（界面仍可手动重启）
    "ws_caps": {},  # 工作集硬上限规则（高级选项）：{规范化路径: {"mb":int, "orig_max":int}}
}

# 清理操作合法键（GUI 六开关全量映射）；历史遗留键（compress/combine 等旧版操作名）
# 无任何消费方——加载时白名单清洗，防止死配置残留（名不副实）
CLEAN_OPS_WHITELIST = {"ws", "standby", "modified", "filecache", "volume", "registry"}

# 2026-12-15（D4-L5.1）：清理模式名称唯一来源（参数表仍按模式各自定义，但合法模式集不再手抄）
CLEAN_MODES = MODE_NAMES
CLEAN_MODE_SET = frozenset(CLEAN_MODES)

# 工作集硬上限的界面/配置共用上限（P19：两处口径必须同一常量，防“界面能设、加载被截”）
WS_CAP_MAX_MB = 65536
WS_CAP_MAX_RULES = 32

# 2026-12-15（D3-L2.2）：状态文件清单唯一来源——迁移/备份/导入/清理都从这里取，
# 避免各模块各写一份导致新增状态文件漏迁移。
PACKAGE_STATE_FILES = ("config.yaml", "memwise_state.json",
                       "memwise_efis_state.json", "memwise_eris_ewma.json")
MIGRATE_STATE_FILES = ("memwise_state.json", "memwise_efis_state.json",
                       "memwise_eris_ewma.json", "memwise_eris_calib.json",
                       "memwise_update.json")
RUNTIME_MIGRATE_FILES = MIGRATE_STATE_FILES + ("watchdog.json", "memwise.log", "memwise.log.1")


def _norm_proc_name(raw):
    """进程名规范化：去空格转小写，自动补 .exe 后缀（与 GUI _normalize_proc_name、
    cleaner._get_user_game_procs 同款）。config.load 归一 never 黑名单用——保证手改配置
    与 GUI 写入的条目口径一致（4 处消费方直接 `name in never` 比较快照带 .exe 名，
    不规范化则无后缀条目排除静默失效）"""
    n = str(raw).strip().lower()
    if n and not n.endswith(".exe"):
        n += ".exe"
    return n


_STATE_BASE_OVERRIDE = None


def set_state_base(path):
    """迁移失败时回退到旧数据目录（仅本进程有效；engine.init_runtime 调用）。"""
    global _STATE_BASE_OVERRIDE
    _STATE_BASE_OVERRIDE = path or None


def get_state_path():
    """获取 memwise_state.json 路径（运行时数据统一在 <base>/data），与 CONFIG_PATH 同一 base。"""
    return os.path.join(_STATE_BASE_OVERRIDE or resolve_base(), "data", "memwise_state.json")

def load():
    """加载 config.yaml，缺失字段用 DEFAULT_CFG 兜底。

    ⛔ 契约（2026-10-15 实测加固）：无论走哪条分支（无配置文件 / 无 PyYAML / 解析异常 /
    类型畸形），返回字典都必须含 efis_params 键——存在直接下标访问的消费方，缺键当场崩溃。
    """
    # 深拷贝列表/字典默认值：防消费方 append/赋值污染 DEFAULT_CFG（曾见 clean_operations 被 toggle_op 追加）
    d = {k: (list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v))
         for k, v in DEFAULT_CFG.items()}
    d["efis_params"] = {}   # 契约键（DEFAULT_CFG 不含它，显式落位；文件值经 d.update 覆盖后归一）
    if not yaml:
        _warn_once("no_yaml", "未找到 PyYAML：config.yaml 不会被读取或保存（本次运行使用默认配置）")
    path = CONFIG_PATH
    if not os.path.isfile(path):
        return d
    try:
        if yaml:
            with open(path, "r", encoding="utf-8") as f:
                u = yaml.safe_load(f) or {}
        else:
            alt_path = path.replace(".yaml", ".json")
            if os.path.isfile(alt_path):
                import json
                with open(alt_path, "r", encoding="utf-8") as f:
                    u = json.load(f)
                # 2026-12-10（D2-L1.1）：读到旧 .json 时必须留痕——否则「静默用过期配置」无从排查。
                _warn_once("json_fallback", "未找到 PyYAML：已从 config.json 读取配置（config.yaml 未被读取）")
            else:
                _warn_once("no_yaml_file", "配置文件是 .yaml 但环境无 PyYAML：已回退默认配置")
                return d
        if not isinstance(u, dict):
            _warn_once("load_non_dict", "配置顶层不是映射，本次使用默认配置")
            u = {}
        d.update(u)
        # 顶层键白名单（2026-08-14 审查）：历史遗留键（daemon_trim_every_ticks/scheduled_clean 等）
        # 零消费方，加载即过滤防残留（下次 save 自动清除，防死配置名不副实）
        _wl = set(DEFAULT_CFG.keys()) | {"efis_params"}
        for _k in list(d.keys()):
            if _k not in _wl:
                # 2026-11-25 审查 D2-L2.1：未知键不再静默丢弃（手改/外部工具写入时无线索）
                _warn_once("unknown_key_" + str(_k), f"配置含未知键 {_k!r}，已忽略（不会写入下次保存）")
                del d[_k]
        # 列表键类型归一：yaml 空值（never: / null）解析为 None，消费方 `in` 判断会 TypeError
        # （曾致守护线程崩溃）；统一归一为空列表（clean_operations 保留默认集合并走白名单清洗）
        for _k in ("never", "game_processes"):
            if not isinstance(d.get(_k), list):
                d[_k] = []
        # 2026-12-19（D2-L4.1）：布尔键严格归一——引号字符串 'false' 等按字面值解析，防 truthy 字符串误开联网/日志
        for _bk in ('extreme_warning_ack', 'auto_start_daemon', 'update_check', 'update_auto_apply',
                    'auto_start_admin', 'auto_start_minimize', 'combine_enabled', 'log_to_file',
                    'ui_animation', 'elevate_declined'):
            if _bk not in d:
                continue  # 缺省键不回填（保持最小配置/保存复刻）——只归一已写出的值
            _bv = d.get(_bk, DEFAULT_CFG[_bk])
            if isinstance(_bv, bool):
                _bb = _bv
            elif isinstance(_bv, (int, float)):
                _bb = bool(_bv)
            elif isinstance(_bv, str):
                _bs = _bv.strip().lower()
                if _bs in ('1', 'true', 'yes', 'on'):
                    _bb = True
                elif _bs in ('0', 'false', 'no', 'off', ''):
                    _bb = False
                else:
                    _bb = bool(DEFAULT_CFG[_bk])
            else:
                _bb = bool(DEFAULT_CFG[_bk])
            d[_bk] = _bb
        # never 黑名单规范化（2026-09-06 审查 F9）：手改配置的无后缀条目（如 chrome）也能
        # 精准匹配快照进程名；幂等——GUI 写回的已规范化条目零变化，空/None 条目剔除
        d["never"] = [n for n in (_norm_proc_name(x) for x in d["never"] if x and str(x).strip()) if n]
        # P35：游戏名单与 never 同口径归一（补 .exe/小写）；旧配置零行为变化（消费方本就会归一）
        d["game_processes"] = [n for n in (_norm_proc_name(x) for x in d["game_processes"] if x and str(x).strip()) if n]
        # 工作集硬上限规则（高级选项）：键=规范化完整路径；mb 钳 256-65536；条目上限 32（WS_CAP_MAX_RULES）
        # （先全量校验再截断——有效条目优先于位置）；非法/越界/畸形条目整体剔除
        _wc = d.get("ws_caps")
        if not isinstance(_wc, dict):
            _wc = {}
        _clean = {}
        for _k, _v in _wc.items():
            try:
                if not isinstance(_v, dict):
                    continue
                _mb = int(float(_v.get("mb", 0)))
                _om = int(float(_v.get("orig_max", 0)))
            except (TypeError, ValueError, OverflowError, AttributeError):
                continue
            if isinstance(_k, str) and _k and 256 <= _mb <= WS_CAP_MAX_MB and _om > 0:
                _clean[_k.strip().lower().replace("/", "\\")] = {"mb": _mb, "orig_max": _om}
        if len(_clean) > WS_CAP_MAX_RULES:
            # 2026-12-10（D2-L1.2）：截断必须留痕，否则用户加规则「没生效也无提示」。
            _warn_once("ws_caps_trunc", "工作集硬上限规则超过 %d 条，超出部分已忽略" % WS_CAP_MAX_RULES)
        d["ws_caps"] = dict(list(_clean.items())[:WS_CAP_MAX_RULES])
        # efis_params 类型校验（2026-08-15 审查）：畸形配置（列表/字符串）会致
        # Judger 构造 .get 崩溃（启动即崩）；内层数值键清洗——手改字符串会在
        # PidController 运行时 TypeError（守护异常），坏键删除回退默认
        if not isinstance(d.get("efis_params"), dict):
            d["efis_params"] = {}
        else:
            for _k in list(d["efis_params"]):
                try:
                    float(d["efis_params"][_k])
                except (TypeError, ValueError):
                    del d["efis_params"][_k]
        # 数值键范围钳制（2026-08-30 审查；2026-09-11 扩充）：GUI 滑块范围是唯一合法面，手改
        # 越界值会绕过全部门槛——已实证两例：emergency_threshold:0 → 每周期固定紧急 full；
        # emergency_abs_pct ≥100 → "可用率 ≤ ap" 恒真 → 同样每周期恒紧急 full（本次新增钳制）。
        # EFIS 恒提供 target_usage；顶层不再保存旧回退键。
        # P20：emergency_abs_pct 是“可用率 ≤ ap”的兜底；ap=90/99 在可用率常态 20-60% 下恒真
        # ⇒ 每周期紧急 full。上限收到 50（仍足够激进），0=禁用。
        for _k, _lo, _hi in (("emergency_threshold", 50, 99), ("emergency_abs_pct", 0, 50),
                             ("clean_passes", 2, 6), ("interval", 10, 3600),
                             ("gap_seconds", 8, 20)):
            try:
                _v = int(float(d.get(_k, DEFAULT_CFG[_k])))
            except (TypeError, ValueError):
                _v = DEFAULT_CFG[_k]
            d[_k] = max(_lo, min(_hi, _v))
        if not isinstance(d.get("clean_operations"), list):
            d["clean_operations"] = [k for k in DEFAULT_CFG["clean_operations"] if k in CLEAN_OPS_WHITELIST]
        else:
            _good_ops, _bad_ops = [], []
            for _op in d["clean_operations"]:
                if isinstance(_op, str) and _op in CLEAN_OPS_WHITELIST:
                    _good_ops.append(_op)
                else:
                    _bad_ops.append(_op)
            if _bad_ops:
                # 2026-11-25 审查 D2-L1.2：写错的清理项此前静默变"未勾选"，用户无从排查
                _warn_once("bad_ops", f"清理操作含未知项 {_bad_ops!r}，已忽略")
            d["clean_operations"] = _good_ops
    except Exception as e:
        _warn_once("load_fail", f"配置加载失败，本次使用默认配置：{e!r}")
        # 2026-12-15（D2-L4.1）：异常前 d 已混入部分加载值；提示既称“默认配置”，
        # 就必须真的回到完整默认（防非法 clean_operations 等残留继续传下去）。
        d = {k: (list(v) if isinstance(v, list) else (dict(v) if isinstance(v, dict) else v))
             for k, v in DEFAULT_CFG.items()}
        d["efis_params"] = {}
    # 枚举键归一（2026-11-24 2.1）：必须在异常路径之后执行；未知模式曾走
    # cleaner._run_fallback（normal 语义）而 ERIS/日志仍带原串，口径漂移。
    try:
        for _k, _allowed, _dflt in (("clean_mode", CLEAN_MODE_SET, "normal"),
                                    ("close_action", {"ask", "minimize", "exit"}, "ask"),
                                    ("tray_left_action", {"show", "clean"}, "show")):
            _v = d.get(_k)
            if not isinstance(_v, str) or _v not in _allowed:
                _warn_once("enum_" + _k, f"配置 {_k} 非法：{d.get(_k)!r}，已回退 {_dflt}")
                d[_k] = _dflt
    except Exception:
        pass
    # 契约兜底：任何异常路径都不得让 efis_params 退化为非 dict（消费方直接下标访问）
    if not isinstance(d.get("efis_params"), dict):
        d["efis_params"] = {}
    return d

# 写锁：EFIS 调参（daemon 线程）与 GUI 设置（主线程）可能并发写同一 tmp 文件，加锁防交错损坏
_save_lock = threading.Lock()

def save(cfg):
    """原子保存配置到 config.yaml（先写 tmp 再 rename，防止写半截崩溃）。

    ⛔ 无 PyYAML 时必须留痕：save() 直接返回 = 用户所有设置静默丢失（2026-10-15 实测）。
    """
    if not yaml:
        _warn_once("save_no_yaml", "未找到 PyYAML：设置无法保存到文件")
        return
    with _save_lock:
        try:
            os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
            # tmp 附加进程号（2026-09-06 审查 F3）：跨进程并发写退化为"最后写者胜"而非交错损坏
            tmp = f"{CONFIG_PATH}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                yaml.dump(cfg, f, default_flow_style=False, allow_unicode=True)
                f.flush()
                os.fsync(f.fileno())   # 原子替换 + 落盘（2026-11-20 审查 11.4）
            try:
                os.replace(tmp, CONFIG_PATH)
            except Exception:
                # 2026-12-10：杀软/索引器瞬时锁（与 ReplaceFileW EIO 同族）——等 150ms 重试一次
                time.sleep(0.15)
                os.replace(tmp, CONFIG_PATH)
        except Exception as e:
            _warn_once("save_fail", f"配置保存失败（本次设置不会落盘）：{e!r}")
