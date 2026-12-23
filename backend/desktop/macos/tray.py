"""macOS 桌面适配层：基于 ``AppKit.NSStatusBar`` 与内存绘制模板图标的顶部菜单栏实现。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from backend.common.logging import get_logger
from backend.desktop.macos.dispatch import dispatch_to_worker, run_on_main_thread
from backend.desktop.macos.permissions import (
    restart_macos_application,
    show_accessibility_guide_dialog,
)

_LOGGER = get_logger(__name__)

_MENU_TARGET_CLS: Any = None


def _get_menu_target_class() -> Any:
    """延迟定义并缓存响应 ``NSMenuItem`` 点击动作的 Objective-C Target 子类。

    :returns: 继承自 ``NSObject`` 的菜单动作代理类。
    """
    global _MENU_TARGET_CLS
    if _MENU_TARGET_CLS is not None:
        return _MENU_TARGET_CLS

    from Foundation import NSObject
    import objc

    class _LearnEnglishStatusMenuTarget(NSObject):
        """转发 macOS 状态栏菜单点击事件至后台工作线程。"""

        def initWithCallbacks_(
            self,
            callbacks: tuple[
                Callable[[], None],
                Callable[[], None],
                Callable[[], None],
                Callable[[], None],
                Callable[[], None],
            ],
        ) -> Any:
            """绑定显示、隐藏、热重启、权限指引与退出回调函数。"""
            self = objc.super(_LearnEnglishStatusMenuTarget, self).init()
            if self is None:
                return None
            (
                self._on_show,
                self._on_hide,
                self._on_restart,
                self._on_perm_guide,
                self._on_quit,
            ) = callbacks
            return self

        @objc.IBAction
        def handleShow_(self, _sender: Any) -> None:
            """响应「显示学习卡片」菜单项。"""
            dispatch_to_worker(self._on_show, name="learn-english-tray-show")

        @objc.IBAction
        def handleHide_(self, _sender: Any) -> None:
            """响应「隐藏窗口」菜单项。"""
            dispatch_to_worker(self._on_hide, name="learn-english-tray-hide")

        @objc.IBAction
        def handleRestart_(self, _sender: Any) -> None:
            """响应「重启应用」菜单项（免重编热重载最新代码与配置）。"""
            dispatch_to_worker(self._on_restart, name="learn-english-tray-restart")

        @objc.IBAction
        def handlePermissionGuide_(self, _sender: Any) -> None:
            """响应「全局划词权限指引...」菜单项。"""
            dispatch_to_worker(self._on_perm_guide, name="learn-english-tray-perm")

        @objc.IBAction
        def handleQuit_(self, _sender: Any) -> None:
            """响应「退出」菜单项。"""
            dispatch_to_worker(self._on_quit, name="learn-english-tray-quit")

    _MENU_TARGET_CLS = _LearnEnglishStatusMenuTarget
    return _MENU_TARGET_CLS


def _create_status_bar_template_image() -> Any:
    """在内存中绘制 18x18 逻辑点的 macOS 状态栏模板图标（自动适配浅色/深色系统菜单栏）。

    :returns: ``isTemplate=True`` 的 ``NSImage`` 实例；若绘制异常则返回 ``None``。
    """
    try:
        import AppKit
        from Foundation import NSMakeRect, NSMakeSize

        image = AppKit.NSImage.alloc().initWithSize_(NSMakeSize(18.0, 18.0))
        image.lockFocus()
        try:
            AppKit.NSColor.blackColor().setStroke()
            border = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(1.5, 1.5, 15.0, 15.0),
                3.6,
                3.6,
            )
            border.setLineWidth_(1.5)
            border.stroke()

            AppKit.NSColor.blackColor().setFill()
            for y_pos, line_w in ((11.5, 9.0), (8.2, 6.8), (4.9, 9.0)):
                bar = AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(4.5, y_pos, line_w, 1.6),
                    0.8,
                    0.8,
                )
                bar.fill()
        finally:
            image.unlockFocus()
        image.setTemplate_(True)
        return image
    except Exception:
        _LOGGER.debug("绘制 macOS 状态栏模板图标失败，回退文字标题", exc_info=True)
        return None


class MacosTrayAdapter:
    """macOS 顶部状态菜单栏控制器（遵守 :class:`TrayPort` 协议）。"""

    def __init__(
        self,
        *,
        hotkey_label: str,
        on_show: Callable[[], None],
        on_hide: Callable[[], None],
        on_quit: Callable[[], None],
        on_restart: Callable[[], None] | None = None,
        on_permission_guide: Callable[[], None] | None = None,
    ) -> None:
        """初始化 macOS 状态栏菜单控制器。

        :param hotkey_label: 已按平台格式化的热键展示标签（如 ``Option + Q``）。
        :param on_show: 点击「显示学习卡片」时的回调。
        :param on_hide: 点击「隐藏窗口」时的回调。
        :param on_quit: 点击「退出」时的回调。
        :param on_restart: 点击「重启应用」时的热重启回调。
        :param on_permission_guide: 点击「全局划词权限指引...」时的回调。
        """
        #: 已格式化的热键展示名称
        self._hotkey_label = hotkey_label
        #: 显示窗口回调
        self._on_show = on_show
        #: 隐藏窗口回调
        self._on_hide = on_hide
        #: 退出应用回调
        self._on_quit = on_quit
        #: 免重编热重启回调
        self._on_restart = on_restart or restart_macos_application
        #: 划词权限指引回调
        self._on_permission_guide = on_permission_guide or (
            lambda: show_accessibility_guide_dialog(startup=False)
        )
        #: NSStatusItem 强引用
        self._status_item: Any = None
        #: Objective-C 菜单事件接收代理强引用
        self._target: Any = None

    def start(self) -> None:
        """在 Cocoa 主线程挂载 macOS 顶部状态栏图标与下拉菜单。"""
        if self._status_item is not None:
            return

        def _mount() -> None:
            """在主线程创建 NSStatusItem 与 NSMenu。"""
            import AppKit

            status_bar = AppKit.NSStatusBar.systemStatusBar()
            item = status_bar.statusItemWithLength_(AppKit.NSVariableStatusItemLength)
            button = item.button()
            if button is not None:
                icon = _create_status_bar_template_image()
                if icon is not None:
                    button.setImage_(icon)
                else:
                    button.setTitle_("LE")
                button.setToolTip_(f"Learn English · {self._hotkey_label} 划词")

            target_cls = _get_menu_target_class()
            target = target_cls.alloc().initWithCallbacks_(
                (
                    self._on_show,
                    self._on_hide,
                    self._on_restart,
                    self._on_permission_guide,
                    self._on_quit,
                )
            )

            menu = AppKit.NSMenu.alloc().init()
            show_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "显示学习卡片",
                "handleShow:",
                "",
            )
            show_item.setTarget_(target)
            menu.addItem_(show_item)

            hide_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "隐藏窗口",
                "handleHide:",
                "",
            )
            hide_item.setTarget_(target)
            menu.addItem_(hide_item)

            menu.addItem_(AppKit.NSMenuItem.separatorItem())

            restart_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "重启应用（热加载配置/代码）",
                "handleRestart:",
                "r",
            )
            restart_item.setTarget_(target)
            menu.addItem_(restart_item)

            perm_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "全局划词权限指引...",
                "handlePermissionGuide:",
                "",
            )
            perm_item.setTarget_(target)
            menu.addItem_(perm_item)

            menu.addItem_(AppKit.NSMenuItem.separatorItem())

            quit_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                "退出",
                "handleQuit:",
                "q",
            )
            quit_item.setTarget_(target)
            menu.addItem_(quit_item)

            item.setMenu_(menu)
            self._target = target
            self._status_item = item
            _LOGGER.info("macOS 顶部状态菜单栏图标已启动")

        run_on_main_thread(_mount, wait=True)

    def stop(self) -> None:
        """在 Cocoa 主线程移除顶部状态栏图标并释放强引用。"""
        if self._status_item is None:
            return

        def _unmount() -> None:
            """从系统状态栏卸载图标。"""
            import AppKit

            if self._status_item is not None:
                AppKit.NSStatusBar.systemStatusBar().removeStatusItem_(self._status_item)
                self._status_item = None
            self._target = None

        try:
            run_on_main_thread(_unmount, wait=True, timeout=1.5)
        except Exception:
            _LOGGER.debug("停止 macOS 状态栏图标时忽略异常", exc_info=True)
