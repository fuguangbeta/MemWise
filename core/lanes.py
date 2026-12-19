# -*- coding: utf-8 -*-
"""FW-2.0 异步 lane 与窗口账本（单飞；无排队堆积；报告不等待）。"""
import queue
import threading
import time


class Lane:
    """单 worker 线程的异步 lane。submit 不阻塞调用方；busy=True 表示排队或在途。"""
    def __init__(self, name):
        self.name = name
        self._q = queue.Queue()
        self._lock = threading.Lock()
        self._busy = 0
        self._current = None
        self._current_start = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._thread.start()

    @property
    def busy(self):
        with self._lock:
            return self._busy > 0

    def submit(self, fn, *args, **kwargs):
        """返回 concurrent.futures.Future 兼容对象；lane 停止后返回 None。"""
        from concurrent.futures import Future
        fut = Future()
        with self._lock:
            if self._stop.is_set():
                return None
            # 2026-12-19（D5-L1.1）：先登记 busy 再入队，且与 stop 同锁——防极快任务在入队→busy+1 间隙完成致 busy 卡 1
            self._busy += 1
            self._q.put((fn, args, kwargs, fut))
        return fut

    def _run(self):
        while not self._stop.is_set():
            try:
                item = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                continue
            fn, args, kwargs, fut = item
            with self._lock:
                self._current = (fn, args, kwargs)
                self._current_start = time.monotonic()
            val = None
            err = None
            try:
                val = fn(*args, **kwargs)
            except BaseException as e:
                err = e
            finally:
                with self._lock:
                    self._current = None
                    self._current_start = 0.0
                    self._busy = max(0, self._busy - 1)
            # 先释放 busy 再交付 Future：result() 返回时 lane 必已 idle，
            # 避免“future 完成但 busy 仍为真”被报告/调度误判为 pending。
            try:
                if err is not None:
                    fut.set_exception(err)
                else:
                    fut.set_result(val)
            except Exception:
                pass

    def stop(self):
        """停止 worker：置位、排空未开始项并让对应 Future 有终态（D5-L4.2）；在途项仍会完成。"""
        drain = []
        with self._lock:
            if self._stop.is_set():
                return
            self._stop.set()
            while True:
                try:
                    item = self._q.get_nowait()
                except queue.Empty:
                    break
                if item is None:
                    continue
                drain.append(item)
            self._busy = max(0, self._busy - len(drain))
        for _fn, _a, _k, _fut in drain:
            try:
                _fut.set_exception(RuntimeError("lane stopped"))
            except Exception:
                pass

    def join(self, timeout=1.0):
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)


class WindowLedger:
    """按完成时间累计一个报告窗口的源/操作账本。线程安全。"""
    COUNTED = ('proc', 'reclaim', 'mem', 'emergency')
    AUX = ('io', 'combine')

    def __init__(self):
        self._lock = threading.Lock()
        self.reset()

    def reset(self):
        with getattr(self, '_lock', threading.Lock()):
            self._sources = {k: 0 for k in self.COUNTED + self.AUX}
            self._aux_freed = 0
            self._records = []
            self._global_rounds = 0
            self._global_freed = 0
            self._shell_rounds = 0
            self._shell_freed = 0
            self._combine_pages = 0
            self._combine_ms = 0.0
            self._combine_calls = 0
            self._io_ops = 0

    def add(self, result, window_id=None):
        if not result or not isinstance(result, dict):
            return
        src = result.get('source') or 'mem'
        if src == 'manual':
            return
        with self._lock:
            if src in self._sources:
                self._sources[src] += int(result.get('freed') or 0) if src in self.COUNTED else 0
            self._aux_freed += int(result.get('aux_freed') or 0)
            self._global_rounds += int(result.get('global_rounds') or 0)
            self._global_freed += int(result.get('global_freed') or 0)
            self._shell_rounds += int(result.get('shell_rounds') or 0)
            self._shell_freed += int(result.get('shell_freed') or 0)
            self._combine_pages += int(result.get('combine_pages') or 0)
            self._combine_ms += float(result.get('combine_ms') or 0.0)
            if src == 'combine':
                self._combine_calls += 1
            for rec in (result.get('records') or []):
                r = dict(rec)
                r['source'] = src
                r['aux'] = src in self.AUX
                self._records.append(r)
                if r.get('op') in ('volume', 'filecache'):
                    self._io_ops += 1

    def add_freed(self, source, nbytes):
        if source not in self._sources:
            return
        try:
            n = int(nbytes or 0)
        except Exception:
            n = 0
        if n <= 0:
            return
        with self._lock:
            if source in self.COUNTED:
                self._sources[source] += n
            else:
                self._aux_freed += n

    def snapshot(self):
        with self._lock:
            return {
                'sources': dict(self._sources),
                'freed': sum(self._sources[k] for k in self.COUNTED),
                'aux_freed': self._aux_freed,
                'records': list(self._records),
                'global_rounds': self._global_rounds,
                'global_freed': self._global_freed,
                'shell_rounds': self._shell_rounds,
                'shell_freed': self._shell_freed,
                'combine_pages': self._combine_pages,
                'combine_ms': self._combine_ms,
                'combine_calls': self._combine_calls,
                'io_ops': self._io_ops,
            }
