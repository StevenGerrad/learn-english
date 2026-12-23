"""Windows 桌面适配层：物理 DPI 换算、显示器工作区读取、前台进程判定与 WinForms 失焦钩子。"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import os
from typing import Any

from backend.common.logging import get_logger
from backend.desktop.geometry import CursorMonitorSnapshot, ScreenRect

_LOGGER = get_logger(__name__)

#: Win32 MonitorFromPoint / MonitorFromWindow 常量
_MONITOR_DEFAULTTOPRIMARY = 1
_MONITOR_DEFAULTTONEAREST = 2
#: Win32 GetDpiForMonitor 有效 DPI 类型常量
_MDT_EFFECTIVE_DPI = 0


class _MONITORINFO(ctypes.Structure):
    """Win32 ``MONITORINFO`` 结构体，用于读取显示器真实工作区 ``rcWork``。"""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


# 显式声明 64 位安全的 Win32 API
_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_USER32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
_USER32.GetCursorPos.restype = wintypes.BOOL

_USER32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
_USER32.MonitorFromPoint.restype = ctypes.c_void_p

_USER32.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
_USER32.MonitorFromWindow.restype = ctypes.c_void_p

_USER32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
_USER32.GetMonitorInfoW.restype = wintypes.BOOL

_USER32.GetForegroundWindow.argtypes = []
_USER32.GetForegroundWindow.restype = ctypes.c_void_p

_USER32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
_USER32.GetWindowThreadProcessId.restype = wintypes.DWORD

_USER32.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
_USER32.GetWindowRect.restype = wintypes.BOOL

try:
    _SHCORE = ctypes.WinDLL("shcore", use_last_error=True)
    _SHCORE.GetDpiForMonitor.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.POINTER(wintypes.UINT),
        ctypes.POINTER(wintypes.UINT),
    ]
    _SHCORE.GetDpiForMonitor.restype = ctypes.c_long
except OSError:
    _SHCORE = None


def _get_monitor_scale_factor(hmonitor: int) -> float:
    """查询指定显示器的有效 DPI 缩放系数。

    :param hmonitor: Win32 显示器句柄。
    :returns: 缩放系数（如 ``1.0``、``1.25``、``1.5``、``2.0``）；查询失败时返回 ``1.0``。
    """
    if _SHCORE is None or not hmonitor:
        return 1.0
    dpi_x = wintypes.UINT(96)
    dpi_y = wintypes.UINT(96)
    hr = _SHCORE.GetDpiForMonitor(
        ctypes.c_void_p(hmonitor),
        _MDT_EFFECTIVE_DPI,
        ctypes.byref(dpi_x),
        ctypes.byref(dpi_y),
    )
    if hr == 0 and dpi_x.value > 0:
        return dpi_x.value / 96.0
    return 1.0


def _read_monitor_logical_work_area(hmonitor: int) -> tuple[ScreenRect, float]:
    """读取指定显示器句柄的逻辑工作区与 DPI 缩放系数。

    :param hmonitor: Win32 显示器句柄。
    :returns: ``(逻辑工作区 ScreenRect, 有效 DPI 缩放系数)``。
    """
    work_left, work_top, work_right, work_bottom = 0, 0, 1920, 1040
    scale = 1.0
    if hmonitor:
        scale = _get_monitor_scale_factor(hmonitor)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if _USER32.GetMonitorInfoW(ctypes.c_void_p(hmonitor), ctypes.byref(info)):
            work_left = info.rcWork.left
            work_top = info.rcWork.top
            work_right = info.rcWork.right
            work_bottom = info.rcWork.bottom

    safe_scale = scale if scale > 0 else 1.0
    return (
        ScreenRect(
            left=round(work_left / safe_scale),
            top=round(work_top / safe_scale),
            right=round(work_right / safe_scale),
            bottom=round(work_bottom / safe_scale),
        ),
        safe_scale,
    )


class WindowsWindowNativeAdapter:
    """Windows 原生窗口坐标、DPI 换算、前台进程检测与 WinForms 失焦钩子适配器。"""

    def get_cursor_and_work_area(self) -> CursorMonitorSnapshot:
        """获取鼠标当前逻辑坐标及所在显示器的逻辑可用工作区。

        :returns: 已除以显示器 DPI 缩放系数的 :class:`CursorMonitorSnapshot`。
        """
        point = wintypes.POINT()
        if not _USER32.GetCursorPos(ctypes.byref(point)):
            return CursorMonitorSnapshot(
                cursor_x=120,
                cursor_y=120,
                work_area=ScreenRect(0, 0, 1920, 1040),
            )
        monitor = _USER32.MonitorFromPoint(point, _MONITOR_DEFAULTTONEAREST)
        work_rect, scale = _read_monitor_logical_work_area(int(monitor) if monitor else 0)
        return CursorMonitorSnapshot(
            cursor_x=round(point.x / scale),
            cursor_y=round(point.y / scale),
            work_area=work_rect,
        )

    def get_primary_work_area(self) -> ScreenRect:
        """获取主显示器的逻辑可用工作区（供右下角迷你启动提示定位）。

        :returns: 主屏逻辑工作区 :class:`ScreenRect`。
        """
        origin = wintypes.POINT(0, 0)
        monitor = _USER32.MonitorFromPoint(origin, _MONITOR_DEFAULTTOPRIMARY)
        work_rect, _scale = _read_monitor_logical_work_area(int(monitor) if monitor else 0)
        return work_rect

    def get_window_bounds_and_work_area(
        self,
        window: Any,
        *,
        fallback_pos: tuple[int, int],
    ) -> tuple[int, int, ScreenRect]:
        """获取当前悬浮窗的逻辑左上角坐标及所在显示器逻辑工作区（供 2x 扩屏使用）。

        :param window: ``pywebview`` 窗口对象。
        :param fallback_pos: 读取原生句柄失败时的兜底逻辑坐标 ``(x, y)``。
        :returns: ``(win_x, win_y, work_area)`` 逻辑像素三元组。
        """
        win_x, win_y = fallback_pos
        hwnd: int | None = None
        if window is not None:
            try:
                from webview.platforms import winforms

                form = winforms.BrowserView.instances.get(window.uid)
                if form is not None:
                    hwnd = int(form.Handle.ToInt64())
            except Exception:
                hwnd = None

        if not hwnd:
            fg = _USER32.GetForegroundWindow()
            if fg:
                hwnd = int(fg)

        if hwnd:
            monitor = _USER32.MonitorFromWindow(
                ctypes.c_void_p(hwnd),
                _MONITOR_DEFAULTTONEAREST,
            )
            work_rect, scale = _read_monitor_logical_work_area(int(monitor) if monitor else 0)
            rect = wintypes.RECT()
            if _USER32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                win_x = round(rect.left / scale)
                win_y = round(rect.top / scale)
            return win_x, win_y, work_rect

        return win_x, win_y, ScreenRect(0, 0, 1920, 1040)

    def is_own_window_foreground(self) -> bool:
        """判断当前处于前台焦点的顶层窗口是否属于本应用进程。

        :returns: 前台窗口归属当前进程返回 ``True``，否则返回 ``False``。
        """
        hwnd = _USER32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = wintypes.DWORD(0)
        _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value) == os.getpid()

    def attach_native_window_hooks(
        self,
        window: Any,
        *,
        on_deactivate: Callable[[], object],
        on_reopen: Callable[[], object] | None = None,
    ) -> None:
        """在 WinForms 原生窗体层挂载 ``Deactivate`` 事件，实现点外部空白自动隐藏。

        :param window: ``pywebview`` 窗口对象。
        :param on_deactivate: 窗体失焦时的回调函数。
        :param on_reopen: 可选应用二次打开回调（Windows 端通过托盘与单实例重启控制）。
        """
        del on_reopen
        if window is None:
            return
        try:
            from webview.platforms import winforms

            form = winforms.BrowserView.instances.get(window.uid)
            if form is not None:
                form.Deactivate += lambda _sender, _args: on_deactivate()
        except Exception:
            _LOGGER.debug("挂载 WinForms 原生 Deactivate 自动隐藏钩子失败", exc_info=True)
