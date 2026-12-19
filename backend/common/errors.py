"""项目统一异常定义模块。

所有自定义异常均继承自 :class:`LearnEnglishError`，便于接入层按异常类型
映射为统一的错误响应或用户提示。
"""

from __future__ import annotations


class LearnEnglishError(Exception):
    """learn-english 项目基础异常类。"""


class ConfigError(LearnEnglishError):
    """配置文件或密钥文件加载、校验失败时抛出的异常。"""


class ValidationError(LearnEnglishError):
    """服务入参校验不通过时抛出的异常。"""


class ExternalServiceError(LearnEnglishError):
    """外部能力（如大模型 API 或语音合成引擎）调用失败时抛出的异常。"""


class SpeechTimeoutError(ExternalServiceError):
    """语音合成等待超时时抛出的异常。"""
