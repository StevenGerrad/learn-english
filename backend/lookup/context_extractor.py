"""划词服务层：跨平台通用的划词选区快照与同段落上下文语境提取器。

本模块完全不依赖任何操作系统原生窗口或剪贴板 API（零 Win32 / Cocoa 耦合），
供 Windows、macOS 等各平台桌面取词适配器与单元测试统一调用。
"""

from __future__ import annotations

from dataclasses import dataclass
import re

#: 默认向选中词前后各扩展的最大完整词数（遇段落换行即停止）
DEFAULT_CONTEXT_WORD_WINDOW = 30

#: 识别 PDF 阅读器窗口标题的通用关键词集合（小写匹配，Windows 与 macOS 通用）
_PDF_TITLE_KEYWORDS: tuple[str, ...] = (
    ".pdf",
    "adobe acrobat",
    "foxit",
    "sumatrapdf",
    "pdf viewer",
    "pdf阅读",
    "preview",
    "skim",
)


@dataclass(frozen=True)
class SelectionSnapshot:
    """跨平台统一的划词取词快照结果，包含精准选中文本与可选同段语境。"""

    #: 用户选中的核心英文单词、短语或句子
    text: str
    #: 选中文本所在的同段落前后语境（前后最多各 30 词，并以 ``[[...]]`` 标出选中词）
    context_sentence: str | None = None
    #: 来源应用或窗口标题提示（可选）
    source_hint: str | None = None


def is_pdf_window_title(title: str) -> bool:
    """根据前台活动窗口标题判断当前是否处于 PDF 阅读器场景。

    :param title: 前台活动窗口标题。
    :returns: 命中 PDF 阅读器特征返回 ``True``，否则返回 ``False``。
    """
    lowered = title.strip().lower()
    if not lowered:
        return False
    return any(keyword in lowered for keyword in _PDF_TITLE_KEYWORDS)


def extract_context_window(
    surrounding_text: str,
    selected_text: str,
    *,
    window_words: int = DEFAULT_CONTEXT_WORD_WINDOW,
) -> str | None:
    """从局部周边文本中提取同段落内选中词前后各 ``window_words`` 个完整词的语境。

    核心规则：
    1. 遇段落换行（``\\r`` / ``\\n``）即停止扩展，绝不跨段漂移；
    2. 校验 ``selected_text`` 确实存在于当前段落中，防止 PDF 字符偏移带来错误语境；
    3. 使用 ``[[...]]`` 显式标出本次选中的确切词句，让大模型精准感知当前语境焦点。

    :param surrounding_text: 辅助功能接口扩展读取到的局部周边文本。
    :param selected_text: 精准读取到的用户选中文本。
    :param window_words: 选中文本前后各自最多保留的完整词数（默认 ``30``）。
    :returns: 标记了 ``[[选中词]]`` 的上下文语境字符串；校验不通过或无额外周边词时返回 ``None``。
    """
    target = selected_text.strip()
    if not target or not surrounding_text or not surrounding_text.strip():
        return None

    normalized_lines = [
        line.strip() for line in re.split(r"[\r\n]+", surrounding_text) if line.strip()
    ]
    if not normalized_lines:
        return None

    target_pattern = re.compile(re.escape(target), re.IGNORECASE)
    best_line: str | None = None
    best_match: re.Match[str] | None = None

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
            line_mid = len(line) / 2.0
            best_match = min(
                matches,
                key=lambda m: abs(((m.start() + m.end()) / 2.0) - line_mid),
            )

    if best_line is None or best_match is None:
        return None

    before_raw = best_line[: best_match.start()].strip()
    matched_raw = best_line[best_match.start() : best_match.end()]
    after_raw = best_line[best_match.end() :].strip()

    before_words = before_raw.split()[-window_words:] if before_raw else []
    after_words = after_raw.split()[:window_words] if after_raw else []

    if not before_words and not after_words:
        return None

    parts: list[str] = []
    if before_words:
        parts.append(" ".join(before_words))
    parts.append(f"[[{matched_raw}]]")
    if after_words:
        parts.append(" ".join(after_words))
    return " ".join(parts)
