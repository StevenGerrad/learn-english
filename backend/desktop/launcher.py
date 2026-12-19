"""Windows 桌面悬浮窗启动器：整合本地 FastAPI、无边框 WebView2、混合取词与托盘。"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import html as html_lib
import json
import os
import socket
import threading
import time
import urllib.parse

import uvicorn
import webview

from backend.api.app import RuntimeStatus, create_app
from backend.common.config import AppConfig
from backend.common.errors import ConfigError
from backend.common.logging import get_logger
from backend.desktop.hotkey import GlobalHotkeyListener
from backend.desktop.selection import SelectionReader, create_selection_reader
from backend.desktop.single_instance import ShutdownEventListener
from backend.desktop.tray import TrayController

_LOGGER = get_logger(__name__)

#: Win32 MonitorFromPoint 最近显示器与主显示器常量
_MONITOR_DEFAULTTOPRIMARY = 1
_MONITOR_DEFAULTTONEAREST = 2
#: Win32 GetDpiForMonitor 有效 DPI 类型常量
_MDT_EFFECTIVE_DPI = 0

#: 启动成功迷你提示浮窗逻辑宽高（像素）
_TOAST_WIDTH = 280
_TOAST_HEIGHT = 48
#: 启动迷你提示自动关闭延迟（秒）
_TOAST_DURATION_SECONDS = 2.5
#: 唤起窗口后的失焦防误关宽限期（秒）
_BLUR_GRACE_SECONDS = 0.35


class _MONITORINFO(ctypes.Structure):
    """Win32 ``MONITORINFO`` 结构体，用于读取显示器真实工作区 ``rcWork``。"""

    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


# 显式声明 64 位安全的 Win32 坐标、显示器与 DPI API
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


def compute_popup_position(
    cursor_x: int,
    cursor_y: int,
    width: int,
    height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    margin_x: int = 14,
    margin_y: int = 18,
) -> tuple[int, int]:
    """根据鼠标逻辑坐标与所在显示器逻辑工作区计算悬浮窗左上角位置（默认鼠标右下方）。

    若鼠标右侧空间不足则自动翻转至鼠标左侧，下方空间不足则自动翻转至鼠标上方，
    并最终严格限制在当前显示器可用工作区（不含任务栏）内。

    :param cursor_x: 鼠标当前 X 逻辑坐标。
    :param cursor_y: 鼠标当前 Y 逻辑坐标。
    :param width: 悬浮窗逻辑宽度。
    :param height: 悬浮窗逻辑高度。
    :param work_left: 显示器逻辑工作区左边界。
    :param work_top: 显示器逻辑工作区上边界。
    :param work_right: 显示器逻辑工作区右边界。
    :param work_bottom: 显示器逻辑工作区下边界。
    :param margin_x: 水平方向与鼠标的逻辑间距。
    :param margin_y: 垂直方向与鼠标的逻辑间距。
    :returns: 计算后的窗口左上角逻辑坐标 ``(x, y)``。
    """
    edge_pad = 8
    x = cursor_x + margin_x
    if x + width > work_right - edge_pad:
        x = cursor_x - width - margin_x

    y = cursor_y + margin_y
    if y + height > work_bottom - edge_pad:
        y = cursor_y - height - margin_y

    min_x = work_left + edge_pad
    max_x = max(min_x, work_right - width - edge_pad)
    min_y = work_top + edge_pad
    max_y = max(min_y, work_bottom - height - edge_pad)

    return max(min_x, min(x, max_x)), max(min_y, min(y, max_y))


def compute_toast_position(
    width: int,
    height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    margin: int = 18,
) -> tuple[int, int]:
    """计算主屏幕右下角（任务栏上方）迷你启动提示浮窗的逻辑左上角坐标。

    :param width: 提示浮窗逻辑宽度。
    :param height: 提示浮窗逻辑高度。
    :param work_left: 主屏逻辑工作区左边界。
    :param work_top: 主屏逻辑工作区上边界。
    :param work_right: 主屏逻辑工作区右边界。
    :param work_bottom: 主屏逻辑工作区下边界。
    :param margin: 距离右下角工作区边缘的留白（像素）。
    :returns: 提示浮窗逻辑坐标 ``(x, y)``。
    """
    x = max(work_left + margin, work_right - width - margin)
    y = max(work_top + margin, work_bottom - height - margin)
    return x, y


def compute_expanded_window_geometry(
    current_x: int,
    current_y: int,
    primary_width: int,
    height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
) -> tuple[int, int, int]:
    """计算主屏向右扩一倍打开并列延伸子屏后的逻辑位置与总宽度。

    尽量保持当前左上角 ``(current_x, current_y)`` 不跳动；若右侧空间不足以容纳 2 倍宽，
    则将窗口向左平移至刚好贴合当前显示器右工作区边缘，且不超过工作区可用总宽度。

    :param current_x: 当前窗口左上角逻辑 X 坐标。
    :param current_y: 当前窗口左上角逻辑 Y 坐标。
    :param primary_width: 单屏（主屏）逻辑宽度。
    :param height: 当前窗口逻辑高度。
    :param work_left: 显示器逻辑工作区左边界。
    :param work_top: 显示器逻辑工作区上边界。
    :param work_right: 显示器逻辑工作区右边界。
    :param work_bottom: 显示器逻辑工作区下边界。
    :returns: ``(new_x, new_y, expanded_width)`` 逻辑几何三元组。
    """
    edge_pad = 8
    avail_width = max(primary_width, work_right - work_left - edge_pad * 2)
    expanded_width = min(primary_width * 2, avail_width)

    min_x = work_left + edge_pad
    max_x = max(min_x, work_right - expanded_width - edge_pad)
    new_x = max(min_x, min(current_x, max_x))

    min_y = work_top + edge_pad
    max_y = max(min_y, work_bottom - height - edge_pad)
    new_y = max(min_y, min(current_y, max_y))
    return new_x, new_y, expanded_width


def _is_own_window_foreground() -> bool:
    """判断当前处于前台焦点的顶层窗口是否属于本应用进程。

    :returns: 前台窗口归属当前进程返回 ``True``，否则返回 ``False``。
    """
    hwnd = _USER32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wintypes.DWORD(0)
    _USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value) == os.getpid()


def physical_to_logical_popup_position(
    cursor_x: int,
    cursor_y: int,
    logical_width: int,
    logical_height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    scale: float,
) -> tuple[int, int]:
    """将物理像素坐标按显示器 DPI 缩放比换算为逻辑坐标后再计算弹出位置。

    :param cursor_x: 鼠标物理 X 坐标。
    :param cursor_y: 鼠标物理 Y 坐标。
    :param logical_width: 悬浮窗逻辑宽度。
    :param logical_height: 悬浮窗逻辑高度。
    :param work_left: 显示器物理工作区左边界。
    :param work_top: 显示器物理工作区上边界。
    :param work_right: 显示器物理工作区右边界。
    :param work_bottom: 显示器物理工作区下边界。
    :param scale: 显示器有效 DPI 缩放系数（例如 150% 缩放对应 ``1.5``）。
    :returns: 可直接传给 ``window.move(x, y)`` 的逻辑坐标 ``(x, y)``。
    """
    safe_scale = scale if scale > 0 else 1.0
    return compute_popup_position(
        round(cursor_x / safe_scale),
        round(cursor_y / safe_scale),
        logical_width,
        logical_height,
        round(work_left / safe_scale),
        round(work_top / safe_scale),
        round(work_right / safe_scale),
        round(work_bottom / safe_scale),
    )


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


def _get_primary_toast_position(width: int = _TOAST_WIDTH, height: int = _TOAST_HEIGHT) -> tuple[int, int]:
    """读取主显示器逻辑工作区并计算右下角启动提示浮窗位置。

    :param width: 提示浮窗逻辑宽度。
    :param height: 提示浮窗逻辑高度。
    :returns: 提示浮窗逻辑坐标 ``(x, y)``。
    """
    origin = wintypes.POINT(0, 0)
    monitor = _USER32.MonitorFromPoint(origin, _MONITOR_DEFAULTTOPRIMARY)
    work_left, work_top, work_right, work_bottom = 0, 0, 1920, 1040
    scale = 1.0
    if monitor:
        scale = _get_monitor_scale_factor(int(monitor))
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if _USER32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            work_left = info.rcWork.left
            work_top = info.rcWork.top
            work_right = info.rcWork.right
            work_bottom = info.rcWork.bottom

    safe_scale = scale if scale > 0 else 1.0
    return compute_toast_position(
        width,
        height,
        round(work_left / safe_scale),
        round(work_top / safe_scale),
        round(work_right / safe_scale),
        round(work_bottom / safe_scale),
    )


def _get_cursor_popup_position(logical_width: int, logical_height: int) -> tuple[int, int]:
    """读取当前鼠标物理坐标、显示器工作区与真实缩放比，换算为 ``window.move`` 逻辑坐标。

    :param logical_width: 悬浮窗逻辑宽度。
    :param logical_height: 悬浮窗逻辑高度。
    :returns: 窗口左上角逻辑坐标 ``(x, y)``。
    """
    point = wintypes.POINT()
    if not _USER32.GetCursorPos(ctypes.byref(point)):
        return 120, 120

    work_left, work_top, work_right, work_bottom = 0, 0, 1920, 1040
    scale = 1.0
    monitor = _USER32.MonitorFromPoint(point, _MONITOR_DEFAULTTONEAREST)
    if monitor:
        scale = _get_monitor_scale_factor(int(monitor))
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if _USER32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            work_left = info.rcWork.left
            work_top = info.rcWork.top
            work_right = info.rcWork.right
            work_bottom = info.rcWork.bottom

    return physical_to_logical_popup_position(
        point.x,
        point.y,
        logical_width,
        logical_height,
        work_left,
        work_top,
        work_right,
        work_bottom,
        scale,
    )


def _build_startup_toast_html(hotkey: str, *, hotkey_active: bool) -> str:
    """生成 2.5 秒自动消失的右下角迷你启动成功提示浮窗 HTML。

    :param hotkey: 配置的全局划词热键名称。
    :param hotkey_active: 全局热键是否成功注册。
    :returns: 内联样式自包含的 HTML 文档字符串。
    """
    hotkey_text = html_lib.escape(hotkey.upper())
    if hotkey_active:
        dot_color = "#10b981"
        title = f"learn-english 已启动 · {hotkey_text} 划词"
    else:
        dot_color = "#f59e0b"
        title = f"learn-english 已启动 · {hotkey_text} 被占用"

    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        "html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;"
        "background:#0f172a;color:#f8fafc;"
        "font-family:'Segoe UI','Microsoft YaHei',sans-serif;}"
        ".box{box-sizing:border-box;width:100%;height:100%;display:flex;"
        "align-items:center;gap:10px;padding:0 16px;"
        "border:1px solid #334155;font-size:13px;font-weight:500;user-select:none;}"
        f".dot{{width:8px;height:8px;border-radius:999px;background:{dot_color};flex-shrink:0;}}"
        "</style></head><body>"
        f"<div class='box'><span class='dot'></span><span>{title}</span></div>"
        "</body></html>"
    )


def _wait_for_port(host: str, port: int, timeout_seconds: float = 5.0) -> None:
    """轮询等待本地 HTTP 服务端口进入监听状态。

    :param host: 服务监听主机地址。
    :param port: 服务监听端口。
    :param timeout_seconds: 最长等待时间（单位：秒）。
    """
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            if sock.connect_ex((host, port)) == 0:
                return
        time.sleep(0.05)
    _LOGGER.warning("等待本地后端端口就绪超时: %s:%d", host, port)


class DesktopJsApi:
    """暴露给 WebView2 前端的轻量原生窗口控制桥接对象。"""

    def __init__(
        self,
        *,
        on_hide: Callable[[], None],
        on_resized: Callable[[int, int], None],
        on_set_expanded: Callable[[bool], dict[str, int | bool]],
        get_last_show_time: Callable[[], float],
        initial_pinned: bool = False,
        get_window: Callable[[], webview.Window | None],
    ) -> None:
        """初始化前端 JS 桥接接口。

        :param on_hide: 隐藏悬浮窗到托盘的回调函数。
        :param on_resized: 窗口尺寸更新后的尺寸同步回调（逻辑宽高）。
        :param on_set_expanded: 切换单屏（1x）与并列延伸双屏（2x）宽度的回调。
        :param get_last_show_time: 获取最近一次弹出窗口单调时间戳的回调。
        :param initial_pinned: 窗口初始是否固定（默认 ``False``，点击外部自动隐藏）。
        :param get_window: 获取当前 ``webview.Window`` 实例的回调。
        """
        #: 隐藏窗口回调
        self._on_hide = on_hide
        #: 同步最新逻辑宽高回调
        self._on_resized = on_resized
        #: 切换单双屏宽度回调
        self._on_set_expanded = on_set_expanded
        #: 获取最近一次弹出窗口时间（用于 350ms 失焦宽限期）
        self._get_last_show_time = get_last_show_time
        #: 当前是否锁定固定（True=点击外部不自动隐藏，False=点击外部自动隐藏）
        self._pinned = initial_pinned
        #: 获取窗口句柄回调
        self._get_window = get_window

    def hide_window(self) -> None:
        """隐藏悬浮窗至系统托盘（供前端关闭按钮或 ``Esc`` 键调用）。"""
        self._on_hide()

    def on_window_blur(self) -> bool:
        """处理窗口失焦（点击弹窗外部）事件：未固定且超过宽限期时自动隐藏。

        :returns: 本次触发了自动隐藏返回 ``True``，被固定或处于宽限期忽略返回 ``False``。
        """
        if self._pinned:
            return False
        if (time.monotonic() - self._get_last_show_time()) < _BLUR_GRACE_SECONDS:
            return False
        self._on_hide()
        return True

    def resize_window(self, width: int, height: int) -> dict[str, int]:
        """按前端右下角拖拽手柄传来的逻辑宽高动态调整无边框窗口大小。

        :param width: 目标逻辑宽度（自动限制在 ``380`` ~ ``2400`` 像素之间以兼容双屏展开）。
        :param height: 目标逻辑高度（自动限制在 ``360`` ~ ``1200`` 像素之间）。
        :returns: 实际生效的逻辑宽高字典 ``{"width": ..., "height": ...}``。
        """
        clamped_w = max(380, min(2400, int(round(width))))
        clamped_h = max(360, min(1200, int(round(height))))
        window = self._get_window()
        if window is not None:
            try:
                window.resize(clamped_w, clamped_h)
            except Exception:
                _LOGGER.debug("调整 WebView2 窗口尺寸时忽略异常", exc_info=True)
        self._on_resized(clamped_w, clamped_h)
        return {"width": clamped_w, "height": clamped_h}

    def set_expanded_mode(self, expanded: bool) -> dict[str, int | bool]:
        """展开或收起右侧并列延伸子屏（逻辑宽度 1x ↔ 2x）。

        :param expanded: ``True`` 向右扩一倍展开双屏，``False`` 收回单屏宽度。
        :returns: 生效后的 ``{"expanded": bool, "width": int, "height": int}`` 字典。
        """
        return self._on_set_expanded(bool(expanded))

    def set_pinned(self, pinned: bool) -> bool:
        """切换悬浮窗固定状态（固定后点击外部不自动关闭）。

        :param pinned: ``True`` 表示锁定固定，``False`` 表示恢复点外部自动隐藏。
        :returns: 切换后的最新固定状态。
        """
        self._pinned = bool(pinned)
        return self._pinned

    def is_pinned(self) -> bool:
        """查询当前悬浮窗是否处于固定状态。

        :returns: ``True`` 表示固定，``False`` 表示点外部自动隐藏。
        """
        return self._pinned


class DesktopApp:
    """桌面端主控类，负责协调本地后端线程、无边框 WebView2 窗口、热键与系统托盘。"""

    def __init__(
        self,
        config: AppConfig,
        *,
        selection_reader: SelectionReader | None = None,
    ) -> None:
        """初始化桌面端主控实例。

        :param config: 应用全局配置对象。
        :param selection_reader: 可选划词选区读取器（默认按配置构建混合策略读取器）。
        """
        #: 应用全局配置对象
        self._config = config
        #: 多态选区读取器
        self._selection_reader: SelectionReader = (
            selection_reader or create_selection_reader(config.desktop.selection_mode)
        )
        #: 桌面运行期状态（记录热键是否注册成功）
        self._runtime_status = RuntimeStatus()
        #: 本地 FastAPI 应用实例
        self._fastapi_app = create_app(config, runtime_status=self._runtime_status)
        #: 本地 uvicorn 服务实例
        self._uvicorn_server: uvicorn.Server | None = None
        #: WebView2 悬浮窗句柄
        self._window: webview.Window | None = None
        #: 单屏（主屏）逻辑宽度基准（展开双屏时向右扩为 2 倍，收起时恢复该宽度）
        self._primary_width: int = config.desktop.window_width
        #: 当前生效的悬浮窗总逻辑宽度（单屏时等于 ``_primary_width``，双屏时约为 2 倍）
        self._current_width: int = config.desktop.window_width
        #: 当前生效的悬浮窗逻辑高度（随用户右下角拖拽动态更新）
        self._current_height: int = config.desktop.window_height
        #: 当前是否处于向右扩一倍的双屏延伸查阅状态
        self._is_expanded: bool = False
        #: 最近一次定位悬浮窗的逻辑左上角坐标（作为获取 Win32 坐标失败时的兜底值）
        self._last_window_pos: tuple[int, int] = (120, 120)
        #: 最近一次显示悬浮窗的单调时间（用于防误关宽限期）
        self._last_show_monotonic: float = 0.0
        #: 暴露给前端的 JS 桥接对象（默认未固定，点击外部自动隐藏）
        self._js_api = DesktopJsApi(
            on_hide=self._hide_window,
            on_resized=self._update_window_size,
            on_set_expanded=self._set_expanded_mode,
            get_last_show_time=lambda: self._last_show_monotonic,
            initial_pinned=False,
            get_window=lambda: self._window,
        )
        #: 全局热键监听器
        self._hotkey_listener: GlobalHotkeyListener | None = None
        #: 系统托盘控制器
        self._tray: TrayController | None = None
        #: 命名退出事件监听器（用于接收新实例的优雅重启信号）
        self._shutdown_listener = ShutdownEventListener()
        #: 是否处于用户主动触发的彻底退出流程
        self._is_quitting: bool = False

    def _start_backend_server(self) -> None:
        """在后台守护线程启动本地 FastAPI + Uvicorn 服务。"""
        uv_config = uvicorn.Config(
            self._fastapi_app,
            host=self._config.server.host,
            port=self._config.server.port,
            log_level="warning",
            access_log=False,
        )
        self._uvicorn_server = uvicorn.Server(uv_config)
        server_thread = threading.Thread(
            target=self._uvicorn_server.run,
            name="learn-english-api",
            daemon=True,
        )
        server_thread.start()
        _wait_for_port(self._config.server.host, self._config.server.port)

    def _show_window(self) -> None:
        """显示悬浮卡片窗口并刷新失焦防误关时间戳。"""
        if self._window is None:
            return
        self._last_show_monotonic = time.monotonic()
        try:
            self._window.show()
        except Exception:
            _LOGGER.debug("显示 WebView2 窗口时忽略异常", exc_info=True)

    def _hide_window(self) -> None:
        """隐藏悬浮卡片窗口至系统托盘，并自动收起延伸子屏恢复单屏宽度。"""
        if self._window is None:
            return
        if self._is_expanded:
            self._set_expanded_mode(False)
            try:
                self._window.evaluate_js(
                    "window.dispatchEvent(new CustomEvent('learn-english:collapse-secondary'));"
                )
            except Exception:
                _LOGGER.debug("通知前端收起延伸子屏时忽略异常", exc_info=True)
        try:
            self._window.hide()
        except Exception:
            _LOGGER.debug("隐藏 WebView2 窗口时忽略异常", exc_info=True)

    def _update_window_size(self, width: int, height: int) -> None:
        """同步记录用户拖拽调整后的窗口逻辑尺寸，供后续鼠标旁定位裁剪使用。

        :param width: 最新逻辑宽度（像素）。
        :param height: 最新逻辑高度（像素）。
        """
        self._current_width = width
        self._current_height = height
        if self._is_expanded:
            self._primary_width = max(380, round(width / 2))
        else:
            self._primary_width = width

    def _get_native_window_bounds_and_work_area(self) -> tuple[int, int, int, int, int, int]:
        """读取当前悬浮窗逻辑左上角坐标及所在显示器逻辑工作区。

        :returns: ``(win_x, win_y, work_left, work_top, work_right, work_bottom)`` 逻辑像素元组。
        """
        win_x, win_y = self._last_window_pos
        work_left, work_top, work_right, work_bottom = 0, 0, 1920, 1040
        scale = 1.0

        hwnd: int | None = None
        if self._window is not None:
            try:
                from webview.platforms import winforms

                form = winforms.BrowserView.instances.get(self._window.uid)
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
            if monitor:
                scale = _get_monitor_scale_factor(int(monitor))
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(_MONITORINFO)
                if _USER32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                    work_left = info.rcWork.left
                    work_top = info.rcWork.top
                    work_right = info.rcWork.right
                    work_bottom = info.rcWork.bottom

            rect = wintypes.RECT()
            if _USER32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect)):
                safe_scale = scale if scale > 0 else 1.0
                win_x = round(rect.left / safe_scale)
                win_y = round(rect.top / safe_scale)
                return (
                    win_x,
                    win_y,
                    round(work_left / safe_scale),
                    round(work_top / safe_scale),
                    round(work_right / safe_scale),
                    round(work_bottom / safe_scale),
                )

        safe_scale = scale if scale > 0 else 1.0
        return (
            win_x,
            win_y,
            round(work_left / safe_scale),
            round(work_top / safe_scale),
            round(work_right / safe_scale),
            round(work_bottom / safe_scale),
        )

    def _set_expanded_mode(self, expanded: bool) -> dict[str, int | bool]:
        """在当前窗口内向右扩一倍展开延伸子屏，或收回至单屏基准宽度。

        :param expanded: ``True`` 表示展开双屏，``False`` 表示恢复单屏。
        :returns: 切换后的状态与逻辑尺寸字典。
        """
        if expanded:
            if self._is_expanded:
                return {
                    "expanded": True,
                    "width": self._current_width,
                    "height": self._current_height,
                }
            win_x, win_y, wl, wt, wr, wb = self._get_native_window_bounds_and_work_area()
            new_x, new_y, expanded_w = compute_expanded_window_geometry(
                win_x,
                win_y,
                self._primary_width,
                self._current_height,
                wl,
                wt,
                wr,
                wb,
            )
            self._is_expanded = True
            self._current_width = expanded_w
            self._last_window_pos = (new_x, new_y)
            self._last_show_monotonic = time.monotonic()
            if self._window is not None:
                try:
                    self._window.resize(expanded_w, self._current_height)
                    if new_x != win_x or new_y != win_y:
                        self._window.move(new_x, new_y)
                except Exception:
                    _LOGGER.debug("向右扩屏展开双栏时忽略异常", exc_info=True)
            return {
                "expanded": True,
                "width": expanded_w,
                "height": self._current_height,
            }

        if not self._is_expanded:
            return {
                "expanded": False,
                "width": self._current_width,
                "height": self._current_height,
            }

        self._is_expanded = False
        self._current_width = self._primary_width
        self._last_show_monotonic = time.monotonic()
        if self._window is not None:
            try:
                self._window.resize(self._primary_width, self._current_height)
            except Exception:
                _LOGGER.debug("收回延伸子屏恢复单屏宽度时忽略异常", exc_info=True)
        return {
            "expanded": False,
            "width": self._primary_width,
            "height": self._current_height,
        }

    def _attach_native_deactivate_hook(self) -> None:
        """在 WinForms 原生窗体层挂载 ``Deactivate`` 事件，确保未点击卡片内部也能点外部自动收起。"""
        if self._window is None:
            return
        try:
            from webview.platforms import winforms

            form = winforms.BrowserView.instances.get(self._window.uid)
            if form is not None:
                form.Deactivate += lambda _sender, _args: self._js_api.on_window_blur()
        except Exception:
            _LOGGER.debug("挂载原生 Deactivate 自动隐藏钩子失败，将仅依赖前端 blur 事件", exc_info=True)

    def _show_startup_toast(self) -> None:
        """在屏幕右下角弹出 2.5 秒后自动销毁的迷你启动成功提示浮窗。"""
        tx, ty = _get_primary_toast_position(_TOAST_WIDTH, _TOAST_HEIGHT)
        toast_html = _build_startup_toast_html(
            self._config.desktop.hotkey,
            hotkey_active=self._runtime_status.hotkey_active,
        )
        try:
            toast_window = webview.create_window(
                title="learn-english-toast",
                html=toast_html,
                width=_TOAST_WIDTH,
                height=_TOAST_HEIGHT,
                x=tx,
                y=ty,
                frameless=True,
                on_top=True,
                resizable=False,
                focus=False,
            )

            def _auto_close() -> None:
                """延迟指定秒数后自动销毁启动提示浮窗。"""
                time.sleep(_TOAST_DURATION_SECONDS)
                try:
                    toast_window.destroy()
                except Exception:
                    pass

            threading.Thread(
                target=_auto_close,
                name="learn-english-toast-timer",
                daemon=True,
            ).start()
        except Exception:
            _LOGGER.debug("弹出迷你启动提示浮窗失败", exc_info=True)

    def _on_webview_ready(self) -> None:
        """WebView2 主循环启动就绪后的初始化钩子：挂载失焦自动收起并展示 2.5 秒启动提示。"""
        self._attach_native_deactivate_hook()
        self._show_startup_toast()

    def _on_hotkey_triggered(self) -> None:
        """响应全局热键：区分「应用内延伸查词」与「外部软件划词」两条路径。

        - 若当前前台窗口是本悬浮窗自身：不触碰外部剪贴板/UIA，也不挪动主窗，
          直接派发 ``learn-english:nested-hotkey`` 通知前端读取左侧主屏 DOM 选区并在右侧扩一倍子屏展示；
        - 若当前前台窗口是外部软件：先取外部选区，收起可能残留的右侧子屏并恢复单屏宽度，
          在鼠标右下方弹出卡片并触发全新主屏解析。
        """
        if self._window is not None and _is_own_window_foreground():
            _LOGGER.debug("检测到全局热键在本应用窗口内触发，转交前端主屏选区做右侧延伸查阅")
            try:
                self._window.evaluate_js(
                    "window.dispatchEvent(new CustomEvent('learn-english:nested-hotkey'));"
                )
            except Exception:
                _LOGGER.debug("派发应用内延伸查词热键事件失败", exc_info=True)
            return

        # 必须在唤起自身窗口（抢走前台焦点）之前读取外部应用选区与周边上下文
        selection = self._selection_reader.read_selection()

        # 外部重新划词时收起旧的延伸子屏，恢复单屏基准宽度后再按鼠标定位
        if self._is_expanded:
            self._set_expanded_mode(False)

        # 传入最新单屏逻辑宽高，与 pywebview window.move() 内部乘以 scale 的约定保持严格一致
        x, y = _get_cursor_popup_position(self._primary_width, self._current_height)
        self._last_window_pos = (x, y)
        # 先显示再移动坐标，防止窗口从隐藏恢复时跳回旧位置
        self._show_window()
        if self._window is not None:
            try:
                self._window.move(x, y)
            except Exception:
                _LOGGER.debug("移动悬浮窗到鼠标右下方时忽略异常", exc_info=True)

        if self._window is None:
            return

        if not selection.text:
            try:
                self._window.evaluate_js(
                    "window.dispatchEvent(new CustomEvent('learn-english:focus-input'));"
                )
            except Exception:
                _LOGGER.debug("聚焦输入框事件派发失败", exc_info=True)
            return

        # 通过 json.dumps 安全转义任意英文标点、换行与引号，同时透传上下文语境与来源窗口
        payload_js = json.dumps(
            {
                "text": selection.text,
                "contextSentence": selection.context_sentence,
                "sourceHint": selection.source_hint,
            },
            ensure_ascii=False,
        )
        script = (
            "window.dispatchEvent(new CustomEvent('learn-english:lookup', "
            f"{{ detail: {payload_js} }}));"
        )
        try:
            self._window.evaluate_js(script)
        except Exception:
            _LOGGER.debug("向 WebView2 派发划词事件失败，回退为 URL 导航", exc_info=True)
            encoded = urllib.parse.quote(selection.text)
            base_url = f"http://{self._config.server.host}:{self._config.server.port}"
            self._window.load_url(f"{base_url}/?text={encoded}")

    def _on_window_closing(self) -> bool:
        """拦截窗口关闭按钮：非彻底退出时隐藏到系统托盘并保持后台运行。

        :returns: 仅在彻底退出流程中返回 ``True`` 允许销毁窗口，否则返回 ``False``。
        """
        if not self._is_quitting:
            self._hide_window()
            return False
        return True

    def _shutdown(self) -> None:
        """按逆序安全关闭退出事件监听、热键监听、托盘图标、WebView 窗口与本地服务。"""
        self._is_quitting = True
        self._shutdown_listener.stop()
        if self._hotkey_listener is not None:
            self._hotkey_listener.stop()
        if self._tray is not None:
            self._tray.stop()
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
        if self._uvicorn_server is not None:
            self._uvicorn_server.should_exit = True

    def run(self) -> None:
        """启动完整的桌面学习助手主循环（阻塞直到用户退出）。"""
        # 先尝试注册全局热键，以便启动提示与 /api/config 展示真实热键状态
        try:
            self._hotkey_listener = GlobalHotkeyListener(
                self._config.desktop.hotkey,
                self._on_hotkey_triggered,
            )
            self._hotkey_listener.start()
            self._runtime_status.hotkey_active = True
            self._runtime_status.hotkey_error = None
        except ConfigError as exc:
            self._runtime_status.hotkey_active = False
            self._runtime_status.hotkey_error = str(exc)
            _LOGGER.warning("全局热键未启用: %s", exc)

        self._start_backend_server()
        base_url = f"http://{self._config.server.host}:{self._config.server.port}"

        # 启动时主卡片静默隐藏待命，通过右下角 2.5 秒迷你浮窗告知用户启动成功
        self._window = webview.create_window(
            title="learn-english",
            url=base_url,
            width=self._config.desktop.window_width,
            height=self._config.desktop.window_height,
            frameless=True,
            hidden=True,
            easy_drag=False,
            on_top=self._config.desktop.always_on_top,
            resizable=True,
            js_api=self._js_api,
        )
        self._window.events.closing += self._on_window_closing

        self._tray = TrayController(
            on_show=self._show_window,
            on_hide=self._hide_window,
            on_quit=self._shutdown,
        )
        self._tray.start()
        self._shutdown_listener.start(self._shutdown)

        try:
            webview.start(self._on_webview_ready)
        finally:
            self._shutdown()
