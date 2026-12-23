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
# 6.0.194 P0b：仅额外计数/记最坏时刻，不改 max/samples 原义
_over25 = 0
_over150 = 0
_max_wall = 0.0


def heartbeat(period=None):
    global _last, _max_ms, _n, _huge, _over25, _over150, _max_wall
    p = _period if period is None else float(period)
    now = time.perf_counter()
    with _lock:
        if _last is not None:
            overdue = (now - _last) * 1000.0 - p * 1000.0
            if overdue < 0.0:
                overdue = 0.0
            if overdue > 25.0:
                _over25 += 1
            if overdue > 150.0:
                _over150 += 1
            if overdue > _max_ms:
                _max_ms = overdue
                _max_wall = time.time()
            _n += 1
            if overdue > 1000.0:
                _huge += 1
        _last = now


def take_fields():
    """6.0.194：窗口收口取 max/n + >25/>150 tick数 + 最坏时刻(epoch秒)；无采样 '-'/0/0/-。"""
    global _last, _max_ms, _n, _huge, _last_taken, _over25, _over150, _max_wall
    with _lock:
        if _n <= 0:
            _last_taken = ""
            return "-", 0, 0, "-"
        s = "%.0f/%d" % (_max_ms, _n)
        _last_taken = s
        w = "%.3f" % _max_wall if _max_wall > 0 else "-"
        o25, o150 = int(_over25), int(_over150)
        _last = None
        _max_ms = 0.0
        _n = 0
        _huge = 0
        _over25 = 0
        _over150 = 0
        _max_wall = 0.0
        return s, o25, o150, w


def take_str():
    """旧接口：仅取 max_ms/采样数（take_fields()[0]；同样清空窗口统计）。"""
    return take_fields()[0]


def peek():
    with _lock:
        return {"max_ms": _max_ms, "n": _n, "huge": _huge,
                "over25": _over25, "over150": _over150, "max_wall": _max_wall}



def last_taken():
    return _last_taken
