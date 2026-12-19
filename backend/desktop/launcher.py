"""Windows 桌面悬浮窗启动器：整合本地 FastAPI、WebView2、全局热键与托盘。"""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.parse

import uvicorn
import webview

from backend.api.app import create_app
from backend.common.config import AppConfig
from backend.common.errors import ConfigError
from backend.common.logging import get_logger
from backend.desktop.clipboard import capture_selected_text
from backend.desktop.hotkey import GlobalHotkeyListener
from backend.desktop.tray import TrayController

_LOGGER = get_logger(__name__)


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
    """桌面端主控类，负责协调本地后端线程、WebView2 窗口、热键与系统托盘。"""

    def __init__(self, config: AppConfig) -> None:
        """初始化桌面端主控实例。

        :param config: 应用全局配置对象。
        """
        #: 应用全局配置对象
        self._config = config
        #: 本地 FastAPI 应用实例
        self._fastapi_app = create_app(config)
        #: 本地 uvicorn 服务实例
        self._uvicorn_server: uvicorn.Server | None = None
        #: WebView2 悬浮窗句柄
        self._window: webview.Window | None = None
        #: 全局热键监听器
        self._hotkey_listener: GlobalHotkeyListener | None = None
        #: 系统托盘控制器
        self._tray: TrayController | None = None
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
        """显示并恢复置顶悬浮卡片窗口。"""
        if self._window is None:
            return
        try:
            self._window.show()
            self._window.restore()
        except Exception:
            _LOGGER.debug("显示 WebView2 窗口时忽略异常", exc_info=True)

    def _hide_window(self) -> None:
        """隐藏悬浮卡片窗口至系统托盘。"""
        if self._window is None:
            return
        try:
            self._window.hide()
        except Exception:
            _LOGGER.debug("隐藏 WebView2 窗口时忽略异常", exc_info=True)

    def _on_hotkey_triggered(self) -> None:
        """响应全局热键：抓取选中文本、唤起悬浮窗并向前端派发查词事件。"""
        selected = capture_selected_text()
        self._show_window()
        if not selected or self._window is None:
            return

        # 通过 json.dumps 安全转义任意英文标点、换行与引号
        payload_js = json.dumps({"text": selected}, ensure_ascii=False)
        script = (
            "window.dispatchEvent(new CustomEvent('learn-english:lookup', "
            f"{{ detail: {payload_js} }}));"
        )
        try:
            self._window.evaluate_js(script)
        except Exception:
            _LOGGER.debug("向 WebView2 派发划词事件失败，回退为 URL 导航", exc_info=True)
            encoded = urllib.parse.quote(selected)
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
        """按逆序安全关闭热键监听、托盘图标、WebView 窗口与本地服务。"""
        self._is_quitting = True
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
        self._start_backend_server()
        base_url = f"http://{self._config.server.host}:{self._config.server.port}"

        self._window = webview.create_window(
            title="learn-english",
            url=base_url,
            width=self._config.desktop.window_width,
            height=self._config.desktop.window_height,
            on_top=self._config.desktop.always_on_top,
            resizable=True,
        )
        # 点击右上角关闭按钮时隐藏至托盘，保持后台热键常驻
        self._window.events.closing += self._on_window_closing

        self._tray = TrayController(
            on_show=self._show_window,
            on_hide=self._hide_window,
            on_quit=self._shutdown,
        )
        self._tray.start()

        try:
            self._hotkey_listener = GlobalHotkeyListener(
                self._config.desktop.hotkey,
                self._on_hotkey_triggered,
            )
            self._hotkey_listener.start()
        except ConfigError as exc:
            _LOGGER.warning("全局热键未启用: %s", exc)

        try:
            webview.start()
        finally:
            self._shutdown()
