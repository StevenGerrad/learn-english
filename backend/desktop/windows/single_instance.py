"""Windows 桌面适配层：单实例互斥锁、内核命名退出事件、``--app-id`` 清理与原生提示弹窗实现。"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import threading
import time

from backend.common.logging import get_logger
from backend.desktop.process_utils import filter_matching_pids

_LOGGER = get_logger(__name__)

#: 默认命名互斥体与命名退出事件名称
_DEFAULT_MUTEX_NAME = "Local\\learn-english-desktop-singleton"
_DEFAULT_SHUTDOWN_EVENT_NAME = "Local\\learn-english-shutdown-event"

#: Win32 互斥体已存在错误码
_ERROR_ALREADY_EXISTS = 183
#: Win32 弹窗样式常量
_MB_OK = 0x00000000
_MB_ICONERROR = 0x00000010
_MB_ICONINFORMATION = 0x00000040

#: Win32 进程与内核事件常量
_PROCESS_TERMINATE = 0x0001
_SYNCHRONIZE = 0x00100000
_EVENT_MODIFY_STATE = 0x0002
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0x00000000

# 显式声明 64 位安全的 Win32 HANDLE 返回值与参数类型
_WIN_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
_WIN_KERNEL32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_WIN_KERNEL32.CreateMutexW.restype = wintypes.HANDLE

_WIN_KERNEL32.CreateEventW.argtypes = [
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.BOOL,
    wintypes.LPCWSTR,
]
_WIN_KERNEL32.CreateEventW.restype = wintypes.HANDLE

_WIN_KERNEL32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_WIN_KERNEL32.OpenEventW.restype = wintypes.HANDLE

_WIN_KERNEL32.SetEvent.argtypes = [wintypes.HANDLE]
_WIN_KERNEL32.SetEvent.restype = wintypes.BOOL

_WIN_KERNEL32.ResetEvent.argtypes = [wintypes.HANDLE]
_WIN_KERNEL32.ResetEvent.restype = wintypes.BOOL

_WIN_KERNEL32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_WIN_KERNEL32.WaitForSingleObject.restype = wintypes.DWORD

_WIN_KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_WIN_KERNEL32.OpenProcess.restype = wintypes.HANDLE

_WIN_KERNEL32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_WIN_KERNEL32.TerminateProcess.restype = wintypes.BOOL

_WIN_KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
_WIN_KERNEL32.CloseHandle.restype = wintypes.BOOL


def show_info_dialog(title: str, message: str, *, is_error: bool = False) -> None:
    """使用 Win32 ``MessageBoxW`` 弹出图形化提示框。

    :param title: 弹窗标题。
    :param message: 弹窗正文内容。
    :param is_error: 为 ``True`` 时显示错误图标，否则显示信息图标。
    """
    flags = _MB_OK | (_MB_ICONERROR if is_error else _MB_ICONINFORMATION)
    ctypes.windll.user32.MessageBoxW(None, message, title, flags)


def signal_existing_instance_shutdown(
    event_name: str = _DEFAULT_SHUTDOWN_EVENT_NAME,
) -> bool:
    """向正在运行的旧实例发送内核命名事件信号，请求其优雅注销热键与托盘并退出。

    :param event_name: Windows 内核命名事件名称。
    :returns: 成功触发事件返回 ``True``；旧实例未监听该事件时返回 ``False``。
    """
    handle = _WIN_KERNEL32.OpenEventW(_EVENT_MODIFY_STATE, False, event_name)
    if not handle:
        return False
    try:
        return bool(_WIN_KERNEL32.SetEvent(handle))
    finally:
        _WIN_KERNEL32.CloseHandle(handle)


def _query_python_processes() -> list[tuple[int, str]]:
    """无弹窗查询本机所有 ``pythonw.exe`` 与 ``python.exe`` 进程的 PID 及命令行。

    :returns: 由 ``(ProcessId, CommandLine)`` 组成的列表；查询失败时返回空列表。
    """
    ps_script = (
        "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe' OR Name='python.exe'\" "
        "| Select-Object ProcessId, CommandLine | ConvertTo-Json -Compress"
    )
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=5.0,
            creationflags=creation_flags,
        )
    except Exception:
        _LOGGER.debug("枚举本机 Python 进程失败", exc_info=True)
        return []

    raw = completed.stdout.strip()
    if not raw:
        return []

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []

    items = parsed if isinstance(parsed, list) else [parsed]
    rows: list[tuple[int, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        pid = item.get("ProcessId")
        cmdline = item.get("CommandLine") or ""
        if isinstance(pid, int):
            rows.append((pid, str(cmdline)))
    return rows


def terminate_instances_by_app_id(
    app_id: str,
    *,
    exclude_pids: set[int] | None = None,
    timeout_seconds: float = 2.0,
) -> int:
    """按唯一命令行标识 ``--app-id`` 强制结束无响应的旧实例。

    :param app_id: 唯一应用标识名称。
    :param exclude_pids: 需要排除的 PID 集合；默认自动排除当前进程与父进程。
    :param timeout_seconds: 等待每个被终止进程退出的最长秒数。
    :returns: 成功终止的旧进程数量。
    """
    resolved_excludes = (
        set(exclude_pids)
        if exclude_pids is not None
        else {os.getpid(), os.getppid()}
    )
    rows = _query_python_processes()
    target_pids = filter_matching_pids(rows, app_id, resolved_excludes)
    if not target_pids:
        return 0

    wait_ms = max(100, int(timeout_seconds * 1000))
    terminated_count = 0

    for pid in target_pids:
        handle = _WIN_KERNEL32.OpenProcess(_PROCESS_TERMINATE | _SYNCHRONIZE, False, pid)
        if not handle:
            continue
        try:
            if _WIN_KERNEL32.TerminateProcess(handle, 0):
                _WIN_KERNEL32.WaitForSingleObject(handle, wait_ms)
                terminated_count += 1
        finally:
            _WIN_KERNEL32.CloseHandle(handle)

    return terminated_count


class ShutdownEventListener:
    """监听 Win32 内核命名退出事件，实现零 PID 文件的优雅重启。"""

    def __init__(self, event_name: str = _DEFAULT_SHUTDOWN_EVENT_NAME) -> None:
        """初始化命名退出事件监听器。

        :param event_name: Windows 内核命名事件名称。
        """
        #: 内核命名事件名称
        self._event_name = event_name
        #: 内核事件句柄
        self._handle: wintypes.HANDLE | None = None
        #: 后台等待线程
        self._thread: threading.Thread | None = None
        #: 是否由本进程主动停止监听
        self._stopping = False

    def start(self, on_shutdown: Callable[[], None]) -> None:
        """创建命名事件并在后台守护线程等待外部重启信号。

        :param on_shutdown: 收到外部退出信号时触发的回调。
        """
        if self._handle is not None:
            return

        handle = _WIN_KERNEL32.CreateEventW(None, True, False, self._event_name)
        if not handle:
            return
        _WIN_KERNEL32.ResetEvent(handle)
        self._handle = handle
        self._stopping = False

        def _wait_loop() -> None:
            """阻塞等待内核退出事件被外部进程激活。"""
            res = _WIN_KERNEL32.WaitForSingleObject(handle, _INFINITE)
            if res == _WAIT_OBJECT_0 and not self._stopping:
                _LOGGER.info("收到新实例重启信号，正在优雅退出旧实例")
                on_shutdown()

        self._thread = threading.Thread(
            target=_wait_loop,
            name="learn-english-shutdown-wait",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """停止监听并释放内核事件句柄。"""
        self._stopping = True
        if self._handle is not None:
            _WIN_KERNEL32.SetEvent(self._handle)
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=1.0)
            _WIN_KERNEL32.CloseHandle(self._handle)
            self._handle = None


class SingleInstanceGuard:
    """基于 Win32 命名互斥体的单实例保护器。"""

    def __init__(self, mutex_name: str = _DEFAULT_MUTEX_NAME) -> None:
        """初始化单实例互斥锁保护器。

        :param mutex_name: Windows 内核命名互斥体名称。
        """
        #: 内核命名互斥体名称
        self._mutex_name = mutex_name
        #: 当前进程持有的互斥体句柄
        self._handle: wintypes.HANDLE | None = None

    def acquire(self) -> bool:
        """尝试获取全局单实例互斥锁。

        :returns: 成功抢占主实例返回 ``True``；已有实例运行返回 ``False``。
        """
        if self._handle is not None:
            return True

        ctypes.set_last_error(0)
        handle = _WIN_KERNEL32.CreateMutexW(None, False, self._mutex_name)
        last_error = ctypes.get_last_error()

        if not handle:
            return False

        if last_error == _ERROR_ALREADY_EXISTS:
            _WIN_KERNEL32.CloseHandle(handle)
            return False

        self._handle = handle
        return True

    def release(self) -> None:
        """释放已持有的互斥体句柄。"""
        if self._handle is not None:
            _WIN_KERNEL32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> bool:
        """支持 ``with`` 上下文进入时获取锁。

        :returns: 是否成功获取主实例锁。
        """
        return self.acquire()

    def __exit__(self, _exc_type: object, _exc_val: object, _exc_tb: object) -> None:
        """退出上下文时释放互斥体句柄。

        :param _exc_type: 异常类型。
        :param _exc_val: 异常实例。
        :param _exc_tb: 异常回溯。
        """
        self.release()


class WindowsSingleInstanceAdapter:
    """组合互斥锁、命名退出事件与 ``--app-id`` 清理的 Windows 单实例端口实现。"""

    def __init__(
        self,
        *,
        mutex_name: str = _DEFAULT_MUTEX_NAME,
        shutdown_event_name: str = _DEFAULT_SHUTDOWN_EVENT_NAME,
    ) -> None:
        """初始化 Windows 单实例适配器。

        :param mutex_name: 命名互斥体名称。
        :param shutdown_event_name: 命名退出事件名称。
        """
        #: 单实例互斥锁保护器
        self._guard = SingleInstanceGuard(mutex_name)
        #: 命名退出事件名称
        self._shutdown_event_name = shutdown_event_name
        #: 命名退出事件监听器
        self._listener = ShutdownEventListener(shutdown_event_name)

    def acquire_with_takeover(self, *, app_id: str) -> bool:
        """获取单实例锁；若已有旧实例运行，依次尝试优雅信号与 ``--app-id`` 强杀接管。

        :param app_id: 唯一命令行标识（默认 ``"learn-english"``）。
        :returns: 成功独占主实例锁返回 ``True``，抢占失败返回 ``False``。
        """
        if self._guard.acquire():
            return True

        if signal_existing_instance_shutdown(self._shutdown_event_name):
            _LOGGER.info("已向旧实例发送优雅退出信号，等待互斥锁释放")
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                if self._guard.acquire():
                    return True
                time.sleep(0.1)

        _LOGGER.info("准备按唯一标识 --app-id=%s 清理旧后台实例", app_id)
        killed = terminate_instances_by_app_id(
            app_id,
            exclude_pids={os.getpid(), os.getppid()},
            timeout_seconds=2.0,
        )
        if killed > 0:
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                if self._guard.acquire():
                    return True
                time.sleep(0.1)

        return False

    def start_shutdown_listener(self, on_shutdown: Callable[[], None]) -> None:
        """开始监听来自后续新实例发起的优雅退出事件。

        :param on_shutdown: 收到退出事件时的清理回调。
        """
        self._listener.start(on_shutdown)

    def stop_shutdown_listener(self) -> None:
        """停止退出事件监听器。"""
        self._listener.stop()

    def release(self) -> None:
        """释放单实例互斥锁。"""
        self._guard.release()

    def show_alert(self, title: str, message: str, *, is_error: bool = False) -> None:
        """弹出 Win32 原生对话框。

        :param title: 对话框标题。
        :param message: 对话框正文。
        :param is_error: 是否使用错误图标。
        """
        show_info_dialog(title, message, is_error=is_error)
