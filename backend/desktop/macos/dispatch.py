"""macOS 桌面适配层：Cocoa 主线程 UI 调度与后台工作线程解耦工具。

在 macOS + ``pywebview`` (WKWebView) 架构下：
1. 所有 ``AppKit`` 原生控件（``NSStatusBar``、``NSMenu``、``NSWindow``）必须在主线程访问；
2. 所有会反调 ``pywebview`` 窗口接口（如 ``evaluate_js``、``show``、``hide``、``move``、``resize``）
   的回调必须在后台线程运行，否则 ``pywebview`` 内部等待主线程完成句柄的信号量会导致主循环死锁。
"""

from __future__ import annotations

from collections.abc import Callable
import threading
from typing import TypeVar

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

_T = TypeVar("_T")


def run_on_main_thread(
    func: Callable[[], _T],
    *,
    wait: bool = True,
    timeout: float = 3.0,
) -> _T | None:
    """确保目标函数在 macOS Cocoa 主线程执行。

    若当前已处于主线程则直接同步调用；若处于后台线程则通过 ``PyObjCTools.AppHelper.callAfter``
    投递至主运行循环。

    :param func: 待在主线程执行的无参可调用对象。
    :param wait: 为 ``True`` 时阻塞当前后台线程直至主线程执行完毕并返回结果。
    :param timeout: 当 ``wait=True`` 时等待主线程执行的最长秒数。
    :returns: ``wait=True`` 时返回 ``func`` 的返回值；``wait=False`` 或超时返回 ``None``。
    :raises BaseException: 当 ``wait=True`` 且 ``func`` 在主线程抛出异常时原样重新抛出。
    """
    if threading.current_thread() is threading.main_thread():
        return func()

    from PyObjCTools import AppHelper

    if not wait:
        AppHelper.callAfter(func)
        return None

    done = threading.Event()
    result_box: list[_T] = []
    error_box: list[BaseException] = []

    def _wrapped() -> None:
        """在主线程执行目标函数并捕获结果或异常。"""
        try:
            result_box.append(func())
        except BaseException as exc:
            error_box.append(exc)
        finally:
            done.set()

    AppHelper.callAfter(_wrapped)
    if not done.wait(timeout=timeout):
        _LOGGER.warning("等待 Cocoa 主线程执行回调超时 (%.1fs): %s", timeout, getattr(func, "__name__", func))
        return None
    if error_box:
        raise error_box[0]
    return result_box[0] if result_box else None


def dispatch_to_worker(
    func: Callable[[], object],
    *,
    name: str = "learn-english-mac-cb",
) -> None:
    """将来自 Cocoa 主线程的原生事件回调异步派发至独立守护线程执行。

    避免回调内调用 ``window.evaluate_js`` 或剪贴板轮询时阻塞 Cocoa 主事件循环。

    :param func: 待异步执行的无参回调函数。
    :param name: 守护线程名称前缀。
    """

    def _runner() -> None:
        """安全执行回调并记录未捕获异常。"""
        try:
            func()
        except Exception:
            _LOGGER.exception("执行 macOS 桌面异步事件回调时发生异常")

    threading.Thread(target=_runner, name=name, daemon=True).start()
