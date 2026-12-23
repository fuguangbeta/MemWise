# -*- coding: utf-8 -*-
"""6.0.194 UX 只读计时探针（无后台线程、无行为改动）。

只在内存保留：启动里程碑（perf_counter 相对毫秒）、命名事件耗时统计。
调用方负责 try/except 静默退化；本模块不写日志、不调 UI、不改调度。
"""
import time

_START = None
_MARKS = {}
_EVENTS = {}

def set_entry(t0=None, reset=True):
    """记录模块入口的 monotonic 基准。"""
    global _START, _MARKS, _EVENTS
    _START = float(time.perf_counter() if t0 is None else t0)
    if reset:
        _MARKS = {'entry': 0.0}
        _EVENTS = {}

def elapsed_ms():
    if _START is None:
        return None
    return (time.perf_counter() - _START) * 1000.0

def mark_once(name):
    """首次到达某里程碑时记相对入口毫秒；重复调用返回 False，不刷屏。"""
    if _START is None or name in _MARKS:
        return False
    _MARKS[name] = round(elapsed_ms(), 1)
    return True

def marks_text():
    return '|'.join('%s=%.0fms' % (k, float(v)) for k, v in _MARKS.items())

def record_since(name, t0):
    """记录从 t0 到现在的单次耗时（ms）。空 t0 静默忽略。"""
    if t0 is None:
        return
    ms = (time.perf_counter() - float(t0)) * 1000.0
    if ms < 0:
        ms = 0.0
    d = _EVENTS.setdefault(name, [0, 0.0, 0.0, 0.0, []])
    d[0] += 1
    d[1] = ms
    if ms > d[2]:
        d[2] = ms
    d[3] += ms
    if len(d) < 5:
        d.append([])
    d[4].append(ms)

def drain_events_text():
    """返回自上次 drain 的事件统计并清空；无事件返回空串。"""
    if not _EVENTS:
        return ''
    parts = []
    for name, d in _EVENTS.items():
        _vals = sorted(d[4]) if len(d) > 4 else []
        _n = len(_vals)
        if _n:
            _mid = _n // 2
            _med = _vals[_mid] if _n % 2 else (_vals[_mid - 1] + _vals[_mid]) / 2.0
            _p95 = _vals[max(0, min(_n - 1, int((_n * 95 + 99) // 100) - 1))]
        else:
            _med = _p95 = 0.0
        parts.append('%s=n%d,last=%.1f,max=%.1f,sum=%.0f,med=%.1f,p95=%.1f' % (name, d[0], d[1], d[2], d[3], _med, _p95))
    _EVENTS.clear()
    return ';'.join(parts)

