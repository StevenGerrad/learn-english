"""StarDict 离线词典读取器与多态词典渠道（离线优先 + 在线兜底）的单元测试。"""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from backend.common.config import GroundingSourceConfig
from backend.common.errors import ExternalServiceError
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
from backend.grounding.stardict_reader import StarDictDirectoryReader


def _create_mini_stardict(root: Path, prefix: str = "en-en") -> Path:
    """在临时目录中构造一份最小可运行的标准 StarDict 词典夹具（含 ``.ifo`` / ``.idx`` / ``.syn`` / ``.dict``）。

    :param root: 临时根目录。
    :param prefix: 词典文件前缀名。
    :returns: 词典子目录路径。
    """
    dict_dir = root / prefix
    dict_dir.mkdir(parents=True, exist_ok=True)

    entry_html = (
        "<div><b>Noun</b> IPA: /ˈkɑndʌkt/ (verb) /kənˈdʌkt/</div>"
        "<p>The act or method of controlling or directing people or tasks.</p>"
        "<h3>Etymology</h3>"
        "<p>From Late Latin conductus, from Latin conduco (bring together). Doublet of conduit.</p>"
    ).encode("utf-8")

    (dict_dir / f"{prefix}.dict").write_bytes(entry_html)
    idx_data = b"conduct\x00" + struct.pack(">II", 0, len(entry_html))
    (dict_dir / f"{prefix}.idx").write_bytes(idx_data)
    syn_data = b"conducted\x00" + struct.pack(">I", 0)
    (dict_dir / f"{prefix}.syn").write_bytes(syn_data)
    (dict_dir / f"{prefix}.ifo").write_text(
        (
            "StarDict's dict ifo file\n"
            "version=3.0.0\n"
            "bookname=Wiktionary English-English\n"
            "wordcount=1\n"
            "synwordcount=1\n"
            f"idxfilesize={len(idx_data)}\n"
            "idxoffsetbits=32\n"
            "sametypesequence=h\n"
        ),
        encoding="utf-8",
    )
    return dict_dir


class TestStarDictAndProviders(unittest.IsolatedAsyncioTestCase):
    """验证离线 StarDict 解析、同源降级在线、韦氏清洗及多渠道并发聚合。"""

    def test_stardict_reader_extracts_ipa_etymology_and_syn_lemma(self) -> None:
        """测试 StarDict 读取器可准确解析词头、词形还原（``.syn``）、音标与词源。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            _create_mini_stardict(Path(tmp_dir))
            reader = StarDictDirectoryReader(
                Path(tmp_dir),
                source_id="wiktionary",
                source_name="Wiktionary",
            )
            self.assertTrue(reader.has_entry("conduct"))
            self.assertTrue(reader.has_entry("conducted"))
            self.assertFalse(reader.has_entry("nonexistentword"))

            ev = reader.lookup("conducted")
            self.assertIsNotNone(ev)
            assert ev is not None
            self.assertEqual(ev.transport, "offline")
            self.assertEqual(ev.headword, "conduct")
            self.assertIn("/ˈkɑndʌkt/", ev.pronunciations)
            self.assertIn("Late Latin conductus", ev.etymology)
            self.assertIn("conduit", ev.etymology)

    def test_stardict_reader_raises_on_missing_directory(self) -> None:
        """测试离线目录不存在时抛出 ``ExternalServiceError`` 以便上层记录并降级。"""
        reader = StarDictDirectoryReader(
            Path("F:/nonexistent_dict_dir_xyz_999"),
            source_id="wiktionary",
            source_name="Wiktionary",
        )
        with self.assertRaises(ExternalServiceError):
            reader.lookup("conduct")

    async def test_wiktionary_channel_prefers_offline_without_network(self) -> None:
        """测试同一词典命中本地离线词表时不触发任何在线网络请求。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            _create_mini_stardict(Path(tmp_dir))
            cfg = GroundingSourceConfig(
                id="wiktionary",
                name="Wiktionary",
                provider="wiktionary",
                offline_path=tmp_dir,
                online_url="https://en.wiktionary.org/w/api.php",
            )
            channel = WiktionaryChannel(cfg, project_root=Path(tmp_dir), timeout_seconds=3.0)
            with patch.object(channel, "_lookup_online", new_callable=AsyncMock) as online_mock:
                ev, failures = await channel.lookup("conduct")
                self.assertIsNotNone(ev)
                self.assertEqual(failures, [])
                online_mock.assert_not_awaited()

    async def test_wiktionary_channel_falls_back_online_and_reports_offline_failure(self) -> None:
        """测试本地离线目录损坏/缺失时记录故障并自动降级同一词典的在线接口。"""
        cfg = GroundingSourceConfig(
            id="wiktionary",
            name="Wiktionary",
            provider="wiktionary",
            offline_path="Z:/missing_offline_dicts_path",
            online_url="https://en.wiktionary.org/w/api.php",
        )
        channel = WiktionaryChannel(cfg, project_root=Path("."), timeout_seconds=3.0)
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

        # 整句跳过
        sent_res = await svc.gather(GroundingQuery(text="We need to conduct a review"))
        self.assertEqual(sent_res.scope, "sentence")
        self.assertEqual(sent_res.evidences, ())

        # 单词并发聚合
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
