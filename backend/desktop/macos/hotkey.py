"""macOS 桌面适配层：基于 Carbon ``RegisterEventHotKey`` 的全局热键监听实现。

采用 Carbon ``RegisterEventHotKey`` 的核心工程优势：
1. 由 macOS WindowServer 直接拦截热键组合，按 ``Option+Q`` 时不会在当前编辑器中额外输入特殊字符 ``œ``；
2. 无需额外申请「输入监控（Input Monitoring）」权限即可完成注册，且热键冲突时立即返回非零状态码。
"""

from __future__ import annotations

from collections.abc import Callable
import ctypes
from typing import Any

from backend.common.errors import ConfigError
from backend.common.logging import get_logger
from backend.desktop.macos.dispatch import dispatch_to_worker, run_on_main_thread

_LOGGER = get_logger(__name__)

#: Carbon HIToolbox 修饰键位掩码常量 (Events.h)
_CMD_KEY = 1 << 8       # 0x0100 (256)
_SHIFT_KEY = 1 << 9     # 0x0200 (512)
_OPTION_KEY = 1 << 11   # 0x0800 (2048)
_CONTROL_KEY = 1 << 12  # 0x1000 (4096)

#: Carbon 键盘事件类与热键按下事件常量 (CarbonEvents.h)
_EVENT_CLASS_KEYBOARD = int.from_bytes(b"keyb", "big")
_EVENT_HOTKEY_PRESSED = 5
_HOTKEY_SIGNATURE = int.from_bytes(b"LENG", "big")
_EVENT_HOTKEY_EXISTS_ERR = -9878

#: 支持的跨平台修饰键别名映射
_MODIFIER_MAP: dict[str, int] = {
    "alt": _OPTION_KEY,
    "option": _OPTION_KEY,
    "opt": _OPTION_KEY,
    "ctrl": _CONTROL_KEY,
    "control": _CONTROL_KEY,
    "shift": _SHIFT_KEY,
    "cmd": _CMD_KEY,
    "command": _CMD_KEY,
    "win": _CMD_KEY,
    "super": _CMD_KEY,
}

#: macOS ANSI 虚拟键码映射表 (HIToolbox/Events.h kVK_ANSI_* 与功能键)
_ANSI_VK_MAP: dict[str, int] = {
    "a": 0x00,
    "s": 0x01,
    "d": 0x02,
    "f": 0x03,
    "h": 0x04,
    "g": 0x05,
    "z": 0x06,
    "x": 0x07,
    "c": 0x08,
    "v": 0x09,
    "b": 0x0B,
    "q": 0x0C,
    "w": 0x0D,
    "e": 0x0E,
    "r": 0x0F,
    "y": 0x10,
    "t": 0x11,
    "1": 0x12,
    "2": 0x13,
    "3": 0x14,
    "4": 0x15,
    "6": 0x16,
    "5": 0x17,
    "9": 0x19,
    "7": 0x1A,
    "8": 0x1C,
    "0": 0x1D,
    "o": 0x1F,
    "u": 0x20,
    "i": 0x22,
    "p": 0x23,
    "l": 0x25,
    "j": 0x26,
    "k": 0x28,
    "n": 0x2D,
    "m": 0x2E,
    "enter": 0x24,
    "return": 0x24,
    "tab": 0x30,
    "space": 0x31,
    "esc": 0x35,
    "escape": 0x35,
    "f1": 0x7A,
    "f2": 0x78,
    "f3": 0x63,
    "f4": 0x76,
    "f5": 0x60,
    "f6": 0x61,
    "f7": 0x62,
    "f8": 0x64,
    "f9": 0x65,
    "f10": 0x6D,
    "f11": 0x67,
    "f12": 0x6F,
}


class _EventTypeSpec(ctypes.Structure):
    """Carbon ``EventTypeSpec`` 结构体。"""

    _fields_ = [
        ("eventClass", ctypes.c_uint32),
        ("eventKind", ctypes.c_uint32),
    ]


class _EventHotKeyID(ctypes.Structure):
    """Carbon ``EventHotKeyID`` 结构体。"""

    _fields_ = [
        ("signature", ctypes.c_uint32),
        ("id", ctypes.c_uint32),
    ]


_EVENT_HANDLER_UPP = ctypes.CFUNCTYPE(
    ctypes.c_int32,
    ctypes.c_void_p,
    ctypes.c_void_p,
    ctypes.c_void_p,
)

_CARBON_LIB: ctypes.CDLL | None = None


def _get_carbon() -> ctypes.CDLL:
    """延迟加载并绑定 macOS ``Carbon.framework`` C 接口签名。

    :returns: 已声明参数与返回值类型的 ``Carbon`` 动态库句柄。
    :raises ConfigError: 当无法加载系统 Carbon 框架时抛出。
    """
    global _CARBON_LIB
    if _CARBON_LIB is not None:
        return _CARBON_LIB

    try:
        lib = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
    except OSError as exc:
        raise ConfigError(f"无法加载 macOS Carbon 框架以注册全局热键: {exc}") from exc

    lib.GetApplicationEventTarget.argtypes = []
    lib.GetApplicationEventTarget.restype = ctypes.c_void_p

    lib.InstallEventHandler.argtypes = [
        ctypes.c_void_p,
        _EVENT_HANDLER_UPP,
        ctypes.c_uint32,
        ctypes.POINTER(_EventTypeSpec),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.InstallEventHandler.restype = ctypes.c_int32

    lib.RemoveEventHandler.argtypes = [ctypes.c_void_p]
    lib.RemoveEventHandler.restype = ctypes.c_int32

    lib.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        _EventHotKeyID,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.RegisterEventHotKey.restype = ctypes.c_int32

    lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
    lib.UnregisterEventHotKey.restype = ctypes.c_int32

    _CARBON_LIB = lib
    return lib


def parse_hotkey(hotkey: str) -> tuple[int, int]:
    """将文本格式的热键组合解析为 Carbon ``(modifiers, virtual_keycode)`` 二元组。

    :param hotkey: 热键字符串，例如 ``"alt+q"``、``"option+q"`` 或 ``"cmd+shift+space"``。
    :returns: ``(Carbon 修饰键掩码, macOS ANSI 虚拟键码)``。
    :raises ConfigError: 当热键为空、缺少修饰键或包含不支持的按键时抛出。
    """
    raw_parts = [part.strip().lower() for part in hotkey.split("+") if part.strip()]
    if len(raw_parts) < 2:
        raise ConfigError(f"热键配置 '{hotkey}' 无效，至少需要一个修饰键和主键（如 alt+q / option+q）。")

    modifiers = 0
    for mod_part in raw_parts[:-1]:
        if mod_part not in _MODIFIER_MAP:
            raise ConfigError(f"热键配置 '{hotkey}' 包含不支持的修饰键: {mod_part}")
        modifiers |= _MODIFIER_MAP[mod_part]

    key_part = raw_parts[-1]
    if key_part not in _ANSI_VK_MAP:
        raise ConfigError(f"热键配置 '{hotkey}' 包含不支持的主键: {key_part}")

    return modifiers, _ANSI_VK_MAP[key_part]


class MacosHotkeyAdapter:
    """基于 macOS Carbon 事件目标注册并监听全局划词热键（遵守 :class:`HotkeyPort` 协议）。"""

    def __init__(self, hotkey: str, callback: Callable[[], None]) -> None:
        """初始化 macOS 全局热键监听器。

        :param hotkey: 热键组合字符串，例如 ``"alt+q"``。
        :param callback: 热键按下时执行的无参回调函数。
        """
        #: 解析后的 Carbon 修饰键掩码与虚拟键码
        self._modifiers, self._vk_code = parse_hotkey(hotkey)
        #: 原始热键描述文本
        self._hotkey = hotkey
        #: 热键触发回调
        self._callback = callback
        #: 热键数字标识
        self._hotkey_id = 1
        #: Carbon 事件处理器引用句柄
        self._handler_ref: ctypes.c_void_p | None = None
        #: Carbon 已注册热键引用句柄
        self._hotkey_ref: ctypes.c_void_p | None = None
        #: 保持对 ctypes 回调闭包的强引用，防止运行期被 GC 回收
        self._handler_upp: Any = None

    def _on_carbon_hotkey(
        self,
        _next_handler: int | None,
        _event_ref: int | None,
        _user_data: int | None,
    ) -> int:
        """Carbon 热键按下底层 C 回调：异步派发至后台守护线程后立即返回 ``noErr``。"""
        _LOGGER.info("收到 macOS 划词热键: %s", self._hotkey)
        dispatch_to_worker(self._callback, name="learn-english-hotkey-mac")
        return 0

    def start(self) -> None:
        """在主线程注册全局热键并安装 Carbon 事件处理器。

        :raises ConfigError: 当全局热键已被系统或其他软件占用时抛出。
        """
        if self._hotkey_ref is not None:
            return

        def _register() -> None:
            """在主线程执行 Carbon 热键注册。"""
            carbon = _get_carbon()
            target = carbon.GetApplicationEventTarget()
            if not target:
                raise ConfigError("无法获取 macOS ApplicationEventTarget，全局热键注册失败。")

            spec = _EventTypeSpec(
                eventClass=_EVENT_CLASS_KEYBOARD,
                eventKind=_EVENT_HOTKEY_PRESSED,
            )
            handler_upp = _EVENT_HANDLER_UPP(self._on_carbon_hotkey)
            handler_ref = ctypes.c_void_p()
            status = carbon.InstallEventHandler(
                target,
                handler_upp,
                1,
                ctypes.byref(spec),
                None,
                ctypes.byref(handler_ref),
            )
            if status != 0:
                raise ConfigError(f"安装 macOS 热键事件监听器失败（OSStatus={status}）。")

            hotkey_id = _EventHotKeyID(signature=_HOTKEY_SIGNATURE, id=self._hotkey_id)
            hotkey_ref = ctypes.c_void_p()
            reg_status = carbon.RegisterEventHotKey(
                self._vk_code,
                self._modifiers,
                hotkey_id,
                target,
                0,
                ctypes.byref(hotkey_ref),
            )
            if reg_status != 0:
                carbon.RemoveEventHandler(handler_ref)
                if reg_status == _EVENT_HOTKEY_EXISTS_ERR:
                    raise ConfigError(
                        f"注册全局热键 '{self._hotkey}' 失败，该快捷键已被系统或其他软件占用。"
                    )
                raise ConfigError(
                    f"注册全局热键 '{self._hotkey}' 失败（macOS OSStatus={reg_status}），可能已被占用。"
                )

            self._handler_upp = handler_upp
            self._handler_ref = handler_ref
            self._hotkey_ref = hotkey_ref
            _LOGGER.info("macOS 全局热键已注册: %s", self._hotkey)

        run_on_main_thread(_register, wait=True)

    def stop(self) -> None:
        """注销 Carbon 全局热键并移除事件处理器。"""
        if self._hotkey_ref is None and self._handler_ref is None:
            return

        def _unregister() -> None:
            """在主线程注销热键与事件句柄。"""
            carbon = _get_carbon()
            if self._hotkey_ref is not None:
                carbon.UnregisterEventHotKey(self._hotkey_ref)
                self._hotkey_ref = None
            if self._handler_ref is not None:
                carbon.RemoveEventHandler(self._handler_ref)
                self._handler_ref = None
            self._handler_upp = None
            _LOGGER.info("macOS 全局热键已注销: %s", self._hotkey)

        try:
            run_on_main_thread(_unregister, wait=True, timeout=1.5)
        except Exception:
            _LOGGER.debug("注销 macOS 全局热键时忽略异常", exc_info=True)
