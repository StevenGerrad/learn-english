"""macOS 桌面适配层：组装完整 macOS 原生端口集合的工厂函数。"""

from __future__ import annotations

from collections.abc import Callable

from backend.common.config import AppConfig
from backend.desktop.macos.hotkey import MacosHotkeyAdapter
from backend.desktop.macos.permissions import (
    handle_permission_guide_action,
    is_accessibility_trusted,
)
from backend.desktop.macos.selection import create_macos_selection_adapter
from backend.desktop.macos.single_instance import MacosSingleInstanceAdapter
from backend.desktop.macos.tray import MacosTrayAdapter
from backend.desktop.macos.window_native import MacosWindowNativeAdapter
from backend.desktop.platform_port import DesktopPlatform, HotkeyPort, TrayPort


def create_macos_desktop_platform(config: AppConfig) -> DesktopPlatform:
    """按应用全局配置装配完整的 macOS 桌面原生适配器集合。

    :param config: 应用全局配置对象。
    :returns: 已绑定全部 Carbon / Accessibility / AppKit 端口实现的 :class:`DesktopPlatform`。
    """

    def _build_hotkey(hotkey_str: str, callback: Callable[[], None]) -> HotkeyPort:
        """创建 macOS 全局热键监听器。"""
        return MacosHotkeyAdapter(hotkey_str, callback)

    def _build_tray(
        on_show: Callable[[], None],
        on_hide: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> TrayPort:
        """创建 macOS 顶部状态菜单栏控制器。"""
        return MacosTrayAdapter(
            hotkey_label=config.desktop.formatted_hotkey(platform_key="darwin"),
            on_show=on_show,
            on_hide=on_hide,
            on_quit=on_quit,
        )

    return DesktopPlatform(
        platform_name="macos",
        single_instance=MacosSingleInstanceAdapter(),
        selection=create_macos_selection_adapter(config.desktop.selection_mode),
        window_native=MacosWindowNativeAdapter(),
        create_hotkey=_build_hotkey,
        create_tray=_build_tray,
        is_selection_permission_trusted=lambda: is_accessibility_trusted(prompt_system=False),
        open_selection_permission_guide=handle_permission_guide_action,
    )
