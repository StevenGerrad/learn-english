"""语音合成服务 DTO 的单元测试。"""

from __future__ import annotations

import unittest

from backend.common.errors import ValidationError
from backend.speech.dto.speech_service_dto import SpeakParam


class TestSpeechServiceDto(unittest.TestCase):
    """验证 ``SpeakParam`` 的入参校验逻辑。"""

    def test_validate_accepts_valid_param(self) -> None:
        """测试合法语音合成参数通过校验。"""
        param = SpeakParam(text="We took immediate remedial action.", accent="uk", speed=1.2)
        param.validate()

    def test_validate_rejects_blank_text(self) -> None:
        """测试空白朗读文本抛出 ``ValidationError``。"""
        with self.assertRaises(ValidationError):
            SpeakParam(text="").validate()

    def test_validate_rejects_invalid_accent(self) -> None:
        """测试非法口音抛出 ``ValidationError``。"""
        with self.assertRaises(ValidationError):
            SpeakParam(text="remedy", accent="jp").validate()

    def test_validate_rejects_out_of_range_speed(self) -> None:
        """测试超出范围的语速抛出 ``ValidationError``。"""
        with self.assertRaises(ValidationError):
            SpeakParam(text="remedy", speed=0.2).validate()
        with self.assertRaises(ValidationError):
            SpeakParam(text="remedy", speed=2.5).validate()


if __name__ == "__main__":
    unittest.main()
