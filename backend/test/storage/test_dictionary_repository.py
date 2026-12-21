"""存储层：StarDict 离线词典仓储（``StarDictDictionaryRepository``）的单元测试。"""

from __future__ import annotations

from pathlib import Path
import struct
import tempfile
import unittest

from backend.common.errors import ExternalServiceError
from backend.storage.dictionary_repository import StarDictDictionaryRepository


def create_mini_stardict_ifo(root: Path, prefix: str = "en-en") -> Path:
    """在临时目录中构造一份最小可运行的标准 StarDict 词典夹具并返回 ``.ifo`` 具体文件路径。

    :param root: 临时根目录。
    :param prefix: 词典文件前缀名。
    :returns: ``.ifo`` 文件绝对路径。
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
    ifo_path = dict_dir / f"{prefix}.ifo"
    ifo_path.write_text(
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
    return ifo_path


class TestStarDictDictionaryRepository(unittest.TestCase):
    """验证具体词典文件校验、索引查询与 ``.syn`` 词形还原读取。"""

    def test_lookup_entries_accepts_exact_ifo_or_dict_file(self) -> None:
        """测试传入具体 ``.ifo`` 或 ``.dict`` 文件均可精确命中词头与 ``.syn`` 变形词。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            ifo_file = create_mini_stardict_ifo(Path(tmp_dir))
            dict_file = ifo_file.with_suffix(".dict")

            for exact_file in (ifo_file, dict_file):
                repo = StarDictDictionaryRepository(exact_file)
                self.assertTrue(repo.has_entry("conduct"))
                self.assertTrue(repo.has_entry("conducted"))
                self.assertFalse(repo.has_entry("nonexistentword"))

                entries = repo.lookup_entries("conducted")
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0].headword, "conduct")
                self.assertIn("Late Latin conductus", entries[0].raw_html)

    def test_repository_rejects_directory_path_and_missing_file(self) -> None:
        """测试配置传入文件夹而非具体词典文件或文件不存在时抛出 ``ExternalServiceError``。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            create_mini_stardict_ifo(Path(tmp_dir))
            dir_repo = StarDictDictionaryRepository(Path(tmp_dir))
            with self.assertRaises(ExternalServiceError):
                dir_repo.lookup_entries("conduct")

        missing_repo = StarDictDictionaryRepository(Path("Z:/missing/en-en.ifo"))
        with self.assertRaises(ExternalServiceError):
            missing_repo.lookup_entries("conduct")


if __name__ == "__main__":
    unittest.main()
