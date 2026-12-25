# -*- coding: utf-8 -*-
"""系统级操作执行器（FW-2.0 单一系统原语入口）。

所有 winapi 系统清理调用集中在本模块：进程层/基础内存/目标回收/IO/Combine/手动/紧急都只
通过这里执行，便于统一 owner、计时、释放测量、失败留痕与退避。

约定：
- Memory Gate 由调用方（Cleaner._exec_lock）持有；本模块不自行加锁；
- 计入 cycle_freed 的源：reclaim/mem/emergency（global/shell/modified/standby/registry/self）；
- volume/filecache 与 combine 是辅助操作，不计入 cycle_freed（只进 O 行与 net）；
- 所有开关判定都经过 auth_ops/global 配对规则（global/shell EWS 需 ws+modified 同时授权）。
"""
import os
import time

from core import winapi
from core.config import CLEAN_OPS_WHITELIST, CLEAN_MODES
from core.modes import get_policy
from core.learner import is_system_shell, _is_self_path


def auth_ops(mode, operations):
    """返回该模式实际授权的操作集合。extreme 全开；None=内部全量；[]=零动作。"""
    if get_policy(mode).ignore_operations:
        return set(CLEAN_OPS_WHITELIST)
    if operations is None:
        return set(CLEAN_OPS_WHITELIST)
    try:
        return set(operations) & CLEAN_OPS_WHITELIST
    except TypeError:
        return set()


def self_allowed(mode, auth):
    """P08：仅当至少一项系统操作被授权（或 extreme）时才清自身工作集。"""
    return get_policy(mode).ignore_operations or bool(auth & {'standby', 'modified', 'filecache', 'volume', 'registry'})


def combine_allowed(mode, combine_enabled):
    """combine 仅 full/extreme；full 遵守 combine_enabled，extreme 强制（与操作勾选解耦）。"""
    return mode == 'extreme' or (mode == 'full' and bool(combine_enabled))


def _new(source):
    return {'source': source, 'freed': 0, 'aux_freed': 0, 'records': [],
            'gain': 0, 'global_rounds': 0, 'global_freed': 0,
            'shell_rounds': 0, 'shell_freed': 0, 'combine_pages': 0,
            'combine_ms': 0.0}


def _rec(result, op, count, total, last, elapsed, ok=True, success=None, pre_mb=None, extra=None):
    r = {'op': op, 'count': int(count), 'total': int(total), 'last': int(last),
         'time': float(elapsed), 'ok': bool(ok),
         'success': int(count if success is None else success)}
    if pre_mb is not None:
        r['pre_mb'] = float(pre_mb)
    if extra:
        r.update(extra)
    result['records'].append(r)


def _status_avail():
    try:
        m = winapi.get_memory_status() or {}
        return int(m.get('avail') or 0)
    except Exception:
        return None  # D4-L4.1：测量失败返回 None，不得当 0 记账


def _run_avail(cleaner, fn, op, result, *, count_key=None, aux=False, success_always=False):
    pre = _status_avail()
    t0 = time.perf_counter()
    ok = False
    try:
        ok = bool(fn())
    except Exception:
        ok = False
    el = time.perf_counter() - t0
    post = _status_avail()
    _meas = (pre is not None and post is not None)  # D4-L4.1：前后都有效才计 freed
    freed = max(0, post - pre) if _meas else 0
    rec_ok = ok if not success_always else True
    _rec(result, op, 1, freed, freed, el, ok=rec_ok, success=1 if ok else 0,
         pre_mb=(pre / (1 << 20)) if pre else None)
    if count_key and ok:
        cleaner._stats_inc(count_key)
    if not aux:
        result['freed'] += freed
        if freed:
            cleaner._stats_inc('freed_bytes', freed)
    else:
        result['aux_freed'] += freed
    return ok, freed, el


def run_self(cleaner, result):
    try:
        pre = _status_avail()
        t0 = time.perf_counter()
        ok = bool(winapi.empty_ws(os.getpid()))
        el = time.perf_counter() - t0
        post = _status_avail()
        freed = max(0, post - pre) if (pre is not None and post is not None) else 0  # D4-L4.1
        _rec(result, 'self', 1, freed, freed, el, ok=ok, success=1 if ok else 0,
             pre_mb=(pre / (1 << 20)) if pre else None)
        result['freed'] += freed
        if freed:
            cleaner._stats_inc('freed_bytes', freed)
    except Exception as e:
        _rec(result, 'self', 1, 0, 0, 0.0, ok=False, success=0)  # D4-L2.1：失败可由 records 诊断


def run_modified(cleaner, result, stats_key='modified'):
    if cleaner.game_mode:
        return False
    ok, _f, _el = _run_avail(cleaner, winapi.flush_modified_pages, 'modified', result, count_key=stats_key)
    if not ok:
        cleaner._op_fail_note('modified')
    return ok


def run_standby_full(cleaner, result):
    if cleaner.game_mode:
        return False
    ok, _f, _el = _run_avail(cleaner, winapi.empty_standby, 'standby', result, count_key='standby')
    if not ok:
        cleaner._op_fail_note('standby')
    return ok


def run_standby_low(cleaner, result):
    ok, _f, _el = _run_avail(cleaner, winapi.purge_low_priority_standby, 'standby_low', result, count_key='standby')
    if not ok:
        cleaner._op_fail_note('standby_low')
    return ok


def run_registry(cleaner, result):
    ok, _f, _el = _run_avail(cleaner, winapi.clear_registry_cache, 'registry', result, count_key='registry')
    if not ok:
        cleaner._op_fail_note('registry')
    return ok


def run_global(cleaner, result):
    if cleaner.game_mode:
        return False, 0, 0.0
    pre = _status_avail()
    t0 = time.perf_counter()
    ok = False
    # 2026-12-25 用户报告修复：全系统MemoryEmptyWorkingSets无法排除用户名单；
    # 名单非空时逐进程EWS并硬跳过never（不调用全局原语）；空名单仍走原快速路径。
    _never = {str(x).lower() for x in (cleaner.judger.cfg.get("never", []) or []) if x}
    if _never:
        try:
            _selfp = set(getattr(cleaner.judger, "_self_pids", set()) or set()) | {os.getpid()}
            _gamep = set(getattr(cleaner.judger, "_game_pid_set", set()) or set()) if cleaner.game_mode else set()
            for _pid, _nm, _ppid in winapi.enum_processes():
                if _pid in (0, 4) or _pid in _selfp or _pid in _gamep:
                    continue
                if str(_nm or "").lower() in _never:
                    continue
                try:
                    if winapi.empty_ws(_pid):
                        ok = True
                except Exception:
                    continue
        except Exception:
            ok = False
    else:
        try:
            ok = bool(winapi.empty_all_working_sets())
        except Exception:
            ok = False
    el = time.perf_counter() - t0
    post = _status_avail()
    freed = max(0, post - pre) if (pre is not None and post is not None) else 0  # D4-L4.1
    result['global_rounds'] += 1
    result['global_freed'] += freed
    result['freed'] += freed
    if freed:
        cleaner._stats_inc('freed_bytes', freed)
    _rec(result, 'global', 1, freed, freed, el, ok=ok, success=1 if ok else 0,
         pre_mb=(pre / (1 << 20)) if pre else None)
    return ok, freed, el


def run_shell(cleaner, result, source='reclaim', protect_foreground=True, include_dwm=True):
    """逐进程清系统壳层：deep 主通道 / full-extreme 全局失败回退。"""
    if cleaner.game_mode:
        return 0
    judger = cleaner.judger
    never = set(judger.cfg.get('never', []) or [])
    _fg = winapi.get_foreground_pid() if protect_foreground else 0
    game_pids = getattr(judger, '_game_pid_set', set()) or set()
    self_pids = set(getattr(judger, '_self_pids', set()) or set())
    self_pids.add(os.getpid())
    pre_used = 0
    try:
        pre_used = int(winapi.get_memory_used_bytes() or 0)
    except Exception:
        pre_used = 0
    t0 = time.perf_counter()
    ok_n = 0; try_n = 0; skip_n = 0; _had_err = False  # D4-L2.1：errors/ok 死字段移除，记录仍由 _rec 表达
    try:
        for pid, name, _ppid in winapi.enum_processes():
            if pid in (0, 4) or pid in self_pids or pid in game_pids:
                continue
            if not is_system_shell(name, include_dwm=include_dwm):
                continue
            _nl = str(name or '').lower()
            if _nl in never or (protect_foreground and pid == _fg):
                skip_n += 1; continue
            try:
                path = winapi.get_process_path(pid)
                if path and (judger.ws_cap_blocked(path) or _is_self_path(path)):
                    skip_n += 1; continue
                try_n += 1
                if winapi.empty_ws(pid):
                    ok_n += 1
            except Exception:
                continue
    except Exception as e:
        _had_err = True
    el = time.perf_counter() - t0
    try:
        post_used = int(winapi.get_memory_used_bytes() or 0)
    except Exception:
        post_used = pre_used
    freed = max(0, pre_used - post_used)
    result['shell_rounds'] += 1
    result['shell_freed'] += freed
    result['freed'] += freed
    if freed:
        cleaner._stats_inc('freed_bytes', freed)
    _rec(result, 'shell', 1, freed, freed, el, ok=(not _had_err),
         success=1 if not _had_err else 0,
     extra={'tried': try_n, 'ok_n': ok_n, 'skipped': skip_n})
    return freed


def run_volume(cleaner, result):
    ok, _f, _el = _run_avail(cleaner, winapi.flush_volume_cache, 'volume', result,
                             count_key='volume', aux=True)
    if not ok:
        cleaner._op_fail_note('volume')
    return ok


def run_filecache(cleaner, result):
    now = time.time()
    if now < float(getattr(cleaner, '_fc_backoff_until', 0.0) or 0.0):
        return False
    try:
        pre = winapi.get_performance_info() or {}
        t0 = time.perf_counter()
        ok = bool(winapi.clear_system_file_cache_ex())
        el = time.perf_counter() - t0
        post = winapi.get_performance_info() or {}
        freed = max(0, int(pre.get('system_cache') or 0) - int(post.get('system_cache') or 0))
        noop = bool(getattr(winapi, 'LAST_FILE_CACHE_NOOP', False))
        _rec(result, 'filecache', 1, freed, freed, el, ok=ok, success=1 if (ok and not noop) else 0,
             pre_mb=((pre.get('system_cache') or 0) / (1 << 20)))
        result['aux_freed'] += freed
        if ok and not noop:
            cleaner._stats_inc('filecache')
            cleaner._fc_fail_streak = 0
            cleaner._fc_backoff_until = 0.0
        elif not ok:
            cleaner._op_fail_note('filecache')
            cleaner._fc_fail_streak = int(getattr(cleaner, '_fc_fail_streak', 0) or 0) + 1
            if cleaner._fc_fail_streak >= 3:
                cleaner._fc_backoff_until = now + 600.0
        return ok
    except Exception as e:
        cleaner._fc_fail_streak = int(getattr(cleaner, '_fc_fail_streak', 0) or 0) + 1
        if cleaner._fc_fail_streak >= 3:
            cleaner._fc_backoff_until = now + 600.0
        return False


def run_combine(cleaner, result):
    try:
        t0 = time.perf_counter()
        ok, pages, ms, _status = winapi.combine_physical_memory()
        el = time.perf_counter() - t0
        result['combine_pages'] += int(pages or 0)
        result['combine_ms'] += float(ms or 0.0)
        try:
            cleaner._note_combine_result(ok, pages, ms)
        except Exception:
            pass
        _rec(result, 'combine', 1, 0, 0, el, ok=ok, success=1 if ok else 0,
             extra={'pages': int(pages or 0), 'combine_ms': float(ms or 0.0)})
        return ok
    except Exception as e:
        return False


# ── 计划层：唯一 owner / 顺序 / 配对规则 ──

def reclaim_transaction(cleaner, mode, operations, *, base=False, game=False):
    """full/extreme Reclaim：target=global→(shell fallback)→modified→standby；base=modified→standby。
    global/shell EWS 需 ws+modified 同时授权（避免只制造脏页不写回）。"""
    r = _new('reclaim')
    auth = auth_ops(mode, operations)
    if game or cleaner.game_mode:
        return r
    want_ws = 'ws' in auth
    want_mod = 'modified' in auth
    want_sb = 'standby' in auth
    _pol = get_policy(mode)
    if not base and want_ws and want_mod and _pol.global_ws:
        g_ok, _gf, _ge = run_global(cleaner, r)
        if not g_ok and _pol.system_shell:
            run_shell(cleaner, r, source='reclaim', protect_foreground=_pol.foreground_protect, include_dwm=True)
    if want_mod:
        run_modified(cleaner, r)
    if want_sb:
        sb_ok = run_standby_full(cleaner, r)
        if not sb_ok:
            run_standby_low(cleaner, r)
    return r


def memory_base(cleaner, mode, operations, *, game=False):
    """Memory base：normal/deep 拥有 modified/standby；full/extreme 只 self/registry。"""
    r = _new('mem')
    auth = auth_ops(mode, operations)
    if self_allowed(mode, auth):
        run_self(cleaner, r)
    if mode in ('normal', 'deep'):
        if not game:
            if 'modified' in auth:
                run_modified(cleaner, r)
            if 'standby' in auth:
                if not run_standby_full(cleaner, r):
                    run_standby_low(cleaner, r)
        elif 'standby' in auth:
            run_standby_low(cleaner, r)
    else:
        if (game or cleaner.game_mode) and 'standby' in auth:
            run_standby_low(cleaner, r)
    if 'registry' in auth:
        run_registry(cleaner, r)
    return r


def reclaim_base(cleaner, mode, operations, *, game=False):
    """full/extreme 基础覆盖：main 后一次 modified→standby（无 global；游戏跳过）。"""
    r = _new('reclaim')
    if game or cleaner.game_mode:
        return r
    auth = auth_ops(mode, operations)
    if 'modified' in auth:
        run_modified(cleaner, r)
    if 'standby' in auth:
        if not run_standby_full(cleaner, r):
            run_standby_low(cleaner, r)
    return r


def memory_target(cleaner, mode, operations, *, game=False, shell_due=False):
    """normal/deep 目标：deep 可含 shell（在 modified 之前）；无 global。"""
    r = _new('mem')
    if game or cleaner.game_mode:
        return r
    auth = auth_ops(mode, operations)
    want_ws = 'ws' in auth
    want_mod = 'modified' in auth
    want_sb = 'standby' in auth
    _pol = get_policy(mode)
    if mode in ('deep', 'full') and want_ws and want_mod and shell_due and _pol.system_shell:
        # D4-L1.3：full 的壳层路径（保护前台、include_dwm=False）；全局 EWS 只留 extreme
        run_shell(cleaner, r, source='mem', protect_foreground=_pol.foreground_protect, include_dwm=False)
    if want_mod:
        run_modified(cleaner, r)
    if want_sb:
        if not run_standby_full(cleaner, r):
            run_standby_low(cleaner, r)
    return r


def io_round(cleaner, mode, operations, *, game=False):
    """IO/Cache 辅助 lane：volume→filecache；不入 cycle_freed。"""
    r = _new('io')
    auth = auth_ops(mode, operations)
    if game or cleaner.game_mode:
        return r
    if 'volume' in auth:
        run_volume(cleaner, r)
    if 'filecache' in auth:
        run_filecache(cleaner, r)
    return r


def combine_round(cleaner, result, combine_enabled=True):
    if combine_allowed(cleaner._last_mode or 'normal', combine_enabled):
        try:
            if cleaner._combine_eligible():
                run_combine(cleaner, result)
        except Exception as e:
            pass
    return result


def emergency_round(cleaner, operations, *, game=False):
    """紧急：进程走 full 参数（调用方负责），系统只做 self/registry/modified/standby，
    不做 global/IO/Combine（避免长磁盘与重复全局）。"""
    r = _new('emergency')
    auth = auth_ops('full', operations)
    if self_allowed('full', auth):
        run_self(cleaner, r)
    if not game:
        if 'modified' in auth:
            run_modified(cleaner, r)
        if 'standby' in auth:
            if not run_standby_full(cleaner, r):
                run_standby_low(cleaner, r)
    elif 'standby' in auth:
        run_standby_low(cleaner, r)
    if 'registry' in auth:
        run_registry(cleaner, r)
    return r


def manual_round(cleaner, mode, operations, *, game=False, combine_enabled=True):
    """手动/CLI 单次系统事务：进程由调用方先跑；此处系统只执行一次。"""
    out = _new('manual')
    mem = memory_base(cleaner, mode, operations, game=game)
    out['records'].extend(mem['records'])
    out['freed'] += mem['freed']
    if mode in ('full', 'extreme') and not game:
        if mode == 'full':
            # D4-L1.3：full 系统事务改走 memory_target（壳层保前台/跳 dwm + modified + standby），无 global
            rec = memory_target(cleaner, mode, operations, game=False, shell_due=True)
        else:
            rec = reclaim_transaction(cleaner, mode, operations, base=False, game=False)
        out['records'].extend(rec['records'])
        out['freed'] += rec['freed']
        out['global_rounds'] += rec['global_rounds']
        out['global_freed'] += rec['global_freed']
        out['shell_rounds'] += rec['shell_rounds']
        out['shell_freed'] += rec['shell_freed']
    io = io_round(cleaner, mode, operations, game=game)
    out['records'].extend(io['records'])
    out['aux_freed'] += io['aux_freed']
    if mode in ('full', 'extreme') and not (game or cleaner.game_mode):
        combine_round(cleaner, out, combine_enabled)
    return out
