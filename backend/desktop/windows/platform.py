"""Windows 桌面适配层：组装完整 Windows 原生端口集合的工厂函数。"""

from __future__ import annotations

from collections.abc import Callable

from backend.common.config import AppConfig
from backend.desktop.platform_port import DesktopPlatform, HotkeyPort, TrayPort
from backend.desktop.windows.hotkey import WindowsHotkeyAdapter
from backend.desktop.windows.selection import create_windows_selection_adapter
from backend.desktop.windows.single_instance import WindowsSingleInstanceAdapter
from backend.desktop.windows.tray import WindowsTrayAdapter
from backend.desktop.windows.window_native import WindowsWindowNativeAdapter


def create_windows_desktop_platform(config: AppConfig) -> DesktopPlatform:
    """按应用全局配置装配完整的 Windows 桌面原生适配器集合。

    :param config: 应用全局配置对象。
    :returns: 已绑定全部 Win32 / UIA / WinForms 端口实现的 :class:`DesktopPlatform`。
    """

    def _build_hotkey(hotkey_str: str, callback: Callable[[], None]) -> HotkeyPort:
        """创建 Windows 全局热键监听器。"""
        return WindowsHotkeyAdapter(hotkey_str, callback)

    def _build_tray(
        on_show: Callable[[], None],
        on_hide: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> TrayPort:
        """创建 Windows 系统托盘控制器。"""
        return WindowsTrayAdapter(
            hotkey_label=config.desktop.formatted_hotkey(platform_key="win32"),
            on_show=on_show,
            on_hide=on_hide,
            on_quit=on_quit,
        )

    return DesktopPlatform(
        platform_name="windows",
        single_instance=WindowsSingleInstanceAdapter(),
        selection=create_windows_selection_adapter(config.desktop.selection_mode),
        window_native=WindowsWindowNativeAdapter(),
        create_hotkey=_build_hotkey,
        create_tray=_build_tray,
    )
