"""桌面交互通用层：暴露给 WebView 前端（WebView2 / WKWebView 共用）的窗口控制桥接接口。"""

from __future__ import annotations

from collections.abc import Callable
import time
from typing import Any

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

#: 唤起窗口后的失焦防误关宽限期（秒）
BLUR_GRACE_SECONDS = 0.35


class DesktopJsApi:
    """暴露给前端页面的轻量跨平台原生窗口控制桥接对象。"""

    def __init__(
        self,
        *,
        on_hide: Callable[[], None],
        on_resized: Callable[[int, int], None],
        on_set_expanded: Callable[[bool], dict[str, int | bool]],
        get_last_show_time: Callable[[], float],
        initial_pinned: bool = False,
        get_window: Callable[[], Any],
        on_open_permission_settings: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        """初始化前端 JS 桥接接口。

        :param on_hide: 隐藏悬浮窗到托盘/状态栏的回调函数。
        :param on_resized: 窗口尺寸更新后的逻辑宽高同步回调。
        :param on_set_expanded: 切换单屏（1x）与并列延伸双屏（2x）宽度的回调。
        :param get_last_show_time: 获取最近一次弹出窗口单调时间戳的回调。
        :param initial_pinned: 窗口初始是否固定（默认 ``False``，点击外部自动隐藏）。
        :param get_window: 获取当前 ``pywebview`` 窗口实例的回调。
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
        #: 打开系统辅助功能权限设置并复制解释器路径的回调
        self._on_open_permission_settings = on_open_permission_settings

    def hide_window(self) -> None:
        """隐藏悬浮窗至系统托盘或菜单栏（供前端关闭按钮或 ``Esc`` 键调用）。"""
        self._on_hide()

    def on_window_blur(self) -> bool:
        """处理窗口失焦（点击弹窗外部）事件：未固定且超过宽限期时自动隐藏。

        :returns: 本次触发了自动隐藏返回 ``True``，被固定或处于宽限期忽略返回 ``False``。
        """
        if self._pinned:
            return False
        if (time.monotonic() - self._get_last_show_time()) < BLUR_GRACE_SECONDS:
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
                _LOGGER.debug("调整 WebView 窗口尺寸时忽略异常", exc_info=True)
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

    def open_accessibility_settings(self) -> dict[str, Any]:
        """复制当前 Python 解释器真实路径并打开操作系统辅助功能权限设置页。

        :returns: 包含 ``trusted`` 与 ``executablePath`` 的字典。
        """
        if self._on_open_permission_settings is None:
            return {"trusted": True, "executablePath": ""}
        return self._on_open_permission_settings()
