# -*- coding: utf-8 -*-
"""配置包：导出 / 导入 / 自动备份 / 恢复出厂（包格式 v2，含 partial/contains_learning）

单文件 ZIP 包（根目录平铺）：状态文件 + manifest.json 清单。
manifest = {"format_version": 1, "app_version": ..., "source": "export"|"backup",
            "exported_at": ..., "files": [实际打包的状态文件名]}
导入校验链：manifest 可解析 → format_version 支持（未知版本拒绝——为未来格式
演进扫清地基）→ files 与 ZIP 实际内容双向精确 diff（多/少/名不符全拒并列出
差异清单）→ 逐文件解析校验 → 落位（写 files + 删预期集外——完整复刻导出方状态）。
供 GUI（设置面板 配置传输/重置 栏）与 CLI（export/import/reset）共用。
所有面向用户的串经 tr/tr_msg 翻译（英文界面零残留）。
"""
import json, os, sys, time, zipfile, subprocess

try:
    import yaml
except ImportError:
    yaml = None

from core.i18n import tr, tr_msg
from core.config import PACKAGE_STATE_FILES

class ExportBlocked(Exception):
    """拒绝导出（无法安全脱敏时抛出）——调用方必须给出可操作提示，不得静默产出明文包。"""


PACKAGE_VERSION = 2   # v2：manifest 增加 partial（仅配置/不含学习数据的包）；旧版读 v2 会拒绝导入（安全方向）
APP_VERSION = "6.0.208"  # 当前开发版本（README/CHANGELOG/manifest/发布断言以此为唯一源）；6.0 系列累计 208 条，上一正式版 5.10.154 记录在 release_identity.json / 记忆库
# 本地临时构建标识（2026-11-11 用户规则）：未正式发布前，本地构建显示号加 ".beta"
# （如 "6.0.208.beta"）；正式发布时把本行置空。6.0 系列第三位按累计条目数（208）补齐，下一维护从 6.0.209 起。
# ⚠ 只有**运行时显示**（窗口标题/启动日志/单实例提示）用 display_version()；
#   仓库文档与发布断言继续用 APP_VERSION —— beta 因此不会污染发布检查。
BUILD_VERSION = "6.0.208.beta"   # 6.0.208 本地构建（2026-12-25，P2-b：refresh first/steady子段+tick/poll/typewriter只读探针）；发布时置空


def display_version():
    """运行时显示的版本号：有本地构建标识时返回它，否则回退当前版本基线。"""
    return BUILD_VERSION or APP_VERSION
PACKAGE_FILE_MAX = 8 * 1024 * 1024    # 单个状态文件上限（2026-09-11 加固；2026-11-06 由 64MB 收紧：
                                       # 实际四文件约 1MB，64MB 只会让校验期多占 4×64MB 内存）
PACKAGE_TOTAL_MAX = 16 * 1024 * 1024  # 四文件解压总量上限（7.1：四个单文件 8MB 合计正好 32MB，32MB 上限永远触发不了）

# 2026-12-15（D3-L2.2）：与 config 唯一清单同源
_STATE_NAMES = PACKAGE_STATE_FILES
# ② ERIS 自校准数据：**刻意不进配置包**（机器相关，跨机迁移会把曲线置于错误位置），
# 但恢复默认必须清除（属"学习到的标尺"）——见记忆 learning-engine-specs §B5
_CALIB_NAME = "memwise_eris_calib.json"


def _data_root(base=None):
    """数据目录根（base 供测试注入临时目录）"""
    if base is not None:
        return base
    from core.config import get_state_path
    return os.path.dirname(get_state_path())


def _state_paths(base=None):
    """四个状态文件 → {标准文件名: 绝对路径}（config.yaml 位于数据根的兄弟 config/ 目录）"""
    root = _data_root(base)
    out = {}
    for _n in PACKAGE_STATE_FILES:
        if _n == "config.yaml":
            out[_n] = os.path.join(root, "..", "config", "config.yaml")
        else:
            out[_n] = os.path.join(root, _n)
    return out


def import_export_dir(base=None):
    """配置包统一目录（用户定名 import_export）：导出包、自动备份包、
    待导入的包三合一——导出/备份生成于此，导入也扫描此目录"""
    return os.path.join(_data_root(base), "import_export")


def _now_stamp():
    """时间戳 = 秒 + 定宽 3 位毫秒。

    2026-10-15 实测：秒级精度下同一秒内的两次 create_backup 会算出同一文件名，后写覆盖前写
    （强制同一时间戳实测：2 次调用只剩 1 个文件）——与 BACKUP_KEEP「保留最近 N 份可回滚资产」
    的语义冲突。定宽毫秒 ⇒ 字典序仍等于时间序，_prune_backups 无需改动。
    """
    return time.strftime("%Y%m%d-%H%M%S") + ("%03d" % (int(time.time() * 1000) % 1000))


_PA_TOKEN = "%USERPROFILE%"
# 2026-11-11：导出包的"个人画像"哨兵。never/game_processes = 用户装了哪些软件、玩什么游戏，
# 比路径更可识别；导出包会被分享，故用哨兵替换、导入端保留本机原值（与 update_proxy 同策略，
# 功能不丢：导入后排除名单/游戏名单仍是本机那份）。backup 包（本机回滚用）不脱敏。
_REDACT_SENTINEL = "__memwise_redacted__"
# 2026-12-15（D12-L2.1）：学习画像键=进程名，会暴露用户装过/用过的软件。共享导出时
# 与软件清单同策略去标识化（本机 backup 包仍原样）。导入后这些匿名画像不会匹配真实进程，
# 静默失效即可——跨机本来也无法复用进程名画像；至少不泄露、不破坏导入。
_PROFILE_TOKEN_PREFIX = "__memwise_redacted_profile_"
# 2026-12-15（D12-L1.1）：机器私有偏好，导入时保留本机值（与代理、软件清单同策略）。
_LOCAL_PREF_KEYS = ("update_check", "language")


def _path_tokenize(p):
    """把当前用户的 profile 前缀替换为 %USERPROFILE%（导出用）。
    只替换用户名片段 ⇒ 换用户导入仍能落位到本机 profile；比整体哈希更保功能
    （哈希会让稳定锚点/硬上限规则在导入后永远匹配不上真实路径，等于丢功能）。"""
    try:
        up = os.environ.get("USERPROFILE") or ""
        s = str(p)
        if up and s.lower().startswith(up.lower() + "\\"):
            return _PA_TOKEN + s[len(up):]
    except Exception:
        pass
    return p


def _path_expand(p):
    """导入时还原 %USERPROFILE%（当前用户的 profile）。"""
    try:
        s = str(p)
        if s.lower().startswith(_PA_TOKEN.lower()):
            return (os.environ.get("USERPROFILE") or "") + s[len(_PA_TOKEN):]
    except Exception:
        pass
    return p


def _map_keys(d, fn):
    try:
        return {fn(k): v for k, v in d.items()} if isinstance(d, dict) else d
    except Exception:
        return d


def _pack_bytes(name, p, redact_pii=True):
    """导出前脱敏：移除代理地址（机器/账号私有）、路径中的用户名替换为令牌、
    用户软件清单（never/game_processes）替换为哨兵、学习画像键去标识化。
    redact_pii=False 时只做代理与路径脱敏（backup 包用于本机回滚，清单/画像必须原样）。
    redact_pii=True（共享导出）时解析失败必须抛 ExportBlocked（fail-closed，不产出明文包）；
    本机备份（redact_pii=False）解析失败仍退回原文（宁可本机回滚可用，也不产出损坏包）。"""
    try:
        raw = open(p, "rb").read().decode("utf-8")
    except Exception:
        # 2026-12-17（第5段 D7-L2.1/D12-L4.1）：共享导出（redact_pii=True）解码失败必须
        # fail-closed，不能把原文（可能是 UTF-16 配置/含凭据）原样放进包；仅本机回滚备份
        # （redact_pii=False）允许退回原始字节。
        if redact_pii:
            raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
        try:
            return open(p, "rb").read()
        except Exception:
            return b""
    try:
        if name == "config.yaml":
            if yaml is None:
                if redact_pii:
                    raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
                return raw.encode("utf-8")
            try:
                d = yaml.safe_load(raw) or {}
            except Exception:
                if redact_pii:
                    raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
                return raw.encode("utf-8")
            if not isinstance(d, dict):
                if redact_pii:
                    raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
                return raw.encode("utf-8")
            if "update_proxy" in d and redact_pii:
                d["update_proxy"] = ""      # 凭据不随共享包外流；本机 backup 保留（D7-L2.2）
            if redact_pii:
                for _k in ("never", "game_processes"):
                    if isinstance(d.get(_k), list) and d[_k]:
                        d[_k] = [_REDACT_SENTINEL]
            if isinstance(d.get("ws_caps"), dict):
                d["ws_caps"] = _map_keys(d["ws_caps"], _path_tokenize)
            return yaml.safe_dump(d, allow_unicode=True, sort_keys=False).encode("utf-8")
        if name == "memwise_state.json":
            try:
                d = json.loads(raw)
            except Exception:
                if redact_pii:
                    raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
                return raw.encode("utf-8")
            if not isinstance(d, dict):
                if redact_pii:
                    raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
                return raw.encode("utf-8")
            if isinstance(d.get("stable_anchors"), dict):
                _sa = {}
                for _ak, _av in d["stable_anchors"].items():
                    _nk = _path_tokenize(_ak)
                    if isinstance(_av, dict):
                        _av = dict(_av)
                        _ls = _av.get("launch_sig")
                        if isinstance(_ls, str) and "|" in _ls:
                            _p, _sep, _c = _ls.rpartition("|")
                            _av["launch_sig"] = _path_tokenize(_p) + _sep + _c
                    _sa[_nk] = _av
                d["stable_anchors"] = _sa
            rb = d.get("rebound")
            if isinstance(rb, dict):
                for k in ("ewma", "count", "backoff_until", "last_record"):
                    if isinstance(rb.get(k), dict):
                        rb[k] = _map_keys(rb[k], _path_tokenize)
            if redact_pii and isinstance(d.get("profiles"), dict):
                _anon = {}
                for _i, _v in enumerate(d["profiles"].values()):
                    _key = "%s%d" % (_PROFILE_TOKEN_PREFIX, _i)
                    if isinstance(_v, dict):
                        _v = dict(_v)
                        _v["name"] = _key
                    _anon[_key] = _v
                d["profiles"] = _anon
            return json.dumps(d, ensure_ascii=False).encode("utf-8")
    except ExportBlocked:
        raise
    except Exception:
        if redact_pii:
            raise ExportBlocked("配置包中有文件无法安全隐去敏感信息（已中止导出）")
    return raw.encode("utf-8")


def _unpack_bytes(name, data, local_proxy="", local_lists=None, local_prefs=None, local_defaults=None):
    """导入前还原令牌；config.yaml 的代理地址保持本机原值（代理是机器私有配置）。
    local_lists: 本机 never/game_processes —— 遇到脱敏哨兵时用它回填，导入后功能不丢。
    local_prefs: 本机 update_check/language —— 导入时保留（机器私有偏好，与代理同策略）。"""
    try:
        raw = data.decode("utf-8")
    except Exception:
        return data
    try:
        if name == "config.yaml" and yaml is not None:
            d = yaml.safe_load(raw) or {}
            if isinstance(d, dict):
                if isinstance(d.get("ws_caps"), dict):
                    d["ws_caps"] = _map_keys(d["ws_caps"], _path_expand)
                if "update_proxy" in d and local_proxy is not None:
                    d["update_proxy"] = local_proxy   # 有本机 config 时保留本机值；本机无 config（恢复备份）时保留包内代理（D7-L2.2）
                for _k in ("never", "game_processes"):
                    if d.get(_k) == [_REDACT_SENTINEL]:
                        d[_k] = list((local_lists or {}).get(_k) or [])
                for _k, _v in (local_prefs or {}).items():
                    d[_k] = _v
                for _k, _v in (local_defaults or {}).items():
                    if _k in d:  # 2026-12-19 D12-L4.1：本机无此偏好（或全新环境）时，包内值以默认值覆盖；包内没写的键不注入
                        d[_k] = _v
                return yaml.safe_dump(d, allow_unicode=True, sort_keys=False).encode("utf-8")
        elif name == "memwise_state.json":
            d = json.loads(raw)
            if isinstance(d, dict):
                if isinstance(d.get("stable_anchors"), dict):
                    _sa = {}
                    for _ak, _av in d["stable_anchors"].items():
                        _nk = _path_expand(_ak)
                        if isinstance(_av, dict):
                            _av = dict(_av)
                            _ls = _av.get("launch_sig")
                            if isinstance(_ls, str) and "|" in _ls:
                                _p, _sep, _c = _ls.rpartition("|")
                                _av["launch_sig"] = _path_expand(_p) + _sep + _c
                        _sa[_nk] = _av
                    d["stable_anchors"] = _sa
                rb = d.get("rebound")
                if isinstance(rb, dict):
                    for k in ("ewma", "count", "backoff_until", "last_record"):
                        if isinstance(rb.get(k), dict):
                            rb[k] = _map_keys(rb[k], _path_expand)
            return json.dumps(d, ensure_ascii=False).encode("utf-8")
    except Exception:
        pass
    return data


def export_state(source="export", base=None, include_learning=True, allow_unredacted=False):
    """打包当前状态文件 → data/import_export/ 下 ZIP 包，返回 (路径, 缺失未打包列表)。
    路径为 None 表示无任何状态文件可打包。不存在的文件跳过，
    manifest.files 忠实记录实际内容（导入端按其完整复刻）。
    include_learning=False ⇒ 仅配置与调参（不含画像/锚点/回弹与 ERIS 平滑窗），manifest.partial=True。"""
    paths = _state_paths(base)
    files = {n: p for n, p in paths.items() if os.path.isfile(p)}
    if not include_learning:
        for _skip in ("memwise_state.json", "memwise_eris_ewma.json"):
            files.pop(_skip, None)
    if not files:
        return None, sorted(paths.keys())
    # 2026-12-10（D12-L1.1）：脱敏依赖 PyYAML——缺失时配置原文（代理凭据/软件清单）会随包外流。
    # 共享导出必须拒绝；本机自动备份（allow_unredacted=True）不外流，保持可用。
    if yaml is None and not allow_unredacted and "config.yaml" in files:
        raise ExportBlocked("缺少配置解析组件，无法安全导出配置包")
    pkg_dir = import_export_dir(base)
    os.makedirs(pkg_dir, exist_ok=True)
    prefix = "MemWise_Export_" if source == "export" else "MemWise_Backup_"
    # 唯一性保证（2026-10-15 循环验证补强）：毫秒时间戳并不绝对——同一毫秒内的两次调用
    # 实测仍算出同一文件名（zipfile "w" 直接覆盖，丢一份可回滚资产）。这里在同一时间戳内
    # 顺延 -2/-3…；后缀用 "_" 而非 "-"（"_" 的码位大于 "."），保证「后写的排在后」⇒
    # 字典序仍严格等于时间序，_prune_backups 的逻辑无需任何改动。
    stamp = _now_stamp()
    pkg_path = os.path.join(pkg_dir, f"{prefix}{stamp}.zip")
    if os.path.exists(pkg_path):
        for _i in range(2, 1000):
            _cand = os.path.join(pkg_dir, f"{prefix}{stamp}_{_i}.zip")
            if not os.path.exists(_cand):
                pkg_path = _cand
                break
    manifest = {
        "format_version": PACKAGE_VERSION,
        "app_version": APP_VERSION,
        "source": source,
        "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "files": sorted(files.keys()),
        "partial": bool(not include_learning),
        # 供导入方判断包内是否含学习数据（画像键=软件清单；2026-11-20 审查 10.3）
        "contains_learning": bool(include_learning),
    }
    try:
        with zipfile.ZipFile(pkg_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, p in sorted(files.items()):
                # 脱敏打包：config 去代理、路径去用户名（详见 _pack_bytes）
                zf.writestr(name, _pack_bytes(name, p, redact_pii=(source == "export")))
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    except Exception:
        # 2026-12-15（D7-L1.1）：共享导出在脱敏失败时可能已写出半个 zip；
        # 清理残包再抛出，绝不留“看起来存在、实际含明文半包”的资产。
        try:
            os.remove(pkg_path)
        except Exception:
            pass
        raise
    return pkg_path, sorted(set(paths.keys()) - set(files.keys()))


BACKUP_KEEP = 10   # 自动备份包保留个数（2026-09-11 审查 F29）


def _prune_backups(pkg_dir):
    """只保留最近 BACKUP_KEEP 个自动备份包：原先每次重置/导入都新增一个包且永不清理 ⇒
    磁盘无界增长（包内含画像 JSON，单个可达数百 KB~数 MB）。
    仅清理 MemWise_Backup_*（程序自动产物）；MemWise_Export_* 是用户主动导出资产，一律不动。"""
    try:
        bs = sorted((f for f in os.listdir(pkg_dir) if f.startswith("MemWise_Backup_")), reverse=True)
        for f in bs[BACKUP_KEEP:]:
            try:
                os.remove(os.path.join(pkg_dir, f))  # 2026-12-19 D12-L4.2：逐个兜底，一个删不掉不阻断其余
            except Exception:
                continue
    except Exception:
        pass


def create_backup(base=None):
    """当前状态打包为 Backup 包（重置/导入前自动备份），返回包路径。
    生成后按 BACKUP_KEEP 保留最近若干个（2026-09-11 审查 F29）"""
    p, _ = export_state("backup", base=base, allow_unredacted=True)
    _prune_backups(import_export_dir(base))
    return p


def validate_package(pkg_path):
    """校验配置包 → (manifest 或 None, 错误列表)。错误列表非空即拒绝，
    每条为用户可读原因（显示层经 tr_msg 翻译，已是目标语言）。"""
    errors = []
    if not os.path.isfile(pkg_path):
        return None, [tr("配置包不存在")]
    try:
        zf = zipfile.ZipFile(pkg_path)
    except Exception:
        return None, [tr("配置包缺少清单文件或已损坏")]
    manifest = None
    try:
        with zf:
            names = zf.namelist()
            if "manifest.json" not in names:
                return None, [tr("配置包缺少清单文件或已损坏")]
            try:
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            except Exception:
                return None, [tr("配置包缺少清单文件或已损坏")]
            if not isinstance(manifest, dict):
                return None, [tr("配置包缺少清单文件或已损坏")]
            fv = manifest.get("format_version")
            if not isinstance(fv, int) or fv < 1:
                return None, [tr("配置包缺少清单文件或已损坏")]
            if fv > PACKAGE_VERSION:
                return manifest, [tr_msg(f"配置包版本较新（{fv}），请先升级程序")]
            if not isinstance(manifest.get("partial", False), bool):
                return manifest, [tr("配置包缺少清单文件或已损坏")]
            expected = manifest.get("files")
            if not isinstance(expected, list) or not expected \
                    or not all(isinstance(x, str) for x in expected):
                return manifest, [tr("配置包缺少清单文件或已损坏")]
            actual = sorted(n for n in names if n != "manifest.json")
            extra = sorted(set(actual) - set(expected))
            missing = sorted(set(expected) - set(actual))
            if extra or missing:
                parts = []
                if missing:
                    parts.append(tr("缺少：") + "、".join(missing))
                if extra:
                    parts.append(tr("多出：") + "、".join(extra))
                return manifest, [tr("配置包内容不符") + "（" + "；".join(parts) + "）"]
            # 清单只允许声明程序认识的四类状态文件（2026-09-11 加固）：否则"完整复刻"语义
            # 会因包内不含任何已知文件而清空本机数据；且未知目标一律不落盘（防路径穿越）
            unknown = sorted(set(expected) - set(_STATE_NAMES))
            if unknown:
                return manifest, [tr("配置包内容不符") + "（" + tr("含未知文件：")
                                   + "、".join(unknown) + "）"]
            _total_sz = 0
            for name in expected:
                try:
                    _sz = zf.getinfo(name).file_size
                except Exception:
                    _sz = 0
                _total_sz += _sz
                if _sz > PACKAGE_FILE_MAX:
                    errors.append(tr("文件 ") + name + tr(" 过大，已拒绝导入")
                                  + "（%d MB）" % (_sz // (1 << 20)))
                    continue
                data = zf.read(name)
                ok = True
                if name.endswith(".json"):
                    try:
                        _obj = json.loads(data.decode("utf-8"))
                        # 2026-12-17（第5段 D12-L2.2）：状态 JSON 顶层必须是对象；
                        # 合法但非对象的 []/1/null 会过 json.loads，落盘后加载崩溃。
                        if name in _STATE_NAMES and not isinstance(_obj, dict):
                            ok = False
                    except Exception:
                        ok = False
                elif name.endswith(".yaml") or name.endswith(".yml"):
                    try:
                        if yaml:
                            yaml.safe_load(data.decode("utf-8"))
                    except Exception:
                        ok = False
                if not ok:
                    errors.append(tr_msg(f"文件 {name} 无法解析（可能已损坏）"))
            if _total_sz > PACKAGE_TOTAL_MAX:
                errors.append(tr("配置包解压总量过大，已拒绝导入")
                              + "（%d MB）" % (_total_sz // (1 << 20)))
    except Exception:
        return None, [tr("配置包缺少清单文件或已损坏")]
    return manifest, errors


def import_warnings(manifest, base=None):
    """导入前的兼容性/影响提示（只作确认信息，不改变校验与落位语义）。

    2026-12-15（D12-L5.1）：format_version 只保证格式能读；app_version 差异与
    “完整复刻会删除本机较新版本生成的文件”必须在导入前告知用户。
    返回待翻译的中文串列表（GUI/CLI 用 tr_msg 逐条显示）。"""
    warns = []
    _src = manifest.get("source")
    if _src not in ("export", "backup"):
        # 2026-12-17（第5段 D12-L5.1）：缺 source 不得按“本机备份”静默处理。
        warns.append("配置包未记录有效来源，按共享导出处理")
    pv = str(manifest.get("app_version") or "").strip()
    if not pv:
        warns.append("配置包未记录程序版本，无法判断跨版本兼容性")
    elif pv != APP_VERSION:
        warns.append("配置包来自其他程序版本（%s），导入后部分状态可能按当前版本重建，已移除的配置项会被忽略" % pv)
    if not manifest.get("partial", False):
        files = set(manifest.get("files") or [])
        sp = _state_paths(base)
        for n in _STATE_NAMES:
            if n not in files and sp.get(n) and os.path.isfile(sp[n]):
                warns.append("导入后将删除本机文件：%s" % n)
    if _src != "backup" and "memwise_eris_ewma.json" in set(manifest.get("files") or []):
        # 2026-12-15（D3-L2.1）：共享包只带平滑窗、不带校准基线；不处理会让效率读数
        # 用本机基线给外来窗口打分。延后到启动时重置校准并重新标定（不删包/不改包内容）。
        warns.append("配置包含其他机器/时点的效率平滑窗（不含校准基线），下次启动将重新标定效率基线")
    return warns


def _journal_path(base=None):
    """P18：导入事务日志（跨四文件）。存在 ⇒ 上次导入未完成。"""
    return os.path.join(_data_root(base), "import.pending")


def _import_state_core(pkg_path, backup=True, base=None):
    """导入配置包核心 → (True, "") 或 (False, 错误串)。公开入口见 import_state。
    backup=True 先把当前状态打包为 Backup 包（可供再次导入恢复）。
    落位 = 按 manifest.files 写入 + 删除预期四文件中包内没有的
    （完整复刻导出方状态——导出方没有的文件，导入方也不保留）。
    仅落盘不刷新内存态，重启后生效（调用方负责重启）。

    P18：两阶段 + 事务日志——先把全部内容写 .importing 临时文件，再逐个 replace；
    任一失败立即从自动备份回滚并清理 journal；断电残留由 recover_pending 在启动时恢复。"""
    manifest, errors = validate_package(pkg_path)
    if errors:
        return False, "\n".join(errors)
    # v2 partial（仅配置/调参）：只覆盖包内文件，不删除本机未包含的学习数据
    partial = bool(manifest.get("partial", False))
    bak = ""
    if backup:
        try:
            bak = create_backup(base=base) or ""   # 返回单一路径（P18：旧代码误按二元组解包，备份实际从未建立）
        except Exception:
            bak = ""
        if not bak:
            # 2026-12-17（第5段 D7-L4.1）：全新空 base 没有可备份文件；此时允许无回滚备份导入。
            # 有本机状态却备份失败才中止（保住“失败可回滚”的语义）。
            _has_local = any(os.path.isfile(_p) for _p in _state_paths(base).values())
            if _has_local:
                return False, "自动备份失败，已中止导入（未改动任何文件）"
            bak = ""
    paths = _state_paths(base)
    # 导入保持本机代理地址（代理属于机器私有配置，不随包迁移）；同时还原路径令牌
    _local_proxy = None  # D7-L2.2：None=本机无 config（恢复出厂后还原备份）→ 保留包内代理
    _local_lists = {}
    _local_prefs = {}
    _local_prefs_default = {'update_check': False, 'language': 'zh_CN'}  # 2026-12-19 D12-L4.1：本机无该偏好时包内值以默认值覆盖
    _cp = paths.get("config.yaml")
    if _cp and os.path.isfile(_cp):
        # 2026-12-15（D12-L4.2）：本机配置读不出时不能带着空清单/空偏好继续导入——
        # 脱敏哨兵会还原成空名单、代理/语言等本机值会丢。明确中止且不改任何文件。
        if yaml is None:
            return False, tr_msg("本机配置无法读取，已中止导入（未改动任何文件）")
        try:
            _cd = yaml.safe_load(open(_cp, "r", encoding="utf-8").read()) or {}
            if not isinstance(_cd, dict):
                raise ValueError("bad config")
            _local_proxy = _cd.get("update_proxy", "")
            # 本机软件清单：供脱敏哨兵回填（2026-11-11）
            _local_lists = {k: list(_cd.get(k) or []) for k in ("never", "game_processes")}
            # 本机私有偏好（2026-12-15）
            _local_prefs = {k: _cd[k] for k in _LOCAL_PREF_KEYS if k in _cd}
        except Exception:
            return False, tr_msg("本机配置无法读取，已中止导入（未改动任何文件）")
    temps = {}
    journal = _journal_path(base)
    done = journal + ".done"
    try:
        os.remove(done)
    except Exception:
        pass
    try:
        with zipfile.ZipFile(pkg_path) as zf:
            for name in manifest["files"]:
                target = paths.get(name)
                if not target:
                    continue  # manifest 声明了当前程序不认识的文件名（format_version 已挡，防御）
                data = _unpack_bytes(name, zf.read(name), _local_proxy, _local_lists, _local_prefs, _local_prefs_default)
                tmp = "%s.%d.importing" % (target, os.getpid())
                with open(tmp, "wb") as f:
                    f.write(data)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except Exception:
                        pass
                temps[name] = tmp
        if bak:
            try:
                os.makedirs(os.path.dirname(journal), exist_ok=True)
                with open(journal, "w", encoding="utf-8") as f:
                    json.dump({"backup": bak, "ts": time.time()}, f)
            except Exception:
                raise RuntimeError("journal_write_failed")  # 2026-12-19 D14-L4.3：无 journal 不得继续落位
        for name, tmp in temps.items():
            os.replace(tmp, paths[name])
        if not partial:
            for name, target in paths.items():
                if name not in manifest["files"] and os.path.isfile(target):
                    os.remove(target)
        if bak:
            # 3.1（2026-11-24）：先把事务标记为完成，再清 journal；
            # 清理失败时下次启动只清标记，不再用备份回滚已成功导入。
            try:
                with open(done, "w", encoding="utf-8") as f:
                    f.write("done")
            except Exception:
                pass
            _removed = False
            try:
                os.remove(journal)
                _removed = True
            except Exception:
                pass
            if _removed:
                try:
                    os.remove(done)
                except Exception:
                    pass
        # 2026-12-15（D3-L2.1）：共享导出包带 ERIS 平滑窗却不带校准；标记下次启动重标定，
        # 避免本机旧校准与导入窗口混配。本机自动备份（source=backup）不触发。
        if manifest.get("source") != "backup" and "memwise_eris_ewma.json" in set(manifest.get("files") or []):
            try:
                _flag = os.path.join(os.path.dirname(paths["memwise_state.json"]), "memwise_eris_recalib.flag")
                with open(_flag, "w", encoding="utf-8") as _f:
                    _f.write("cross-import")
            except Exception:
                pass
        return True, ""
    except Exception as e:
        for tmp in temps.values():
            try:
                os.remove(tmp)
            except Exception:
                pass
        _restored = False
        _rb_err = ""
        if bak:
            try:
                _rb_ok, _rb_msg = _import_state_core(bak, backup=False, base=base)
                _restored = bool(_rb_ok)
                _rb_err = "" if _restored else str(_rb_msg or "")
            except Exception as _re:
                _restored = False
                _rb_err = repr(_re)
        try:
            if _restored:
                os.remove(journal)
                if os.path.isfile(done):
                    os.remove(done)
            elif os.path.isfile(journal):
                # 回滚失败：保留证据但不阻塞下次启动（避免每次启动都重复恢复尝试）
                os.replace(journal, journal + ".failed")
        except Exception:
            pass
        _msg = tr_msg("导入失败：%s" % e)
        if _rb_err:
            _msg += tr_msg("；回滚失败：%s" % _rb_err)
        return False, _msg


def import_state(pkg_path, backup=True, base=None):
    """导入配置包公开入口（包装 _import_state_core，保留原签名）。"""
    return _import_state_core(pkg_path, backup=backup, base=base)


def recover_pending(base=None):
    """P18：启动时恢复未完成导入（有 journal 且备份包仍在）。返回可展示的提示串。"""
    journal = _journal_path(base)
    done = journal + ".done"
    if not os.path.isfile(journal):
        try:
            if os.path.isfile(done):
                os.remove(done)
        except Exception:
            pass
        return ""
    # 3.1（2026-11-24）：已完成标记存在 ⇒ 上次导入已成功，只清事务，不回滚。
    if os.path.isfile(done):
        try:
            os.remove(journal)
        except Exception:
            pass
        try:
            os.remove(done)
        except Exception:
            pass
        return tr_msg("上次导入已完成，已清理事务标记")
    try:
        with open(journal, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    bak = d.get("backup") or ""
    if bak and os.path.isfile(bak):
        # 2026-12-17（第5段 D7-L4.2）：恢复前先快照当前状态；恢复失败则还原并保留 journal，
        # 避免四状态文件出现半新半旧且无法重试。
        import shutil as _shutil
        _snap = {}
        for _name, _p in _state_paths(base).items():
            if os.path.isfile(_p):
                try:
                    _t = _p + ".recover-snap.%d" % os.getpid()
                    _shutil.copy2(_p, _t)
                    _snap[_name] = _t
                except Exception:
                    pass
        ok, _err = import_state(bak, backup=False, base=base)
        if ok:
            for _t in _snap.values():
                try:
                    os.remove(_t)
                except Exception:
                    pass
            try:
                os.remove(journal)
            except Exception:
                pass
            return tr_msg("检测到未完成的导入，已从自动备份恢复")
        # 恢复失败：还原快照并保留 journal（下次启动仍可尝试；不产生半态加重）
        _paths = _state_paths(base)
        for _name, _t in _snap.items():
            try:
                _shutil.copy2(_t, _paths[_name])
            except Exception:
                pass
        for _t in _snap.values():
            try:
                os.remove(_t)
            except Exception:
                pass
        return tr_msg("检测到未完成的导入，恢复失败；请手动导入最近的备份包")
    try:
        if os.path.isfile(journal):
            os.replace(journal, journal + ".failed")
    except Exception:
        pass
    return tr_msg("检测到未完成的导入，恢复失败；请手动导入最近的备份包")


def _two_phase_delete(paths):
    """原子两阶段删除：先逐个改名为 `<名>.del.<pid>`，全部成功后统一删；
    任一改名失败立即把已改名的还原（不进入删除阶段）。返回错误串（"" = 成功）。
    2026-12-10：原 reset_factory 逐个 remove，中途失败会留下「删了一半、配置丢了」的中间态。"""
    moved = []
    try:
        for p in paths:
            if not os.path.isfile(p):
                continue
            dst = p + ".del.%d" % os.getpid()
            os.replace(p, dst)
            moved.append((p, dst))
    except Exception as e:
        for p, dst in moved:
            try:
                os.replace(dst, p)
            except Exception:
                pass
        return "%s" % (e,)
    for _p, dst in moved:
        try:
            os.remove(dst)
        except Exception:
            pass   # 已不在原位；残留 .del.* 由启动清理兜底
    return ""


def reset_factory(backup=True, base=None):
    """恢复出厂：可选备份当前状态 → 删除四个状态文件（重启后全默认冷启动）。
    返回 (True, 备份包路径或 "")。仅落盘，调用方负责重启生效。"""
    bak = create_backup(base=base) if backup else None
    errors = []
    # 待删清单（2026-12-10 汇总为一次性两阶段删除）
    _victims = list(_state_paths(base).values())
    _victims.append(os.path.join(_data_root(base), _CALIB_NAME))
    _victims.append(os.path.join(_data_root(base), "memwise_update.json"))
    _victims.extend([_journal_path(base), _journal_path(base) + ".done",
                     _journal_path(base) + ".failed"])
    _del_err = _two_phase_delete(_victims)
    if _del_err:
        try:
            from core.engine import _event_log
            _event_log("恢复出厂失败（已整体回滚，未删除任何文件）：%s" % _del_err)
        except Exception:
            pass
        return False, bak or ""
    # §②③④ 的清理项（自校准标尺、更新运行态、未完成导入标记）已并入上面的 _victims 一次性
    # 两阶段删除；失败路径由上方的整体回滚统一处理（2026-12-10 去重，旧的三段逐个 remove 已删）。
    return True, bak or ""


def restart_application(delay_seconds=3):
    """删除 watchdog.json（防看门狗把主动重启误判为崩溃而 --restored 抢跑），
    然后**直启**新程序进程并由它自己承担延迟（`--delay-start N`）——延迟期内当前实例
    完全退出（单实例互斥锁与窗口随进程释放），新实例的单实例检查才能干净通过，
    不会被"激活旧实例"路径误杀（实测：并行启动会被单实例机制拒绝致程序直接关闭）。
    调用方随后立即优雅关闭自身——重置/导入场景不得保存任何状态（需要丢弃的正是旧状态），
    句柄正常释放让 PyInstaller bootloader 干净清理临时目录。

    2026-10-15 循环验证后的改造（原为 `cmd /c timeout /t 3 /nobreak >nul & start …`）：
    ①`timeout` 在 stdin 为管道时立即报 "Input redirection is not supported" 并退出，
    而 `&` 仍会执行 `start` ⇒ **延迟静默消失**、新旧实例抢互斥（真实风险，非理论）；
    ②cmd 会把路径里的 `%VAR%` 展开，改写待启动的目标路径；
    ③argv 形式在四种句柄形态下实测延迟均为精确 3.0s（替身进程验证：延迟/cwd/env 过滤全对）。
    """
    try:
        from core.engine import _watchdog_path
        wd = _watchdog_path()
        if os.path.exists(wd):
            os.remove(wd)
    except Exception:
        pass
    # 清除 PyInstaller bootloader 环境变量（_MEI*/_PYI*）：子进程继承会导致新实例
    # 误用旧解包目录 → "Failed to import encodings module" 启动失败（实测实证）
    env = {k: v for k, v in os.environ.items() if not k.startswith(("_MEI", "_PYI"))}
    if getattr(sys, "frozen", False):
        argv = [sys.executable]
    else:
        pythonw = sys.executable.replace("python.exe", "pythonw.exe")
        py = pythonw if os.path.isfile(pythonw) else sys.executable
        gui = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "memwise_gui.py")
        argv = [py, gui]
    argv += ["--delay-start", str(int(delay_seconds))]
    # 工作目录显式指向程序位置（防继承旧实例的 _MEI 临时目录导致占用与清理竞争）
    cwd = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) \
        else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        subprocess.Popen(argv, creationflags=0x08000000, env=env, cwd=cwd)  # CREATE_NO_WINDOW
        return True
    except Exception:
        return False
