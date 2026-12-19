"""纯标准库 StarDict（``.ifo`` / ``.idx`` / ``.syn`` / ``.dict.dz``）离线词典随机访问读取器。

特性：
- 零第三方依赖：基于 ``struct`` 与 ``zlib`` 解析 RFC 1952 ``dictzip`` 块头，实现单词亚毫秒级随机读取；
- 轻量内存索引：保留原始 ``.idx`` / ``.syn`` 字节流并用 2 字节前缀桶 + ``array('I')`` 偏移索引，
  81 万词条总内存约 40 MB，不依赖文件排序严格性；
- 支持自动扫描目录下全部 StarDict 词库（优先英英词典，兼容 ``.syn`` 词形还原索引）。
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from html import unescape
from pathlib import Path
import re
import struct
import threading
import zlib

from backend.common.errors import ExternalServiceError
from backend.common.logging import get_logger
from backend.grounding.dto.grounding_service_dto import GroundingEvidence

_LOGGER = get_logger(__name__)

#: 匹配 HTML script/style 标签块（用于剔除内置样式噪声）
_STYLE_SCRIPT_RE = re.compile(r"<(?:style|script)[^>]*>.*?</(?:style|script)>", re.IGNORECASE | re.DOTALL)

#: 匹配 HTML 块级换行标签，转成换行以便分段抽取
_BLOCK_TAG_RE = re.compile(r"</?(?:p|div|li|ol|ul|h[1-6]|br|tr|dt|dd)[^>]*>", re.IGNORECASE)

#: 匹配其余 HTML 标签
_HTML_TAG_RE = re.compile(r"<[^>]+>")

#: 匹配标准 IPA 音标片段（如 ``/ˈkɑndʌkt/`` 或 ``/kənˈdʌkt/``）
_IPA_RE = re.compile(r"/[^/\s]{2,48}/")

#: 匹配 Wiktionary StarDict 词条中的 Etymology 段落
_ETYMOLOGY_SECTION_RE = re.compile(
    r"(?:^|\n)\s*Etymology(?:\s*\d+)?\s*(?:\n|:)\s*(.+?)(?=\n\s*(?:Pronunciation|Noun|Verb|Adjective|Adverb|Derived terms|Related terms|Synonyms|Antonyms|Anagrams|Further reading|References)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)

#: 行内 Etymology 兜底匹配（当词条未按标题换行时使用）
_ETYMOLOGY_INLINE_RE = re.compile(
    r"\bEtymology\b\s*:?\s*(.+?)(?=\s+(?:Derived terms|Related terms|Synonyms|Antonyms|Pronunciation|Translations|References)\b|\Z)",
    re.IGNORECASE,
)


@dataclass
class _DictZipMeta:
    """``dictzip`` 随机块解压元数据。"""

    #: 压缩字典文件路径（``.dict.dz`` 或未压缩 ``.dict``）
    dict_path: Path
    #: 是否为 dictzip 压缩格式
    is_compressed: bool
    #: 单个未压缩块长度（字节）
    chunk_length: int
    #: 每个压缩块的字节长度列表
    chunk_sizes: tuple[int, ...]
    #: 每个压缩块在文件中的起始偏移（前缀和）
    chunk_offsets: tuple[int, ...]


def _parse_dictzip_meta(dict_path: Path) -> _DictZipMeta:
    """解析 ``.dict.dz`` 的 RFC 1952 ``RA`` 扩展头或兼容未压缩 ``.dict`` 文件。

    :param dict_path: 字典正文文件路径。
    :returns: 随机访问块元数据。
    :raises ExternalServiceError: 当 ``.dict.dz`` 头损坏或缺少 ``RA`` 随机访问表时抛出。
    """
    if not dict_path.name.lower().endswith(".dz"):
        return _DictZipMeta(
            dict_path=dict_path,
            is_compressed=False,
            chunk_length=0,
            chunk_sizes=(),
            chunk_offsets=(),
        )

    try:
        with dict_path.open("rb") as fh:
            hdr = fh.read(10)
            if len(hdr) < 10 or hdr[0] != 0x1F or hdr[1] != 0x8B:
                raise ExternalServiceError(f"离线词典压缩头无效: {dict_path}")
            flg = hdr[3]
            if not (flg & 0x04):
                raise ExternalServiceError(f"离线词典缺少 dictzip 随机访问头 (FEXTRA): {dict_path}")

            xlen = struct.unpack("<H", fh.read(2))[0]
            extra = fh.read(xlen)
            ep = 0
            chunk_length = 0
            chunk_sizes: list[int] = []
            while ep + 4 <= len(extra):
                si1, si2, slen = struct.unpack_from("<BBH", extra, ep)
                ep += 4
                if si1 == ord("R") and si2 == ord("A"):
                    _ver, chunk_length, chunk_count = struct.unpack_from("<HHH", extra, ep)
                    chunk_sizes = list(struct.unpack_from(f"<{chunk_count}H", extra, ep + 6))
                    break
                ep += slen

            if chunk_length <= 0 or not chunk_sizes:
                raise ExternalServiceError(f"离线词典 dictzip 分块表为空: {dict_path}")

            if flg & 0x08:  # FNAME
                while fh.read(1) not in (b"", b"\x00"):
                    pass
            if flg & 0x10:  # FCOMMENT
                while fh.read(1) not in (b"", b"\x00"):
                    pass
            if flg & 0x02:  # FHCRC
                fh.read(2)

            data_start = fh.tell()
            offsets: list[int] = [data_start]
            for size in chunk_sizes:
                offsets.append(offsets[-1] + size)

            return _DictZipMeta(
                dict_path=dict_path,
                is_compressed=True,
                chunk_length=chunk_length,
                chunk_sizes=tuple(chunk_sizes),
                chunk_offsets=tuple(offsets),
            )
    except ExternalServiceError:
        raise
    except (OSError, struct.error) as exc:
        raise ExternalServiceError(f"解析离线词典文件头失败: {dict_path} ({exc})") from exc


class _SingleStarDict:
    """单本 StarDict 词典的内存前缀桶索引与随机读取封装。"""

    def __init__(self, ifo_path: Path) -> None:
        """解析 ``.ifo`` 并延迟构建内存轻量索引。

        :param ifo_path: ``.ifo`` 描述文件绝对路径。
        :raises ExternalServiceError: 当必要伴生文件缺失或 ``.ifo`` 解析失败时抛出。
        """
        #: ``.ifo`` 文件路径
        self.ifo_path = ifo_path
        #: 词典目录
        self.dir_path = ifo_path.parent
        #: 词典文件前缀名
        self.prefix = ifo_path.stem
        #: ``.ifo`` 键值元数据
        self.meta = self._parse_ifo(ifo_path)
        #: 词典书名
        self.bookname = self.meta.get("bookname", self.prefix)
        #: 偏移字段是否为 64 位
        self._offset_64 = self.meta.get("idxoffsetbits") == "64"
        #: 偏移解包格式与字节宽
        self._off_fmt = ">Q" if self._offset_64 else ">I"
        self._off_size = 8 if self._offset_64 else 4

        #: 索引与正文文件路径
        self._idx_path = self.dir_path / f"{self.prefix}.idx"
        self._syn_path = self.dir_path / f"{self.prefix}.syn"
        dz_path = self.dir_path / f"{self.prefix}.dict.dz"
        raw_dict_path = self.dir_path / f"{self.prefix}.dict"
        self._dict_path = dz_path if dz_path.exists() else raw_dict_path

        if not self._idx_path.exists() or not self._dict_path.exists():
            raise ExternalServiceError(f"离线词典缺少必要文件 (.idx / .dict.dz): {self.dir_path}")

        #: 懒加载保护锁
        self._lock = threading.RLock()
        #: 是否已完成索引构建
        self._loaded = False
        #: 原始 ``.idx`` 字节流
        self._idx_bytes = b""
        #: 每条 idx 记录的起始字节位置数组（供 ``.syn`` 按序号直达）
        self._idx_record_starts = array("I")
        #: ``.idx`` 的 2 字节小写前缀桶
        self._idx_buckets: dict[bytes, array] = {}
        #: 原始 ``.syn`` 字节流
        self._syn_bytes = b""
        #: ``.syn`` 的 2 字节小写前缀桶
        self._syn_buckets: dict[bytes, array] = {}
        #: dictzip 随机访问头元数据
        self._dz_meta: _DictZipMeta | None = None

    @staticmethod
    def _parse_ifo(ifo_path: Path) -> dict[str, str]:
        """读取 StarDict ``.ifo`` 头部键值表。

        :param ifo_path: ``.ifo`` 文件路径。
        :returns: 键值映射字典。
        :raises ExternalServiceError: 文件读取失败时抛出。
        """
        try:
            content = ifo_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise ExternalServiceError(f"读取离线词典 .ifo 失败: {ifo_path}") from exc
        result: dict[str, str] = {}
        for line in content.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                result[k.strip().lower()] = v.strip()
        return result

    def _ensure_loaded(self) -> None:
        """按需将 ``.idx`` / ``.syn`` 与 dictzip 块表加载至轻量内存结构。"""
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return
            try:
                self._idx_bytes = self._idx_path.read_bytes()
            except OSError as exc:
                raise ExternalServiceError(f"读取离线词典索引失败: {self._idx_path}") from exc

            # 构建 .idx 前缀桶与序号定位表
            rec_starts = array("I")
            buckets: dict[bytes, array] = {}
            pos = 0
            total = len(self._idx_bytes)
            step_after_null = self._off_size + 4
            while pos < total:
                end = self._idx_bytes.find(0, pos)
                if end == -1 or end + 1 + step_after_null > total:
                    break
                word_bytes = self._idx_bytes[pos:end]
                prefix = word_bytes[:2].lower()
                bucket = buckets.get(prefix)
                if bucket is None:
                    bucket = array("I")
                    buckets[prefix] = bucket
                bucket.append(pos)
                rec_starts.append(pos)
                pos = end + 1 + step_after_null

            self._idx_record_starts = rec_starts
            self._idx_buckets = buckets

            # 可选构建 .syn 变形/同义词前缀桶
            if self._syn_path.exists():
                try:
                    self._syn_bytes = self._syn_path.read_bytes()
                except OSError as exc:
                    _LOGGER.warning("读取离线词典 .syn 索引失败，将跳过词形还原索引: %s (%s)", self._syn_path, exc)
                    self._syn_bytes = b""

                syn_buckets: dict[bytes, array] = {}
                spos = 0
                stotal = len(self._syn_bytes)
                while spos < stotal:
                    send = self._syn_bytes.find(0, spos)
                    if send == -1 or send + 5 > stotal:
                        break
                    sword = self._syn_bytes[spos:send]
                    sprefix = sword[:2].lower()
                    sbucket = syn_buckets.get(sprefix)
                    if sbucket is None:
                        sbucket = array("I")
                        syn_buckets[sprefix] = sbucket
                    sbucket.append(spos)
                    spos = send + 5
                self._syn_buckets = syn_buckets

            self._dz_meta = _parse_dictzip_meta(self._dict_path)
            self._loaded = True
            _LOGGER.info(
                "离线 StarDict 词库加载就绪: book=%s, words=%d, has_syn=%s",
                self.bookname,
                len(self._idx_record_starts),
                bool(self._syn_buckets),
            )

    def _find_idx_positions(self, term: str) -> list[int]:
        """查找精确匹配（大小写不敏感）的 ``.idx`` 记录起始偏移列表。

        :param term: 查询词或短语。
        :returns: 命中的 ``.idx`` 记录起始偏移列表（支持同一词多词性多词条）。
        """
        self._ensure_loaded()
        target = term.strip().encode("utf-8").lower()
        if not target:
            return []

        prefix = target[:2]
        hits: list[int] = []
        bucket = self._idx_buckets.get(prefix)
        if bucket is not None:
            for pos in bucket:
                end = self._idx_bytes.index(0, pos)
                if self._idx_bytes[pos:end].lower() == target:
                    hits.append(pos)
        if hits:
            return hits

        # 精确词头未命中时，通过 .syn 查找词形还原（如 conducted -> conduct）
        sbucket = self._syn_buckets.get(prefix)
        if sbucket is not None:
            seen_idx_pos: set[int] = set()
            for spos in sbucket:
                send = self._syn_bytes.index(0, spos)
                if self._syn_bytes[spos:send].lower() == target:
                    orig_index = struct.unpack_from(">I", self._syn_bytes, send + 1)[0]
                    if 0 <= orig_index < len(self._idx_record_starts):
                        idx_pos = self._idx_record_starts[orig_index]
                        if idx_pos not in seen_idx_pos:
                            seen_idx_pos.add(idx_pos)
                            hits.append(idx_pos)
        return hits

    def has_entry(self, term: str) -> bool:
        """判断当前词典是否包含目标词条或词形索引。

        :param term: 待检测的英文词或短语。
        :returns: 命中返回 ``True``，否则返回 ``False``。
        """
        return bool(self._find_idx_positions(term))

    def _read_dict_slice(self, offset: int, size: int) -> str:
        """按偏移和长度从 ``.dict.dz`` 或 ``.dict`` 随机读取词条原文。

        :param offset: 未压缩数据流中的字节偏移。
        :param size: 词条字节长度。
        :returns: 解码后的 UTF-8 词条原文。
        :raises ExternalServiceError: 文件读取或解压失败时抛出。
        """
        assert self._dz_meta is not None
        meta = self._dz_meta
        try:
            with meta.dict_path.open("rb") as fh:
                if not meta.is_compressed:
                    fh.seek(offset)
                    return fh.read(size).decode("utf-8", "replace")

                first_chunk = offset // meta.chunk_length
                last_chunk = (offset + size - 1) // meta.chunk_length
                if last_chunk >= len(meta.chunk_sizes):
                    raise ExternalServiceError(f"离线词典偏移越界: offset={offset}, size={size}")

                fh.seek(meta.chunk_offsets[first_chunk])
                buf = bytearray()
                for ci in range(first_chunk, last_chunk + 1):
                    compressed = fh.read(meta.chunk_sizes[ci])
                    decomp = zlib.decompressobj(-zlib.MAX_WBITS)
                    buf.extend(decomp.decompress(compressed))
                    buf.extend(decomp.flush())
                rel = offset - first_chunk * meta.chunk_length
                return buf[rel : rel + size].decode("utf-8", "replace")
        except ExternalServiceError:
            raise
        except (OSError, zlib.error) as exc:
            raise ExternalServiceError(f"读取或解压离线词典词条失败: {meta.dict_path} ({exc})") from exc

    def lookup_entries(self, term: str, *, max_entries: int = 3) -> list[tuple[str, str]]:
        """查找并读取目标词条的全部匹配记录（如 Noun / Verb 分词条）。

        :param term: 查询词或短语。
        :param max_entries: 最多返回的词条数上限。
        :returns: ``[(headword, raw_html), ...]`` 列表。
        """
        positions = self._find_idx_positions(term)
        results: list[tuple[str, str]] = []
        for pos in positions[:max_entries]:
            end = self._idx_bytes.index(0, pos)
            headword = self._idx_bytes[pos:end].decode("utf-8", "replace")
            offset = struct.unpack_from(self._off_fmt, self._idx_bytes, end + 1)[0]
            size = struct.unpack_from(">I", self._idx_bytes, end + 1 + self._off_size)[0]
            results.append((headword, self._read_dict_slice(offset, size)))
        return results


def _html_to_structured_lines(html: str) -> list[str]:
    """将 StarDict HTML 词条清洗为保留段落结构的纯文本行列表。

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


def _extract_evidence_from_entries(
    *,
    source_id: str,
    source_name: str,
    entries: list[tuple[str, str]],
) -> GroundingEvidence:
    """从 StarDict 原始 HTML 词条列表中提炼音标、词源与核心释义。

    :param source_id: 渠道唯一标识。
    :param source_name: 渠道展示名称。
    :param entries: ``[(headword, raw_html), ...]`` 命中列表。
    :returns: 结构化 :class:`GroundingEvidence` 实例。
    """
    headword = entries[0][0]
    pronunciations: list[str] = []
    seen_ipa: set[str] = set()
    etymologies: list[str] = []
    definitions: list[str] = []
    excerpt_blocks: list[str] = []

    for hw, html in entries:
        lines = _html_to_structured_lines(html)
        joined = "\n".join(lines)

        # 1. 提取 IPA 音标（去重，保留前 6 个）
        for ipa in _IPA_RE.findall(joined):
            if ipa not in seen_ipa and len(pronunciations) < 6:
                seen_ipa.add(ipa)
                pronunciations.append(ipa)

        # 2. 提取权威词源段落
        etym_match = _ETYMOLOGY_SECTION_RE.search(joined) or _ETYMOLOGY_INLINE_RE.search(
            " ".join(lines)
        )
        if etym_match:
            etym_text = " ".join(etym_match.group(1).split())[:420]
            if etym_text and etym_text not in etymologies:
                etymologies.append(etym_text)

        # 3. 提取最具代表性的英文释义行（跳过纯标题/音标元信息行）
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
        transport="offline",
        headword=headword,
        pronunciations=tuple(pronunciations),
        etymology=" | ".join(etymologies[:2]),
        definitions=tuple(definitions[:6]),
        raw_excerpt="\n".join(excerpt_blocks)[:1500],
    )


class StarDictDirectoryReader:
    """扫描并管理本机 StarDict 离线词典目录的聚合读取器。"""

    def __init__(self, root_path: Path, *, source_id: str, source_name: str) -> None:
        """初始化离线词典目录读取器。

        :param root_path: 离线词典根目录或单个 ``.ifo`` 文件路径。
        :param source_id: 所属渠道标识。
        :param source_name: 所属渠道展示名称。
        """
        #: 配置的离线根目录或 ``.ifo`` 路径
        self._root_path = root_path
        #: 所属渠道标识
        self._source_id = source_id
        #: 所属渠道展示名称
        self._source_name = source_name
        #: 扫描初始化锁
        self._lock = threading.RLock()
        #: 已发现并按优先级排序的词典实例列表
        self._dicts: list[_SingleStarDict] | None = None

    def _discover_dicts(self) -> list[_SingleStarDict]:
        """扫描目录中全部 ``.ifo`` 词典，优先排序英英词典以保证英文词源与释义精度。

        :returns: 按优先级排序的 :class:`_SingleStarDict` 列表。
        :raises ExternalServiceError: 当目录不存在或未发现任何有效 ``.ifo`` 文件时抛出。
        """
        if self._dicts is not None:
            return self._dicts

        with self._lock:
            if self._dicts is not None:
                return self._dicts

            if not self._root_path.exists():
                raise ExternalServiceError(f"本地离线词典目录不存在: {self._root_path}")

            ifo_files = (
                [self._root_path]
                if self._root_path.is_file() and self._root_path.suffix.lower() == ".ifo"
                else sorted(self._root_path.rglob("*.ifo"))
            )
            if not ifo_files:
                raise ExternalServiceError(f"本地离线词典目录中未找到 .ifo 词库: {self._root_path}")

            dicts = [_SingleStarDict(p) for p in ifo_files]

            # 优先使用英英词典（含英文 Etymology），其余词典（如 en-zh）排在后面作为补充
            def _priority(d: _SingleStarDict) -> tuple[int, str]:
                key = f"{d.prefix} {d.bookname}".lower()
                if "en-en" in key or "english-english" in key:
                    return (0, key)
                if "en-zh" in key or "漢語" in d.bookname or "汉语" in d.bookname:
                    return (2, key)
                return (1, key)

            dicts.sort(key=_priority)
            self._dicts = dicts
            return dicts

    def has_entry(self, term: str) -> bool:
        """探测任一本离线词典中是否存在该词条（用于短语/习语先验判定）。

        :param term: 待检测的英文词或短语。
        :returns: 存在返回 ``True``，否则返回 ``False``。
        """
        dicts = self._discover_dicts()
        return any(d.has_entry(term) for d in dicts)

    def lookup(self, term: str) -> GroundingEvidence | None:
        """在离线词典集合中检索指定英文词条并提炼结构化证据。

        :param term: 待查询英文词或短语。
        :returns: 命中返回 :class:`GroundingEvidence`，全部词库未命中返回 ``None``。
        :raises ExternalServiceError: 当目录不可访问或词典文件损坏时抛出。
        """
        dicts = self._discover_dicts()
        for single in dicts:
            entries = single.lookup_entries(term)
            if entries:
                return _extract_evidence_from_entries(
                    source_id=self._source_id,
                    source_name=f"{self._source_name} 离线({single.prefix})",
                    entries=entries,
                )
        return None
