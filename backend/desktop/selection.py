"""Windows 多策略划词选区与上下文语境读取模块（UIA + PDF 无痕剪贴板还原）。

参考开源项目 ``pot-desktop``（``pot-app/Selection``）的 Windows 双策略实践，并扩展
无感上下文语境读取能力：
1. 普通网页、Word、编辑器优先通过 Windows UI Automation 一次性读取选中文本及
   同一段落内前后最多 30 个完整词的语境（零接触剪贴板、零光标抖动）；
2. 针对 Edge / Chromium 内置 PDF 阅读器，采用「无痕剪贴板还原取得 100% 精准选中词 +
   静默 UIA 扩展读取局部段落并用选中词锚定校验」的组合方案，既规避 Edge PDFium
   选区偏移 Bug，又能无感附带真实上下文语境（并用 ``[[选中词]]`` 精确标记目标词）。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import re
import time
from typing import Any, Protocol

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

#: UIA TextPattern 与 TextPattern2 标识常量
_UIA_TEXT_PATTERN_ID = 10014
_UIA_TEXT_PATTERN2_ID = 10024

#: UIA MoveEndpointByUnit 端点与单位常量
_UIA_ENDPOINT_START = 0
_UIA_ENDPOINT_END = 1
_UIA_TEXT_UNIT_WORD = 2

#: 默认向选中词前后各扩展的最大完整词数（遇段落换行即停止）
DEFAULT_CONTEXT_WORD_WINDOW = 30

#: 识别 PDF 阅读器窗口标题的关键词集合（小写匹配）
_PDF_TITLE_KEYWORDS = (
    ".pdf",
    "adobe acrobat",
    "foxit",
    "sumatrapdf",
    "pdf viewer",
    "pdf阅读",
)

#: Win32 剪贴板与键盘输入常量
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_MAPVK_VK_TO_VSC = 0
_VK_MENU = 0x12
_VK_LMENU = 0xA4
_VK_RMENU = 0xA5
_VK_LCONTROL = 0xA2
_VK_C = 0x43


@dataclass(frozen=True)
class SelectionResult:
    """划词取词结果，包含精准选中文本与可选上下文语境。"""

    #: 用户选中的核心英文单词、短语或句子
    text: str
    #: 选中文本所在的同段落前后语境（前后最多各 30 词，并以 ``[[...]]`` 标出选中词）
    context_sentence: str | None = None
    #: 来源窗口标题提示（可选）
    source_hint: str | None = None


class _MOUSEINPUT(ctypes.Structure):
    """Win32 ``MOUSEINPUT`` 结构体定义（用于对齐 64 位 ``INPUT`` 联合体至 40 字节）。"""

    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    """Win32 ``KEYBDINPUT`` 结构体定义。"""

    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    """Win32 ``HARDWAREINPUT`` 结构体定义。"""

    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    """Win32 ``INPUT`` 完整联合体（必须包含 ``mi``，否则 64 位 ``sizeof(INPUT)`` 不足 40 字节）。"""

    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    """Win32 ``SendInput`` 输入事件结构体。"""

    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


# 显式声明 64 位安全的 Win32 API 签名，避免指针与句柄被 ctypes 默认 c_int 截断
_USER32 = ctypes.WinDLL("user32", use_last_error=True)
_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)

_USER32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
_USER32.GetCursorPos.restype = wintypes.BOOL

_USER32.GetForegroundWindow.argtypes = []
_USER32.GetForegroundWindow.restype = wintypes.HWND

_USER32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
_USER32.GetWindowTextLengthW.restype = ctypes.c_int

_USER32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_USER32.GetWindowTextW.restype = ctypes.c_int

_USER32.OpenClipboard.argtypes = [wintypes.HWND]
_USER32.OpenClipboard.restype = wintypes.BOOL

_USER32.CloseClipboard.argtypes = []
_USER32.CloseClipboard.restype = wintypes.BOOL

_USER32.EmptyClipboard.argtypes = []
_USER32.EmptyClipboard.restype = wintypes.BOOL

_USER32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
_USER32.IsClipboardFormatAvailable.restype = wintypes.BOOL

_USER32.GetClipboardData.argtypes = [wintypes.UINT]
_USER32.GetClipboardData.restype = ctypes.c_void_p

_USER32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
_USER32.SetClipboardData.restype = ctypes.c_void_p

_USER32.GetClipboardSequenceNumber.argtypes = []
_USER32.GetClipboardSequenceNumber.restype = wintypes.DWORD

_USER32.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
_USER32.RegisterClipboardFormatW.restype = wintypes.UINT

_USER32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
_USER32.MapVirtualKeyW.restype = wintypes.UINT

_USER32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_USER32.GetAsyncKeyState.restype = ctypes.c_short

_USER32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
_USER32.SendInput.restype = wintypes.UINT

_KERNEL32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
_KERNEL32.GlobalAlloc.restype = ctypes.c_void_p

_KERNEL32.GlobalFree.argtypes = [ctypes.c_void_p]
_KERNEL32.GlobalFree.restype = ctypes.c_void_p

_KERNEL32.GlobalLock.argtypes = [ctypes.c_void_p]
_KERNEL32.GlobalLock.restype = ctypes.c_void_p

_KERNEL32.GlobalUnlock.argtypes = [ctypes.c_void_p]
_KERNEL32.GlobalUnlock.restype = wintypes.BOOL


class SelectionReader(Protocol):
    """划词选区与语境读取器协议。"""

    def read_selected_text(self) -> str:
        """仅读取当前前台应用用户选中的英文文本。

        :returns: 去除首尾空白后的选中文本；无法读取或未选中任何文本时返回空字符串。
        """
        ...

    def read_selection(self) -> SelectionResult:
        """读取选中文本以及同段落前后语境。

        :returns: 包含精准选中文本与可选语境的 :class:`SelectionResult`。
        """
        ...


def is_pdf_window_title(title: str) -> bool:
    """根据前台窗口标题判断当前是否处于 PDF 阅读场景。

    :param title: 前台活动窗口标题。
    :returns: 命中 PDF 阅读特征时返回 ``True``，否则返回 ``False``。
    """
    lowered = title.strip().lower()
    if not lowered:
        return False
    return any(keyword in lowered for keyword in _PDF_TITLE_KEYWORDS)


def get_foreground_window_title() -> str:
    """获取当前前台活动窗口的标题文本。

    :returns: 窗口标题字符串；获取失败时返回空字符串。
    """
    hwnd = _USER32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = _USER32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    _USER32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def extract_context_window(
    surrounding_text: str,
    selected_text: str,
    *,
    window_words: int = DEFAULT_CONTEXT_WORD_WINDOW,
) -> str | None:
    """从局部周边文本中提取同段落内选中词前后各 ``window_words`` 个完整词的语境。

    核心规则：
    1. 遇段落换行（``\\r`` / ``\\n``）即停止扩展，绝不跨段漂移；
    2. 校验 ``selected_text`` 确实存在于当前段落中，防止 PDF 偏移带来错误语境；
    3. 使用 ``[[...]]`` 显式标出本次选中的确切词句，让大模型精准感知当前语境焦点。

    :param surrounding_text: UIA 扩展读取到的局部周边文本。
    :param selected_text: 精准读取到的用户选中文本。
    :param window_words: 选中文本前后各自最多保留的完整词数（默认 ``30``）。
    :returns: 标记了 ``[[选中词]]`` 的上下文语境字符串；校验不通过或无有效周边语境时返回 ``None``。
    """
    target = selected_text.strip()
    if not target or not surrounding_text or not surrounding_text.strip():
        return None

    # 先按段落换行拆行，定位包含目标词且最靠近周边文本中心的那个段落
    normalized_lines = [line.strip() for line in re.split(r"[\r\n]+", surrounding_text) if line.strip()]
    if not normalized_lines:
        return None

    target_pattern = re.compile(re.escape(target), re.IGNORECASE)
    best_line: str | None = None
    best_match: re.Match[str] | None = None

    # 优先选包含目标词的段落（多个段落命中时取最中间的一段，更贴合选区中心）
    mid_idx = len(normalized_lines) / 2.0
    best_dist = float("inf")
    for idx, line in enumerate(normalized_lines):
        matches = list(target_pattern.finditer(line))
        if not matches:
            continue
        dist = abs(idx - mid_idx)
        if dist < best_dist:
            best_dist = dist
            best_line = line
            # 同段多次出现时取最靠近段落中点的那次匹配
            line_mid = len(line) / 2.0
            best_match = min(matches, key=lambda m: abs(((m.start() + m.end()) / 2.0) - line_mid))

    if best_line is None or best_match is None:
        return None

    before_raw = best_line[: best_match.start()].strip()
    matched_raw = best_line[best_match.start() : best_match.end()]
    after_raw = best_line[best_match.end() :].strip()

    before_words = before_raw.split()[-window_words:] if before_raw else []
    after_words = after_raw.split()[:window_words] if after_raw else []

    # 若前后均无任何额外词，说明上下文与选中文本完全相同，无需重复发送语境
    if not before_words and not after_words:
        return None

    parts: list[str] = []
    if before_words:
        parts.append(" ".join(before_words))
    parts.append(f"[[{matched_raw}]]")
    if after_words:
        parts.append(" ".join(after_words))
    return " ".join(parts)


def _read_element_selection_and_surrounding(
    element: Any,
    text_pattern_iface: Any,
    *,
    word_radius: int = DEFAULT_CONTEXT_WORD_WINDOW + 8,
) -> tuple[str, str]:
    """尝试从单个 UIA 元素同时读取高亮选区文本及其前后扩展文本。

    :param element: ``IUIAutomationElement`` 实例。
    :param text_pattern_iface: ``IUIAutomationTextPattern`` COM 接口类。
    :param word_radius: 克隆选区后向前后各自扩展的词数。
    :returns: ``(选区文本, 扩展周边文本)`` 二元组；未命中时返回 ``("", "")``。
    """
    if element is None:
        return "", ""

    for pattern_id in (_UIA_TEXT_PATTERN2_ID, _UIA_TEXT_PATTERN_ID):
        try:
            raw_pattern = element.GetCurrentPattern(pattern_id)
            if not raw_pattern:
                continue
            pattern = raw_pattern.QueryInterface(text_pattern_iface)
            ranges = pattern.GetSelection()
            if not ranges or ranges.Length <= 0:
                continue

            parts: list[str] = []
            first_range = ranges.GetElement(0)
            for idx in range(ranges.Length):
                text_range = ranges.GetElement(idx)
                fragment = text_range.GetText(-1)
                if fragment:
                    parts.append(str(fragment))
            joined = "".join(parts).strip()
            if not joined:
                continue

            surrounding = ""
            try:
                # 克隆选区范围后按词单位前后扩展，完全不影响原应用的真实高亮与光标
                expanded = first_range.Clone()
                expanded.MoveEndpointByUnit(_UIA_ENDPOINT_START, _UIA_TEXT_UNIT_WORD, -word_radius)
                expanded.MoveEndpointByUnit(_UIA_ENDPOINT_END, _UIA_TEXT_UNIT_WORD, word_radius)
                raw_surrounding = expanded.GetText(1200)
                if raw_surrounding:
                    surrounding = str(raw_surrounding)
            except Exception:
                surrounding = ""

            return joined, surrounding
        except Exception:
            continue
    return "", ""


def _walk_and_read(
    start_element: Any,
    walker: Any,
    text_pattern_iface: Any,
    *,
    max_depth: int = 4,
    word_radius: int = DEFAULT_CONTEXT_WORD_WINDOW + 8,
) -> tuple[str, str]:
    """从起始 UIA 元素起向上遍历父级容器，直到读取到有效选区与周边文本。

    :param start_element: 起始 ``IUIAutomationElement``。
    :param walker: UIA ``ControlViewWalker`` 实例。
    :param text_pattern_iface: ``IUIAutomationTextPattern`` COM 接口类。
    :param max_depth: 最多向上追溯的父节点层数。
    :param word_radius: 前后扩展的词数半径。
    :returns: ``(选区文本, 周边文本)``；均无选区时返回 ``("", "")``。
    """
    current = start_element
    for _ in range(max_depth + 1):
        if current is None:
            break
        text, surrounding = _read_element_selection_and_surrounding(
            current,
            text_pattern_iface,
            word_radius=word_radius,
        )
        if text:
            return text, surrounding
        try:
            current = walker.GetParentElement(current)
        except Exception:
            break
    return "", ""


class UiaSelectionReader:
    """基于 ``UIAutomationCore.dll`` 的零剪贴板选区与前后语境读取实现。"""

    def __init__(self, *, window_words: int = DEFAULT_CONTEXT_WORD_WINDOW) -> None:
        """初始化 UIA 选区读取器。

        :param window_words: 前后各自最多提取的完整词数（默认 ``30``）。
        """
        #: 前后最大语境词数
        self._window_words = max(1, window_words)

    def _read_raw_uia(self, *, word_radius: int | None = None) -> tuple[str, str]:
        """执行单次 UIA 读取并返回原始选区与扩展周边文本。

        :param word_radius: 可选前后扩展词数半径。
        :returns: ``(原始选区文本, 原始周边文本)``。
        """
        import comtypes
        import comtypes.client

        radius = word_radius if word_radius is not None else (self._window_words + 8)
        comtypes.CoInitialize()
        try:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen.UIAutomationClient import (
                CUIAutomation,
                IUIAutomation,
                IUIAutomationTextPattern,
            )

            uia = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
            walker = uia.ControlViewWalker

            # 1. 优先从前台焦点控件读取文本选区与前后语境
            try:
                focused = uia.GetFocusedElement()
                text, surrounding = _walk_and_read(
                    focused,
                    walker,
                    IUIAutomationTextPattern,
                    word_radius=radius,
                )
                if text:
                    return text, surrounding
            except Exception:
                _LOGGER.debug("从焦点控件读取 UIA 选区失败", exc_info=True)

            # 2. 焦点控件未暴露 TextPattern 时，回退从鼠标下方元素读取
            point = wintypes.POINT()
            if _USER32.GetCursorPos(ctypes.byref(point)):
                try:
                    under_cursor = uia.ElementFromPoint(point)
                    text, surrounding = _walk_and_read(
                        under_cursor,
                        walker,
                        IUIAutomationTextPattern,
                        word_radius=radius,
                    )
                    if text:
                        return text, surrounding
                except Exception:
                    _LOGGER.debug("从鼠标下方元素读取 UIA 选区失败", exc_info=True)

            return "", ""
        except Exception:
            _LOGGER.debug("初始化或调用 UI Automation 读取选区失败", exc_info=True)
            return "", ""
        finally:
            comtypes.CoUninitialize()

    def read_surrounding_text(self, *, word_radius: int = 45) -> str:
        """无感读取当前选区附近较宽范围的局部文本（供 PDF 混合模式校验与裁剪语境）。

        :param word_radius: 向前后各自扩展的词数半径（默认 ``45``，吸收 PDF UIA 偏移）。
        :returns: 局部周边文本；不可用时返回空字符串。
        """
        _text, surrounding = self._read_raw_uia(word_radius=word_radius)
        return surrounding

    def read_selection(self) -> SelectionResult:
        """在不触碰系统剪贴板的前提下直接读取选中文本及同段落前后语境。

        :returns: 包含精准选区与 ``[[选中词]]`` 语境的 :class:`SelectionResult`。
        """
        text, surrounding = self._read_raw_uia()
        if not text:
            return SelectionResult(text="", context_sentence=None)
        context = extract_context_window(surrounding, text, window_words=self._window_words)
        return SelectionResult(
            text=text,
            context_sentence=context,
            source_hint=get_foreground_window_title() or None,
        )

    def read_selected_text(self) -> str:
        """仅返回当前选中的文本字符串。

        :returns: 去除首尾空白后的选中文本。
        """
        return self.read_selection().text


def _key_event(vk: int, *, key_up: bool = False) -> _INPUT:
    """构造带硬件扫描码的 Win32 键盘事件（兼容 Edge / Chromium / Electron）。

    :param vk: 虚拟键码。
    :param key_up: ``True`` 表示抬起，``False`` 表示按下。
    :returns: 填充完毕的 :class:`_INPUT` 结构体。
    """
    scan = _USER32.MapVirtualKeyW(vk, _MAPVK_VK_TO_VSC)
    flags = _KEYEVENTF_KEYUP if key_up else 0
    return _INPUT(
        type=_INPUT_KEYBOARD,
        union=_INPUT_UNION(
            ki=_KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
        ),
    )


def _send_inputs(events: tuple[_INPUT, ...]) -> int:
    """向系统输入队列发送一组键盘事件。

    :param events: 待发送的 :class:`_INPUT` 事件元组。
    :returns: 成功注入系统输入队列的事件数量。
    """
    array_type = _INPUT * len(events)
    sent = int(
        _USER32.SendInput(
            len(events),
            ctypes.cast(array_type(*events), ctypes.c_void_p),
            ctypes.sizeof(_INPUT),
        )
    )
    if sent != len(events):
        _LOGGER.warning(
            "SendInput 注入事件数不足: expected=%d, sent=%d, err=%d",
            len(events),
            sent,
            ctypes.get_last_error(),
        )
    return sent


def _alloc_global_bytes(data: bytes) -> int:
    """分配全局可移动堆内存并拷贝字节数据，供 ``SetClipboardData`` 使用。

    :param data: 待写入全局内存的原始字节串。
    :returns: 分配得到的全局内存句柄（失败时返回 ``0``）。
    """
    hmem = _KERNEL32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
    if not hmem:
        return 0
    ptr = _KERNEL32.GlobalLock(hmem)
    if not ptr:
        _KERNEL32.GlobalFree(hmem)
        return 0
    try:
        ctypes.memmove(ptr, data, len(data))
    finally:
        _KERNEL32.GlobalUnlock(hmem)
    return int(hmem)


def _read_clipboard_text_safe() -> str | None:
    """读取当前剪贴板中的 Unicode 文本；无文本格式时返回 ``None``。

    :returns: 当前剪贴板文本，若不存在文本格式或剪贴板被占用则返回 ``None``。
    """
    for _ in range(5):
        if _USER32.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        return None

    try:
        if not _USER32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            return None
        handle = _USER32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _KERNEL32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _KERNEL32.GlobalUnlock(handle)
    finally:
        _USER32.CloseClipboard()


def _restore_clipboard_text_silent(text: str) -> None:
    """静默还原原剪贴板文本，并附加 Windows 11 防历史记录污染标记。

    :param text: 触发取词前备份的原剪贴板文本。
    """
    for _ in range(5):
        if _USER32.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        return

    try:
        _USER32.EmptyClipboard()
        encoded = text.encode("utf-16-le") + b"\x00\x00"
        h_text = _alloc_global_bytes(encoded)
        if h_text and not _USER32.SetClipboardData(_CF_UNICODETEXT, h_text):
            _KERNEL32.GlobalFree(h_text)

        # 告知 Windows 11 剪贴板历史（Win+V）与监控工具忽略本次还原写入
        zero_dword = ctypes.c_uint32(0)
        raw_zero = bytes(zero_dword)
        for fmt_name in (
            "CanIncludeInClipboardHistory",
            "CanUploadToCloudClipboard",
            "ExcludeClipboardContentFromMonitorProcessing",
        ):
            fmt_id = _USER32.RegisterClipboardFormatW(fmt_name)
            if fmt_id:
                h_flag = _alloc_global_bytes(raw_zero)
                if h_flag and not _USER32.SetClipboardData(fmt_id, h_flag):
                    _KERNEL32.GlobalFree(h_flag)
    finally:
        _USER32.CloseClipboard()


def _wait_alt_released(timeout_ms: int = 220) -> None:
    """等待用户按下 ``Alt+Q`` 后松开 ``Alt`` 键，防止形成 ``Ctrl+Alt+C`` 冲突。

    :param timeout_ms: 最长等待毫秒数。
    """
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    while time.monotonic() < deadline:
        alt_down = (
            (_USER32.GetAsyncKeyState(_VK_MENU) & 0x8000)
            or (_USER32.GetAsyncKeyState(_VK_LMENU) & 0x8000)
            or (_USER32.GetAsyncKeyState(_VK_RMENU) & 0x8000)
        )
        if not alt_down:
            break
        time.sleep(0.015)

    _send_inputs(
        (
            _key_event(_VK_LMENU, key_up=True),
            _key_event(_VK_RMENU, key_up=True),
            _key_event(_VK_MENU, key_up=True),
        )
    )


class ClipboardRestoreSelectionReader:
    """基于「备份原剪贴板 → 硬件扫描码 ``Ctrl+C`` → 立即静默还原」的精准取词器。"""

    def __init__(self, *, wait_timeout_ms: int = 350) -> None:
        """初始化无痕剪贴板还原取词器。

        :param wait_timeout_ms: 发送 ``Ctrl+C`` 后等待剪贴板序列号变化的最长毫秒数。
        """
        #: 等待复制完成的最长超时（毫秒）
        self._wait_timeout_ms = wait_timeout_ms

    def read_selected_text(self) -> str:
        """备份原剪贴板、发送 ``Ctrl+C`` 读取选区并在读取后立即还原原剪贴板。

        :returns: 成功复制到的最新选中文本；若未触发新复制则返回空字符串。
        """
        saved_text = _read_clipboard_text_safe()
        _wait_alt_released()
        seq_before = _USER32.GetClipboardSequenceNumber()

        _send_inputs(
            (
                _key_event(_VK_LCONTROL, key_up=False),
                _key_event(_VK_C, key_up=False),
                _key_event(_VK_C, key_up=True),
                _key_event(_VK_LCONTROL, key_up=True),
            )
        )

        copied = False
        deadline = time.monotonic() + (self._wait_timeout_ms / 1000.0)
        while time.monotonic() < deadline:
            if _USER32.GetClipboardSequenceNumber() != seq_before:
                copied = True
                break
            time.sleep(0.02)

        if not copied:
            return ""

        try:
            time.sleep(0.015)
            return (_read_clipboard_text_safe() or "").strip()
        finally:
            if saved_text is not None:
                _restore_clipboard_text_silent(saved_text)

    def read_selection(self) -> SelectionResult:
        """返回剪贴板还原通道读取到的选中文本。

        :returns: 包含选中文本与窗口标题提示的 :class:`SelectionResult`。
        """
        text = self.read_selected_text()
        return SelectionResult(
            text=text,
            context_sentence=None,
            source_hint=get_foreground_window_title() or None,
        )


class HybridSelectionReader:
    """混合划词取词器：普通软件优先 UIA，PDF 场景组合精准取词与无感 UIA 前后语境。"""

    def __init__(
        self,
        uia_reader: SelectionReader,
        clipboard_reader: SelectionReader,
        *,
        title_provider: Any = get_foreground_window_title,
        window_words: int = DEFAULT_CONTEXT_WORD_WINDOW,
    ) -> None:
        """初始化混合取词器。

        :param uia_reader: 零剪贴板 UIA 读取器（同时可提供局部周边段落）。
        :param clipboard_reader: 无痕剪贴板备份还原读取器。
        :param title_provider: 获取当前前台窗口标题的函数（便于单元测试注入）。
        :param window_words: 前后各自最多保留的完整词数（默认 ``30``）。
        """
        #: UIA 选区与周边语境读取器
        self._uia_reader = uia_reader
        #: 无痕剪贴板还原读取器
        self._clipboard_reader = clipboard_reader
        #: 前台窗口标题获取函数
        self._title_provider = title_provider
        #: 前后语境最大词数
        self._window_words = max(1, window_words)

    def _try_attach_uia_context(self, selected_text: str) -> str | None:
        """尝试从 UIA 读取较宽局部段落，并用精准选中词锚定裁剪前后 30 词语境。

        :param selected_text: 已经确认精准的选中文本。
        :returns: 校验通过并标记 ``[[选中词]]`` 的上下文语境；无法匹配时返回 ``None``。
        """
        read_surrounding = getattr(self._uia_reader, "read_surrounding_text", None)
        if read_surrounding is None:
            return None
        try:
            raw_surrounding = read_surrounding(word_radius=self._window_words + 15)
        except Exception:
            return None
        return extract_context_window(
            raw_surrounding,
            selected_text,
            window_words=self._window_words,
        )

    def read_selection(self) -> SelectionResult:
        """按前台应用类型智能读取精准选中文本及同段落前后 30 词语境。

        :returns: 完整的 :class:`SelectionResult`。
        """
        title = self._title_provider() or ""
        if is_pdf_window_title(title):
            _LOGGER.debug("检测到 PDF 阅读窗口（%s），组合无痕精准取词与 UIA 前后语境", title[:60])
            text = self._clipboard_reader.read_selected_text()
            if not text:
                return SelectionResult(text="", context_sentence=None, source_hint=title or None)
            context = self._try_attach_uia_context(text)
            return SelectionResult(
                text=text,
                context_sentence=context,
                source_hint=title or None,
            )

        uia_result = self._uia_reader.read_selection()
        if uia_result.text:
            return SelectionResult(
                text=uia_result.text,
                context_sentence=uia_result.context_sentence,
                source_hint=title or uia_result.source_hint,
            )

        _LOGGER.debug("UIA 未返回选区（窗口：%s），降级走无痕剪贴板还原取词", title[:60])
        text = self._clipboard_reader.read_selected_text()
        if not text:
            return SelectionResult(text="", context_sentence=None, source_hint=title or None)
        context = self._try_attach_uia_context(text)
        return SelectionResult(
            text=text,
            context_sentence=context,
            source_hint=title or None,
        )

    def read_selected_text(self) -> str:
        """仅返回精准选中的文本字符串。

        :returns: 去除首尾空白后的选中文本。
        """
        return self.read_selection().text


def create_selection_reader(mode: str = "hybrid") -> SelectionReader:
    """按配置名称构建对应的多态选区读取器实例。

    :param mode: 策略名称（``hybrid`` / ``uia`` / ``clipboard``）。
    :returns: 实现 :class:`SelectionReader` 协议的读取器实例。
    """
    normalized = mode.strip().lower()
    if normalized == "uia":
        return UiaSelectionReader()
    if normalized == "clipboard":
        return ClipboardRestoreSelectionReader()
    return HybridSelectionReader(
        uia_reader=UiaSelectionReader(),
        clipboard_reader=ClipboardRestoreSelectionReader(),
    )
