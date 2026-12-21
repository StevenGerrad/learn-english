"""词典检索服务层：多态渠道适配器（存储层离线优先 + 在线兜底）与多源并发聚合的单元测试。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from backend.common.config import GroundingSourceConfig
from backend.grounding.composite_grounding_service import CompositeGroundingService
from backend.grounding.dto.grounding_service_dto import (
    GroundingEvidence,
    GroundingQuery,
    SourceFailure,
)
from backend.grounding.providers import (
    MerriamWebsterChannel,
    WiktionaryChannel,
    _clean_merriam_webster_markup,
)
from backend.storage.dictionary_repository import StarDictDictionaryRepository
from backend.test.storage.test_dictionary_repository import create_mini_stardict_ifo


class TestGroundingProviders(unittest.IsolatedAsyncioTestCase):
    """验证离线仓储命中、同源在线兜底、韦氏标记清洗与词组分词并发聚合。"""

    async def test_wiktionary_channel_prefers_offline_repository_without_network(self) -> None:
        """测试注入离线词典仓储且命中具体文件词条时不触发任何在线网络请求。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ifo_file = create_mini_stardict_ifo(Path(tmp_dir))
            cfg = GroundingSourceConfig(
                id="wiktionary",
                name="Wiktionary",
                provider="wiktionary",
                offline_path_env="WIKTIONARY_OFFLINE_PATH",
                online_url="https://en.wiktionary.org/w/api.php",
            )
            channel = WiktionaryChannel(
                cfg,
                offline_repository=StarDictDictionaryRepository(ifo_file),
                timeout_seconds=3.0,
            )
            with patch.object(channel, "_lookup_online", new_callable=AsyncMock) as online_mock:
                ev, failures = await channel.lookup("conducted")
                self.assertIsNotNone(ev)
                assert ev is not None
                self.assertEqual(ev.transport, "offline")
                self.assertEqual(ev.headword, "conduct")
                self.assertIn("/ˈkɑndʌkt/", ev.pronunciations)
                self.assertIn("Late Latin conductus", ev.etymology)
                self.assertEqual(failures, [])
                online_mock.assert_not_awaited()

    async def test_wiktionary_channel_falls_back_online_and_reports_offline_failure(self) -> None:
        """测试离线词典文件路径失效时记录故障并自动降级同一词典的在线接口。"""
        cfg = GroundingSourceConfig(
            id="wiktionary",
            name="Wiktionary",
            provider="wiktionary",
            offline_path_env="WIKTIONARY_OFFLINE_PATH",
            online_url="https://en.wiktionary.org/w/api.php",
        )
        broken_repo = StarDictDictionaryRepository(Path("Z:/missing_offline_file/en-en.ifo"))
        channel = WiktionaryChannel(cfg, offline_repository=broken_repo, timeout_seconds=3.0)
        fake_online = GroundingEvidence(
            source_id="wiktionary",
            source_name="Wiktionary 在线",
            transport="online",
            headword="conduct",
            pronunciations=("/ˈkɑndʌkt/",),
            etymology="From Latin conduco.",
            definitions=("To lead or guide.",),
            raw_excerpt="conduct",
        )
        with patch.object(
            channel,
            "_lookup_online",
            new=AsyncMock(return_value=fake_online),
        ) as online_mock:
            ev, failures = await channel.lookup("conduct")
            self.assertEqual(ev, fake_online)
            self.assertEqual(len(failures), 1)
            self.assertEqual(failures[0].transport, "offline")
            online_mock.assert_awaited_once()

    async def test_merriam_webster_skips_when_key_missing_and_cleans_markup(self) -> None:
        """测试韦氏词典未配置密钥时静默跳过，并验证词源内联标记清洗规则。"""
        cfg = GroundingSourceConfig(
            id="merriam_webster",
            name="Merriam-Webster",
            provider="merriam_webster",
            online_url="https://www.dictionaryapi.com/api/v3/references/collegiate/json/{word}",
            api_key_name="MERRIAM_WEBSTER_API_KEY",
        )
        channel = MerriamWebsterChannel(cfg, api_key="", timeout_seconds=3.0)
        ev, failures = await channel.lookup("conduct")
        self.assertIsNone(ev)
        self.assertEqual(failures, [])

        cleaned = _clean_merriam_webster_markup(
            "Middle English, from Latin {it}conductus{/it}, from {et_link|conducere|conduce} {mat|conduce|}"
        )
        self.assertEqual(cleaned, "Middle English, from Latin conductus, from conducere conduce")

    async def test_composite_grounding_skips_sentences_and_aggregates_lexical(self) -> None:
        """测试聚合检索服务跳过无标点整句，对词汇并发汇总多源证据与故障。"""

        class _StubChannel:
            """用于并发聚合测试的桩渠道。"""

            def __init__(self, cid: str, ev: GroundingEvidence | None, err: SourceFailure | None) -> None:
                #: 渠道标识
                self._id = cid
                #: 预设返回证据
                self._ev = ev
                #: 预设返回故障
                self._err = err

            @property
            def source_id(self) -> str:
                """返回桩渠道标识。"""
                return self._id

            @property
            def source_name(self) -> str:
                """返回桩渠道名称。"""
                return self._id

            def has_offline_entry(self, term: str) -> bool:
                """桩渠道不命中离线索引。"""
                return False

            async def lookup(
                self,
                term: str,
                *,
                trace_id: str | None = None,
            ) -> tuple[GroundingEvidence | None, list[SourceFailure]]:
                """返回预设的证据与故障。"""
                return self._ev, ([self._err] if self._err else [])

        ev = GroundingEvidence(
            source_id="wiktionary",
            source_name="Wiktionary 离线",
            transport="offline",
            headword="conduct",
            pronunciations=("/ˈkɑndʌkt/",),
            etymology="Latin conduco",
            definitions=("To lead or direct.",),
            raw_excerpt="conduct",
        )
        err = SourceFailure(
            source_id="freedictionaryapi",
            source_name="FreeDictionaryAPI",
            transport="online",
            message="接口超时",
        )
        svc = CompositeGroundingService(
            [_StubChannel("wiktionary", ev, None), _StubChannel("freedictionaryapi", None, err)]
        )

        sent_res = await svc.gather(GroundingQuery(text="We need to conduct a review"))
        self.assertEqual(sent_res.scope, "sentence")
        self.assertEqual(sent_res.evidences, ())

        word_res = await svc.gather(GroundingQuery(text="conduct"))
        self.assertEqual(word_res.scope, "lexical")
        self.assertEqual(len(word_res.evidences), 1)
        self.assertEqual(len(word_res.failures), 1)

    async def test_composite_grounding_falls_back_to_phrase_content_words(self) -> None:
        """测试词组整条未命中时，自动剔除虚词并并发检索各核心实词合并为单次核验结果。"""
        queried_terms: list[str] = []

        class _WordOnlyChannel:
            """仅收录单个实词、不收录整组搭配的模拟渠道。"""

            @property
            def source_id(self) -> str:
                """返回渠道标识。"""
                return "wiktionary"

            @property
            def source_name(self) -> str:
                """返回渠道展示名。"""
                return "Wiktionary 离线"

            def has_offline_entry(self, term: str) -> bool:
                """仅单词命中。"""
                return term.lower() in {"firm", "grasp"}

            async def lookup(
                self,
                term: str,
                *,
                trace_id: str | None = None,
            ) -> tuple[GroundingEvidence | None, list[SourceFailure]]:
                """记录查询词，仅对核心实词返回证据。"""
                queried_terms.append(term.lower())
                if term.lower() in {"firm", "grasp"}:
                    return (
                        GroundingEvidence(
                            source_id="wiktionary",
                            source_name="Wiktionary 离线",
                            transport="offline",
                            headword=term.lower(),
                            pronunciations=(f"/{term.lower()}/",),
                            etymology=f"etymology of {term.lower()}",
                            definitions=(f"meaning of {term.lower()}",),
                            raw_excerpt=term.lower(),
                        ),
                        [],
                    )
                return None, []

        svc = CompositeGroundingService([_WordOnlyChannel()])
        res = await svc.gather(GroundingQuery(text="a firm grasp"))
        self.assertEqual(res.scope, "lexical")
        self.assertEqual(queried_terms[0], "a firm grasp")
        self.assertEqual({ev.headword for ev in res.evidences}, {"firm", "grasp"})
        self.assertEqual(res.failures, ())


if __name__ == "__main__":
    unittest.main()
