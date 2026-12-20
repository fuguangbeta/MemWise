# -*- coding: utf-8 -*-
"""6.0.159 轻量响应性探针（UI 心跳）：Tk 每 50ms 触一次；记录事件循环最大迟到。
不做全局钩子、不注入、不采样别的进程；只回答“我自己的 UI 线程有没有被拖住”。"""
import threading
import time
_lock = threading.Lock()
_period = 0.05
_last = None
_max_ms = 0.0
_n = 0
_huge = 0
_last_taken = ""


def heartbeat(period=None):
    global _last, _max_ms, _n, _huge
    p = _period if period is None else float(period)
    now = time.perf_counter()
    with _lock:
        if _last is not None:
            overdue = (now - _last) * 1000.0 - p * 1000.0
            if overdue < 0.0:
                overdue = 0.0
            if overdue > _max_ms:
                _max_ms = overdue
            _n += 1
            if overdue > 1000.0:
                _huge += 1
        _last = now


def take_str():
    """窗口收口取走：max_ms/采样数；无采样返回 '-'。"""
    global _last, _max_ms, _n, _huge, _last_taken
    with _lock:
        if _n <= 0:
            _last_taken = ""
            return "-"
        s = "%.0f/%d" % (_max_ms, _n)
        _last_taken = s
        _last = None
        _max_ms = 0.0
        _n = 0
        _huge = 0
        return s


def peek():
    with _lock:
        return {"max_ms": _max_ms, "n": _n, "huge": _huge}



def last_taken():
    return _last_taken
