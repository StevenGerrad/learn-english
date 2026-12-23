"""桌面交互通用层：跨操作系统（Windows / macOS）原生适配端口协议定义。

通用桌面编排主控 ``DesktopApp`` 与启动入口 ``backend.main`` 仅依赖本文件中的
``typing.Protocol`` 端口契约，不直接导入任何 Win32 / WinForms 或 Cocoa / AppKit 模块。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from backend.desktop.geometry import CursorMonitorSnapshot, ScreenRect
from backend.lookup.context_extractor import SelectionSnapshot


class HotkeyPort(Protocol):
    """全局热键注册与生命周期管理端口。"""

    def start(self) -> None:
        """注册并开始监听全局划词热键。

        :raises ConfigError: 当热键格式非法或被系统其他软件占用时抛出。
        """
        ...

    def stop(self) -> None:
        """注销全局热键并释放监听资源。"""
        ...


class SelectionPort(Protocol):
    """跨外部应用读取当前选中文本及同段落前后语境的端口。"""

    def read_selected_text(self) -> str:
        """仅读取外部前台应用中用户选中的英文文本。

        :returns: 去除首尾空白后的选中文本；未选中或无法读取时返回空字符串。
        """
        ...

    def read_selection(self) -> SelectionSnapshot:
        """读取外部前台应用中的选中文本、同段落前后 30 词语境与窗口来源提示。

        :returns: 统一的 :class:`SelectionSnapshot` 快照对象。
        """
        ...


class TrayPort(Protocol):
    """系统托盘（Windows）或顶部状态菜单栏图标（macOS）生命周期端口。"""

    def start(self) -> None:
        """在 WebView 主循环就绪时挂载托盘/状态栏图标（兼容 macOS Cocoa 主线程约束）。"""
        ...

    def stop(self) -> None:
        """销毁托盘/状态栏图标并释放资源。"""
        ...


class SingleInstancePort(Protocol):
    """单实例独占、平滑重启抢占、退出信号监听与无控制台图形告警端口。"""

    def acquire_with_takeover(self, *, app_id: str) -> bool:
        """获取单实例锁；若检测到旧实例正在运行，自动通知其退出或按 ``app_id`` 抢占。

        :param app_id: 唯一命令行标识（例如 ``"learn-english"``）。
        :returns: 成功独占主实例锁返回 ``True``；抢占失败返回 ``False``。
        """
        ...

    def start_shutdown_listener(self, on_shutdown: Callable[[], None]) -> None:
        """开始监听来自后续新实例发起的优雅重启退出信号。

        :param on_shutdown: 收到退出信号时触发的清理回调。
        """
        ...

    def stop_shutdown_listener(self) -> None:
        """停止退出信号监听器。"""
        ...

    def release(self) -> None:
        """释放当前进程持有的单实例互斥锁或文件锁。"""
        ...

    def show_alert(self, title: str, message: str, *, is_error: bool = False) -> None:
        """在无终端后台启动模式下弹出操作系统原生提示对话框。

        :param title: 对话框标题。
        :param message: 对话框正文。
        :param is_error: 是否使用错误级别图标。
        """
        ...


class WindowNativePort(Protocol):
    """与具体操作系统窗口管理器交互的原生窗口增强端口。"""

    def get_cursor_and_work_area(self) -> CursorMonitorSnapshot:
        """获取当前鼠标所在的逻辑坐标及对应显示器的逻辑可用工作区。

        :returns: 已换算为左上角原点逻辑像素的 :class:`CursorMonitorSnapshot`。
        """
        ...

    def get_primary_work_area(self) -> ScreenRect:
        """获取主显示器的逻辑可用工作区（供右下角迷你启动提示定位）。

        :returns: 左上角原点逻辑像素的 :class:`ScreenRect`。
        """
        ...

    def get_window_bounds_and_work_area(
        self,
        window: Any,
        *,
        fallback_pos: tuple[int, int],
    ) -> tuple[int, int, ScreenRect]:
        """获取当前悬浮窗的逻辑左上角坐标及其所在显示器逻辑工作区（供 2x 扩屏使用）。

        :param window: ``pywebview`` 窗口对象。
        :param fallback_pos: 无法读取原生句柄时使用的兜底逻辑坐标 ``(x, y)``。
        :returns: ``(win_x, win_y, work_area)`` 逻辑元组。
        """
        ...

    def is_own_window_foreground(self) -> bool:
        """判断当前操作系统前台活动窗口是否属于本应用自身进程。

        :returns: 前台窗口归属本进程返回 ``True``，否则返回 ``False``。
        """
        ...

    def attach_native_window_hooks(
        self,
        window: Any,
        *,
        on_deactivate: Callable[[], object],
        on_reopen: Callable[[], object] | None = None,
    ) -> None:
        """在 WebView 窗体就绪后挂载原生失焦自动收起、二次打开唤醒或 macOS 全屏 Space 悬浮属性。

        :param window: ``pywebview`` 窗口对象。
        :param on_deactivate: 窗口失焦（点击弹窗外部）时的回调。
        :param on_reopen: 用户在应用已驻留后台时再次双击应用图标的唤醒回调。
        """
        ...


@dataclass(frozen=True)
class DesktopPlatform:
    """单个操作系统完整桌面原生能力的聚合装配对象。"""

    #: 操作系统标识（例如 ``windows`` 或 ``macos``）
    platform_name: str
    #: 单实例抢占与原生告警端口
    single_instance: SingleInstancePort
    #: 外部应用划词选区与语境读取端口
    selection: SelectionPort
    #: 原生窗口坐标、前台检测与失焦钩子端口
    window_native: WindowNativePort
    #: 按热键字符串与回调创建热键监听器的工厂函数
    create_hotkey: Callable[[str, Callable[[], None]], HotkeyPort]
    #: 按显示/隐藏/退出回调创建托盘控制器的工厂函数
    create_tray: Callable[[Callable[[], None], Callable[[], None], Callable[[], None]], TrayPort]
    #: 检查当前操作系统跨应用划词所需权限是否已就绪（Windows 默认恒为 True，macOS 检查辅助功能权限）
    is_selection_permission_trusted: Callable[[], bool] = lambda: True
    #: 打开跨应用划词权限指引弹窗或系统设置页（startup=True 表示启动期主动自检引导）
    open_selection_permission_guide: Callable[[bool], dict[str, Any]] = (
        lambda _startup=False: {"trusted": True, "executablePath": ""}
    )
