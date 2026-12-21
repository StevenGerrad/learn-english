"""Windows 桌面适配层：基于 Win32 ``RegisterHotKey`` 的全局热键监听实现。"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from ctypes import wintypes
import threading

from backend.common.errors import ConfigError
from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

#: Win32 修饰键常量
_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000

#: Win32 热键与退出消息常量
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012

#: 常见修饰键别名映射（同时兼容跨平台 ``option`` 别名）
_MODIFIER_MAP = {
    "alt": _MOD_ALT,
    "option": _MOD_ALT,
    "ctrl": _MOD_CONTROL,
    "control": _MOD_CONTROL,
    "shift": _MOD_SHIFT,
    "win": _MOD_WIN,
    "super": _MOD_WIN,
}

#: 非字母数字功能键到虚拟键码（VK）的映射
_SPECIAL_VK_MAP = {
    "space": 0x20,
    "enter": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


def parse_hotkey(hotkey: str) -> tuple[int, int]:
    """将文本格式的热键组合解析为 Win32 ``(modifiers, vk_code)`` 二元组。

    :param hotkey: 热键字符串，例如 ``"alt+q"``。
    :returns: ``(Win32 修饰键位掩码, 虚拟键码)``。
    :raises ConfigError: 当热键为空、缺少修饰键或包含未知按键时抛出。
    """
    raw_parts = [part.strip().lower() for part in hotkey.split("+") if part.strip()]
    if len(raw_parts) < 2:
        raise ConfigError(f"热键配置 '{hotkey}' 无效，至少需要一个修饰键和主键（如 alt+q）。")

    modifiers = _MOD_NOREPEAT
    for mod_part in raw_parts[:-1]:
        if mod_part not in _MODIFIER_MAP:
            raise ConfigError(f"热键配置 '{hotkey}' 包含不支持的修饰键: {mod_part}")
        modifiers |= _MODIFIER_MAP[mod_part]

    key_part = raw_parts[-1]
    if len(key_part) == 1 and ("a" <= key_part <= "z" or "0" <= key_part <= "9"):
        vk_code = ord(key_part.upper())
    elif key_part in _SPECIAL_VK_MAP:
        vk_code = _SPECIAL_VK_MAP[key_part]
    else:
        raise ConfigError(f"热键配置 '{hotkey}' 包含不支持的主键: {key_part}")

    return modifiers, vk_code


class WindowsHotkeyAdapter:
    """在独立后台线程中注册并监听 Windows 全局热键（遵守 :class:`HotkeyPort` 协议）。"""

    def __init__(self, hotkey: str, callback: Callable[[], None]) -> None:
        """初始化 Windows 全局热键监听器。

        :param hotkey: 热键组合字符串，例如 ``"alt+q"``。
        :param callback: 热键按下时执行的无参回调函数。
        """
        #: 解析后的 Win32 修饰键掩码与虚拟键码
        self._modifiers, self._vk_code = parse_hotkey(hotkey)
        #: 热键文本描述
        self._hotkey = hotkey
        #: 热键触发回调
        self._callback = callback
        #: Win32 热键注册 ID
        self._hotkey_id = 1
        #: 后台消息循环线程
        self._thread: threading.Thread | None = None
        #: 后台消息循环线程的 Win32 线程 ID
        self._thread_id: int = 0
        #: 通知启动方注册结果已就绪的事件
        self._ready_event = threading.Event()
        #: 注册热键失败时的异常描述
        self._start_error: str | None = None

    def _run_message_loop(self) -> None:
        """在后台线程注册热键并运行 Win32 ``GetMessageW`` 消息循环。"""
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = kernel32.GetCurrentThreadId()

        if not user32.RegisterHotKey(None, self._hotkey_id, self._modifiers, self._vk_code):
            err_code = kernel32.GetLastError()
            self._start_error = (
                f"注册全局热键 '{self._hotkey}' 失败（Win32 错误码 {err_code}），可能已被其他软件占用。"
            )
            self._ready_event.set()
            return

        self._ready_event.set()
        _LOGGER.info("Windows 全局热键已注册: %s", self._hotkey)

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY and msg.wParam == self._hotkey_id:
                    try:
                        self._callback()
                    except Exception:
                        _LOGGER.exception("执行全局热键回调时发生异常")
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnregisterHotKey(None, self._hotkey_id)
            _LOGGER.info("Windows 全局热键已注销: %s", self._hotkey)

    def start(self) -> None:
        """启动后台热键监听线程并等待注册结果。

        :raises ConfigError: 当全局热键被占用或系统拒绝注册时抛出。
        """
        if self._thread is not None and self._thread.is_alive():
            return

        self._ready_event.clear()
        self._start_error = None
        self._thread = threading.Thread(
            target=self._run_message_loop,
            name="learn-english-hotkey-win",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=3.0)
        if self._start_error:
            raise ConfigError(self._start_error)

    def stop(self) -> None:
        """向消息循环发送退出消息并等待后台线程结束。"""
        if self._thread is None or not self._thread.is_alive():
            return
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
        self._thread.join(timeout=2.0)
