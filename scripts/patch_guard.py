# -*- coding: utf-8 -*-
"""6.0.176 改动命中硬闸（防止 6.0.173 式"补丁没命中却当已实施"）。"""
from pathlib import Path


def checked_replace(path, old, new, n=1):
    p = Path(path)
    s = p.read_text(encoding='utf-8')
    c = s.count(old)
    if c != n:
        raise SystemExit("PATCH MISS: %s count=%d expected=%d old=%r" % (path, c, n, old[:90]))
    p.write_text(s.replace(old, new, n), encoding='utf-8')
    print("patch hit %dx: %s" % (c, path))
    return c
