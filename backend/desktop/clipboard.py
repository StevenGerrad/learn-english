"""Windows 剪贴板读取与模拟 ``Ctrl+C`` 划词取词工具模块。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import time

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

#: Win32 剪贴板 Unicode 文本格式
_CF_UNICODETEXT = 13

#: SendInput 键盘事件常量
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_VK_CONTROL = 0x11
_VK_MENU = 0x12
_VK_C = 0x43


class _KEYBDINPUT(ctypes.Structure):
    """Win32 ``KEYBDINPUT`` 结构体定义。"""

    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUT_UNION(ctypes.Union):
    """Win32 ``INPUT`` 联合体（当前仅使用键盘输入分支）。"""

    _fields_ = [("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    """Win32 ``SendInput`` 输入事件结构体。"""

    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


def get_clipboard_text() -> str:
    """读取当前 Windows 系统剪贴板中的 Unicode 文本。

    :returns: 剪贴板中的文本内容；若剪贴板为空、非文本格式或被占用则返空字符串。
    """
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    if not user32.OpenClipboard(None):
        return ""

    try:
        if not user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return ""
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _key_event(vk: int, key_up: bool = False) -> _INPUT:
    """构造单个 Win32 键盘事件结构体。

    :param vk: 虚拟键码。
    :param key_up: ``True`` 表示抬起按键，``False`` 表示按下按键。
    :returns: 填充完毕的 :class:`_INPUT` 结构体。
    """
    flags = _KEYEVENTF_KEYUP if key_up else 0
    return _INPUT(
        type=_INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
        ),
    )


def send_copy_shortcut() -> None:
    """向当前前台窗口发送 ``Ctrl+C`` 组合键以复制用户选中的文本。

    发送前先主动释放可能仍处于按下状态的 ``Alt`` 键，避免形成 ``Ctrl+Alt+C``。
    """
    events = (
        _key_event(_VK_MENU, key_up=True),
        _key_event(_VK_CONTROL, key_up=False),
        _key_event(_VK_C, key_up=False),
        _key_event(_VK_C, key_up=True),
        _key_event(_VK_CONTROL, key_up=True),
    )
    array_type = _INPUT * len(events)
    ctypes.windll.user32.SendInput(
        len(events),
        array_type(*events),
        ctypes.sizeof(_INPUT),
    )


def capture_selected_text(timeout_ms: int = 250) -> str:
    """模拟复制并读取当前选中的英文文本。

    :param timeout_ms: 等待剪贴板内容更新的最长毫秒数。
    :returns: 去除首尾空白后的选中文本；未获取到有效文本时返回空字符串。
    """
    previous = get_clipboard_text()
    send_copy_shortcut()

    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        time.sleep(0.03)
        current = get_clipboard_text()
        if current and current != previous:
            return current.strip()

    # 若用户选中文本恰好与上次剪贴板内容一致，则直接返回当前非空文本
    fallback = get_clipboard_text().strip()
    if fallback:
        _LOGGER.debug("剪贴板内容未变化，沿用当前文本（len=%d）", len(fallback))
    return fallback
