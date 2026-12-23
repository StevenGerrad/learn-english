"""macOS 桌面适配层：左下角坐标系翻转、多显示器工作区读取、前台进程判定、全屏 Space 悬浮与失焦钩子。"""

from __future__ import annotations

from collections.abc import Callable
import os
from typing import Any

from backend.common.logging import get_logger
from backend.desktop.geometry import CursorMonitorSnapshot, ScreenRect
from backend.desktop.macos.dispatch import dispatch_to_worker, run_on_main_thread

_LOGGER = get_logger(__name__)

#: NSWindowCollectionBehavior 常量：跨桌面空间与全屏应用上方辅助悬浮
_NS_WINDOW_CAN_JOIN_ALL_SPACES = 1 << 0
_NS_WINDOW_FULL_SCREEN_AUXILIARY = 1 << 8

_DEACTIVATE_OBSERVER_CLS: Any = None


def cocoa_point_to_top_left(
    px: float,
    py: float,
    primary_height: float,
) -> tuple[int, int]:
    """将 macOS Cocoa 左下角原点逻辑点坐标转换为跨平台左上角原点逻辑坐标。

    :param px: Cocoa 全局 X 逻辑点坐标。
    :param py: Cocoa 全局 Y 逻辑点坐标（主屏底边为 0，向上递增）。
    :param primary_height: 主显示器（``NSScreen.screens()[0]``）总逻辑高度。
    :returns: 左上角原点逻辑坐标 ``(x, y)``。
    """
    return round(px), round(primary_height - py)


def cocoa_rect_to_screen_rect(
    rx: float,
    ry: float,
    rw: float,
    rh: float,
    primary_height: float,
) -> ScreenRect:
    """将 macOS Cocoa 左下角原点的 ``NSRect`` 转换为左上角原点的 :class:`ScreenRect`。

    :param rx: 矩形左下角 X 逻辑点。
    :param ry: 矩形左下角 Y 逻辑点。
    :param rw: 矩形逻辑宽度。
    :param rh: 矩形逻辑高度。
    :param primary_height: 主显示器（``NSScreen.screens()[0]``）总逻辑高度。
    :returns: 左上角原点逻辑像素的 :class:`ScreenRect`。
    """
    return ScreenRect(
        left=round(rx),
        top=round(primary_height - (ry + rh)),
        right=round(rx + rw),
        bottom=round(primary_height - ry),
    )


def _get_deactivate_observer_class() -> Any:
    """延迟定义监听 ``NSWindowDidResignKeyNotification`` 的 Objective-C 观察者类。

    :returns: 继承自 ``NSObject`` 的窗口失焦通知观察者类。
    """
    global _DEACTIVATE_OBSERVER_CLS
    if _DEACTIVATE_OBSERVER_CLS is not None:
        return _DEACTIVATE_OBSERVER_CLS

    from Foundation import NSObject
    import objc

    class _LearnEnglishWindowBlurObserver(NSObject):
        """监听悬浮窗失去 Key 焦点事件并派发到后台线程处理自动收起。"""

        def initWithCallback_(self, callback: Callable[[], object]) -> Any:
            """绑定失焦回调函数。"""
            self = objc.super(_LearnEnglishWindowBlurObserver, self).init()
            if self is None:
                return None
            self._callback = callback
            return self

        def handleWindowDidResignKey_(self, _notification: Any) -> None:
            """响应窗口失去焦点通知。"""
            dispatch_to_worker(self._callback, name="learn-english-blur-mac")

    _DEACTIVATE_OBSERVER_CLS = _LearnEnglishWindowBlurObserver
    return _DEACTIVATE_OBSERVER_CLS


def _resolve_ns_window(window: Any) -> Any:
    """从 ``pywebview`` 窗口实例安全解析底层 ``AppKit.NSWindow`` 对象。

    :param window: ``pywebview`` 窗口对象。
    :returns: ``NSWindow`` 实例；未就绪时返回 ``None``。
    """
    if window is None:
        return None
    native = getattr(window, "native", None)
    if native is not None:
        return native
    try:
        from webview.platforms import cocoa

        bv = cocoa.BrowserView.instances.get(getattr(window, "uid", None))
        if bv is not None:
            return getattr(bv, "window", None)
    except Exception:
        pass
    return None


def _find_screen_for_cocoa_point(screens: list[Any], px: float, py: float) -> Any:
    """查找包含指定 Cocoa 逻辑坐标点的显示器对象（未命中时回退主显示器）。

    :param screens: ``NSScreen.screens()`` 返回的显示器列表（首项为主屏）。
    :param px: Cocoa 全局 X 坐标。
    :param py: Cocoa 全局 Y 坐标。
    :returns: 命中的 ``NSScreen`` 对象。
    """
    for screen in screens:
        frame = screen.frame()
        if (
            frame.origin.x <= px <= frame.origin.x + frame.size.width
            and frame.origin.y <= py <= frame.origin.y + frame.size.height
        ):
            return screen
    return screens[0]


class MacosWindowNativeAdapter:
    """macOS 原生窗口坐标转换、前台检测、全屏 Space 悬浮与失焦自动隐藏适配器。"""

    def __init__(self) -> None:
        """初始化 macOS 原生窗口适配器。"""
        #: 保持对 NSNotificationCenter 失焦观察者的强引用，防止被 GC 回收
        self._blur_observers: list[Any] = []

    def get_cursor_and_work_area(self) -> CursorMonitorSnapshot:
        """获取当前鼠标所在的逻辑坐标及对应显示器的逻辑可用工作区（不含顶栏与 Dock）。

        :returns: 已翻转至左上角原点逻辑坐标系的 :class:`CursorMonitorSnapshot`。
        """

        def _query() -> CursorMonitorSnapshot:
            import AppKit

            screens = list(AppKit.NSScreen.screens() or [])
            if not screens:
                return CursorMonitorSnapshot(
                    cursor_x=120,
                    cursor_y=120,
                    work_area=ScreenRect(0, 0, 1440, 900),
                )

            primary_h = float(screens[0].frame().size.height)
            mouse_loc = AppKit.NSEvent.mouseLocation()
            target_screen = _find_screen_for_cocoa_point(
                screens,
                float(mouse_loc.x),
                float(mouse_loc.y),
            )
            vis = target_screen.visibleFrame()
            cx, cy = cocoa_point_to_top_left(
                float(mouse_loc.x),
                float(mouse_loc.y),
                primary_h,
            )
            work_rect = cocoa_rect_to_screen_rect(
                float(vis.origin.x),
                float(vis.origin.y),
                float(vis.size.width),
                float(vis.size.height),
                primary_h,
            )
            return CursorMonitorSnapshot(cursor_x=cx, cursor_y=cy, work_area=work_rect)

        res = run_on_main_thread(_query, wait=True)
        return res or CursorMonitorSnapshot(
            cursor_x=120,
            cursor_y=120,
            work_area=ScreenRect(0, 0, 1440, 900),
        )

    def get_primary_work_area(self) -> ScreenRect:
        """获取主显示器的逻辑可用工作区（供右下角迷你启动提示定位）。

        :returns: 左上角原点逻辑坐标系的 :class:`ScreenRect`。
        """

        def _query() -> ScreenRect:
            import AppKit

            screens = list(AppKit.NSScreen.screens() or [])
            if not screens:
                return ScreenRect(0, 0, 1440, 900)

            primary = screens[0]
            primary_h = float(primary.frame().size.height)
            vis = primary.visibleFrame()
            return cocoa_rect_to_screen_rect(
                float(vis.origin.x),
                float(vis.origin.y),
                float(vis.size.width),
                float(vis.size.height),
                primary_h,
            )

        res = run_on_main_thread(_query, wait=True)
        return res or ScreenRect(0, 0, 1440, 900)

    def get_window_bounds_and_work_area(
        self,
        window: Any,
        *,
        fallback_pos: tuple[int, int],
    ) -> tuple[int, int, ScreenRect]:
        """获取当前悬浮窗的逻辑左上角坐标及其所在显示器逻辑工作区（供 2x 扩屏使用）。

        :param window: ``pywebview`` 窗口对象。
        :param fallback_pos: 无法读取原生窗口时使用的兜底逻辑坐标 ``(x, y)``。
        :returns: ``(win_x, win_y, work_area)`` 逻辑元组。
        """

        def _query() -> tuple[int, int, ScreenRect]:
            import AppKit

            screens = list(AppKit.NSScreen.screens() or [])
            if not screens:
                return fallback_pos[0], fallback_pos[1], ScreenRect(0, 0, 1440, 900)

            primary_h = float(screens[0].frame().size.height)
            ns_win = _resolve_ns_window(window)
            if ns_win is None:
                vis = screens[0].visibleFrame()
                return (
                    fallback_pos[0],
                    fallback_pos[1],
                    cocoa_rect_to_screen_rect(
                        float(vis.origin.x),
                        float(vis.origin.y),
                        float(vis.size.width),
                        float(vis.size.height),
                        primary_h,
                    ),
                )

            win_frame = ns_win.frame()
            win_rect = cocoa_rect_to_screen_rect(
                float(win_frame.origin.x),
                float(win_frame.origin.y),
                float(win_frame.size.width),
                float(win_frame.size.height),
                primary_h,
            )
            win_screen = ns_win.screen() or screens[0]
            vis = win_screen.visibleFrame()
            work_rect = cocoa_rect_to_screen_rect(
                float(vis.origin.x),
                float(vis.origin.y),
                float(vis.size.width),
                float(vis.size.height),
                primary_h,
            )
            return win_rect.left, win_rect.top, work_rect

        res = run_on_main_thread(_query, wait=True)
        if res is None:
            return fallback_pos[0], fallback_pos[1], ScreenRect(0, 0, 1440, 900)
        return res

    def is_own_window_foreground(self) -> bool:
        """判断当前 macOS 前台活动应用是否属于本进程。

        :returns: 前台应用归属当前进程返回 ``True``，否则返回 ``False``。
        """
        try:
            import AppKit

            front_app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            if front_app is None:
                return False
            return int(front_app.processIdentifier()) == os.getpid()
        except Exception:
            return False

    def attach_native_window_hooks(
        self,
        window: Any,
        *,
        on_deactivate: Callable[[], object],
        on_reopen: Callable[[], object] | None = None,
    ) -> None:
        """在 Cocoa 窗体就绪后切换菜单栏常驻模式、开启全屏 Space 辅助悬浮、二次打开唤醒并挂载失焦收起监听。

        :param window: ``pywebview`` 窗口对象。
        :param on_deactivate: 窗口失去 Key 焦点（点击卡片外部）时的回调。
        :param on_reopen: 应用已在后台运行时用户再次双击 ``Learn English.app`` 图标的唤醒回调。
        """
        if window is None:
            return

        def _attach() -> None:
            import AppKit
            from Foundation import NSNotificationCenter
            import objc

            app = AppKit.NSApplication.sharedApplication()
            # 设为 Accessory 菜单栏工具模式：不占用 Dock 图标，且支持在全屏应用 Space 上方悬浮
            app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)

            # 注入 applicationShouldHandleReopen:hasVisibleWindows:，支持后台驻留时双击 App 图标直接呼出主卡片
            delegate = app.delegate()
            if delegate is not None and on_reopen is not None:
                try:
                    delegate_cls = type(delegate)
                    if not delegate.respondsToSelector_("applicationShouldHandleReopen:hasVisibleWindows:"):
                        def _handle_reopen(_self: Any, _sender: Any, _has_visible: bool) -> bool:
                            cb = getattr(_self, "_learn_english_reopen_cb", None)
                            if cb is not None:
                                dispatch_to_worker(cb, name="learn-english-reopen-mac")
                            return True

                        sel = objc.selector(
                            _handle_reopen,
                            selector=b"applicationShouldHandleReopen:hasVisibleWindows:",
                            signature=b"Z@:@Z",
                        )
                        objc.classAddMethod(
                            delegate_cls,
                            b"applicationShouldHandleReopen:hasVisibleWindows:",
                            sel,
                        )
                    delegate._learn_english_reopen_cb = on_reopen
                except Exception:
                    _LOGGER.debug("注册 macOS App Reopen 唤醒回调时忽略异常", exc_info=True)

            screens = list(AppKit.NSScreen.screens() or [])
            # 对齐 pywebview BrowserView.screen 至主屏坐标系，确保多屏 move(x, y) 零偏移
            try:
                from webview.platforms import cocoa

                bv = cocoa.BrowserView.instances.get(getattr(window, "uid", None))
                if bv is not None and screens:
                    bv.screen = screens[0].frame()
            except Exception:
                pass

            ns_win = _resolve_ns_window(window)
            if ns_win is None:
                return

            behavior = int(ns_win.collectionBehavior())
            behavior |= _NS_WINDOW_CAN_JOIN_ALL_SPACES | _NS_WINDOW_FULL_SCREEN_AUXILIARY
            ns_win.setCollectionBehavior_(behavior)

            obs_cls = _get_deactivate_observer_class()
            observer = obs_cls.alloc().initWithCallback_(on_deactivate)
            NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
                observer,
                "handleWindowDidResignKey:",
                AppKit.NSWindowDidResignKeyNotification,
                ns_win,
            )
            self._blur_observers.append(observer)
            _LOGGER.debug("已挂载 macOS NSWindow 全屏悬浮属性与失焦自动收起钩子")

        try:
            run_on_main_thread(_attach, wait=True)
        except Exception:
            _LOGGER.debug("挂载 macOS 原生窗口钩子失败", exc_info=True)
