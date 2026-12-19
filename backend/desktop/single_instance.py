"""Windows 单实例互斥锁与无终端提示弹窗工具模块。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes

#: Win32 互斥体已存在错误码
_ERROR_ALREADY_EXISTS = 183
#: Win32 弹窗样式常量
_MB_OK = 0x00000000
_MB_ICONERROR = 0x00000010
_MB_ICONINFORMATION = 0x00000040


def show_info_dialog(title: str, message: str, *, is_error: bool = False) -> None:
    """使用 Win32 ``MessageBoxW`` 弹出图形化提示框。

    适用于通过 ``pythonw.exe`` 无控制台后台启动时向用户报告重复启动或异常信息。

    :param title: 弹窗标题。
    :param message: 弹窗正文内容。
    :param is_error: 为 ``True`` 时显示错误图标，否则显示信息图标。
    """
    flags = _MB_OK | (_MB_ICONERROR if is_error else _MB_ICONINFORMATION)
    ctypes.windll.user32.MessageBoxW(None, message, title, flags)


class SingleInstanceGuard:
    """基于 Win32 命名互斥体的单实例保护器。

    防止用户重复双击启动多个后台进程导致端口或全局热键冲突。
    """

    def __init__(self, mutex_name: str = "Local\\learn-english-desktop-singleton") -> None:
        """初始化单实例互斥锁保护器。

        :param mutex_name: Windows 内核命名互斥体名称。
        """
        #: 内核命名互斥体名称
        self._mutex_name = mutex_name
        #: 当前进程持有的互斥体句柄（未持有时为 ``None``）
        self._handle: wintypes.HANDLE | None = None

    def acquire(self) -> bool:
        """尝试获取全局单实例互斥锁。

        :returns: 成功抢占主实例返回 ``True``；若已有实例运行则立即释放句柄并返回 ``False``。
        """
        if self._handle is not None:
            return True

        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, self._mutex_name)
        last_error = kernel32.GetLastError()

        if not handle:
            return False

        # 若互斥体在本次调用前已存在，则说明已有后台实例正在运行
        if last_error == _ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False

        self._handle = handle
        return True

    def release(self) -> None:
        """释放已持有的互斥体句柄。"""
        if self._handle is not None:
            ctypes.windll.kernel32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self) -> bool:
        """支持 ``with`` 上下文管理器进入时尝试获取锁。

        :returns: 是否成功获取主实例锁。
        """
        return self.acquire()

    def __exit__(self, _exc_type: object, _exc_val: object, _exc_tb: object) -> None:
        """退出上下文时自动释放互斥体句柄。

        :param _exc_type: 异常类型（未使用）。
        :param _exc_val: 异常实例（未使用）。
        :param _exc_tb: 异常回溯（未使用）。
        """
        self.release()
