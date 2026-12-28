# -*- coding: utf-8 -*-
"""版本号一致性审计（只读，本地工具）——发布前必跑，避免同步面漏改。

用法：
    python -B scripts\version_audit.py                    # 列出所有出现位置
    python -B scripts\version_audit.py --expect 5.3.011   # 断言当前版本（众数）等于该值
    python -B scripts\version_audit.py --strict           # 非众数项也判失败（默认只提示）

说明：测试里会故意出现旧版本号（如版本比较用例），默认标为「非众数」并提示，不直接判失败。
"""
import argparse
import hashlib
import os
import re
import sys
from collections import Counter

try:
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = [
    "memwise.py", "memwise_gui.py", "core/engine.py", "core/i18n.py",
    "core/backup.py", "scripts/test_regression.py", "README.md",
    "AGENTS.md", "MemWise.manifest", "CHANGELOG.md",
    "docs/ARCHITECTURE.md", "docs/log-schema.md", "docs/appendix.md",  # D1-L5.1：适用版本也入审计
]
PAT = re.compile(r"v?(\d+\.\d+\.\d{3})")
# 2026-11-25 审查 D9-L5.1：manifest 用四段文件版本（如 5.8.0.36），原正则只认三段 ⇒ 该文件
# 恒 0 命中、审计空转。四段按 "X.Y.<百位><两位>" 归一成 X.Y.ZZZ 再与 APP_VERSION 比对。
PAT4 = re.compile(r"v?(\d+)\.(\d+)\.(\d+)\.(\d+)")


# 2026-12-15（D13-L5.2）：排除清单唯一来源 = MemWise.spec 的 excludes；不再手工维护第二份。
def _excluded_modules_from_spec():
    import ast
    p = os.path.join(ROOT, "MemWise.spec")
    try:
        tree = ast.parse(open(p, encoding="utf-8").read())
    except Exception:
        return set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Analysis":
            for kw in node.keywords:
                if kw.arg == "excludes":
                    try:
                        return set(ast.literal_eval(kw.value))
                    except Exception:
                        return set()
    return set()


def audit_excluded_imports():
    """返回 [(文件, 模块)]：生产代码里 import 了构建已排除的模块。"""
    import ast
    bad = []
    _EXCLUDED_MODULES = _excluded_modules_from_spec()
    if not _EXCLUDED_MODULES:
        return [("MemWise.spec", "excludes 解析失败或为空")]
    targets = []
    for rel in sorted(os.listdir(os.path.join(ROOT, "core"))):
        if rel.endswith(".py"):
            targets.append(os.path.join("core", rel))
    targets += ["memwise.py", "memwise_gui.py"]
    for rel in targets:
        p = os.path.join(ROOT, rel.replace("/", os.sep))
        if not os.path.isfile(p):
            continue
        try:
            tree = ast.parse(open(p, encoding="utf-8").read())
        except Exception as e:
            bad.append((rel, "解析失败 %r" % (e,)))
            continue
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module.split(".")[0]]
            for n in names:
                if n in _EXCLUDED_MODULES:
                    bad.append((rel, n))
    return bad


def audit_release_identity(main_val):
    """release_identity.json 是版本与资产的第二落点（不入 git 索引）。升版漏改不会有任何红灯——
    这里把它纳入审计：version 必须等于版本众数，tag 必须是 v+version。"""
    import json
    p = os.path.join(ROOT, "release_identity.json")
    if not os.path.isfile(p):
        # 2026-12-17（第5段 D9-L2.1）：身份档案已入库（.gitignore 放行）；缺失不得静默，
        # 发布前必须回填。
        return ["release_identity.json 缺失（发布前必须回填；已从 .gitignore 放行）"]
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception as e:
        return ["release_identity.json 解析失败 %r" % (e,)]
    bad = []
    v = str(d.get("version") or "")
    t = str(d.get("tag") or "")
    if not v:
        bad.append("release_identity.json 缺 version")
    elif main_val and v != main_val:
        bad.append("release_identity.json version=%s 与版本众数 %s 不一致" % (v, main_val))
    if v and t != "v" + v:
        bad.append("release_identity.json tag=%s 与 version=%s 不匹配" % (t, v))
    # 2026-12-15（D9-L2.1）：除 version/tag 外，身份字段也纳入可机检项；
    # current_head 会随本地提交漂移，已废弃（D9-L1.1）——存在即判失败。
    if "current_head" in d:
        bad.append("release_identity.json 含已废弃 current_head（会随本地提交漂移），请删除")
    for _k in ("main_head", "asset_commit", "main_head_at_release"):
        _hv = str(d.get(_k) or "")
        if _hv and not re.fullmatch(r"[0-9a-fA-F]{40}", _hv):
            bad.append("release_identity.json %s 不是 40 位提交哈希" % _k)
    _sha = str(d.get("sha256") or "")
    if _sha and not re.fullmatch(r"[0-9a-fA-F]{64}", _sha):
        bad.append("release_identity.json sha256 不是 64 位十六进制")
    if not isinstance(d.get("exe_size"), int) or int(d.get("exe_size") or 0) <= 0:
        bad.append("release_identity.json exe_size 非法")
    if not isinstance(d.get("regression"), int) or int(d.get("regression") or 0) <= 0:
        bad.append("release_identity.json regression 非法")
    # D9-L1.1（6.0.247）：身份不是只验类型——将可从现物复算的字段纳入 strict 审计。
    _exe = os.path.join(ROOT, "dist", "MemWise.exe")
    _exe_mtime = None
    if not os.path.isfile(_exe):
        bad.append("release_identity.json 无法核对：dist\\MemWise.exe 缺失")
    else:
        _exe_mtime = os.stat(_exe).st_mtime
        if d.get("exe_size") != os.path.getsize(_exe):
            bad.append("release_identity.json exe_size=%r 与 dist 实际 %d 不一致" % (d.get("exe_size"), os.path.getsize(_exe)))
        _h = hashlib.sha256()
        with open(_exe, "rb") as _fh:
            for _chunk in iter(lambda: _fh.read(1 << 20), b""):
                _h.update(_chunk)
        if str(d.get("sha256") or "").lower() != _h.hexdigest():
            bad.append("release_identity.json sha256 与 dist\\MemWise.exe 实际不一致")
    try:
        _cl_head = open(os.path.join(ROOT, "CHANGELOG.md"), encoding="utf-8").read(8192)
        _cm = re.search(r"累计\s*(\d+)\s*项", _cl_head)
        if not _cm:
            bad.append("release_identity.json 无法从 CHANGELOG 标题解析累计条目数")
        elif int(d.get("changelog_entries") or 0) != int(_cm.group(1)):
            bad.append("release_identity.json changelog_entries=%r 与 CHANGELOG 累计 %s 不一致" % (d.get("changelog_entries"), _cm.group(1)))
        if int(d.get("body_entries") or 0) != int(d.get("changelog_entries") or 0):
            bad.append("release_identity.json body_entries=%r 与 changelog_entries=%r 不一致" % (d.get("body_entries"), d.get("changelog_entries")))
    except OSError:
        bad.append("release_identity.json 无法读取 CHANGELOG.md")
    try:
        from datetime import datetime
        _bt = datetime.fromisoformat(str(d.get("built_at") or ""))
        if _bt.tzinfo is None:
            bad.append("release_identity.json built_at 缺时区")
        elif _exe_mtime is not None and abs(_bt.timestamp() - _exe_mtime) > 120:
            bad.append("release_identity.json built_at=%s 与 dist exe 修改时间相差超过120秒" % d.get("built_at"))
    except ValueError:
        bad.append("release_identity.json built_at 不是 ISO 时间")
    _local = str(d.get("stage") or "").startswith("local")
    if v and t and not _local and not str(d.get("url") or "").endswith("/" + t):
        bad.append("release_identity.json url 未指向 tag %s" % t)
    return bad


def main():
    ap = argparse.ArgumentParser(description="版本号一致性审计（只读）")
    ap.add_argument("--expect", default="", help="断言当前版本（众数）等于该值")
    ap.add_argument("--strict", action="store_true", help="非众数项也判失败")
    a = ap.parse_args()
    hits, values, missing = [], Counter(), []
    for rel in FILES:
        p = os.path.join(ROOT, rel)
        if not os.path.isfile(p):
            hits.append((rel, 0, "<缺失文件>"))
            missing.append(rel)  # D9-L2.1：缺文件=审计面不全，必失败
            continue
        with open(p, encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f, 1):
                if rel == "MemWise.manifest":
                    for m in PAT4.finditer(line):
                        v = "%s.%s.%03d" % (m.group(1), m.group(2),
                                            int(m.group(3)) * 100 + int(m.group(4)))
                        hits.append((rel, i, v))
                        values[v] += 1
                    continue
                for m in PAT.finditer(line):
                    hits.append((rel, i, m.group(1)))
                    values[m.group(1)] += 1
    main_val = values.most_common(1)[0][0] if values else ""
    print("当前版本（众数）= %s" % (main_val or "无"))
    bad = 0
    for rel, ln, v in hits:
        tag = ""
        if v != "<缺失文件>" and v != main_val:
            tag = "  [非众数·可能是测试样例或漏改]"
            bad += 1
        print("%-28s :%-5s %s%s" % (rel, ln, v, tag))
    print("\n命中 %d 处 / %d 文件；非众数 %d 处" % (len(hits), len({h[0] for h in hits}), bad))
    fail = False
    if not values:
        print("[FAIL] 未发现任何版本号")
        fail = True
    if missing:
        print("[FAIL] 以下审计文件缺失（审计面不全，不能判 OK）：" + "、".join(missing))
        fail = True
    _hit_files = {h[0] for h in hits if h[2] != "<缺失文件>"}
    _need_hit = {"README.md", "CHANGELOG.md", "MemWise.manifest", "docs/ARCHITECTURE.md", "docs/log-schema.md", "docs/appendix.md"}
    _no_hit = [r for r in FILES if r not in _hit_files and r in _need_hit]  # D9-L5.2：权威版本面每项至少 1 命中
    if _no_hit:
        print("[FAIL] 以下审计文件 0 命中（版本写法/文件未更新，审计空转）：" + "、".join(_no_hit))  # D9-L5.2
        fail = True
    if a.expect and main_val != a.expect:
        print("[FAIL] 期望 %s，实际众数 %s" % (a.expect, main_val))
        fail = True
    # 2026-12-10：--strict 原先必然红——测试里的历史锚点、backup.py 的 BUILD_VERSION（beta 标记）
    # 与版本沿革注释都会被算作「非众数」。严格模式改为只对**权威字面量面**判失败：
    # README 标题 / CHANGELOG 标题 / manifest（其余全部只提示，人工确认）。
    _AUTH_FILES = {"README.md", "CHANGELOG.md", "MemWise.manifest"}
    _strict_bad = [(rel, ln, v) for rel, ln, v in hits
                   if v != "<缺失文件>" and v != main_val and rel in _AUTH_FILES]
    if a.strict and _strict_bad:
        print("[FAIL] --strict：权威面存在非众数版本号 %d 处" % len(_strict_bad))
        for _rel, _ln, _v in _strict_bad:
            print("        %s:%s = %s" % (_rel, _ln, _v))
        fail = True
    _id_bad = audit_release_identity(main_val)
    if _id_bad:
        for _m in _id_bad:
            print("[FAIL] " + _m)
        fail = True
    _bad_imp = audit_excluded_imports()
    if _bad_imp:
        print("[FAIL] 以下位置 import 了构建已排除的模块（打包版会 ImportError）:")
        for _r, _n in _bad_imp:
            print("   %-28s %s" % (_r, _n))
        fail = True
    if fail:
        return 1
    print("[OK] 当前版本 %s；请人工确认每个「非众数」都是测试样例" % main_val)
    return 0


if __name__ == "__main__":
    sys.exit(main())
