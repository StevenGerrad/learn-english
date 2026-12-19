"""划词解析服务 DTO 的单元测试。"""

from __future__ import annotations

import unittest

from backend.common.errors import ValidationError
from backend.lookup.dto.lookup_service_dto import LookupParam


class TestLookupServiceDto(unittest.TestCase):
    """验证 ``LookupParam`` 的入参校验逻辑。"""

    def test_validate_accepts_valid_param(self) -> None:
        """测试合法划词参数通过校验。"""
        param = LookupParam(text="remedial", context_sentence="remedial action", accent="us")
        param.validate()

    def test_validate_rejects_blank_text(self) -> None:
        """测试空白文本抛出 ``ValidationError``。"""
        with self.assertRaises(ValidationError):
            LookupParam(text="   ").validate()

    def test_validate_rejects_invalid_accent(self) -> None:
        """测试非法口音参数抛出 ``ValidationError``。"""
        with self.assertRaises(ValidationError):
            LookupParam(text="remedial", accent="fr").validate()


if __name__ == "__main__":
    unittest.main()
