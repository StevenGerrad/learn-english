"""工程化「词汇/词组 vs 完整句子」范围判定器。

解决两类常见边界情况：
1. 选中的词较多（3–7 词）但实为固定习语或短语（如 ``a blessing in disguise``），
   先通过本地离线词典做亚毫秒级词条先验命中确认；
2. 选中的是完整句子但未选中句末标点（如 ``We need to conduct a thorough review``），
   结合缩写助动词、人称主语+限定谓语及从句连词等语法信号准确识别并跳过词典核验。
"""

from __future__ import annotations

from collections.abc import Callable
import re

#: 匹配被误认为句号的常见缩写或小数（如 e.g. / i.e. / U.S. / 3.14）
_ABBREV_OR_DECIMAL_RE = re.compile(
    r"\b(?:e\.g\.|i\.e\.|etc\.|vs\.|dr\.|mr\.|mrs\.|ms\.|st\.|u\.s\.|u\.k\.)|\d+\.\d+",
    re.IGNORECASE,
)

#: 匹配分句或句末标点（用于识别明显句子）
_SENTENCE_PUNCT_RE = re.compile(r"[.!?;:,]")

#: 匹配标准英文词元（含内部撇号与连字符）
_WORD_TOKEN_RE = re.compile(r"[A-Za-z]+(?:['’-][A-Za-z]+)*")

#: 典型句首人称/指示/疑问主语集合
_SUBJECT_STARTERS = frozenset(
    {
        "i",
        "you",
        "he",
        "she",
        "it",
        "we",
        "they",
        "this",
        "that",
        "these",
        "those",
        "there",
        "here",
        "who",
        "what",
        "when",
        "where",
        "why",
        "how",
    }
)

#: 典型限定系动词、助动词与情态动词集合
_FINITE_AUXILIARIES = frozenset(
    {
        "am",
        "is",
        "are",
        "was",
        "were",
        "be",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "shall",
        "should",
        "can",
        "could",
        "may",
        "might",
        "must",
        "need",
        "needs",
        "want",
        "wants",
        "seem",
        "seems",
    }
)

#: 常见口语缩写谓语（几乎只出现在完整句子/从句中）
_CLAUSE_CONTRACTIONS = frozenset(
    {
        "i'm",
        "i've",
        "i'll",
        "i'd",
        "you're",
        "you've",
        "you'll",
        "you'd",
        "he's",
        "she's",
        "it's",
        "we're",
        "we've",
        "we'll",
        "we'd",
        "they're",
        "they've",
        "they'll",
        "they'd",
        "that's",
        "there's",
        "don't",
        "doesn't",
        "didn't",
        "won't",
        "wouldn't",
        "can't",
        "couldn't",
        "shouldn't",
        "mustn't",
        "isn't",
        "aren't",
        "wasn't",
        "weren't",
        "haven't",
        "hasn't",
        "hadn't",
    }
)

#: 典型引导完整从句的连词集合
_SUBORDINATORS = frozenset(
    {
        "because",
        "although",
        "though",
        "unless",
        "while",
        "whereas",
        "whether",
        "since",
        "whenever",
    }
)

#: 词组分词回退检索时应剔除的英语虚词、冠词、介词、代词与超高频功能词集合
_PHRASE_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "by",
        "from",
        "as",
        "into",
        "onto",
        "upon",
        "about",
        "over",
        "under",
        "through",
        "between",
        "among",
        "and",
        "or",
        "but",
        "nor",
        "not",
        "no",
        "so",
        "than",
        "that",
        "this",
        "these",
        "those",
        "it",
        "its",
        "my",
        "your",
        "his",
        "her",
        "our",
        "their",
        "one",
        "ones",
        "one's",
        "some",
        "any",
        "all",
        "very",
        "just",
        "too",
        "be",
        "is",
        "am",
        "are",
        "was",
        "were",
        "been",
        "being",
        "have",
        "has",
        "had",
        "do",
        "does",
        "did",
        "up",
        "down",
        "out",
        "off",
    }
)


def normalize_lookup_term(text: str) -> str:
    """清理划词文本首尾噪声标点与多余空白，便于词典检索。

    :param text: 原始划词文本。
    :returns: 规范化后的查询词或短语。
    """
    collapsed = " ".join(text.replace("’", "'").split())
    return collapsed.strip(" \t\r\n\"'“”‘’()[]{}<>.,;:!?")


def extract_phrase_content_words(phrase: str, *, max_words: int = 3) -> list[str]:
    """从英文词组中过滤虚词与高频功能词，按出现顺序提取核心实词列表。

    用于在整组词条未命中词典（例如 ``firm grasp``）时，并发检索各核心实词的权威词源与音标。

    :param phrase: 英文词组或搭配文本。
    :param max_words: 最多提取的核心实词数量上限（默认 3）。
    :returns: 去重后的小写核心实词列表。
    """
    tokens = _WORD_TOKEN_RE.findall(phrase.replace("’", "'"))
    content_words: list[str] = []
    seen: set[str] = set()
    for raw_tok in tokens:
        word = raw_tok.lower().strip("'-")
        if len(word) <= 2 or word in _PHRASE_STOPWORDS or word in seen:
            continue
        seen.add(word)
        content_words.append(word)
        if len(content_words) >= max_words:
            break
    return content_words


def classify_lookup_scope(
    text: str,
    *,
    has_dictionary_entry: Callable[[str], bool] | None = None,
) -> tuple[str, str | None]:
    """判定输入文本属于「词/词组（``lexical``）」还是「完整句子（``sentence``）」。

    :param text: 用户划词选中的英文原文。
    :param has_dictionary_entry: 可选离线词典词条探测函数（用于先验确认长习语）。
    :returns: ``(scope, skip_reason)`` 二元组；为 ``lexical`` 时 ``skip_reason`` 为 ``None``。
    """
    stripped = " ".join(text.strip().split())
    if not stripped:
        return "sentence", "输入文本为空"

    # 1. 剥离常见缩写与小数后再检测句末/分句标点（单英文词带尾句号如 "conduct." 除外）
    tokens = _WORD_TOKEN_RE.findall(stripped)
    if not tokens:
        return "sentence", "未检测到有效英文词元"

    if len(tokens) == 1:
        return "lexical", None

    # 2. 词数达到 8 及以上，基本属于完整句子或长片段，直接跳过词典词条核验
    if len(tokens) >= 8:
        return "sentence", "选中文本为长句，跳过词典词条核验"

    # 3. 检查是否包含分句/句末标点（排除如 "e.g."、"U.S."、"3.5" 等合法非句点）
    cleaned_for_punct = _ABBREV_OR_DECIMAL_RE.sub(" ", stripped)
    # 若仅末尾有一个孤立句号但整体是 2 词词组，仍先走后续判断；其余标点直接判句
    punct_without_trailing_dot = cleaned_for_punct.rstrip(".")
    if _SENTENCE_PUNCT_RE.search(punct_without_trailing_dot) or cleaned_for_punct.endswith(
        ("!", "?")
    ):
        return "sentence", "选中文本包含句子标点，跳过词典词条核验"

    # 4. 对 2~7 词先用本地词典做先验确认：命中完整词条（如 "a blessing in disguise"）直接判为词组
    normalized = normalize_lookup_term(stripped)
    if has_dictionary_entry is not None and normalized:
        try:
            if has_dictionary_entry(normalized):
                return "lexical", None
        except Exception:
            # 词典探针异常不应阻断分类逻辑，具体故障由检索阶段统一上报
            pass

    lower_tokens = [tok.replace("’", "'").lower() for tok in tokens]

    # 5. 2 词输入若不含缩写谓语（如 "it's ok"），大概率是短语/搭配（如 "break down"）
    if len(lower_tokens) == 2:
        if any(tok in _CLAUSE_CONTRACTIONS for tok in lower_tokens):
            return "sentence", "检测到缩写谓语短句，跳过词典词条核验"
        return "lexical", None

    # 6. 3~7 词无标点输入：通过缩写谓语、主语+限定动词及从句连词识别无标点整句
    if any(tok in _CLAUSE_CONTRACTIONS for tok in lower_tokens):
        return "sentence", "检测到无标点缩写从句，跳过词典词条核验"

    if any(tok in _SUBORDINATORS for tok in lower_tokens[1:]):
        return "sentence", "检测到从句连词结构，跳过词典词条核验"

    if lower_tokens[0] in _SUBJECT_STARTERS:
        # 主语后 1~2 词内出现限定系动词/助动词/情态动词，或出现明显动词过去式/三单形态
        window = lower_tokens[1:4]
        if any(tok in _FINITE_AUXILIARIES for tok in window):
            return "sentence", "检测到无标点主谓整句，跳过词典词条核验"
        if len(lower_tokens) >= 4 and (
            window[0].endswith(("ed", "s")) and window[0] not in {"this", "his", "as", "us"}
        ):
            return "sentence", "检测到无标点主谓整句，跳过词典词条核验"

    # 词数 >= 4 且内部出现典型限定助动词（如 "The board will review the spec"）
    if len(lower_tokens) >= 4 and any(tok in _FINITE_AUXILIARIES for tok in lower_tokens[1:]):
        return "sentence", "检测到无标点主谓整句，跳过词典词条核验"

    return "lexical", None
