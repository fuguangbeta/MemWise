import ctypes, ctypes.wintypes as w, os, time, math, threading, functools
import sys

TH32CS_SNAPPROCESS = 2
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_SET_QUOTA = 0x0100
PROCESS_SET_INFORMATION = 0x0200
PROCESS_TERMINATE = 0x0001
PROCESS_VM_READ = 0x0010
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD),("cntUsage", w.DWORD),("th32ProcessID", w.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),("th32ModuleID", w.DWORD),("cntThreads", w.DWORD),
        ("th32ParentProcessID", w.DWORD),("pcPriClassBase", w.LONG),("dwFlags", w.DWORD),
        ("szExeFile", w.WCHAR * 260)]

class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", w.DWORD),("dwMemoryLoad", w.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", w.DWORD),("PageFaultCount", w.DWORD),("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),("PrivateUsage", ctypes.c_size_t)]

class PROCESS_MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
    _fields_ = [("MemoryPriority", w.ULONG)]

class FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", w.DWORD),("dwHighDateTime", w.DWORD)]

class IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong)]

class LUID(ctypes.Structure):
    _fields_ = [("LowPart", w.DWORD), ("HighPart", w.LONG)]

class LUID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Luid", LUID), ("Attributes", w.DWORD)]

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
NtQuerySystemInformation = ntdll.NtQuerySystemInformation
NtQuerySystemInformation.argtypes = [w.LONG, ctypes.c_void_p, w.ULONG, ctypes.POINTER(w.ULONG)]
NtQuerySystemInformation.restype = w.LONG
NtSetSystemInformation = ntdll.NtSetSystemInformation; NtSetSystemInformation.argtypes=[w.INT,ctypes.c_void_p,w.ULONG]; NtSetSystemInformation.restype=w.LONG
# Nt 直通（2026-08-11 实验：K32 SetProcessInformation 本机全返回 87，EcoQoS/MemoryPriority 原实现静默失效）
NtSetInformationProcess = ntdll.NtSetInformationProcess
NtSetInformationProcess.argtypes = [w.HANDLE, w.INT, ctypes.c_void_p, w.ULONG]
NtSetInformationProcess.restype = w.LONG
# P36：psapi 非 KnownDLL，绝对路径加载防便携目录 DLL 劫持
_SYS32_W = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")
psapi = ctypes.WinDLL(os.path.join(_SYS32_W, "psapi.dll"), use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
adv32 = ctypes.WinDLL("advapi32", use_last_error=True)

# --- 函数绑定 ---
CreateToolhelp32Snapshot = k32.CreateToolhelp32Snapshot; CreateToolhelp32Snapshot.argtypes=[w.DWORD,w.DWORD]; CreateToolhelp32Snapshot.restype=w.HANDLE
Process32FirstW = k32.Process32FirstW; Process32FirstW.argtypes=[w.HANDLE,ctypes.POINTER(PROCESSENTRY32W)]; Process32FirstW.restype=w.BOOL
Process32NextW = k32.Process32NextW; Process32NextW.argtypes=[w.HANDLE,ctypes.POINTER(PROCESSENTRY32W)]; Process32NextW.restype=w.BOOL
OpenProcess = k32.OpenProcess; OpenProcess.argtypes=[w.DWORD,w.BOOL,w.DWORD]; OpenProcess.restype=w.HANDLE
CloseHandle = k32.CloseHandle; CloseHandle.argtypes=[w.HANDLE]; CloseHandle.restype=w.BOOL
WaitForSingleObject = k32.WaitForSingleObject; WaitForSingleObject.argtypes=[w.HANDLE, w.DWORD]; WaitForSingleObject.restype=w.DWORD
MoveFileExW = k32.MoveFileExW; MoveFileExW.argtypes=[w.LPCWSTR, w.LPCWSTR, w.DWORD]; MoveFileExW.restype=w.BOOL
MOVEFILE_REPLACE_EXISTING = 0x1
MOVEFILE_WRITE_THROUGH = 0x8


def replace_file_atomic(src, dst):
    """原子替换文件（MoveFileEx + REPLACE_EXISTING + WRITE_THROUGH）——更新助手专用。

    用"一步换名"而不是"删除+复制"：后者会留下"目标文件不存在"的窗口（此时用户双击会失败）。
    返回是否成功；失败原因交给调用方（多为文件被占用或权限不足）。"""
    try:
        return bool(MoveFileExW(str(src), str(dst), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
    except Exception:
        return False
GetCurrentProcess = k32.GetCurrentProcess; GetCurrentProcess.argtypes=[]; GetCurrentProcess.restype=w.HANDLE
CreateFileW = k32.CreateFileW; CreateFileW.argtypes=[w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]; CreateFileW.restype=w.HANDLE
FlushFileBuffers = k32.FlushFileBuffers; FlushFileBuffers.argtypes=[w.HANDLE]; FlushFileBuffers.restype=w.BOOL
OpenProcessToken = k32.OpenProcessToken; OpenProcessToken.argtypes=[w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]; OpenProcessToken.restype=w.BOOL
LookupPrivilegeValueW = adv32.LookupPrivilegeValueW; LookupPrivilegeValueW.argtypes=[w.LPCWSTR, w.LPCWSTR, ctypes.POINTER(LUID)]; LookupPrivilegeValueW.restype=w.BOOL
AdjustTokenPrivileges = adv32.AdjustTokenPrivileges; AdjustTokenPrivileges.argtypes=[w.HANDLE, w.BOOL, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, ctypes.c_void_p]; AdjustTokenPrivileges.restype=w.BOOL
EmptyWorkingSet = psapi.EmptyWorkingSet; EmptyWorkingSet.argtypes=[w.HANDLE]; EmptyWorkingSet.restype=w.BOOL
TerminateProcess = k32.TerminateProcess; TerminateProcess.argtypes=[w.HANDLE, w.UINT]; TerminateProcess.restype=w.BOOL
GetProcessTimes = k32.GetProcessTimes; GetProcessTimes.argtypes=[w.HANDLE,ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME)]; GetProcessTimes.restype=w.BOOL
GetProcessIoCounters = k32.GetProcessIoCounters; GetProcessIoCounters.argtypes=[w.HANDLE,ctypes.POINTER(IO_COUNTERS)]; GetProcessIoCounters.restype=w.BOOL
GetSystemTimes = k32.GetSystemTimes; GetSystemTimes.argtypes=[ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME),ctypes.POINTER(FILETIME)]; GetSystemTimes.restype=w.BOOL
GlobalMemoryStatusEx = k32.GlobalMemoryStatusEx; GlobalMemoryStatusEx.argtypes=[ctypes.POINTER(MEMORYSTATUSEX)]; GlobalMemoryStatusEx.restype=w.BOOL
GetProcessMemoryInfo = psapi.GetProcessMemoryInfo; GetProcessMemoryInfo.argtypes=[w.HANDLE,ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),w.DWORD]; GetProcessMemoryInfo.restype=w.BOOL
GetForegroundWindow = u32.GetForegroundWindow; GetForegroundWindow.argtypes=[]; GetForegroundWindow.restype=w.HANDLE
GetSystemMetrics = u32.GetSystemMetrics; GetSystemMetrics.argtypes=[w.INT]; GetSystemMetrics.restype=w.INT
GetWindowThreadProcessId = u32.GetWindowThreadProcessId; GetWindowThreadProcessId.argtypes=[w.HANDLE,ctypes.POINTER(w.DWORD)]; GetWindowThreadProcessId.restype=w.DWORD
IsWindowVisible = u32.IsWindowVisible; IsWindowVisible.argtypes=[w.HANDLE]; IsWindowVisible.restype=w.BOOL
SetWindowLongPtrW = u32.SetWindowLongPtrW; SetWindowLongPtrW.argtypes=[w.HANDLE, w.INT, ctypes.c_void_p]; SetWindowLongPtrW.restype=ctypes.c_void_p
GetWindowLongPtrW = u32.GetWindowLongPtrW; GetWindowLongPtrW.argtypes=[w.HANDLE, w.INT]; GetWindowLongPtrW.restype=ctypes.c_void_p
GetParent = u32.GetParent; GetParent.argtypes=[w.HANDLE]; GetParent.restype=w.HANDLE
SetWindowPos = u32.SetWindowPos; SetWindowPos.argtypes=[w.HANDLE, w.HANDLE, w.INT, w.INT, w.INT, w.INT, w.UINT]; SetWindowPos.restype=w.BOOL

# 2026-11-25 用户定稿：全界面固定大小、不能全屏、不能拖边框拉伸
GWL_STYLE = -16
WS_MAXIMIZEBOX = 0x00010000
WS_THICKFRAME = 0x00040000
WS_MAXIMIZE = 0x01000000
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020


def parent_hwnd(hwnd):
    """Tk 的 winfo_id 是 client 窗口；标题栏/边框样式要发给 wrapper 顶层窗口。"""
    try:
        p = GetParent(w.HANDLE(int(hwnd)))
        return int(p) if p else int(hwnd)
    except Exception:
        return int(hwnd)


def get_window_style(hwnd):
    try:
        return int(GetWindowLongPtrW(w.HANDLE(int(hwnd)), GWL_STYLE) or 0)
    except Exception:
        return 0


def disable_maximize_resize(hwnd):
    """去掉最大化框与可拉伸边框（幂等）。返回 True=已应用。"""
    try:
        h = w.HANDLE(parent_hwnd(hwnd))
        st = get_window_style(h)
        st &= ~(WS_MAXIMIZEBOX | WS_THICKFRAME | WS_MAXIMIZE)
        SetWindowLongPtrW(h, GWL_STYLE, ctypes.c_void_p(st))
        SetWindowPos(h, None, 0, 0, 0, 0,
                     SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
        return True
    except Exception:
        return False
CallWindowProcW = u32.CallWindowProcW; CallWindowProcW.argtypes=[ctypes.c_void_p, w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.c_void_p]; CallWindowProcW.restype=ctypes.c_void_p
# K32 官方通道（跨机器保留：本机 Win11 26100 实测全失效 87，但其他系统可能正常——
# 双通道策略：K32 优先（可反复设置/恢复），失败回退 Nt 直通兜底）
SetProcessInformation = k32.SetProcessInformation; SetProcessInformation.argtypes=[w.HANDLE,w.DWORD,ctypes.c_void_p,w.DWORD]; SetProcessInformation.restype=w.BOOL
GetDriveTypeW = k32.GetDriveTypeW; GetDriveTypeW.argtypes=[w.LPCWSTR]; GetDriveTypeW.restype=w.UINT
RegisterHotKey = u32.RegisterHotKey; RegisterHotKey.argtypes=[w.HANDLE,w.INT,w.UINT,w.UINT]; RegisterHotKey.restype=w.BOOL
UnregisterHotKey = u32.UnregisterHotKey; UnregisterHotKey.argtypes=[w.HANDLE,w.INT]; UnregisterHotKey.restype=w.BOOL
GetLastInputInfo = u32.GetLastInputInfo; GetLastInputInfo.argtypes=[ctypes.c_void_p]; GetLastInputInfo.restype=w.BOOL
RegisterEventSourceW = adv32.RegisterEventSourceW; RegisterEventSourceW.argtypes=[w.LPCWSTR,w.LPCWSTR]; RegisterEventSourceW.restype=w.HANDLE
ReportEventW = adv32.ReportEventW; ReportEventW.argtypes=[w.HANDLE,w.WORD,w.WORD,w.DWORD,w.HANDLE,w.WORD,w.DWORD,ctypes.c_void_p,ctypes.c_void_p]; ReportEventW.restype=w.BOOL
DeregisterEventSource = adv32.DeregisterEventSource; DeregisterEventSource.argtypes=[w.HANDLE]; DeregisterEventSource.restype=w.BOOL

def _ft_to_ns(ft):
    return (ft.dwHighDateTime << 32) + ft.dwLowDateTime

def enum_processes():
    snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE: return []
    try:
        pe = PROCESSENTRY32W(); pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        if not Process32FirstW(snap, ctypes.byref(pe)): return []
        r = []
        while True:
            r.append((pe.th32ProcessID, str(pe.szExeFile), pe.th32ParentProcessID))
            if not Process32NextW(snap, ctypes.byref(pe)): break
        return r
    finally:
        CloseHandle(snap)

def get_commit_info():
    """提交压力：CommitTotal/CommitLimit（GetPerformanceInfo）。

    avail 包含待机页，单看 avail 会把「可复用缓存」误判为宽松；
    提交压力反映真实缺口（应用申请了但物理装不下的量）。
    失败返回 None，调用方按可用内存口径回退。
    """
    try:
        pi = PERFORMANCE_INFORMATION()
        pi.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
        if GetPerformanceInfo(ctypes.byref(pi), pi.cb):
            ps = max(1, int(pi.PageSize))
            total = int(pi.CommitTotal) * ps
            limit = int(pi.CommitLimit) * ps
            if total > 0 and limit > 0:
                return {"commit": total, "limit": limit, "ratio": total / float(limit)}
    except Exception:
        pass
    return None


def get_memory_status():
    ms = MEMORYSTATUSEX(); ms.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if GlobalMemoryStatusEx(ctypes.byref(ms)):
        return {"pct": ms.dwMemoryLoad, "total": ms.ullTotalPhys, "avail": ms.ullAvailPhys, "used": ms.ullTotalPhys - ms.ullAvailPhys}


# 机器内存标度（2026-10-16）：S = 总物理内存 / 参照机 16 GB，夹取 [0.5, 4.0]。
# 依据：固定绝对值阈值在不同内存规模的机器上语义失衡——实测 8MB 收益闸命中率跨 k=0.25~4 为
# 6.8%→49.7%（7.3× 漂移）、50MB 档 17×、256MB 下限从 0% 到 5.1%；按 S 缩放后各档恒定。
# 仅用于「按机器规模相对判断」的**尺寸类**阈值；语义为"划不划算"的代价类阈值
# （WS 低限 MIN_WS_BYTES / PF 允许量 / KB/s 门 / 收益量级类）**不缩放**。
# 读不到或数值异常 ⇒ 1.0（回到固定绝对值行为，绝不产生 0/负值）。本机 S=1 ⇒ 逐位不变。
_S_REFERENCE_BYTES = 16 << 30


def get_window_dpi(hwnd=None):
    """窗口当前 DPI（2026-12-10 DPI 适配）。
    Win10+ 用 GetDpiForWindow（per-monitor 感知下随窗口所在显示器变化）；
    失败回退 GetDeviceCaps(LOGPIXELSX)；再失败回退 96（100%）。"""
    try:
        if hwnd:
            _u = ctypes.windll.user32
            _u.GetDpiForWindow.restype = w.UINT
            _u.GetDpiForWindow.argtypes = [w.HWND]
            dpi = int(_u.GetDpiForWindow(int(hwnd)))
            if dpi > 0:
                return dpi
    except Exception:
        pass
    try:
        _u = ctypes.windll.user32
        hdc = _u.GetDC(0)
        try:
            dpi = int(_u.GetDeviceCaps(hdc, 88))   # LOGPIXELSX
        finally:
            _u.ReleaseDC(0, hdc)
        if dpi > 0:
            return dpi
    except Exception:
        pass
    return 96


def memory_scale():
    """机器内存标度 S（见上方说明）。异常一律回退 1.0。"""
    try:
        st = get_memory_status() or {}
        total = float(st.get("total") or 0)
        if not (total >= (1 << 30)):      # 读不到 / 小于 1GB：视为不可信
            return 1.0
        s = total / _S_REFERENCE_BYTES
        if not (s == s) or s <= 0:        # NaN / 非正
            return 1.0
        # 量化到 0.25 步：①常见容量（8/16/32/64GB）落在整齐档位；②本机 ullTotalPhys 为 15.73GiB
        # （"16GB 机"的可用值）⇒ 原样算出 0.983 会破坏"本机逐位不变"，量化后恰为 1.0 ✔
        return max(0.5, min(4.0, round(s * 4) / 4.0))
    except Exception:
        return 1.0

# ── GetPerformanceInfo（SystemCache 精确测量文件缓存，filecache 释放量统计用）──
class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("CommitTotal", ctypes.c_size_t), ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t), ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t), ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t), ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t), ("PageSize", ctypes.c_size_t),
        ("HandleCount", w.DWORD), ("ProcessCount", w.DWORD), ("ThreadCount", w.DWORD)]

GetPerformanceInfo = psapi.GetPerformanceInfo
GetPerformanceInfo.argtypes = [ctypes.POINTER(PERFORMANCE_INFORMATION), w.DWORD]
GetPerformanceInfo.restype = w.BOOL

def get_performance_info():
    """系统性能信息（PSAPI）：SystemCache 反映文件缓存占用（页数 × page_size 转字节；
    filecache 释放量精确测量用，不受其他进程内存分配干扰）"""
    pi = PERFORMANCE_INFORMATION(); pi.cb = ctypes.sizeof(PERFORMANCE_INFORMATION)
    if GetPerformanceInfo(ctypes.byref(pi), ctypes.sizeof(pi)):
        ps = pi.PageSize
        return {"system_cache": pi.SystemCache * ps, "physical_avail": pi.PhysicalAvailable * ps,
                "page_size": ps}
    return None



def get_process_memory(pid):
    """获取进程内存信息。先用标准权限查询，失败时回退到受限查询。"""
    h = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        h = OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h: return None
    try:
        pmc = PROCESS_MEMORY_COUNTERS_EX(); pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
        if GetProcessMemoryInfo(h, ctypes.byref(pmc), ctypes.sizeof(pmc)):
            return {"ws": pmc.WorkingSetSize, "pf": pmc.PageFaultCount, "priv": pmc.PrivateUsage}
        return None
    finally:
        CloseHandle(h)

def get_foreground_pid():
    hwnd = GetForegroundWindow(); pid = w.DWORD()
    GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value

# ── 可见窗口枚举（窗口状态采集：有可见窗口的后台程序=用户可能随时切回，清理冷却更长）──
# IsWindowVisible 对最小化窗口返回 True（最小化仍属"可见状态"）——覆盖可见+最小化两类
_WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HANDLE, w.LPARAM)

def enum_visible_window_pids():
    """枚举所有可见顶层窗口的 PID 集合（含最小化；调用方按需缓存——窗口状态变化慢）"""
    pids = set()
    @_WNDENUMPROC
    def _cb(hwnd, lparam):
        try:
            if IsWindowVisible(hwnd):
                pid = w.DWORD()
                GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value:
                    pids.add(pid.value)
        except Exception:
            pass
        return True
    try:
        EnumWindows = u32.EnumWindows
        EnumWindows.argtypes = [_WNDENUMPROC, w.LPARAM]
        EnumWindows.restype = w.BOOL
        EnumWindows(_cb, 0)
    except Exception:
        pass
    return pids

def get_process_times(pid):
    """进程时间（FILETIME 100ns 单位；与 get_all_processes_memory 同源）。
    create 供 PID 复用防护使用——两条路径（批量/回退）都必须提供，否则复用防护会随
    数据源切换而静默失效（2026-09-11 审查 F42 附修）"""
    h = OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not h: return None
    try:
        ct, et, kt, ut = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
            return {"create": _ft_to_ns(ct), "kernel": _ft_to_ns(kt), "user": _ft_to_ns(ut)}
        return None
    finally:
        CloseHandle(h)

def get_process_io_counters(pid):
    """进程累计 IO 字节数（读+写，GetProcessIoCounters 累计计数）——IO 活跃判定用；
    速率需调用方与上次采样差分。失败（权限/退出）返回 None"""
    h = OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        io = IO_COUNTERS()
        if GetProcessIoCounters(h, ctypes.byref(io)):
            return io.ReadTransferCount + io.WriteTransferCount
        return None
    finally:
        CloseHandle(h)

def get_system_times():
    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
    if GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return {"idle": _ft_to_ns(idle), "kernel": _ft_to_ns(kernel), "user": _ft_to_ns(user)}
    return None

def empty_ws_ex(pid):
    """EmptyWorkingSet + 状态分类：ok / denied / gone / failed。
    最小权限优先，失败回退 QUERY_INFORMATION；denied/gone 不是真实失败。"""
    h = OpenProcess(0x1000 | 0x0100, False, pid)  # QUERY_LIMITED | SET_QUOTA
    if not h:
        h = OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA, False, pid)
    if not h:
        _e = ctypes.get_last_error()
        return ("denied" if _e == 5 else "gone" if _e == 87 else "failed", _e)
    try:
        if EmptyWorkingSet(h):
            return ("ok", 0)
        _e = ctypes.get_last_error()
        return ("denied" if _e == 5 else "gone" if _e == 87 else "failed", _e)
    finally:
        CloseHandle(h)


def empty_ws(pid):
    return empty_ws_ex(pid)[0] == "ok"


def empty_all_working_sets():
    """MemoryEmptyWorkingSets：系统级全进程 WS 清空（仅 Extreme 模式调用）。"""
    try:
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        info = w.ULONG(2)  # MemoryEmptyWorkingSets = 2 (PHNT standard)
        return NtSetSystemInformation(80, ctypes.byref(info), ctypes.sizeof(info)) == 0
    except Exception:
        return False


def terminate_process(pid, exit_code=1):
    """终止指定进程（管理员权限可强制结束）"""
    h = OpenProcess(PROCESS_TERMINATE, False, pid)
    if not h:
        return False
    try:
        return bool(TerminateProcess(h, exit_code))
    finally:
        CloseHandle(h)


def set_memory_priority(pid, level=0):
    """设置进程内存优先级 (0=最低, 4=正常)。双通道：
    K32 官方通道优先（SetProcessInformation 类 0 = ProcessMemoryPriority，文档值——
    2026-08-30 实验证实可用且可反复设置/恢复，5→4→5 全部 TRUE）；失败回退
    Nt 类 42 (ProcessMemoryPriority, PHNT)——Nt 通道每进程仅可设置一次
    （二次恒 STATUS_ALREADY_COMPLETE）。低优先级进程的页面在内存紧张时被系统优先回收。"""
    h = OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not h:
        return False
    try:
        _lvl = max(0, min(5, level))
        info = PROCESS_MEMORY_PRIORITY_INFORMATION(_lvl)
        if SetProcessInformation(h, 0, ctypes.byref(info), ctypes.sizeof(info)):
            # 2026-12-15（D11-L1.2）：K32 成功同样算“已设置”，写入缓存供后续
            # K32 失效转 Nt 的 ALREADY_COMPLETE 分支判定；超上限逐出最旧而非清空。
            _NT_PRI_LAST[pid] = _lvl
            while len(_NT_PRI_LAST) > 4096:
                _NT_PRI_LAST.pop(next(iter(_NT_PRI_LAST)), None)
            return True
        # K32 失效 → Nt 42 直通（ALREADY_COMPLETE 掩码判定同 EcoQoS）
        v = w.ULONG(_lvl)
        ret = NtSetInformationProcess(h, 42, ctypes.byref(v), ctypes.sizeof(v))
        if ret == 0:
            _NT_PRI_LAST[pid] = _lvl
            while len(_NT_PRI_LAST) > 4096:   # 2026-12-15：逐出最旧，避免已设进程全部失忆
                _NT_PRI_LAST.pop(next(iter(_NT_PRI_LAST)), None)
            return True
        if (ret & 0xFFFFFFFF) == 0xC0000048:
            # 2026-12-10 第 5 段 B2-2：ALREADY_COMPLETE 只在「本次要设的值＝上次成功设的值」
            # 时才算成功；否则值没变、界面却显示已恢复。
            return _NT_PRI_LAST.get(pid) == _lvl
        return False
    finally:
        CloseHandle(h)

# ── EcoQoS (ProcessPowerThrottling) ──
# Win11 引入的节能标记。标记为 EcoQoS 后系统会主动降低 CPU 频率
# 并更积极回收该进程的物理内存页。纯操作系统级提示，零副作用。
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 1

class PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
    _fields_ = [("Version", w.ULONG), ("ControlMask", w.ULONG), ("StateMask", w.ULONG)]

def set_eco_qos(pid, enable=True):
    """标记进程为 EcoQoS(节能)或恢复正常。双通道：
    K32 官方通道优先（SetProcessInformation 类 4 = ProcessPowerThrottling，文档值——
    2026-08-30 实验证实可用且 enable/disable 可反复切换）；失败回退 Nt 类 15 直通。
    EcoQoS 让系统更积极回收该进程的物理内存页。纯性能提示，不影响调度正确性。
    0xC0000048（STATUS_ALREADY_COMPLETE）= 目标状态已达成，同样视为成功（仅 Nt 通道）"""
    h = OpenProcess(PROCESS_SET_INFORMATION, False, pid)
    if not h:
        return False
    try:
        state = PROCESS_POWER_THROTTLING_STATE(
            PROCESS_POWER_THROTTLING_CURRENT_VERSION,
            PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
            PROCESS_POWER_THROTTLING_EXECUTION_SPEED if enable else 0
        )
        if SetProcessInformation(h, 4, ctypes.byref(state), ctypes.sizeof(state)):
            return True
        # K32 失效 → Nt 类 15 直通（ALREADY_COMPLETE 掩码比较：LONG 有符号返回需掩码）
        ret = NtSetInformationProcess(h, 15, ctypes.byref(state), ctypes.sizeof(state))
        return ret == 0 or (ret & 0xFFFFFFFF) == 0xC0000048
    finally:
        CloseHandle(h)


def probe_k32_channels():
    """K32 官方双通道可用性试探（环境画像用）——自身进程、即探即还原、零残留。
    ⚠ 必须直调 SetProcessInformation，不经 set_memory_priority/set_eco_qos 封装：
    封装在 K32 失败时会走 Nt 直通兜底，而 Nt 类 42 每进程仅可设置一次（一次性通道
    不能被试探消耗）。K32 失效的机器上两通道运行期走 Nt 兜底（MemoryPriority 一次性、
    EcoQoS 不可撤），回收行为语义不同 ⇒ 该结果是跨机器归因的字段。
    仅在日志开启时被 engine._log_open 调用（关日志用户零开销）。"""

    def _probe(cls_id, info, restore):
        h = OpenProcess(PROCESS_SET_INFORMATION, False, os.getpid())
        if not h:
            return False
        try:
            if not SetProcessInformation(h, cls_id, ctypes.byref(info), ctypes.sizeof(info)):
                return False
            SetProcessInformation(h, cls_id, ctypes.byref(restore), ctypes.sizeof(restore))
            return True
        finally:
            CloseHandle(h)

    try:
        mp = _probe(0, PROCESS_MEMORY_PRIORITY_INFORMATION(4),
                    PROCESS_MEMORY_PRIORITY_INFORMATION(5))
        eco = _probe(4, PROCESS_POWER_THROTTLING_STATE(1, 1, 1),
                     PROCESS_POWER_THROTTLING_STATE(1, 1, 0))
        return mp, eco
    except Exception:
        return False, False


def _try_enable_privilege(name):
    """尝试启用指定权限，成功返回 True"""
    h_token = w.HANDLE()
    TOKEN_QUERY_ADJUST = 0x0028
    if not OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY_ADJUST, ctypes.byref(h_token)):
        return False
    try:
        luid = LUID()
        if not LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        class TP(ctypes.Structure):
            _fields_ = [("PrivilegeCount", w.DWORD), ("Privileges", LUID_AND_ATTRIBUTES * 1)]
        tp = TP()
        tp.PrivilegeCount = 1
        tp.Privileges[0].Luid = luid
        tp.Privileges[0].Attributes = 2
        ok = AdjustTokenPrivileges(h_token, False, ctypes.byref(tp), ctypes.sizeof(tp), None, None)
        if not ok:
            return False
        # ⛔ 必须用 ctypes.get_last_error()：AdjustTokenPrivileges 在“权限不在令牌中”时仍返回
        # TRUE，只把 last-error 置为 1300(ERROR_NOT_ALL_ASSIGNED)。经
        # ctypes.windll.kernel32.GetLastError() 读取会拿到被 ctypes 调用链清零的值 ⇒ 假成功
        # （2026-11-06 实测：本机过滤令牌无 SeIncreaseQuota，旧实现却返回 True）。
        return ctypes.get_last_error() == 0
    finally:
        CloseHandle(h_token)

# --- 新增常量 ---
EVENTLOG_INFORMATION_TYPE = 0x0004
EVENTLOG_WARNING_TYPE = 0x0002
EVENTLOG_ERROR_TYPE = 0x0001

MOD_ALT = 0x0001
MOD_SHIFT = 0x0004
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

NIM_ADD = 0; NIM_MODIFY = 1; NIM_DELETE = 2
NIF_MESSAGE = 1; NIF_ICON = 2; NIF_TIP = 4; NIF_SHOWTIP = 0x00000080
# 计算 NOTIFYICONDATA 真实大小（64位系统下 976字节）
WM_TRAYICON = 0x8001

class NOTIFYICONDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("hWnd", w.HANDLE),
        ("uID", w.UINT),
        ("uFlags", w.UINT),
        ("uCallbackMessage", w.UINT),
        ("hIcon", w.HANDLE),
        ("szTip", w.WCHAR * 128),
        ("dwState", w.DWORD),
        ("dwStateMask", w.DWORD),
        ("szInfo", w.WCHAR * 256),
        ("uVer", w.UINT),
        ("szInfoTitle", w.WCHAR * 64),
        ("dwInfoFlags", w.DWORD),
        ("guid", w.BYTE * 16),
        ("hBalloonIcon", w.HANDLE),  # 真实 x64 结构 976B；缺此字段会只有 968B
    ]

shell32 = ctypes.WinDLL("shell32", use_last_error=True)
Shell_NotifyIconW = shell32.Shell_NotifyIconW
Shell_NotifyIconW.argtypes = [w.DWORD, ctypes.POINTER(NOTIFYICONDATA)]
Shell_NotifyIconW.restype = w.BOOL
ExtractIconExW = shell32.ExtractIconExW
ExtractIconExW.argtypes = [w.LPCWSTR, w.INT, ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), w.UINT]
ExtractIconExW.restype = w.UINT

LoadIconW = u32.LoadIconW
LoadIconW.argtypes = [w.HANDLE, ctypes.c_void_p]
LoadIconW.restype = w.HANDLE
LoadImageW = u32.LoadImageW
LoadImageW.argtypes = [w.HANDLE, w.LPCWSTR, w.UINT, w.INT, w.INT, w.UINT]
LoadImageW.restype = w.HANDLE

def empty_standby():
    """清空 Standby 列表 — MemoryPurgeStandbyList = 4 (PHNT standard)"""
    try:
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        info = w.ULONG(4)  # MemoryPurgeStandbyList (PHNT standard)
        return NtSetSystemInformation(80, ctypes.byref(info), ctypes.sizeof(info)) == 0
    except Exception:
        return False



# SYSTEM_PROCESS_INFORMATION 布局候选（x64）：(pid_off, ws_off, priv_off, user_off, kernel_off, create_off)
# 微软可能增删字段改变布局（实测 Win11 24H2+ 为 0x50/0x90/0xB8，旧版为 0x68/0x1F8/0x210），
# 用自身进程交叉校验动态选表，跨版本兼容；CPU 时间/创建时间偏移（0x28/0x30/0x20）自 Win10 稳定，
# 仍以自身进程 CPU 时间交叉校验兜底
_SPI_LAYOUTS = (
    (0x50, 0x90, 0xB8, 0x28, 0x30, 0x20),   # Win11 24H2+ 实测布局
    (0x68, 0x1F8, 0x210, 0x28, 0x30, 0x20),  # Win10 2004+ / Win11 早期
    (0x68, 0x1E8, 0x200, 0x28, 0x30, 0x20),  # Win10 1809-1903 附近
    (0x68, 0x1C8, 0x1E0, 0x28, 0x30, 0x20),  # 更早版本
)
_spi_layout = None  # 模块级缓存：首次自校验后锁定；False = 已确认全候选不匹配（防每轮重复重试）
_SPI_LOCK = threading.Lock()  # 11.1：多 Sniffer 并发首次解析只允许一个进入

def _locked_spi(fn):
    @functools.wraps(fn)
    def _wrap(*a, **k):
        with _SPI_LOCK:
            return fn(*a, **k)
    return _wrap


@_locked_spi
def _resolve_spi_layout(buf, ret_len):
    """用自身进程的已知 PID/WS/CPU 时间交叉校验，选定结构布局（失败返回 None，调用方有兜底）。
    单位口径（2026-09-11 审查 F42 修复）：缓冲区内的 KernelTime/UserTime 与 get_process_times()
    同为 FILETIME 100ns 单位——旧实现把缓冲值 ×100 与未换算的自身值比较（差 100 倍），
    使"自证"只在进程 CPU 时间 ≤ 约 50 ms 时偶然通过；一旦进程已运行稍久（GUI 真实启动序列
    实测 kernel 171.9 ms），布局永远解析失败 ⇒ 批量快照整条链路失效（退回逐进程 OpenProcess、
    create 恒空 ⇒ PID 复用防护与锚点代际隔离双双失效）。现两侧同单位比较，不再依赖调用时机。"""
    global _spi_layout
    if _spi_layout is not None:
        return _spi_layout or None
    import os
    self_pid = os.getpid()
    self_ws = 0
    self_kt = self_ut = None
    try:
        m = get_process_memory(self_pid)
        self_ws = m["ws"] if m else 0
        t = get_process_times(self_pid)
        if t:
            self_kt, self_ut = t["kernel"], t["user"]
    except Exception:
        pass
    if self_ws <= 0:
        return None
    for pid_off, ws_off, priv_off, user_off, kernel_off, create_off in _SPI_LAYOUTS:
        off = 0
        while off < ret_len.value:
            ne = ctypes.c_uint32.from_buffer(buf, off).value
            pid = ctypes.c_size_t.from_buffer(buf, off + pid_off).value
            if pid == self_pid:
                ws = ctypes.c_size_t.from_buffer(buf, off + ws_off).value
                if abs(ws - self_ws) <= (1 << 20):  # 1MB 容差（两次读取间瞬时抖动）
                    if self_kt is not None:
                        # CPU 时间交叉校验（同单位 100ns；容差 50ms = 500000）
                        kt = ctypes.c_ulonglong.from_buffer(buf, off + kernel_off).value
                        ut = ctypes.c_ulonglong.from_buffer(buf, off + user_off).value
                        if abs(kt - self_kt) > 500_000 or abs(ut - self_ut) > 500_000:
                            break  # 该候选布局 CPU 偏移不符，试下一个
                    _spi_layout = (pid_off, ws_off, priv_off, user_off, kernel_off, create_off)
                    return _spi_layout
            if ne == 0:
                break
            off += ne
    _spi_layout = False  # 全部候选不匹配：缓存失败态，调用方据此走回退路径且不再重复重试
    # 机器级永久降级 ⇒ crash 通道一次性留痕（不受日志开关门控；下次开启日志自动并入统一
    # 日志）——跨机器报障时这是"快照变慢/学习变笨"类问题的唯一线索（winapi 层无日志体系）
    try:
        from core.engine import _event_log
        _why = "；缓冲不足（系统信息超过 1MB 且扩容未完成）" if LAST_SNAPSHOT_BUFFER_SHORT else ""
        _event_log("系统环境: 批量快照布局自校验失败（Windows build %d）%s，已回退逐进程采集模式（快照开销上升，防护能力维持）"
                   % (get_os_build(), _why))
    except Exception:
        pass
    return None

# 2026-12-10 第 5 段 B2：跨函数状态（模块级，勿放进函数）
_NT_PRI_LAST = {}                  # pid -> 上次经 Nt 通道成功设置的内存优先级
LAST_SNAPSHOT_BUFFER_SHORT = False  # 最近一次批量快照是否因缓冲不足而重试


def get_all_processes_memory():
    """Returns {pid: {"ws":bytes, "priv":bytes, "pf":0, "kernel":ns, "user":ns, "create":ns}}
    for ALL processes via NtQuerySystemInformation —— 内存 + CPU 时间 + 创建时间一次批量获取
    （sniffer 无需再逐进程 OpenProcess 读 CPU 时间；create 供 PID 复用检测）。
    No OpenProcess needed -- works with protected processes like AV.
    布局运行时自校验跨版本兼容；内置重试(×3)和条目上限(8192)。"""
    global LAST_SNAPSHOT_BUFFER_SHORT
    LAST_SNAPSHOT_BUFFER_SHORT = False   # 2026-12-10：语义是「最近一次」，每次调用复位
    MAX_RETRIES = 3
    MAX_ITEMS = 8192
    buf_size = 1 << 20  # 1MB 起始缓冲（2026-12-10：移出重试循环——扩容后失败会白付一次 1MB 重试）
    for attempt in range(MAX_RETRIES):
        status = 0; ret_len = w.ULONG()
        while True:
            buf = (ctypes.c_ubyte * buf_size)()
            ret_len = w.ULONG()
            status = NtQuerySystemInformation(5, buf, buf_size, ctypes.byref(ret_len))
            if status == 0:
                break
            if (status & 0xFFFFFFFF) == 0xC0000004:  # STATUS_INFO_LENGTH_MISMATCH
                # 2026-12-10 第 5 段 B2-1：restype 是 w.LONG（有符号），0xC0000004 回来是负数，
                # 原 `status == 0xC0000004` 恒假 ⇒ 缓冲永不扩容。先掩码；且必须至少翻倍，
                # 防 ret_len 异常为 0 时死循环。
                LAST_SNAPSHOT_BUFFER_SHORT = True
                # 上限 64MB（2026-12-10 子代理桩实验：ret_len=0xFFFFFFFF 会一路翻倍到 MemoryError）
                # 2026-12-15（D11-L4.1）：到上限仍不足必须退出内层循环（原来 min 后保持 64MB，
                # 每轮重新分配 64MB 永不返回）；外层最多 MAX_RETRIES 次，有界失败。
                if buf_size >= (64 << 20):
                    break
                buf_size = min(64 << 20, max(int(ret_len.value) + (512 << 10), buf_size * 2))
                continue
            break
        if status != 0:
            continue
        layout = _resolve_spi_layout(buf, ret_len)
        if not layout:
            if _spi_layout is False:
                return {}   # 布局已确认不匹配：直接回退，不再重复 3 次 NtQuery（省重复系统调用）
            continue
        pid_off, ws_off, priv_off, user_off, kernel_off, create_off = layout
        result = {}
        off = 0; items = 0
        while off < ret_len.value and items < MAX_ITEMS:
            ne = ctypes.c_uint32.from_buffer(buf, off).value
            pid = ctypes.c_size_t.from_buffer(buf, off + pid_off).value
            if pid and pid > 4:
                ws = ctypes.c_size_t.from_buffer(buf, off + ws_off).value
                priv = ctypes.c_size_t.from_buffer(buf, off + priv_off).value
                # 时间字段统一 FILETIME 100ns（与 get_process_times/get_system_times 同源）
                # ——旧实现 ×100 转 ns 而消费方按 100ns 折算，令 CPU% 放大 100 倍并被
                # min(100.0) 截断（2026-09-11 审查 F43：修 F42 后此缺陷会立即暴露）
                kt = ctypes.c_ulonglong.from_buffer(buf, off + kernel_off).value
                ut = ctypes.c_ulonglong.from_buffer(buf, off + user_off).value
                ct = ctypes.c_ulonglong.from_buffer(buf, off + create_off).value
                # pf 在批量布局中不读取（SYSTEM_PROCESS_INFORMATION 的 PF 字段未做跨版本校验）；
                # 清理/试探执行层用 get_process_memory 实时读取，快照 pf 仅供占位兼容（P28）
                result[pid] = {"ws": ws, "priv": priv, "pf": 0,
                               "kernel": kt, "user": ut, "create": ct}
            if ne == 0:
                break
            off += ne
            items += 1
        if items < MAX_ITEMS:
            return result
    return {}

class _OSVERSIONINFOW(ctypes.Structure):
    _fields_ = [("dwOSVersionInfoSize", w.DWORD), ("dwMajorVersion", w.DWORD),
                ("dwMinorVersion", w.DWORD), ("dwBuildNumber", w.DWORD),
                ("dwPlatformId", w.DWORD), ("szCSDVersion", w.WCHAR * 128)]

RtlGetVersion = ntdll.RtlGetVersion
RtlGetVersion.argtypes = [ctypes.POINTER(_OSVERSIONINFOW)]
RtlGetVersion.restype = w.LONG


def get_os_build():
    """真实 Windows build 号（RtlGetVersion 直读 ntdll，不受 manifest 兼容声明影响）——
    环境画像第一字段：build 决定 SPI 布局候选与系统类号的相关性，跨机器报障归因用。
    失败返回 0（画像行显示 0 即探测通道异常本身也是线索）。"""
    try:
        osv = _OSVERSIONINFOW()
        osv.dwOSVersionInfoSize = ctypes.sizeof(_OSVERSIONINFOW)
        if RtlGetVersion(ctypes.byref(osv)) == 0:
            return int(osv.dwBuildNumber)
    except Exception:
        pass
    return 0


def is_admin_group():
    """当前进程令牌是否属于 Administrators 组（**含仅拒绝的组**）。

    为什么不能用 is_admin()：UAC 过滤令牌里 Administrators 是“仅拒绝”，
    IsUserAnAdmin() 返回 False ⇒ 旧启动条件 (not elevated) and is_admin() 永不成立，
    管理员用户双击 exe 不会请求提权，系统缓存类清理全部静默失效。

    实现：直接枚举令牌组（TokenGroups）并 EqualSid 比对——不受“仅拒绝”属性影响。
    （原打算用 CheckTokenMembershipEx+CTMF_INCLUDE_DENY_ONLY_SIDS，但本机 advapi32
    未导出该符号，取到 None ⇒ 退回 is_admin() 仍然 False，实测无效。）
    """
    try:
        adv = ctypes.WinDLL("advapi32", use_last_error=True)
        adv.ConvertStringSidToSidW.argtypes = [w.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        adv.ConvertStringSidToSidW.restype = w.BOOL
        adv.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD,
                                            ctypes.POINTER(w.DWORD)]
        adv.GetTokenInformation.restype = w.BOOL
        adv.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        adv.EqualSid.restype = w.BOOL
        psid = ctypes.c_void_p()
        if not adv.ConvertStringSidToSidW("S-1-5-32-544", ctypes.byref(psid)):
            return is_admin()
        try:
            h = w.HANDLE()
            if not OpenProcessToken(GetCurrentProcess(), 0x0008, ctypes.byref(h)):
                return is_admin()
            try:
                size = w.DWORD(0)
                adv.GetTokenInformation(h, 2, None, 0, ctypes.byref(size))   # TokenGroups
                if size.value <= 0:
                    size = w.DWORD(4096)
                buf = (ctypes.c_ubyte * size.value)()
                if not adv.GetTokenInformation(h, 2, buf, size.value, ctypes.byref(size)):
                    return is_admin()
                cnt = ctypes.c_uint32.from_buffer(buf, 0).value
                off = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 4   # TOKEN_GROUPS 对齐
                step = 16 if ctypes.sizeof(ctypes.c_void_p) == 8 else 12
                for i in range(min(int(cnt), 256)):
                    sid = ctypes.c_void_p.from_buffer(buf, off + i * step).value
                    if sid and adv.EqualSid(sid, psid):
                        return True
                return False
            finally:
                CloseHandle(h)
        finally:
            try:
                k32.LocalFree(psid)
            except Exception:
                pass
    except Exception:
        return is_admin()


def pid_alive(pid):
    """进程是否存活（看门狗自检用）。OpenProcess 失败 = 进程对象已销毁。"""
    try:
        # 需 SYNCHRONIZE 才能 WaitForSingleObject（仅 QUERY_INFORMATION 会 WAIT_FAILED）
        h = OpenProcess(PROCESS_QUERY_INFORMATION | 0x00100000, False, int(pid))
        if not h:
            return False
        try:
            return WaitForSingleObject(h, 0) == 0x102   # WAIT_TIMEOUT
        finally:
            CloseHandle(h)
    except Exception:
        return False


def is_elevated():
    try:
        h_token = w.HANDLE()
        TOKEN_QUERY = 0x0008
        if not OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(h_token)):
            return False
        try:
            elev = w.DWORD()
            sz = w.DWORD(4)
            if ctypes.windll.advapi32.GetTokenInformation(h_token, 20, ctypes.byref(elev), 4, ctypes.byref(sz)):
                return bool(elev.value)
            return False
        finally:
            CloseHandle(h_token)
    except Exception:
        return False


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False

# --- 进程可执行文件路径 ---
_PROCESS_QUERY_LIMITED = 0x1000
def get_process_path(pid):
    h = OpenProcess(_PROCESS_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        # 长路径（>259 字符）在 260 缓冲下 QueryFullProcessImageNameW 会失败返回 None，
        # 使自身排除/锚点/回弹/硬上限第八道门对长路径进程全部失效（2026-11-06 实测：
        # 329 字符路径的进程 260 缓冲 -> None、32768 缓冲 -> 完整 329 字符）。优先给足缓冲，
        # 失败再回退 260（兼容异常环境）。
        for _cap in (32768, 260):
            buf = ctypes.create_unicode_buffer(_cap)
            size = w.DWORD(_cap)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value
        return None
    except AttributeError:
        return None
    finally:
        CloseHandle(h)

try:
    k32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, ctypes.c_wchar_p, ctypes.POINTER(w.DWORD)]
    k32.QueryFullProcessImageNameW.restype = w.BOOL
except AttributeError:
    pass

# ── 事件驱动：内存通知 + 等待 ──

MEMORY_RESOURCE_NOTIFICATION_TYPE_LOW = 0
MEMORY_RESOURCE_NOTIFICATION_TYPE_HIGH = 1

def create_memory_resource_notification(notification_type):
    """创建内存资源通知对象。
    Low: 可用内存低于阈值时触发
    High: 可用内存恢复到阈值以上时触发
    返回 HANDLE，可在 WaitForSingleObject 中使用
    """
    try:
        k32.CreateMemoryResourceNotification.argtypes = [w.DWORD]
        k32.CreateMemoryResourceNotification.restype = w.HANDLE
        return k32.CreateMemoryResourceNotification(notification_type)
    except Exception:
        return None

def wait_for_object(handle, timeout_ms):
    """等待对象置位，或超时。
    timeout_ms=INFINITE(0xFFFFFFFF) → 一直等到有信号
    返回值: WAIT_OBJECT_0(0)=有信号, WAIT_TIMEOUT(0x102)=超时
    """
    WAIT_TIMEOUT = 0x102
    try:
        k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
        k32.WaitForSingleObject.restype = w.DWORD
        ret = k32.WaitForSingleObject(handle, timeout_ms)
        if ret == WAIT_TIMEOUT:
            return "timeout"
        return "signaled"
    except Exception:
        return "error"

def close_handle(handle):
    """关闭内核句柄（供守护等模块释放事件/内存通知对象）"""
    try:
        return bool(CloseHandle(handle))
    except Exception:
        return False

# ============================================================
# 新增: 拓展清理操作
# ============================================================

def purge_low_priority_standby():
    """清空低优先级 Standby — MemoryPurgeLowPriorityStandbyList = 5 (PHNT standard)"""
    try:
        # 2026-12-10：六个系统操作里唯此一个未自启用特权（其余 551/1114/1141/1155 都有）
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        info = w.ULONG(5)  # MemoryPurgeLowPriorityStandbyList = 5 (PHNT standard)
        return NtSetSystemInformation(80, ctypes.byref(info), ctypes.sizeof(info)) == 0
    except Exception:
        return False

# ── 文件缓存上下限（字节口径权威 API）与 SystemFileCacheInformation（Nt 类 0x15）──
# 字段单位（2026-09-11 审查 F45 实测确认）：CurrentSize/PeakSize = 字节；
# Minimum/MaximumWorkingSet = 页（×page_size 恰好等于 GetSystemFileCacheSize 返回的字节值）
GetSystemFileCacheSize = k32.GetSystemFileCacheSize
GetSystemFileCacheSize.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(w.DWORD)]
GetSystemFileCacheSize.restype = w.BOOL
SetSystemFileCacheSize = k32.SetSystemFileCacheSize
SetSystemFileCacheSize.argtypes = [ctypes.c_size_t, ctypes.c_size_t, w.DWORD]
SetSystemFileCacheSize.restype = w.BOOL

_SFCI_CACHE_TARGET_PAGES = 4096   # 回收目标 4096 页 = 16 MB（历史实测回收 99.7%；部分 Win11 版本返回 ACCESS_DENIED，失败即 False）


class _SFCI(ctypes.Structure):
    # 真实布局（x64 64 字节；设置时仅 Min/Max/Flags 生效）。
    # 旧版用 Unused*4 多出 8 字节（72 B），与内核结构不一致；修正为真实布局。
    _fields_ = [
        ("CurrentSize", ctypes.c_size_t),
        ("PeakSize", ctypes.c_size_t),
        ("PageFaultCount", ctypes.c_ulong),
        ("MinimumWorkingSet", ctypes.c_size_t),
        ("MaximumWorkingSet", ctypes.c_size_t),
        ("CurrentSizeIncludingTransitionInPages", ctypes.c_size_t),
        ("PeakSizeIncludingTransitionInPages", ctypes.c_size_t),
        ("TransitionRePurposeCount", ctypes.c_ulong),
        ("Flags", ctypes.c_ulong),
    ]


def get_system_file_cache_limits():
    """文件缓存上下限（字节，权威 API）——供恢复与回读校验使用"""
    mn = ctypes.c_size_t(); mx = ctypes.c_size_t(); fl = w.DWORD()
    if GetSystemFileCacheSize(ctypes.byref(mn), ctypes.byref(mx), ctypes.byref(fl)):
        return (mn.value, mx.value)
    return None


class _MEMORY_COMBINE_INFORMATION_EX(ctypes.Structure):
    # SystemCombinePhysicalMemoryInformation = 130
    # x64 = 24 字节；Handle=NULL/Flags=0 表示全系统页合并。
    _fields_ = [
        ("Handle", w.HANDLE),
        ("PagesCombined", ctypes.c_size_t),
        ("Flags", w.ULONG),
    ]


def combine_physical_memory():
    """Win10+ 物理内存页合并（新增系统能力）。

    返回 (ok, pages, elapsed_ms, status)。失败不抛异常；PagesCombined 由内核回写。
    这是未文档化接口：仅由 full 模式的收尾压实按节流策略调用，默认不进入 normal/deep/gap。
    """
    _t0 = time.perf_counter()
    try:
        # 2026-12-17（第5段 D11-L5.1）：未文档化结构大小兜底；未来代码/架构/系统结构
        # 变化时不向内核发送尺寸不符的结构，宁可放弃页合并。
        if ctypes.sizeof(_MEMORY_COMBINE_INFORMATION_EX) != 24:
            return False, 0, int((time.perf_counter() - _t0) * 1000), -3
        if sys.getwindowsversion().major < 10:
            return False, 0, int((time.perf_counter() - _t0) * 1000), -1
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        _try_enable_privilege("SeProfileSingleProcessPrivilege")
        info = _MEMORY_COMBINE_INFORMATION_EX()
        status = NtSetSystemInformation(130, ctypes.byref(info), ctypes.sizeof(info))
        elapsed = int((time.perf_counter() - _t0) * 1000)
        return bool(status == 0), int(info.PagesCombined), elapsed, int(status)
    except Exception:
        return False, 0, int((time.perf_counter() - _t0) * 1000), -2


LAST_FILE_CACHE_NOOP = False   # 上次 filecache 调用是否"缓存≤32MB 未执行"（2026-11-20 审查 4.1）
LAST_FILE_CACHE_RESTORE_FAILED = False   # 上次钳制后"恢复失败"（2026-11-25 审查 D6-L4.1；启动自检会补救）


def _fc_orig_path():
    """钳制前原始文件缓存上下限的持久化位置（data 目录；失败返回 ""）。"""
    try:
        from core.config import get_state_path
        return os.path.join(os.path.dirname(get_state_path()), "memwise_filecache_orig.json")
    except Exception:
        return ""


def _fc_orig_save(orig):
    p = _fc_orig_path()
    if not p:
        return
    try:
        import json
        os.makedirs(os.path.dirname(p), exist_ok=True)
        # 2026-12-17（第5段 D6-L4.2）：进程隔离 tmp + fsync + 原子替换，
        # 防多进程互相覆盖/掉电丢原值；失败保留原文件。
        tmp = p + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"min": int(orig[0]), "max": int(orig[1]), "ts": time.time()}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except Exception:
        pass


def _fc_orig_load():
    p = _fc_orig_path()
    if not p or not os.path.isfile(p):
        return None
    try:
        import json
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        mn, mx = int(d["min"]), int(d["max"])
        if mn < 0 or mx < mn:
            return None
        return (mn, mx)
    except Exception:
        return None


def _fc_orig_clear():
    p = _fc_orig_path()
    if p:
        try:
            os.remove(p)
        except Exception:
            pass


def clear_system_file_cache_ex():
    """强制 OS 回收文件缓存 —— 可回收 + 可验证 + 不留系统级副作用（2026-09-11 审查 F45 重写）。
    旧实现两处缺陷（均实测）：① 把字节口径的 PeakSize 写进页口径的 Min/Max 字段 ⇒ 等于请求
    1.1 TB 上限，实测回收 0 字节；② "恢复"用新建结构写回（其余字段清零）且不回读校验，实测把
    系统文件缓存上限从 16 TiB 改写成 4 GiB 后不再回滚。
    新序列：① GetSystemFileCacheSize 取原始字节上下限（权威，供恢复）
            ② 保留查询到的真实字段，仅把 Min=Max 设为 4096 页（16 MB）强制回收
            ③ **短暂驻留并轮询**等待缓存管理器执行裁剪（实测：钳制后立刻恢复会被合并/忽略 ⇒
               回收 0；驻留 ~0.4 s 时回收 99.7%）
            ④ SetSystemFileCacheSize 恢复①的字节值 + 回读校验（≤3 次）
    返回值：仅当"上限已确认恢复"且"确实回收了缓存（或缓存本就不足 32 MB 无需回收）"时为 True
            —— 与 Layer1/Layer3 的"按 API 真实成功计数"口径一致，不虚增统计。"""
    global LAST_FILE_CACHE_NOOP, LAST_FILE_CACHE_RESTORE_FAILED
    LAST_FILE_CACHE_NOOP = False
    LAST_FILE_CACHE_RESTORE_FAILED = False
    # 2026-12-17（第5段 D11-L5.1）：未文档化结构尺寸兜底（x64 64B）；不匹配则放弃钳制。
    if ctypes.sizeof(_SFCI) != 64:
        return False
    if not _try_enable_privilege("SeIncreaseQuotaPrivilege"):
        return False
    orig = get_system_file_cache_limits()
    if not orig:
        return False
    _pi0 = get_performance_info()
    before = _pi0["system_cache"] if _pi0 else 0
    # 缓存本已极小（清理待机列表后常见，实测 2114→25 MB）⇒ 无需钳制：直接视为达成，
    # 零耗时且完全不触碰系统上限（2026-09-11 实测：此状态下钳制收益恒为 0）
    if before <= (32 << 20):
        LAST_FILE_CACHE_NOOP = True   # 未执行任何清理（调用方据此不计"成功"）
        return True
    # 2026-12-15（D6-L1.2）：钳制前把原值持久化——进程在 0.4–0.8s 钳制窗口内被杀时，
    # 下次启动优先按原值恢复，而不是猜成“无上限”。
    _fc_orig_save(orig)
    info = _SFCI()
    ret_len = w.ULONG()
    if NtQuerySystemInformation(0x15, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(ret_len)) != 0:
        return False
    ok_set = False
    low = before
    restored = False
    try:
        # ② 保留 CurrentSize/PeakSize/PageFaultCount 等真实字段，只改页口径的上下限
        info.MinimumWorkingSet = _SFCI_CACHE_TARGET_PAGES
        info.MaximumWorkingSet = _SFCI_CACHE_TARGET_PAGES
        ret = NtSetSystemInformation(0x15, ctypes.byref(info), ctypes.sizeof(info))
        ok_set = ret == 0 or (ret & 0xFFFFFFFF) == 0x40000002
        # ③ 驻留 + 轮询观察裁剪是否落实（实测：钳制后立刻恢复会被合并/忽略 ⇒ 回收 0；驻留
        #    ~0.4 s 时曾实测回收 99.7%。上限 0.8 s，多数情况提前命中）
        if ok_set:
            for _ in range(10):
                time.sleep(0.08)
                pi = get_performance_info()
                if pi:
                    low = min(low, pi["system_cache"])
                    if low < max(1 << 20, before // 10):
                        break
    finally:
        # ④ 恢复原始字节上下限 + 回读校验（2026-11-25 审查 D6-L4.1：必须在 finally 里，
        #    否则中途异常/进程被杀会把全系统文件缓存上限永久钳在 4096 页）
        for _ in range(5):
            try:
                SetSystemFileCacheSize(orig[0], orig[1], 0)
                if get_system_file_cache_limits() == orig:
                    restored = True
                    break
            except Exception:
                pass
            time.sleep(0.12)
        if not restored:
            LAST_FILE_CACHE_RESTORE_FAILED = True
        else:
            _fc_orig_clear()
    released = max(0, before - low)
    return bool(restored and ok_set and (released > (1 << 20) or before <= (32 << 20)))


def _page_bytes():
    """系统页大小（字节）：GetPerformanceInfo().PageSize；取不到返回 0（不猜 4096）。

    2026-12-10 第 5 段 B2-4：文件缓存钳制的残留签名不得写死 4096 字节/页——
    64KB 页系统上 4096×64KB 与 4096×4096 永不相等，自检会永久失效。
    复用已有绑定 get_performance_info（psapi），不新增 ctypes 调用。"""
    try:
        pi = get_performance_info()
        if pi and int(pi.get("page_size") or 0) > 0:
            return int(pi["page_size"])
    except Exception:
        pass
    # 2026-12-15（D6-L1.2）：猜 4096 会让 64KB 页系统自检永不命中；返回 0 供调用方放弃签名判定。
    return 0


def fix_file_cache_clamp_on_startup():
    """启动自检（2026-11-25 审查 D6-L4.1）：修复"上一次清理进程被杀/恢复失败"留下的
    全系统文件缓存上限钳制（签名 = 上限恰为 _SFCI_CACHE_TARGET_PAGES 页）。

    只在签名命中时动作（其余情况零副作用，不触碰系统设置）。返回 (hit, ok)：
      hit=True 表示确实发现残留钳制（已尝试恢复），ok 表示恢复成功。
    """
    try:
        lim = get_system_file_cache_limits()
    except Exception:
        return False, True
    if not lim:
        return False, True
    # 2026-12-15（D6-L1.2）：优先恢复上次钳制前持久化的原值（进程被杀也能自愈）。
    _orig = _fc_orig_load()
    if _orig is not None:
        if not _try_enable_privilege("SeIncreaseQuotaPrivilege"):
            return True, False
        try:
            SetSystemFileCacheSize(_orig[0], _orig[1], 0)
        except Exception:
            pass
        for _ in range(3):
            try:
                if get_system_file_cache_limits() == _orig:
                    _fc_orig_clear()
                    return True, True
            except Exception:
                pass
            time.sleep(0.1)
        return True, False
    _pg = _page_bytes()
    if _pg <= 0:
        return False, True   # 页大小未知：不猜 4096、不误判签名；保留现场等下次 PSAPI 正常
    if int(lim[1]) != _SFCI_CACHE_TARGET_PAGES * _pg:
        return False, True
    if not _try_enable_privilege("SeIncreaseQuotaPrivilege"):
        return True, False
    try:
        # 无上限（历史实测：返回 0x40000002 警告级、最终状态正确）
        SetSystemFileCacheSize(0, (1 << 64) - 1, 0)
    except Exception:
        pass
    for _ in range(3):
        lim2 = get_system_file_cache_limits()
        if lim2 and int(lim2[1]) != _SFCI_CACHE_TARGET_PAGES * _pg:
            return True, True
        time.sleep(0.1)
    return True, False


# ============================================================
# 托盘百分比图标
# ============================================================

def enable_reduct_privileges():
    """启用清理所需权限（SE_PROF_SINGLE_PROCESS + SE_INCREASE_QUOTA）"""
    try:
        ok = True
        for priv in ("SeIncreaseQuotaPrivilege", "SeProfileSingleProcessPrivilege"):
            ok = _try_enable_privilege(priv) and ok
        return bool(ok)   # 2026-11-06：返回真实结果（调用方本就忽略，但契约应为布尔真值）
    except Exception:
        return False

def get_memory_used_bytes():
    """获取物理内存已用量（字节）"""
    try:
        s = get_memory_status()
        if s:
            return s["total"] - s["avail"]
        return 0
    except Exception:
        return 0


def flush_modified_pages():
    """冲刷 Modified 脏页列表 — MemoryFlushModifiedList = 3 (PHNT standard)"""
    try:
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        info = w.ULONG(3)  # MemoryFlushModifiedList = 3 (PHNT standard)
        return NtSetSystemInformation(80, ctypes.byref(info), ctypes.sizeof(info)) == 0
    except Exception:
        return False


def deep_compress():
    """单轮完整压缩：flush modified → purge standby — 无 sleep，不碰自身 WS"""
    if not _try_enable_privilege("SeIncreaseQuotaPrivilege"):
        return False
    ok = False
    # Flush modified pages (MemoryFlushModifiedList = 3)
    if NtSetSystemInformation(80, ctypes.byref(w.ULONG(3)), 4) == 0:
        ok = True
    # Purge standby list (MemoryPurgeStandbyList = 4)
    if NtSetSystemInformation(80, ctypes.byref(w.ULONG(4)), 4) == 0:
        ok = True
    return ok

def clear_registry_cache():
    """清空注册表缓存 — SystemRegistryReconciliationInformation = 155。
    2026-09-26 实测订正（本机 Win11 26100，管理员）：原实现写 class 81 —— 81 是**文件缓存**类
    （SystemFileCacheInformationEx），实测返回 STATUS_INFO_LENGTH_MISMATCH(0xC0000004) 恒失败，
    既让"注册表缓存清理"开关空转，又是"调错系统类"的隐患；正确类号 155 实测 (NULL, len 0)
    即 STATUS_SUCCESS。类号 155 自 Win8.1 起提供（旧系统不支持时返回失败，由留痕通道记录）。"""
    try:
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        return NtSetSystemInformation(155, None, 0) == 0
    except Exception:
        return False

_VOLUME_DEVICE_PREFIX = "\\\\.\\"   # 设备命名空间：打开卷必须用它（用 "C:\\" 会 ERROR_PATH_NOT_FOUND=3）

def flush_volume_cache():
    """冲刷所有卷的待写缓冲区（仅本地固定/可移动卷——网络盘/光驱冲刷对内存释放无意义且网络卷可能阻塞数秒）。
    2026-09-26 实测订正：原实现用盘符根目录 "C:\\" 调 CreateFileW，实测 C:/D: 两卷均返回
    ERROR_PATH_NOT_FOUND(3) ⇒ **该开关从未生效过**（此前"两周计数 0"被误读为"执行了但零收益"）。
    正确形式为设备命名空间 "\\\\.\\C:"，实测句柄可开、FlushFileBuffers 成功（管理员）。
    返回真实执行结果：无任何卷成功打开时返回 False（2026-08-30 审查：原恒 True 使统计虚增）"""
    try:
        _try_enable_privilege("SeIncreaseQuotaPrivilege")
        import string
        flushed = False
        for letter in string.ascii_uppercase:
            vol = f"{letter}:\\"
            if not os.path.exists(vol):
                continue
            if GetDriveTypeW(vol) not in (2, 3):  # DRIVE_REMOVABLE / DRIVE_FIXED
                continue
            h = k32.CreateFileW(f"{_VOLUME_DEVICE_PREFIX}{letter}:", 0x40000000, 3, None, 3, 0x80, None)
            if h and h != INVALID_HANDLE_VALUE:
                _ok_flush = bool(k32.FlushFileBuffers(h))   # 2026-12-10 B2-3：返回值不再丢弃
                k32.CloseHandle(h)
                if _ok_flush:
                    flushed = True
        return flushed
    except Exception:
        return False

def empty_standby_deep():
    """深度 Standby 清空：低优先 → 全量 → 冲刷脏页 — 无 sleep，不碰自身 WS"""
    if not _try_enable_privilege("SeIncreaseQuotaPrivilege"):
        return False
    ok = False
    # Low-priority standby (MemoryPurgeLowPriorityStandbyList = 5)
    if NtSetSystemInformation(80, ctypes.byref(w.ULONG(5)), 4) == 0:
        ok = True
    # Full standby purge (MemoryPurgeStandbyList = 4)
    if NtSetSystemInformation(80, ctypes.byref(w.ULONG(4)), 4) == 0:
        ok = True
    # Flush modified list (MemoryFlushModifiedList = 3)
    if NtSetSystemInformation(80, ctypes.byref(w.ULONG(3)), 4) == 0:
        ok = True
    return ok

# ============================================================
# 新增: 全局热键
# ============================================================

def register_hotkey(hwnd, id, modifiers, vk):
    """注册全局热键"""
    return bool(RegisterHotKey(hwnd, id, modifiers, vk))

def unregister_hotkey(hwnd, id):
    """注销全局热键"""
    return bool(UnregisterHotKey(hwnd, id))

# ============================================================
# 新增: Event Viewer 日志
# ============================================================

def report_event(source, message, level=EVENTLOG_INFORMATION_TYPE):
    """写入 Windows 事件查看器"""
    h = RegisterEventSourceW(None, source)
    if not h:
        return False
    try:
        msg_ptr = ctypes.c_wchar_p(message)
        ok = ReportEventW(h, level, 0, 0, None, 1, 0, ctypes.byref(msg_ptr), None)
        return bool(ok)
    finally:
        DeregisterEventSource(h)

# ============================================================
# 开机自启 — 启动文件夹快捷方式（避免杀软拦截）
# ============================================================

# 2026-12-10：IShellLink/IPersistFile COM 通道整块删除（自启已改计划任务 + 启动文件夹，
# 该段全仓零调用；GUID/_com_vtbl_call/_ole32/vtbl 索引注释同属死代码）。

def remove_auto_start(name):
    """移除启动文件夹中的快捷方式"""
    try:
        import os
        startup = os.path.join(os.environ['APPDATA'],
            'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Startup')
        lnk = os.path.join(startup, f'{name}.lnk')
        if os.path.isfile(lnk):
            os.remove(lnk)
        return True
    except Exception:
        return False

# ============================================================
# 新增: 系统托盘图标
# ============================================================

def tray_add(hwnd, uid, icon_handle, tip=""):
    """添加系统托盘图标。
    NIM_ADD 成功后再 NIM_SETVERSION（微软官方样例顺序）——SETVERSION 先于 ADD
    会因图标尚不存在静默失败（2026-08-30 实验：前置 FALSE(0x80004005)/后置 TRUE），
    程序将始终运行在 legacy 回调格式。"""
    nid = NOTIFYICONDATA()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATA)
    nid.hWnd = hwnd
    nid.uID = uid
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = icon_handle
    nid.szTip = tip[:127]
    nid.uVer = 4  # NOTIFYICON_VERSION_4
    ok = bool(Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
    Shell_NotifyIconW(0x00000004, ctypes.byref(nid))  # NIM_SETVERSION（ADD 后设置版本）
    return ok

def tray_modify(hwnd, uid, icon_handle, tip=""):
    """更新托盘图标"""
    nid = NOTIFYICONDATA()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATA)
    nid.hWnd = hwnd
    nid.uID = uid
    nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_SHOWTIP
    nid.uCallbackMessage = WM_TRAYICON
    nid.hIcon = icon_handle
    nid.szTip = tip[:127]
    return bool(Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))

def tray_remove(hwnd, uid):
    """移除托盘图标"""
    nid = NOTIFYICONDATA()
    nid.cbSize = ctypes.sizeof(NOTIFYICONDATA)
    nid.hWnd = hwnd; nid.uID = uid
    return bool(Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid)))

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x10
LR_DEFAULTSIZE = 0x40

# ============================================================
# 新增: 在内存中创建自定义图标 (零外部文件)
# ============================================================

gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG),
        ("biPlanes", w.WORD), ("biBitCount", w.WORD),
        ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
        ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG),
        ("biClrUsed", w.DWORD), ("biClrImportant", w.DWORD),
    ]

class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER)]

class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", w.BOOL), ("xHotspot", w.DWORD), ("yHotspot", w.DWORD),
                ("hbmMask", w.HANDLE), ("hbmColor", w.HANDLE)]

CreateDIBSection = gdi32.CreateDIBSection
CreateDIBSection.argtypes = [w.HANDLE, ctypes.POINTER(BITMAPINFO), w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]
CreateDIBSection.restype = w.HANDLE
CreateBitmap = gdi32.CreateBitmap
CreateBitmap.argtypes = [w.INT, w.INT, w.UINT, w.UINT, ctypes.c_void_p]
CreateBitmap.restype = w.HANDLE
DeleteObject = gdi32.DeleteObject
DeleteObject.argtypes = [w.HANDLE]; DeleteObject.restype = w.BOOL
CreateIconIndirect = u32.CreateIconIndirect
CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
CreateIconIndirect.restype = w.HANDLE
GetObjectW = gdi32.GetObjectW
GetObjectW.argtypes = [w.HANDLE, w.INT, ctypes.c_void_p]
GetObjectW.restype = w.INT
GetDIBits = gdi32.GetDIBits
GetDIBits.argtypes = [w.HANDLE, w.HANDLE, w.UINT, w.UINT, ctypes.c_void_p, ctypes.c_void_p, w.UINT]
GetDIBits.restype = w.INT

def _dist_to_seg_hq(px, py, x1, y1, x2, y2):
    """返回 (距离, 最近点x, 最近点y)"""
    vx, vy = x2 - x1, y2 - y1
    wx, wy = px - x1, py - y1
    c1 = vx * wx + vy * wy
    if c1 <= 0:
        return math.hypot(px - x1, py - y1), x1, y1
    c2 = vx * vx + vy * vy
    if c2 <= c1:
        return math.hypot(px - x2, py - y2), x2, y2
    t = c1 / c2
    nx, ny = x1 + t * vx, y1 + t * vy
    return math.hypot(px - nx, py - ny), nx, ny


def _draw_memwise_pixels_hq(size, buf, base_color=(62, 62, 72), off_mult=0.75, shadow=True, gradient=0.47, force_large=False):
    """HQ 渲染（4x 超采样）：径向渐变圆盘 + 管状法线光照 M + 圆盘内投影。
    base_color 为圆盘基色（托盘变色图标传不同颜色仍可区分）；M 保持白光照。
    shadow=False 时不投影（托盘变色用，小尺寸下投影会糊）；gradient 控制渐变压暗幅度（托盘用 0.12 保持鲜亮）。
    小尺寸：M 等比收进圆内（无伸出毛刺）+ 扁平光照 + 窄柔边（干净锐利）。
    输出写入 buf（BGRA top-down，长度 size*size*4）。"""
    SS = 4
    cs = size * SS
    n = cs * cs
    canvas = [[0, 0, 0, 0] for _ in range(n)]
    cx = cy = cs // 2
    R = (size // 2 - 2) * SS
    s = size / 16.0

    small = (size <= 48) and not force_large
    if small:
        # 小尺寸简洁模式：纯色（零色差）+ 无投影 + 窄柔边（防设计过度显脏）
        shadow = False
        gradient = 0.0
    edge_out = (0.4 if small else 0.5) * SS   # 圆外柔边（小尺寸收窄→边缘更锐利，4x 超采样下仍无锯齿）
    edge_in = (0.7 if small else 1.0) * SS    # 圆内柔边

    # 1. 径向渐变背景（平面感，相对 base_color 明暗：中心亮 → 边缘暗）
    for y in range(cs):
        for x in range(cs):
            dx, dy = x - cx, y - cy
            d = math.sqrt(dx * dx + dy * dy)
            if d > R + edge_out:
                continue
            t = min(1.0, d / R)
            lum = 1.0 - gradient * t
            r = int(min(255, base_color[0] * lum))
            g = int(min(255, base_color[1] * lum))
            b = int(min(255, base_color[2] * lum))
            a = 255
            if d > R - edge_in:
                a = max(0, min(255, int(255 * (R + edge_out - d) / (edge_in + edge_out))))
            canvas[y * cs + x] = [b, g, r, a]

    # 2. M 骨架（off_mult 控制重心下移；小尺寸等比收窄 0.87 防横向显扁，大尺寸与母版同构）
    core_r = 1.1 * s
    soft_r = (1.22 if small else 1.35) * s
    m_scale = 0.87 if small else 1.0
    segs = []
    off = -off_mult * s
    lx = -6 * s * m_scale; rx = 6 * s * m_scale
    ty = -5 * s * m_scale + off; by = 5 * s * m_scale + off
    mx = 0; my = 1 * s * m_scale + off
    segs.extend([(lx, ty, lx, by), (lx, ty, mx, my), (mx, my, rx, ty), (rx, ty, rx, by)])

    # 3. M 掩码 + 管状法线光照
    m_alpha = [0.0] * n
    m_col = [None] * n
    # 小尺寸扁平光照（近白纯色），大尺寸立体管状光照（深色管 + 白色高光）
    DARK = (235, 238, 242) if small else (125, 135, 150)
    BRIGHT = (255, 255, 255)
    MLX, MLY = -0.7071, -0.7071
    for y in range(cs):
        row = y * cs
        for x in range(cs):
            px, py = (x - cx) / SS, (y - cy) / SS
            best = None
            for sg in segs:
                d, nx_, ny_ = _dist_to_seg_hq(px, py, *sg)
                if best is None or d < best[0]:
                    best = (d, nx_, ny_)
            d, nx_, ny_ = best
            if d >= soft_r:
                continue
            a = 1.0 if d < core_r else (soft_r - d) / (soft_r - core_r)
            m_alpha[row + x] = a
            if d > 1e-6:
                nx2, ny2 = (px - nx_) / d, (py - ny_) / d
                diff = nx2 * MLX + ny2 * MLY
                shade = 0.9 if small else (0.55 + 0.45 * diff)
            else:
                shade = 0.9 if small else 0.55
            r = int(DARK[0] + (BRIGHT[0] - DARK[0]) * shade)
            g = int(DARK[1] + (BRIGHT[1] - DARK[1]) * shade)
            b = int(DARK[2] + (BRIGHT[2] - DARK[2]) * shade)
            m_col[row + x] = (b, g, r)

    # 4. 投影（高斯模糊掩码偏移；仅叠加在完全不透明圆内像素，防缩小后暗色扩散到圆外）
    tmp = [0.0] * n
    for y in range(cs):
        row = y * cs
        for x in range(cs):
            v = m_alpha[row + x]
            tmp[row + x] = (m_alpha[row + x - 1] if x > 0 else v) + 2 * v + (m_alpha[row + x + 1] if x < cs - 1 else v)
    blurred = [0.0] * n
    for y in range(cs):
        for x in range(cs):
            i = y * cs + x
            v = tmp[i]
            blurred[i] = ((tmp[i - cs] if y > 0 else v) + 2 * v + (tmp[i + cs] if y < cs - 1 else v)) / 16.0

    if shadow:
        ox, oy = int(0.6 * s * SS), int(0.9 * s * SS)
        for y in range(cs):
            sy = y - oy
            if sy < 0 or sy >= cs:
                continue
            row_s = sy * cs
            for x in range(cs):
                sx = x - ox
                if sx < 0 or sx >= cs:
                    continue
                sh = blurred[row_s + sx] * 0.42
                if sh > 0.01:
                    i = y * cs + x
                    if canvas[i][3] < 250:
                        continue  # 边缘 AA 像素不叠加投影（防扩散出圆）
                    a = int(255 * sh)
                    cb, cg, cr, ca = canvas[i]
                    canvas[i] = [(cb * (255 - a)) // 255, (cg * (255 - a)) // 255,
                                 (cr * (255 - a)) // 255, min(255, ca + a)]

    # 5. M 本体合成（圆外直接画，圆内混合）
    for y in range(cs):
        row = y * cs
        for x in range(cs):
            a_m = m_alpha[row + x]
            if a_m <= 0:
                continue
            a = int(255 * a_m)
            i = row + x
            mb, mg, mr = m_col[i]
            bg_a = canvas[i][3]
            if bg_a == 0:
                canvas[i] = [mb, mg, mr, a]
            else:
                cb, cg, cr, ca = canvas[i]
                canvas[i] = [(cb * (255 - a) + mb * a) // 255,
                             (cg * (255 - a) + mg * a) // 255,
                             (cr * (255 - a) + mr * a) // 255,
                             min(255, ca + a)]

    # 6. 4x 盒式缩小 → 写入 buf
    for y in range(size):
        for x in range(size):
            rs = gs = bs = as_ = 0
            for sy in range(SS):
                for sx in range(SS):
                    b, g, r, a = canvas[(y * SS + sy) * cs + (x * SS + sx)]
                    rs += r; gs += g; bs += b; as_ += a
            nn = SS * SS
            i = (y * size + x) * 4
            buf[i] = bs // nn; buf[i+1] = gs // nn; buf[i+2] = rs // nn
            buf[i+3] = as_ // nn if as_ else 0
    return buf


def _sharpen_bgra(buf, size, amount=0.8):
    """Unsharp 锐化（拉普拉斯 4 邻域）：只处理不透明像素，透明邻域不参与，避免边缘发暗。
    仅任务栏图标使用。"""
    src = bytes(buf)
    for y in range(size):
        for x in range(size):
            i = (y * size + x) * 4
            if src[i + 3] < 100:
                continue
            nb = [(dx, dy) for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))
                  if 0 <= x + dx < size and 0 <= y + dy < size
                  and src[((y + dy) * size + x + dx) * 4 + 3] > 100]
            if len(nb) < 2:
                continue
            for c in range(3):
                v = src[i + c]
                s = sum(src[((y + dy) * size + x + dx) * 4 + c] for dx, dy in nb)
                lap = len(nb) * v - s
                buf[i + c] = max(0, min(255, int(v + amount * lap / len(nb))))


def create_hicon_from_rgba(width, height, rgba):
    """BGRA 像素 → HICON（CreateDIBSection + CreateIconIndirect，与动态渲染同通道。
    替代 GDI+ 解码：GDI+ HICON 句柄经 ctypes c_int 截断后 WM_SETICON 无效（v3.4.19 图标失效根因）"""
    if width <= 0 or height <= 0 or rgba is None or len(rgba) < width * height * 4:
        return None   # 2026-12-15（D11-L5.1）：短缓冲不再越界读
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = width
    bmi.bmiHeader.biHeight = -height
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0
    bits_ptr = ctypes.c_void_p()
    hColor = CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
    if not hColor:
        return None
    ctypes.memmove(bits_ptr.value, rgba, width * height * 4)
    mask_row = ((width + 15) // 16) * 2  # 1bpp scanline aligned to WORD
    mask_bits = (ctypes.c_ubyte * (mask_row * height))()  # all zeros = 不透明
    hMask = CreateBitmap(width, height, 1, 1, mask_bits)
    if not hMask:
        DeleteObject(hColor)
        return None
    ii = ICONINFO()
    ii.fIcon = 1
    ii.hbmMask = hMask
    ii.hbmColor = hColor
    hIcon = CreateIconIndirect(ctypes.byref(ii))
    DeleteObject(hColor)
    DeleteObject(hMask)
    return hIcon


def create_memwise_icon(size=32, bg_color=(45,45,50), shadow=True, gradient=0.47, force_large=False, sharpen=False):
    """在内存中创建 MemWise 图标，bg_color 为 (R,G,B) 自动转 BGRA
    默认深灰(45,45,50)，托盘和大图标都清晰。
    shadow=False + 轻 gradient 供托盘变色图标使用（小尺寸下保持鲜亮、无投影糊边）"""
    # RGB → BGRA
    bg = (bg_color[2], bg_color[1], bg_color[0])
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = size
    bmi.bmiHeader.biHeight = -size
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0

    bits_ptr = ctypes.c_void_p()
    hColor = CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(bits_ptr), None, 0)
    if not hColor:
        return None

    w_addr = bits_ptr.value
    buf = (ctypes.c_ubyte * (size * size * 4)).from_address(w_addr)

    # HQ 渲染：径向渐变圆盘 + 管状光照 M + 圆盘内投影（4x 超采样）
    # base_color 即托盘变色基色——不同状态颜色仍可区分
    _draw_memwise_pixels_hq(size, buf, bg_color, off_mult=0.75, shadow=shadow, gradient=gradient, force_large=force_large)
    if sharpen:
        _sharpen_bgra(buf, size)

    # 创建 1bpp 遮罩（全部为 0 = 不透明）
    mask_row = ((size + 15) // 16) * 2  # 1bpp scanline aligned to WORD
    mask_bits = (ctypes.c_ubyte * (mask_row * size))()  # all zeros
    hMask = CreateBitmap(size, size, 1, 1, mask_bits)
    if not hMask:
        DeleteObject(hColor)
        return None

    ii = ICONINFO()
    ii.fIcon = 1
    ii.hbmMask = hMask
    ii.hbmColor = hColor
    hIcon = CreateIconIndirect(ctypes.byref(ii))

    DeleteObject(hColor)
    DeleteObject(hMask)
    return hIcon


# ─── 开机自启（管理员权限·Task Scheduler） ───

_LAST_TASK_DETAIL = ""   # 最近一次建任务失败详情（见 _create_task_from_xml）

# 任务定义模板（2026-10-15 二次改造：改走 `/Create /XML`）。
#
# 为什么不能用命令行参数：`schtasks /Create` 的 schema 默认值是「**仅交流电启动 / 切到电池即停 /
# 运行 72 小时强制结束**」，而命令行**没有任何开关**能表达这三项。实测本机任务的有效设置正是
#   DisallowStartIfOnBatteries=True / StopIfGoingOnBatteries=True / ExecutionTimeLimit=PT72H，
# 用户可见表现为：笔记本用电池登录时「勾了自启却没反应」，插上适配器才启动；拔掉电源守护被停。
# 用 XML 一次性显式写全，顺带消除 StartWhenAvailable 等其它隐藏默认。
# ⚠ 打包 excludes 里有 `xml`，故此处不 import xml.sax，转义自己实现。
# <Settings> 段抽为单一权威源（2026-10-16）：自启任务与 CLI 服务任务必须**同时**显式关闭
# 「仅交流电启动 / 切电池即停 / 72 小时执行上限」，两处复制粘贴必然漂移——故只此一份。
_TASK_SETTINGS_XML = """  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>"""


# 登录触发 + 当前用户交互令牌（GUI「管理员权限开机自启动」）
_AUTOSTART_TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>MemWise</Author>
    <Description>MemWise 开机自启动（登录时以最高权限静默运行；允许电池供电、不限运行时长）</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
{user_line}      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
{settings}
  <Actions Context="Author">
    <Exec>
{exec_block}
    </Exec>
  </Actions>
</Task>
"""


# 开机触发 + SYSTEM 服务账户（CLI `service` 子命令：无窗口守护，登录与否都运行）
_SERVICE_TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Author>MemWise</Author>
    <Description>MemWise 服务模式（系统启动时以 SYSTEM 运行命令行守护；允许电池供电、不限运行时长）</Description>
  </RegistrationInfo>
  <Triggers>
    <BootTrigger>
      <Enabled>true</Enabled>
    </BootTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
{settings}
  <Actions Context="Author">
    <Exec>
{exec_block}
    </Exec>
  </Actions>
</Task>
"""


def _xml_escape(s):
    """XML 文本转义（路径可能含 & < > "；不依赖 xml.sax——打包 excludes 排除了 xml）。"""
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _task_exec_block(target_path, arguments=""):
    """生成 <Exec> 块：Command 单独一项（无需引号，空格路径天然安全）、参数走 Arguments。"""
    block = "      <Command>%s</Command>" % _xml_escape(target_path)
    if arguments:
        block += "\n      <Arguments>%s</Arguments>" % _xml_escape(arguments)
    return block


def _service_task_xml(target_path, arguments=""):
    """开机触发的服务任务 XML（SYSTEM 服务账户 + 最高权限）——CLI `service` 子命令用。

    与自启模板共用 _TASK_SETTINGS_XML（单一权威源）：两处都必须显式关闭「仅交流电启动 /
    切电池即停 / 72 小时执行上限」，否则命令行建出来的任务会重蹈电池静默失效
    （2026-10-15 实测：schtasks 命令行建任务三项均继承 schema 默认值）。
    """
    return (_SERVICE_TASK_XML.replace("{settings}", _TASK_SETTINGS_XML)
            .replace("{exec_block}", _task_exec_block(target_path, arguments)))


def _create_task_from_xml(name, xml):
    """落盘 UTF-16 XML 并调 `schtasks /Create /XML`（argv 列表，shell=False）：成功返回 True。

    失败详情（schtasks 的 stderr/stdout）存入 `_LAST_TASK_DETAIL` 并经 last_task_detail() 暴露——
    2026-10-16 真机验收时因丢失 stderr 无法定位失败原因，故必须留痕。"""
    global _LAST_TASK_DETAIL
    try:
        import subprocess, tempfile
        fd, path = tempfile.mkstemp(suffix=".xml", prefix="memwise_task_")
        try:
            with os.fdopen(fd, "w", encoding="utf-16") as f:   # schtasks 要求 UTF-16（带 BOM）
                f.write(xml)
            cmd = ["schtasks", "/Create", "/TN", name, "/XML", path, "/F"]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            _LAST_TASK_DETAIL = ((r.stderr or "") + (r.stdout or "")).strip()
            if r.returncode != 0:
                _LAST_TASK_DETAIL = "rc=%d %s" % (r.returncode, _LAST_TASK_DETAIL)
            return r.returncode == 0
        finally:
            try:
                os.remove(path)
            except Exception:
                pass
    except Exception as _e:
        _LAST_TASK_DETAIL = repr(_e)
        return False


def last_task_detail():
    """最近一次建任务失败的原因（成功时为空串）——供 CLI 报错与诊断使用。"""
    return _LAST_TASK_DETAIL


def _autostart_task_xml(target_path, arguments=""):
    """生成任务 XML：Command 单独一项（无需引号，空格路径天然安全）、参数走 Arguments。"""
    user = "%s\\%s" % (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", ""))
    user_line = ("      <UserId>%s</UserId>\n" % _xml_escape(user)) if user.strip("\\") else ""
    exec_block = "      <Command>%s</Command>" % _xml_escape(target_path)
    if arguments:
        exec_block += "\n      <Arguments>%s</Arguments>" % _xml_escape(arguments)
    return (_AUTOSTART_TASK_XML.replace("{user_line}", user_line)
            .replace("{settings}", _TASK_SETTINGS_XML)
            .replace("{exec_block}", _task_exec_block(target_path, arguments)))


def set_auto_start_admin(name, target_path, arguments=""):
    """以管理员权限创建/覆盖开机自启计划任务（登录时最高权限静默运行，无 UAC 弹窗）。

    走 `/Create /XML`：命令行无法表达省电与执行时限，其默认值会让笔记本电池下自启静默失效
    （详见 _AUTOSTART_TASK_XML 上方注释）。argv 列表调用（shell=False），路径含空格/特殊字符安全。
    """
    return _create_task_from_xml(name, _autostart_task_xml(target_path, arguments))


def set_service_task(name, target_path, arguments=""):
    """创建/覆盖 CLI 服务模式计划任务（系统启动时以 SYSTEM 运行命令行守护）。

    与自启任务同走 `/Create /XML`：CLI 原先用命令行建任务，继承了「仅交流电启动 / 切电池即停 /
    72 小时执行上限」三项 schema 默认值（笔记本用电池时不启动、跑满 3 天被系统结束）。
    """
    return _create_task_from_xml(name, _service_task_xml(target_path, arguments))


def auto_start_admin_needs_fix(name):
    """已存在的自启任务是否仍带旧默认（仅交流电启动 / 切电池即停 / 72 小时执行上限）。

    用于程序启动时的**自动迁移**：schtasks 命令行时代创建的任务需要按新 XML 重建一次，
    否则笔记本用电池时表现为「勾了自启却没反应」（用户不会想到要手动取消再勾选）。
    任务不存在 / 查询失败一律返回 False（不折腾）。stdout 按字节比对，避免控制台编码差异。
    """
    try:
        import subprocess
        r = subprocess.run(["schtasks", "/Query", "/TN", name, "/XML"],
                           capture_output=True, timeout=15)
        if r.returncode != 0:
            return False
        out = r.stdout or b""
        return (b"<DisallowStartIfOnBatteries>false<" not in out
                or b"<StopIfGoingOnBatteries>false<" not in out
                or b"<ExecutionTimeLimit>PT0S<" not in out)
    except Exception:
        return False


def service_task_needs_fix(name):
    """CLI 服务任务是否仍带旧默认（电池 / 执行时限）——判据与自启任务完全一致。"""
    return auto_start_admin_needs_fix(name)


def remove_auto_start_admin(name):
    """移除 schtasks 创建的计划任务"""
    try:
        import subprocess
        # 与 set_auto_start_admin 同款 argv 形式（2026-10-15 统一）：彻底不经 cmd，
        # 免去引号/%VAR% 展开一类路径改写问题
        cmd = ["schtasks", "/Delete", "/TN", name, "/F"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return r.returncode == 0
    except Exception:
        return False


# ============================================================
# 工作集硬上限（WS-Hard-Cap 高级选项：仅用户对指定程序显式启用）
# 设计：audit/workstate 第 15 条（v2.0-v2.5）+ P0 实验协议 E1-E8 实证——
# 收敛精确（cap=WS 稳态）、可反复设置/恢复（单通道 K32，无 Nt 兜底需要）、
# 还原无副作用（进程默认 max 配额极小且为软限制）。
# ============================================================

QUOTA_LIMITS_HARDWS_MAX_ENABLE = 0x4    # QUOTA_LIMITS_HARDWS_MAX_ENABLE（MSDN）
QUOTA_LIMITS_HARDWS_MAX_DISABLE = 0x8   # QUOTA_LIMITS_HARDWS_MAX_DISABLE
# ⚠ 此下限**不随机器内存缩放**（2026-10-16 定论）：目标进程的缺页抖动取决于它自身的工作集，
# 与机器内存规模无关；且界面/config 侧限制是固定 256MB，若缩放会造成 64GB 机上 API 下限
# （1024MB）与界面限制（256MB）静默不一致。分类 A（代价类）阈值一律保持绝对值。
WS_CAP_MIN_BYTES = 256 << 20            # 安全下限：低于此值目标程序缺页抖动不可接受（防自残）

GetProcessWorkingSetSize = k32.GetProcessWorkingSetSize
GetProcessWorkingSetSize.argtypes = [w.HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t)]
GetProcessWorkingSetSize.restype = w.BOOL
SetProcessWorkingSetSizeEx = k32.SetProcessWorkingSetSizeEx
SetProcessWorkingSetSizeEx.argtypes = [w.HANDLE, ctypes.c_size_t, ctypes.c_size_t, w.DWORD]
SetProcessWorkingSetSizeEx.restype = w.BOOL


def set_ws_cap(pid, max_bytes):
    """对进程设置工作集硬上限（物理占用被强制钉在 max 之下）→ (ok, reason, orig_max)。

    硬上限 = QUOTA_LIMITS_HARDWS_MAX_ENABLE：进程触碰被换出页即硬缺页，管理器把
    该进程驻留页强制收敛到 max 之下（P0 实证：cap 即 WS 稳态、精确可逆）。
    orig_max = 启用时的原 max 配额——调用方必须持久化（硬标志只写不可读，
    解除时凭它还原）。此为 K32 官方单通道，无 MemoryPriority 的一次性问题，
    不需要 Nt 兜底。下限钳制 WS_CAP_MIN_BYTES 防自残（API/UI 双层之一）。"""
    h = OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False, "权限不足或进程已退出", 0
    try:
        mn, mx = ctypes.c_size_t(), ctypes.c_size_t()
        if not GetProcessWorkingSetSize(h, ctypes.byref(mn), ctypes.byref(mx)):
            return False, "查询工作集配额失败", 0
        cap = int(max_bytes)
        if cap < WS_CAP_MIN_BYTES:
            return False, "上限低于安全下限（256MB）", 0
        if cap <= mn.value:
            return False, "上限不高于进程最低工作集配额", 0
        if SetProcessWorkingSetSizeEx(h, mn.value, cap, QUOTA_LIMITS_HARDWS_MAX_ENABLE):
            return True, "", mx.value
        return False, "系统拒绝（错误码 %d）" % (ctypes.get_last_error() & 0xFFFFFFFF), 0
    finally:
        CloseHandle(h)


def clear_ws_cap(pid, orig_max):
    """解除工作集硬上限并还原原 max 配额（软限制）→ (ok, reason)。
    orig_max 为启用时记录的原配额（设计 v2.4 B4：跨重启稳定的规则存储 + per-pid 簿记优先）。"""
    h = OpenProcess(PROCESS_SET_QUOTA | PROCESS_QUERY_INFORMATION, False, pid)
    if not h:
        return False, "权限不足或进程已退出"
    try:
        mn, mx = ctypes.c_size_t(), ctypes.c_size_t()
        if not GetProcessWorkingSetSize(h, ctypes.byref(mn), ctypes.byref(mx)):
            return False, "查询工作集配额失败"
        if SetProcessWorkingSetSizeEx(h, mn.value, int(orig_max), QUOTA_LIMITS_HARDWS_MAX_DISABLE):
            return True, ""
        return False, "系统拒绝（错误码 %d）" % (ctypes.get_last_error() & 0xFFFFFFFF)
    finally:
        CloseHandle(h)


# ── 用户空闲时长（2026-11-11：重系统操作择时用）──
class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]


k32.GetTickCount.restype = w.DWORD   # 默认 c_int 会返回负数，32 位无符号才是真值


def system_animations_enabled():
    """Windows「显示动画」设置（SPI_GETCLIENTAREAANIMATION）；读不到按开启处理。"""
    try:
        _u = ctypes.windll.user32
        _u.SystemParametersInfoW.argtypes = [w.UINT, w.UINT, ctypes.c_void_p, w.UINT]
        _u.SystemParametersInfoW.restype = w.BOOL
        _v = ctypes.c_int(1)
        if _u.SystemParametersInfoW(0x1042, 0, ctypes.byref(_v), 0):
            return bool(_v.value)
    except Exception:
        pass
    return True


def get_idle_seconds():
    """距上次键鼠输入（含鼠标移动）的秒数。

    用途：重系统操作（WS 全清 / 脏页写回 / 文件缓存清空）择时——用户正在操作时不打断，
    避免"清掉 dwm/explorer 工作集后拖动窗口一顿一顿"这类可感知卡顿。

    取不到输入信息时返回 0.0（视为**活跃**，宁可延后也不误伤）；
    GetTickCount 是 32 位毫秒计数（49.7 天回绕），差值按 & 0xFFFFFFFF 计算。
    """
    try:
        _lii = LASTINPUTINFO()
        _lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not GetLastInputInfo(ctypes.byref(_lii)):
            return 0.0
        _now = k32.GetTickCount() & 0xFFFFFFFF
        return ((_now - _lii.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:
        return 0.0
