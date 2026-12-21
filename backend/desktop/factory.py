"""桌面交互通用层：按当前操作系统动态加载对应平台适配实现的路由工厂。

通过函数内延迟导入严格隔离各操作系统的原生依赖（Windows 的 ``ctypes.WinDLL`` / ``comtypes``
与 macOS 的 ``pyobjc``），避免跨平台导入失败。
"""

from __future__ import annotations

import sys

from backend.common.config import AppConfig
from backend.common.errors import ConfigError
from backend.desktop.platform_port import DesktopPlatform


def create_desktop_platform(config: AppConfig, *, platform_key: str | None = None) -> DesktopPlatform:
    """根据当前操作系统装配对应的多态桌面平台适配器集合。

    :param config: 应用全局配置对象。
    :param platform_key: 可选显式平台标识（默认取 ``sys.platform``，便于跨平台测试）。
    :returns: 实现全部桌面端口协议的 :class:`DesktopPlatform` 实例。
    :raises ConfigError: 当运行在尚未实现桌面适配的操作系统上时抛出。
    """
    active = (platform_key or sys.platform).lower()
    if active.startswith("win"):
        from backend.desktop.windows.platform import create_windows_desktop_platform

        return create_windows_desktop_platform(config)

    if active == "darwin":
        raise ConfigError(
            "macOS 桌面原生适配子包（backend.desktop.macos）待在 Mac 设备上接入；"
            "当前可先使用 `--server-only` 模式运行跨平台后端与前端。"
        )

    raise ConfigError(
        f"当前操作系统 '{active}' 暂未提供桌面悬浮窗适配，请使用 `--server-only` 模式运行。"
    )
