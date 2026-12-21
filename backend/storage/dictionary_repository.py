"""存储层：本地离线词典只读仓储协议与纯标准库 StarDict 随机块读取实现。

遵循「精确到具体词典文件」的配置规范：仓储初始化必须传入具体的词典文件路径
（例如 ``F:\\dicts\\en-en\\en-en.ifo`` 或 ``en-en.dict.dz``），不再模糊扫描文件夹。
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
from pathlib import Path
import struct
import threading
from typing import Protocol
import zlib

from backend.common.errors import ExternalServiceError
from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)


@dataclass(frozen=True)
class RawDictionaryEntry:
    """存储层从本地词典文件中读取出的原始词条实体（不含业务提炼逻辑）。"""

    #: 词典书名（来自 ``.ifo`` 的 ``bookname``）
    bookname: str
    #: 词典文件前缀（例如 ``en-en``）
    prefix: str
    #: 命中的原始标准词头（例如 ``conduct``）
    headword: str
    #: 词条原始 HTML 或纯文本正文
    raw_html: str


class OfflineDictionaryRepository(Protocol):
    """本地离线词典只读仓储协议（可多态扩展 StarDict / MDX / SQLite 实现）。"""

    def has_entry(self, term: str) -> bool:
        """快速判断离线词典中是否存在指定词条或词形还原索引。

        :param term: 待探测的英文单词或词组。
        :returns: 命中返回 ``True``，否则返回 ``False``。
        """
        ...

    def lookup_entries(self, term: str, *, max_entries: int = 3) -> list[RawDictionaryEntry]:
        """按词或词组随机读取匹配的原始词条实体列表。

        :param term: 待检索的英文单词或词组。
        :param max_entries: 返回的最大同形词条数（如名词/动词分词条）。
        :returns: 匹配的 :class:`RawDictionaryEntry` 列表；未命中返回空列表。
        """
        ...


@dataclass(frozen=True)
class _DictZipMeta:
    """``dictzip`` RFC 1952 随机访问块表元数据。"""

    #: 字典正文文件路径（``.dict.dz`` 或未压缩 ``.dict``）
    dict_path: Path
    #: 是否为 dictzip 压缩流
    is_compressed: bool
    #: 单个未压缩块长度（字节）
    chunk_length: int
    #: 各压缩块字节大小元组
    chunk_sizes: tuple[int, ...]
    #: 各压缩块在文件中的起始偏移元组
    chunk_offsets: tuple[int, ...]


def _resolve_stardict_ifo_file(file_path: Path) -> Path:
    """校验传入的具体词典文件路径并解析对应的 ``.ifo`` 描述文件。

    允许用户配置指向 ``.ifo``、``.dict.dz``、``.dict`` 或 ``.idx`` 具体文件，
    若传入的是文件夹或不存在的路径则严格抛出 ``ExternalServiceError``。

    :param file_path: 配置中指定的具体词典文件路径。
    :returns: 校验通过的 ``.ifo`` 文件绝对路径。
    :raises ExternalServiceError: 当路径不存在、指向目录而非具体文件或找不到伴生 ``.ifo`` 时抛出。
    """
    if not file_path.exists():
        raise ExternalServiceError(f"本地离线词典文件不存在: {file_path}")
    if file_path.is_dir():
        raise ExternalServiceError(
            f"本地离线词典配置必须精确到具体词典文件（如 .ifo 或 .dict.dz），不能是文件夹: {file_path}"
        )

    lower_name = file_path.name.lower()
    if lower_name.endswith(".ifo"):
        return file_path.resolve()

    for suffix in (".dict.dz", ".dict", ".idx", ".syn"):
        if lower_name.endswith(suffix):
            prefix = file_path.name[: -len(suffix)]
            candidate_ifo = file_path.parent / f"{prefix}.ifo"
            if candidate_ifo.is_file():
                return candidate_ifo.resolve()
            raise ExternalServiceError(f"离线词典缺少配套的 .ifo 描述文件: {candidate_ifo}")

    raise ExternalServiceError(
        f"不支持的离线词典文件扩展名（需为 .ifo 或 .dict.dz）: {file_path}"
    )


def _parse_dictzip_meta(dict_path: Path) -> _DictZipMeta:
    """解析 ``.dict.dz`` 的 RFC 1952 ``RA`` 随机访问扩展头或兼容未压缩 ``.dict``。

    :param dict_path: 字典正文文件路径。
    :returns: 随机访问块元数据对象。
    :raises ExternalServiceError: 当压缩头损坏或缺少 ``RA`` 分块表时抛出。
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


class StarDictDictionaryRepository:
    """面向单个具体 StarDict 词典文件的纯标准库随机读取仓储实现。

    采用原始 ``.idx`` / ``.syn`` 字节流 + 2 字节小写前缀桶 + ``array('I')`` 偏移索引，
    兼顾 ~40 MB 低内存占用与亚毫秒级查询延迟，天然跨平台（Windows / macOS / Linux）。
    """

    def __init__(self, dict_file: Path) -> None:
        """初始化单本 StarDict 离线词典仓储（延迟至首次查询时加载磁盘索引）。

        :param dict_file: 具体词典文件路径（如 ``F:\\dicts\\en-en\\en-en.ifo`` 或 ``en-en.dict.dz``）。
        """
        #: 配置传入的具体词典文件路径
        self._configured_file = dict_file
        #: 懒加载线程锁
        self._lock = threading.RLock()
        #: 是否已完成磁盘索引加载
        self._loaded = False
        #: 词典书名
        self._bookname = ""
        #: 词典文件前缀
        self._prefix = ""
        #: 偏移解包格式（32 位或 64 位）
        self._off_fmt = ">I"
        #: 偏移字段字节数
        self._off_size = 4
        #: 原始 ``.idx`` 字节流
        self._idx_bytes = b""
        #: 每条 idx 记录的起始位置数组（供 ``.syn`` 按序号定位）
        self._idx_record_starts = array("I")
        #: ``.idx`` 2 字节小写前缀桶
        self._idx_buckets: dict[bytes, array] = {}
        #: 原始 ``.syn`` 字节流
        self._syn_bytes = b""
        #: ``.syn`` 2 字节小写前缀桶
        self._syn_buckets: dict[bytes, array] = {}
        #: dictzip 随机访问元数据
        self._dz_meta: _DictZipMeta | None = None

    @staticmethod
    def _parse_ifo(ifo_path: Path) -> dict[str, str]:
        """读取 ``.ifo`` 描述文件键值表。

        :param ifo_path: ``.ifo`` 文件路径。
        :returns: 小写键名到值的映射字典。
        :raises ExternalServiceError: 读取失败时抛出。
        """
        try:
            content = ifo_path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise ExternalServiceError(f"读取离线词典 .ifo 失败: {ifo_path}") from exc
        meta: dict[str, str] = {}
        for line in content.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                meta[k.strip().lower()] = v.strip()
        return meta

    def _ensure_loaded(self) -> None:
        """校验具体词典文件并将 ``.idx`` / ``.syn`` 与 dictzip 块表加载至内存。"""
        if self._loaded:
            return
        with self._lock:
            if self._loaded:
                return

            ifo_path = _resolve_stardict_ifo_file(self._configured_file)
            dir_path = ifo_path.parent
            prefix = ifo_path.stem
            meta = self._parse_ifo(ifo_path)

            offset_64 = meta.get("idxoffsetbits") == "64"
            off_fmt = ">Q" if offset_64 else ">I"
            off_size = 8 if offset_64 else 4

            idx_path = dir_path / f"{prefix}.idx"
            syn_path = dir_path / f"{prefix}.syn"
            dz_path = dir_path / f"{prefix}.dict.dz"
            raw_dict_path = dir_path / f"{prefix}.dict"
            dict_path = dz_path if dz_path.exists() else raw_dict_path

            if not idx_path.is_file() or not dict_path.is_file():
                raise ExternalServiceError(
                    f"离线词典缺少配套的 .idx 或 .dict(.dz) 数据文件: {ifo_path}"
                )

            try:
                idx_bytes = idx_path.read_bytes()
            except OSError as exc:
                raise ExternalServiceError(f"读取离线词典索引失败: {idx_path}") from exc

            rec_starts = array("I")
            buckets: dict[bytes, array] = {}
            pos = 0
            total = len(idx_bytes)
            step_after_null = off_size + 4
            while pos < total:
                end = idx_bytes.find(0, pos)
                if end == -1 or end + 1 + step_after_null > total:
                    break
                w_prefix = idx_bytes[pos:end][:2].lower()
                bucket = buckets.get(w_prefix)
                if bucket is None:
                    bucket = array("I")
                    buckets[w_prefix] = bucket
                bucket.append(pos)
                rec_starts.append(pos)
                pos = end + 1 + step_after_null

            syn_bytes = b""
            syn_buckets: dict[bytes, array] = {}
            if syn_path.is_file():
                try:
                    syn_bytes = syn_path.read_bytes()
                except OSError as exc:
                    _LOGGER.warning("读取离线词典 .syn 索引失败，将跳过词形还原: %s (%s)", syn_path, exc)
                    syn_bytes = b""

                spos = 0
                stotal = len(syn_bytes)
                while spos < stotal:
                    send = syn_bytes.find(0, spos)
                    if send == -1 or send + 5 > stotal:
                        break
                    sprefix = syn_bytes[spos:send][:2].lower()
                    sbucket = syn_buckets.get(sprefix)
                    if sbucket is None:
                        sbucket = array("I")
                        syn_buckets[sprefix] = sbucket
                    sbucket.append(spos)
                    spos = send + 5

            dz_meta = _parse_dictzip_meta(dict_path)

            self._prefix = prefix
            self._bookname = meta.get("bookname", prefix)
            self._off_fmt = off_fmt
            self._off_size = off_size
            self._idx_bytes = idx_bytes
            self._idx_record_starts = rec_starts
            self._idx_buckets = buckets
            self._syn_bytes = syn_bytes
            self._syn_buckets = syn_buckets
            self._dz_meta = dz_meta
            self._loaded = True
            _LOGGER.info(
                "离线 StarDict 仓储加载就绪: file=%s, book=%s, words=%d, has_syn=%s",
                ifo_path.name,
                self._bookname,
                len(rec_starts),
                bool(syn_buckets),
            )

    def _find_idx_positions(self, term: str) -> list[int]:
        """查找精确匹配（大小写不敏感）的 ``.idx`` 记录起始偏移列表。

        :param term: 待检索的英文单词或短语。
        :returns: 命中的 ``.idx`` 记录起始偏移列表。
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

    def _read_dict_slice(self, offset: int, size: int) -> str:
        """按偏移和长度从 ``.dict.dz`` 或 ``.dict`` 随机读取词条原文。

        :param offset: 未压缩数据流中的字节偏移。
        :param size: 词条字节长度。
        :returns: 解码后的 UTF-8 词条正文。
        :raises ExternalServiceError: 读取或解压失败时抛出。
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

    def has_entry(self, term: str) -> bool:
        """快速判断离线词典中是否存在目标词条或词形还原索引。

        :param term: 待探测的英文词或短语。
        :returns: 命中返回 ``True``，否则返回 ``False``。
        """
        return bool(self._find_idx_positions(term))

    def lookup_entries(self, term: str, *, max_entries: int = 3) -> list[RawDictionaryEntry]:
        """查找并随机读取目标词条的全部匹配原始记录。

        :param term: 待检索的英文词或短语。
        :param max_entries: 最多返回的词条数上限。
        :returns: 匹配的 :class:`RawDictionaryEntry` 列表。
        """
        positions = self._find_idx_positions(term)
        results: list[RawDictionaryEntry] = []
        for pos in positions[:max_entries]:
            end = self._idx_bytes.index(0, pos)
            headword = self._idx_bytes[pos:end].decode("utf-8", "replace")
            offset = struct.unpack_from(self._off_fmt, self._idx_bytes, end + 1)[0]
            size = struct.unpack_from(">I", self._idx_bytes, end + 1 + self._off_size)[0]
            results.append(
                RawDictionaryEntry(
                    bookname=self._bookname,
                    prefix=self._prefix,
                    headword=headword,
                    raw_html=self._read_dict_slice(offset, size),
                )
            )
        return results
