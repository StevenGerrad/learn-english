"""桌面交互通用层：跨平台桌面悬浮窗编排主控（Windows 与 macOS 共用同一套交互流程）。

本模块不直接调用任何操作系统专属 API（零 ``WinDLL`` / ``WinForms`` / ``AppKit`` 引用），
所有原生窗口坐标、全局热键、外部选区读取、托盘/状态栏与单实例信号均通过
:class:`DesktopPlatform` 多态端口完成。
"""

from __future__ import annotations

import html as html_lib
import json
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
from backend.desktop.factory import create_desktop_platform
from backend.desktop.geometry import (
    compute_expanded_window_geometry,
    compute_popup_position,
    compute_toast_position,
)
from backend.desktop.js_api import DesktopJsApi
from backend.desktop.platform_port import (
    DesktopPlatform,
    HotkeyPort,
    SelectionPort,
    TrayPort,
)

_LOGGER = get_logger(__name__)

#: 启动成功迷你提示浮窗逻辑宽高（像素）
_TOAST_WIDTH = 340
_TOAST_HEIGHT = 48
#: 启动迷你提示自动关闭延迟（秒）
_TOAST_DURATION_SECONDS = 2.5


def _build_startup_toast_html(
    hotkey_label: str,
    *,
    hotkey_active: bool,
    permission_trusted: bool = True,
) -> str:
    """生成 2.5 秒自动消失的右下角迷你启动成功提示浮窗 HTML。

    :param hotkey_label: 已按平台格式化的全局划词热键展示标签（如 ``Option + Q`` 或 ``Alt + Q``）。
    :param hotkey_active: 全局热键是否成功注册。
    :param permission_trusted: 跨应用划词所需的系统辅助功能权限是否已就绪。
    :returns: 内联样式自包含的 HTML 文档字符串。
    """
    hotkey_text = html_lib.escape(hotkey_label)
    if not hotkey_active:
        dot_color = "#f59e0b"
        title = f"learn-english 已启动 · {hotkey_text} 被占用"
    elif not permission_trusted:
        dot_color = "#f59e0b"
        title = "learn-english 已启动 · 划词权限见菜单栏"
    else:
        dot_color = "#10b981"
        title = f"learn-english 已启动 · {hotkey_text} 划词"

    return (
        "<!doctype html><html><head><meta charset='utf-8'><style>"
        "html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;"
        "background:#0f172a;color:#f8fafc;"
        "font-family:'Segoe UI','-apple-system','PingFang SC','Microsoft YaHei',sans-serif;}"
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


class DesktopApp:
    """跨平台桌面端主控类，协调本地后端线程、无边框 WebView 窗口、热键与系统托盘/菜单栏。"""

    def __init__(
        self,
        config: AppConfig,
        *,
        platform: DesktopPlatform | None = None,
        selection_reader: SelectionPort | None = None,
    ) -> None:
        """初始化桌面端主控实例。

        :param config: 应用全局配置对象。
        :param platform: 可选已装配的操作系统桌面平台适配器（未传时按当前系统自动创建）。
        :param selection_reader: 可选自定义选区读取器（主要用于集成测试覆盖）。
        """
        #: 应用全局配置对象
        self._config = config
        #: 操作系统桌面原生适配集合
        self._platform: DesktopPlatform = platform or create_desktop_platform(config)
        #: 多态选区读取端口
        self._selection_reader: SelectionPort = selection_reader or self._platform.selection
        #: 桌面运行期状态（记录热键是否注册成功及实时权限状态钩子）
        self._runtime_status = RuntimeStatus(
            check_accessibility=self._platform.is_selection_permission_trusted,
        )
        #: 本地 FastAPI 应用实例
        self._fastapi_app = create_app(config, runtime_status=self._runtime_status)
        #: 本地 uvicorn 服务实例
        self._uvicorn_server: uvicorn.Server | None = None
        #: WebView 悬浮窗句柄
        self._window: webview.Window | None = None
        #: 单屏（主屏）逻辑宽度基准（展开双屏时向右扩为 2 倍，收起时恢复该宽度）
        self._primary_width: int = config.desktop.window_width
        #: 当前生效的悬浮窗总逻辑宽度
        self._current_width: int = config.desktop.window_width
        #: 当前生效的悬浮窗逻辑高度
        self._current_height: int = config.desktop.window_height
        #: 当前是否处于向右扩一倍的双屏延伸查阅状态
        self._is_expanded: bool = False
        #: 最近一次定位悬浮窗的逻辑左上角坐标兜底值
        self._last_window_pos: tuple[int, int] = (120, 120)
        #: 最近一次显示悬浮窗的单调时间（用于防误关宽限期）
        self._last_show_monotonic: float = 0.0
        #: 暴露给前端的 JS 桥接对象
        self._js_api = DesktopJsApi(
            on_hide=self._hide_window,
            on_resized=self._update_window_size,
            on_set_expanded=self._set_expanded_mode,
            get_last_show_time=lambda: self._last_show_monotonic,
            initial_pinned=False,
            get_window=lambda: self._window,
            on_open_permission_settings=lambda: self._platform.open_selection_permission_guide(False),
        )
        #: 全局热键监听器
        self._hotkey_listener: HotkeyPort | None = None
        #: 系统托盘或状态菜单栏控制器
        self._tray: TrayPort | None = None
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
            _LOGGER.debug("显示 WebView 窗口时忽略异常", exc_info=True)

    def _hide_window(self) -> None:
        """隐藏悬浮卡片窗口至托盘/菜单栏，并自动收起延伸子屏恢复单屏宽度。"""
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
            _LOGGER.debug("隐藏 WebView 窗口时忽略异常", exc_info=True)

    def _update_window_size(self, width: int, height: int) -> None:
        """同步记录用户拖拽调整后的窗口逻辑尺寸。

        :param width: 最新逻辑宽度（像素）。
        :param height: 最新逻辑高度（像素）。
        """
        self._current_width = width
        self._current_height = height
        if self._is_expanded:
            self._primary_width = max(380, round(width / 2))
        else:
            self._primary_width = width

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
            win_x, win_y, work = self._platform.window_native.get_window_bounds_and_work_area(
                self._window,
                fallback_pos=self._last_window_pos,
            )
            new_x, new_y, expanded_w = compute_expanded_window_geometry(
                win_x,
                win_y,
                self._primary_width,
                self._current_height,
                work.left,
                work.top,
                work.right,
                work.bottom,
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

    def _show_startup_toast(self, *, permission_trusted: bool = True) -> None:
        """在主屏右下角弹出 2.5 秒后自动销毁的迷你启动成功提示浮窗。

        :param permission_trusted: 当前跨应用划词权限是否已就绪。
        """
        work = self._platform.window_native.get_primary_work_area()
        tx, ty = compute_toast_position(
            _TOAST_WIDTH,
            _TOAST_HEIGHT,
            work.left,
            work.top,
            work.right,
            work.bottom,
        )
        toast_html = _build_startup_toast_html(
            self._config.desktop.formatted_hotkey(),
            hotkey_active=self._runtime_status.hotkey_active,
            permission_trusted=permission_trusted,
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
        """WebView 主循环就绪回调：挂载原生失焦/重开/全屏钩子、启动托盘/菜单栏并执行启动权限自检。"""
        self._platform.window_native.attach_native_window_hooks(
            self._window,
            on_deactivate=self._js_api.on_window_blur,
            on_reopen=self._show_window,
        )
        if self._tray is not None:
            self._tray.start()
        permission_trusted = self._platform.is_selection_permission_trusted()
        self._show_startup_toast(permission_trusted=permission_trusted)
        if not permission_trusted:
            self._platform.open_selection_permission_guide(True)

    def _on_hotkey_triggered(self) -> None:
        """响应全局热键：区分「应用内延伸查词」与「外部软件划词」两条路径。"""
        if self._window is not None and self._platform.window_native.is_own_window_foreground():
            _LOGGER.debug("检测到全局热键在本应用窗口内触发，转交前端主屏选区做右侧延伸查阅")
            try:
                self._window.evaluate_js(
                    "window.dispatchEvent(new CustomEvent('learn-english:nested-hotkey'));"
                )
            except Exception:
                _LOGGER.debug("派发应用内延伸查词热键事件失败", exc_info=True)
            return

        # 必须在唤起自身窗口之前读取外部应用选区与周边语境
        selection = self._selection_reader.read_selection()

        if self._is_expanded:
            self._set_expanded_mode(False)

        snap = self._platform.window_native.get_cursor_and_work_area()
        x, y = compute_popup_position(
            snap.cursor_x,
            snap.cursor_y,
            self._primary_width,
            self._current_height,
            snap.work_area.left,
            snap.work_area.top,
            snap.work_area.right,
            snap.work_area.bottom,
        )
        self._last_window_pos = (x, y)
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
                    "window.__LEARN_ENGLISH_PENDING_FOCUS__ = true;"
                    "window.dispatchEvent(new CustomEvent('learn-english:focus-input'));"
                )
            except Exception:
                _LOGGER.debug("聚焦输入框事件派发失败", exc_info=True)
            return

        payload_js = json.dumps(
            {
                "text": selection.text,
                "contextSentence": selection.context_sentence,
                "sourceHint": selection.source_hint,
            },
            ensure_ascii=False,
        )
        script = (
            f"window.__LEARN_ENGLISH_PENDING_LOOKUP__ = {payload_js};"
            "window.dispatchEvent(new CustomEvent('learn-english:lookup', "
            f"{{ detail: {payload_js} }}));"
        )
        try:
            self._window.evaluate_js(script)
        except Exception:
            _LOGGER.debug("向 WebView 派发划词事件失败，回退为 URL 导航", exc_info=True)
            encoded = urllib.parse.quote(selection.text)
            base_url = f"http://{self._config.server.host}:{self._config.server.port}"
            self._window.load_url(f"{base_url}/?text={encoded}")

    def _on_window_closing(self) -> bool:
        """拦截窗口关闭事件：非彻底退出时隐藏到托盘/状态栏并保持后台运行。

        :returns: 仅在彻底退出流程中返回 ``True`` 允许销毁窗口，否则返回 ``False``。
        """
        if not self._is_quitting:
            self._hide_window()
            return False
        return True

    def _shutdown(self) -> None:
        """按逆序安全关闭退出监听、热键、托盘/状态栏、WebView 窗口与本地服务。"""
        self._is_quitting = True
        self._platform.single_instance.stop_shutdown_listener()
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
        """启动完整的跨平台桌面学习助手主循环（阻塞直到用户退出）。"""
        try:
            self._hotkey_listener = self._platform.create_hotkey(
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

        self._tray = self._platform.create_tray(
            self._show_window,
            self._hide_window,
            self._shutdown,
        )
        self._platform.single_instance.start_shutdown_listener(self._shutdown)

        try:
            webview.start(self._on_webview_ready)
        finally:
            self._shutdown()
