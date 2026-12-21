"""多态外部权威词典渠道适配器实现。

所有离线路径、线上地址与密钥引用名均来自业务配置文件（``grounding_sources.toml``），
绝不在代码中硬编码任何具体 URL、本地目录或明文密钥。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import re
from urllib.parse import quote

import httpx

from backend.common.config import AppConfig, GroundingSourceConfig
from backend.common.errors import ExternalServiceError
from backend.common.logging import get_logger
from backend.grounding.dto.grounding_service_dto import GroundingEvidence, SourceFailure
from backend.grounding.grounding_service import GroundingChannel
from backend.grounding.html_evidence_extractor import extract_evidence_from_html_entries
from backend.storage.dictionary_repository import (
    OfflineDictionaryRepository,
    StarDictDictionaryRepository,
)

_LOGGER = get_logger(__name__)

#: 遵守 Wikimedia API 规范的标准 User-Agent 请求头
_DEFAULT_USER_AGENT = "learn-english/0.1 (https://github.com/StevenGerrad/learn-english)"

#: 匹配 Wiktionary HTML 中 English 一级语言章节
_WIKT_ENGLISH_SECTION_RE = re.compile(
    r"(<h2[^>]*>.*?id=\"English\".*?)(?=<h2[^>]*>|\Z)",
    re.IGNORECASE | re.DOTALL,
)

#: 匹配韦氏词典词源标记中的链接与格式标签（如 ``{it}word{/it}``、``{et_link|lead|lead}``、``{mat|conduce|}``）
_MW_LINK_TAG_RE = re.compile(r"\{(?:et_link|a_link|d_link|sx|dxt|mat)\|([^|}]+)(?:\|[^}]*)?\}")
_MW_FORMAT_TAG_RE = re.compile(r"\{/?[a-z_]+\}")


def _clean_merriam_webster_markup(raw: str) -> str:
    """将韦氏词典 API 返回的词源内联标记清洗为自然英文文本。

    :param raw: 原始含 ``{it}`` / ``{et_link|...}`` 标记的文本。
    :returns: 清洗后的自然英文纯文本。
    """
    text = _MW_LINK_TAG_RE.sub(r"\1", raw)
    text = _MW_FORMAT_TAG_RE.sub("", text)
    return " ".join(text.split())


class WiktionaryChannel:
    """Wiktionary 双模渠道：优先存储层离线词典读取，异常或未命中时自动降级在线 API。"""

    def __init__(
        self,
        source_cfg: GroundingSourceConfig,
        *,
        offline_repository: OfflineDictionaryRepository | None = None,
        timeout_seconds: float,
    ) -> None:
        """初始化 Wiktionary 渠道适配器。

        :param source_cfg: 公开业务渠道配置对象。
        :param offline_repository: 可选存储层本地离线词典仓储实例。
        :param timeout_seconds: 在线兜底请求超时时间（秒）。
        """
        #: 渠道配置对象
        self._cfg = source_cfg
        #: 在线请求超时（秒）
        self._timeout = timeout_seconds
        #: 存储层离线词典仓储
        self._offline_repo = offline_repository

    @property
    def source_id(self) -> str:
        """返回渠道唯一标识。"""
        return self._cfg.id

    @property
    def source_name(self) -> str:
        """返回渠道展示名称。"""
        return self._cfg.name

    def has_offline_entry(self, term: str) -> bool:
        """快速探测本地离线词典仓储是否包含该词条。

        :param term: 待探测的英文词或短语。
        :returns: 命中返回 ``True``；未配置、未命中或读取异常时返回 ``False``。
        """
        if self._offline_repo is None:
            return False
        try:
            return self._offline_repo.has_entry(term)
        except Exception:
            return False

    async def _lookup_online(
        self,
        term: str,
        *,
        trace_id: str | None = None,
    ) -> GroundingEvidence | None:
        """通过配置的 Wiktionary MediaWiki API 在线查询英文词条。

        :param term: 已规范化的英文词或短语。
        :param trace_id: 链路追踪标识。
        :returns: 命中的结构化证据；页面不存在时返回 ``None``。
        :raises ExternalServiceError: 网络超时、HTTP 异常或响应体解析失败时抛出。
        """
        if not self._cfg.online_url:
            return None

        params = {
            "action": "parse",
            "page": term,
            "prop": "text",
            "format": "json",
            "formatversion": "2",
            "redirects": "1",
        }
        headers = {"User-Agent": _DEFAULT_USER_AGENT}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:
                resp = await client.get(self._cfg.online_url, params=params)
                if resp.status_code != 200:
                    raise ExternalServiceError(
                        f"{self._cfg.name} 在线接口返回 HTTP {resp.status_code}"
                    )
                data = resp.json()
        except ExternalServiceError:
            raise
        except httpx.TimeoutException as exc:
            raise ExternalServiceError(f"{self._cfg.name} 在线接口超时（>{self._timeout:.0f}s）") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ExternalServiceError(f"{self._cfg.name} 在线接口请求失败: {exc}") from exc

        error_obj = data.get("error")
        if isinstance(error_obj, dict):
            code = str(error_obj.get("code", ""))
            # 页面不存在属于正常未命中，不视为服务故障
            if code in {"missingtitle", "invalidtitle"}:
                return None
            raise ExternalServiceError(
                f"{self._cfg.name} 在线接口返回业务错误: {error_obj.get('info', code)}"
            )

        parse_obj = data.get("parse")
        if not isinstance(parse_obj, dict):
            return None

        title = str(parse_obj.get("title", term))
        raw_html = str(parse_obj.get("text", ""))
        if not raw_html:
            return None

        # 仅保留 English 语言章节，避免混入法语/德语等同名异源词条
        eng_match = _WIKT_ENGLISH_SECTION_RE.search(raw_html)
        english_html = eng_match.group(1) if eng_match else raw_html
        return extract_evidence_from_html_entries(
            source_id=self._cfg.id,
            source_name=f"{self._cfg.name} 在线",
            transport="online",
            entries=[(title, english_html)],
        )

    async def lookup(
        self,
        term: str,
        *,
        trace_id: str | None = None,
    ) -> tuple[GroundingEvidence | None, list[SourceFailure]]:
        """执行「本地存储层离线优先 → 异常/未命中时在线兜底」检索策略。

        :param term: 已规范化的英文词或短语。
        :param trace_id: 链路追踪标识。
        :returns: ``(命中的权威证据或 None, 过程中产生的渠道故障列表)``。
        """
        failures: list[SourceFailure] = []

        # 1. 同一词典优先通过存储层读取本地离线词典具体文件（亚毫秒级）
        if self._offline_repo is not None:
            try:
                raw_entries = await asyncio.to_thread(self._offline_repo.lookup_entries, term)
                if raw_entries:
                    prefix = raw_entries[0].prefix
                    return (
                        extract_evidence_from_html_entries(
                            source_id=self._cfg.id,
                            source_name=f"{self._cfg.name} 离线({prefix})",
                            transport="offline",
                            entries=[(e.headword, e.raw_html) for e in raw_entries],
                        ),
                        failures,
                    )
            except ExternalServiceError as exc:
                _LOGGER.warning(
                    "离线词典读取失败，准备降级在线兜底: source=%s, trace=%s, err=%s",
                    self._cfg.id,
                    trace_id,
                    exc,
                )
                failures.append(
                    SourceFailure(
                        source_id=self._cfg.id,
                        source_name=self._cfg.name,
                        transport="offline",
                        message=str(exc),
                    )
                )

        # 2. 本地未配置、不可解析或未命中新词时，回退至同一词典的在线接口
        if self._cfg.online_url:
            try:
                online_hit = await self._lookup_online(term, trace_id=trace_id)
                return online_hit, failures
            except ExternalServiceError as exc:
                _LOGGER.warning(
                    "在线兜底词典查询失败: source=%s, trace=%s, err=%s",
                    self._cfg.id,
                    trace_id,
                    exc,
                )
                failures.append(
                    SourceFailure(
                        source_id=self._cfg.id,
                        source_name=self._cfg.name,
                        transport="online",
                        message=str(exc),
                    )
                )

        return None, failures


class MerriamWebsterChannel:
    """Merriam-Webster（韦氏权威词典）纯在线渠道适配器，密钥从 ``.env`` 注入。"""

    def __init__(
        self,
        source_cfg: GroundingSourceConfig,
        *,
        api_key: str,
        timeout_seconds: float,
    ) -> None:
        """初始化韦氏词典在线适配器。

        :param source_cfg: 业务渠道配置对象。
        :param api_key: 从 ``.env`` 解析得到的韦氏 API Key（为空时自动跳过调用）。
        :param timeout_seconds: 单次请求超时时间（秒）。
        """
        #: 渠道配置对象
        self._cfg = source_cfg
        #: 韦氏 API 密钥
        self._api_key = api_key.strip()
        #: 请求超时时间（秒）
        self._timeout = timeout_seconds

    @property
    def source_id(self) -> str:
        """返回渠道唯一标识。"""
        return self._cfg.id

    @property
    def source_name(self) -> str:
        """返回渠道展示名称。"""
        return self._cfg.name

    def has_offline_entry(self, term: str) -> bool:
        """纯在线渠道无本地离线索引，恒返回 ``False``。"""
        return False

    async def lookup(
        self,
        term: str,
        *,
        trace_id: str | None = None,
    ) -> tuple[GroundingEvidence | None, list[SourceFailure]]:
        """调用韦氏 Collegiate Dictionary v3 接口提取权威词源、音标与核心释义。

        :param term: 已规范化的英文词或短语。
        :param trace_id: 链路追踪标识。
        :returns: ``(命中的证据或 None, 渠道故障列表)``。
        """
        if not self._cfg.online_url:
            return None, []
        if self._cfg.api_key_name and not self._api_key:
            _LOGGER.debug(
                "未配置 %s，跳过 %s 在线核验",
                self._cfg.api_key_name,
                self._cfg.name,
            )
            return None, []

        url = self._cfg.online_url.format(word=quote(term.lower(), safe=""))
        headers = {"User-Agent": _DEFAULT_USER_AGENT}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:
                resp = await client.get(url, params={"key": self._api_key})
                if resp.status_code != 200:
                    raise ExternalServiceError(
                        f"{self._cfg.name} 返回 HTTP {resp.status_code}"
                    )
                try:
                    payload = resp.json()
                except ValueError as exc:
                    # 韦氏在 Key 无效时经常返回 HTTP 200 + 纯文本错误提示
                    body_snippet = resp.text.strip()[:120]
                    raise ExternalServiceError(
                        f"{self._cfg.name} 密钥或响应无效: {body_snippet}"
                    ) from exc
        except ExternalServiceError as exc:
            _LOGGER.warning("韦氏词典查询失败: trace=%s, err=%s", trace_id, exc)
            return None, [
                SourceFailure(
                    source_id=self._cfg.id,
                    source_name=self._cfg.name,
                    transport="online",
                    message=str(exc),
                )
            ]
        except httpx.TimeoutException:
            msg = f"{self._cfg.name} 接口超时（>{self._timeout:.0f}s）"
            _LOGGER.warning("%s: trace=%s", msg, trace_id)
            return None, [
                SourceFailure(
                    source_id=self._cfg.id,
                    source_name=self._cfg.name,
                    transport="online",
                    message=msg,
                )
            ]
        except httpx.HTTPError as exc:
            msg = f"{self._cfg.name} 网络请求失败: {exc}"
            _LOGGER.warning("%s: trace=%s", msg, trace_id)
            return None, [
                SourceFailure(
                    source_id=self._cfg.id,
                    source_name=self._cfg.name,
                    transport="online",
                    message=msg,
                )
            ]

        if not isinstance(payload, list):
            return None, []

        # 过滤仅保留词条字典，并将精确词头匹配（如 conduct:1 / conduct:2）排在短语词条（conduct oneself）之前
        dict_entries = [item for item in payload if isinstance(item, dict)]
        if not dict_entries:
            return None, []

        term_lower = term.lower()

        def _mw_entry_rank(item: dict[str, object]) -> int:
            meta = item.get("meta")
            raw_id = str(meta.get("id", "")) if isinstance(meta, dict) else ""
            base_id = raw_id.split(":", 1)[0].lower()
            return 0 if base_id == term_lower else 1

        dict_entries.sort(key=_mw_entry_rank)

        headword = ""
        pronunciations: list[str] = []
        etymologies: list[str] = []
        definitions: list[str] = []

        for entry in dict_entries[:3]:
            hwi = entry.get("hwi", {})
            if isinstance(hwi, dict):
                hw = str(hwi.get("hw", "")).replace("*", "")
                if hw and not headword:
                    headword = hw
                for pr in hwi.get("prs", []) or []:
                    if isinstance(pr, dict) and pr.get("mw"):
                        mw_pr = f"/{pr['mw']}/"
                        if mw_pr not in pronunciations:
                            pronunciations.append(mw_pr)

            for et_item in entry.get("et", []) or []:
                if (
                    isinstance(et_item, list)
                    and len(et_item) >= 2
                    and et_item[0] == "text"
                    and isinstance(et_item[1], str)
                ):
                    cleaned_et = _clean_merriam_webster_markup(et_item[1])
                    if cleaned_et and cleaned_et not in etymologies:
                        etymologies.append(cleaned_et)

            fl = str(entry.get("fl", "")).strip()
            for shortdef in entry.get("shortdef", []) or []:
                if isinstance(shortdef, str) and shortdef.strip():
                    formatted = f"({fl}) {shortdef.strip()}" if fl else shortdef.strip()
                    if formatted not in definitions and len(definitions) < 8:
                        definitions.append(formatted)

        resolved_headword = headword or term
        etymology_text = " | ".join(etymologies[:2])[:500]
        excerpt_parts: list[str] = [f"[{resolved_headword}]"]
        if pronunciations:
            excerpt_parts.append("Pronunciation: " + ", ".join(pronunciations[:4]))
        if etymology_text:
            excerpt_parts.append("Etymology: " + etymology_text)
        if definitions:
            excerpt_parts.append("Definitions: " + "; ".join(definitions[:6]))

        return (
            GroundingEvidence(
                source_id=self._cfg.id,
                source_name=f"{self._cfg.name} 在线",
                transport="online",
                headword=resolved_headword,
                pronunciations=tuple(pronunciations[:4]),
                etymology=etymology_text,
                definitions=tuple(definitions[:6]),
                raw_excerpt="\n".join(excerpt_parts)[:1400],
            ),
            [],
        )


class FreeDictionaryApiChannel:
    """FreeDictionaryAPI 纯在线免密钥渠道适配器，用于补充 RP/US IPA 与结构化义项。"""

    def __init__(
        self,
        source_cfg: GroundingSourceConfig,
        *,
        timeout_seconds: float,
    ) -> None:
        """初始化 FreeDictionaryAPI 渠道适配器。

        :param source_cfg: 业务渠道配置对象。
        :param timeout_seconds: 单次请求超时时间（秒）。
        """
        #: 渠道配置对象
        self._cfg = source_cfg
        #: 请求超时时间（秒）
        self._timeout = timeout_seconds

    @property
    def source_id(self) -> str:
        """返回渠道唯一标识。"""
        return self._cfg.id

    @property
    def source_name(self) -> str:
        """返回渠道展示名称。"""
        return self._cfg.name

    def has_offline_entry(self, term: str) -> bool:
        """纯在线渠道无本地离线索引，恒返回 ``False``。"""
        return False

    async def lookup(
        self,
        term: str,
        *,
        trace_id: str | None = None,
    ) -> tuple[GroundingEvidence | None, list[SourceFailure]]:
        """调用配置的 FreeDictionaryAPI 线上地址拉取结构化音标与释义。

        :param term: 已规范化的英文词或短语。
        :param trace_id: 链路追踪标识。
        :returns: ``(命中的证据或 None, 渠道故障列表)``。
        """
        if not self._cfg.online_url:
            return None, []

        url = self._cfg.online_url.format(word=quote(term.lower(), safe=""))
        headers = {"User-Agent": _DEFAULT_USER_AGENT}
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                follow_redirects=True,
                headers=headers,
            ) as client:
                resp = await client.get(url)
                if resp.status_code == 404:
                    return None, []
                if resp.status_code != 200:
                    raise ExternalServiceError(
                        f"{self._cfg.name} 返回 HTTP {resp.status_code}"
                    )
                payload = resp.json()
        except ExternalServiceError as exc:
            _LOGGER.warning("FreeDictionaryAPI 查询失败: trace=%s, err=%s", trace_id, exc)
            return None, [
                SourceFailure(
                    source_id=self._cfg.id,
                    source_name=self._cfg.name,
                    transport="online",
                    message=str(exc),
                )
            ]
        except httpx.TimeoutException:
            msg = f"{self._cfg.name} 接口超时（>{self._timeout:.0f}s）"
            _LOGGER.warning("%s: trace=%s", msg, trace_id)
            return None, [
                SourceFailure(
                    source_id=self._cfg.id,
                    source_name=self._cfg.name,
                    transport="online",
                    message=msg,
                )
            ]
        except (httpx.HTTPError, ValueError) as exc:
            msg = f"{self._cfg.name} 请求或解析失败: {exc}"
            _LOGGER.warning("%s: trace=%s", msg, trace_id)
            return None, [
                SourceFailure(
                    source_id=self._cfg.id,
                    source_name=self._cfg.name,
                    transport="online",
                    message=msg,
                )
            ]

        if not isinstance(payload, dict):
            return None, []

        entries = payload.get("entries")
        if not isinstance(entries, list) or not entries:
            return None, []

        headword = str(payload.get("word", term))
        pronunciations: list[str] = []
        definitions: list[str] = []
        for entry in entries[:4]:
            if not isinstance(entry, dict):
                continue
            pos = str(entry.get("partOfSpeech", "")).strip()
            for pr in entry.get("pronunciations", []) or []:
                if isinstance(pr, dict) and pr.get("text"):
                    tags = ",".join(pr.get("tags", []) or [])
                    label = f"{pr['text']} ({tags})" if tags else str(pr["text"])
                    if label not in pronunciations and len(pronunciations) < 6:
                        pronunciations.append(label)
            for sense in entry.get("senses", []) or []:
                if isinstance(sense, dict) and sense.get("definition"):
                    text_def = str(sense["definition"]).strip()
                    formatted = f"({pos}) {text_def}" if pos else text_def
                    if formatted not in definitions and len(definitions) < 8:
                        definitions.append(formatted)

        if not pronunciations and not definitions:
            return None, []

        excerpt_lines = [f"[{headword}]"]
        if pronunciations:
            excerpt_lines.append("Pronunciation: " + "; ".join(pronunciations))
        if definitions:
            excerpt_lines.append("Definitions: " + "; ".join(definitions[:6]))

        return (
            GroundingEvidence(
                source_id=self._cfg.id,
                source_name=f"{self._cfg.name} 在线",
                transport="online",
                headword=headword,
                pronunciations=tuple(pronunciations),
                etymology="",
                definitions=tuple(definitions[:6]),
                raw_excerpt="\n".join(excerpt_lines)[:1200],
            ),
            [],
        )


def build_grounding_channels(config: AppConfig) -> list[GroundingChannel]:
    """完全根据业务配置 ``config.grounding_sources`` 动态装配多态词典渠道实例。

    :param config: 应用全局配置对象（包含工程配置、业务数据源配置与 ``.env`` 密钥）。
    :returns: 已启用的 :class:`GroundingChannel` 实例列表。
    """
    channels: list[GroundingChannel] = []
    timeout = config.grounding.timeout_seconds

    for src in config.grounding_sources:
        if not src.enabled:
            continue

        if src.provider == "wiktionary":
            offline_repo: OfflineDictionaryRepository | None = None
            raw_offline_path = (
                config.get_secret(src.offline_path_env) if src.offline_path_env else ""
            )
            if raw_offline_path:
                resolved_file = Path(raw_offline_path)
                if not resolved_file.is_absolute():
                    resolved_file = config.project_root / resolved_file
                offline_repo = StarDictDictionaryRepository(resolved_file)
            channels.append(
                WiktionaryChannel(
                    src,
                    offline_repository=offline_repo,
                    timeout_seconds=timeout,
                )
            )
        elif src.provider == "merriam_webster":
            api_key = config.get_secret(src.api_key_name) if src.api_key_name else ""
            channels.append(
                MerriamWebsterChannel(
                    src,
                    api_key=api_key,
                    timeout_seconds=timeout,
                )
            )
        elif src.provider == "freedictionaryapi":
            channels.append(
                FreeDictionaryApiChannel(
                    src,
                    timeout_seconds=timeout,
                )
            )
        else:
            _LOGGER.warning("跳过未知的外部词典渠道类型: id=%s, provider=%s", src.id, src.provider)

    return channels
