"""词典证据服务层：将词典原始 HTML 词条提炼为结构化权威证据（音标、词源与核心释义）。

供离线词典仓储（如 StarDict）与在线 HTML 接口（如 Wiktionary MediaWiki API）共同复用。
"""

from __future__ import annotations

from collections.abc import Sequence
from html import unescape
import re

from backend.grounding.dto.grounding_service_dto import GroundingEvidence

#: 匹配 HTML script/style 标签块（用于剔除内置样式噪声）
_STYLE_SCRIPT_RE = re.compile(
    r"<(?:style|script)[^>]*>.*?</(?:style|script)>",
    re.IGNORECASE | re.DOTALL,
)

#: 匹配 HTML 块级换行标签，转成换行以便分段抽取
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|li|ol|ul|h[1-6]|br|tr|dt|dd)[^>]*>",
    re.IGNORECASE,
)

#: 匹配其余内联 HTML 标签
_HTML_TAG_RE = re.compile(r"<[^>]+>")

#: 匹配标准 IPA 音标片段（如 ``/ˈkɑndʌkt/`` 或 ``/kənˈdʌkt/``）
_IPA_RE = re.compile(r"/[^/\s]{2,48}/")

#: 匹配 Wiktionary 词条中的 Etymology 独立章节
_ETYMOLOGY_SECTION_RE = re.compile(
    r"(?:^|\n)\s*Etymology(?:\s*\d+)?\s*(?:\n|:)\s*(.+?)(?=\n\s*(?:Pronunciation|Noun|Verb|Adjective|Adverb|Derived terms|Related terms|Synonyms|Antonyms|Anagrams|Further reading|References)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)

#: 行内 Etymology 兜底匹配（当词条未按标题换行时使用）
_ETYMOLOGY_INLINE_RE = re.compile(
    r"\bEtymology\b\s*:?\s*(.+?)(?=\s+(?:Derived terms|Related terms|Synonyms|Antonyms|Pronunciation|Translations|References)\b|\Z)",
    re.IGNORECASE,
)


def html_to_structured_lines(html: str) -> list[str]:
    """将词典 HTML 词条清洗为保留段落层次的纯文本行列表。

    :param html: 原始词条 HTML 文本。
    :returns: 去噪后的非空行列表。
    """
    cleaned = _STYLE_SCRIPT_RE.sub(" ", html)
    cleaned = _BLOCK_TAG_RE.sub("\n", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = unescape(cleaned)
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        compact = " ".join(raw_line.split())
        if compact:
            lines.append(compact)
    return lines


def extract_evidence_from_html_entries(
    *,
    source_id: str,
    source_name: str,
    transport: str,
    entries: Sequence[tuple[str, str]],
) -> GroundingEvidence:
    """从 ``[(headword, raw_html), ...]`` 列表中提炼结构化音标、词源与核心释义。

    :param source_id: 渠道唯一标识。
    :param source_name: 面向日志与前端展示的来源名称。
    :param transport: 传输类型（``offline`` 或 ``online``）。
    :param entries: ``(词头, 原始 HTML)`` 序列（不能为空）。
    :returns: 组装完成的 :class:`GroundingEvidence` 实例。
    """
    headword = entries[0][0]
    pronunciations: list[str] = []
    seen_ipa: set[str] = set()
    etymologies: list[str] = []
    definitions: list[str] = []
    excerpt_blocks: list[str] = []

    for hw, html in entries:
        lines = html_to_structured_lines(html)
        joined = "\n".join(lines)

        for ipa in _IPA_RE.findall(joined):
            if ipa not in seen_ipa and len(pronunciations) < 6:
                seen_ipa.add(ipa)
                pronunciations.append(ipa)

        etym_match = _ETYMOLOGY_SECTION_RE.search(joined) or _ETYMOLOGY_INLINE_RE.search(
            " ".join(lines)
        )
        if etym_match:
            etym_text = " ".join(etym_match.group(1).split())[:420]
            if etym_text and etym_text not in etymologies:
                etymologies.append(etym_text)

        for line in lines:
            if len(definitions) >= 8:
                break
            low = line.lower()
            if len(line) < 18 or len(line) > 220:
                continue
            if low.startswith(
                (
                    "etymology",
                    "pronunciation",
                    "synonyms:",
                    "synonym:",
                    "antonyms:",
                    "derived terms",
                    "related terms",
                    "anagrams",
                    "ipa",
                )
            ):
                continue
            if "ipa :" in low or "enpr :" in low:
                continue
            if line not in definitions:
                definitions.append(line)

        excerpt_blocks.append(f"[{hw}] " + " ".join(lines)[:700])

    return GroundingEvidence(
        source_id=source_id,
        source_name=source_name,
        transport=transport,
        headword=headword,
        pronunciations=tuple(pronunciations),
        etymology=" | ".join(etymologies[:2]),
        definitions=tuple(definitions[:6]),
        raw_excerpt="\n".join(excerpt_blocks)[:1500],
    )
