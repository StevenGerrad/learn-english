"""全局日志与链路追踪标识（trace_id）管理模块。

通过 ``contextvars`` 在同步与异步调用链中传递 ``trace_id``，保证交互层、
服务层与外部适配层的日志能够关联到同一次用户划词或朗读请求。
"""

from __future__ import annotations

import contextvars
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import uuid

#: 当前上下文中的链路追踪标识，未设置时默认为短横线占位
_TRACE_ID_VAR: contextvars.ContextVar[str] = contextvars.ContextVar(
    "learn_english_trace_id",
    default="-",
)

#: 默认日志输出格式，包含时间、级别、trace_id 与模块名
_DEFAULT_LOG_FORMAT = "%(asctime)s [%(levelname)s] [trace=%(trace_id)s] %(name)s: %(message)s"


class TraceIdFilter(logging.Filter):
    """为每条日志记录注入当前上下文的 ``trace_id`` 字段。"""

    def filter(self, record: logging.LogRecord) -> bool:
        """向日志记录写入 ``trace_id`` 属性。

        :param record: 待处理的日志记录对象。
        :returns: 始终返回 ``True``，表示放行该条日志。
        """
        # 仅在未显式指定时读取上下文变量，避免覆盖外部传入的字段
        if not hasattr(record, "trace_id"):
            record.trace_id = get_trace_id()
        return True


def new_trace_id() -> str:
    """生成一个新的短格式链路追踪标识。

    :returns: 12 位十六进制字符串形式的 ``trace_id``。
    """
    return uuid.uuid4().hex[:12]


def get_trace_id() -> str:
    """获取当前上下文的链路追踪标识。

    :returns: 当前 ``trace_id``；若尚未设置则返回 ``"-"``。
    """
    return _TRACE_ID_VAR.get()


def set_trace_id(trace_id: str | None = None) -> tuple[str, contextvars.Token[str]]:
    """设置当前上下文的链路追踪标识并返回恢复令牌。

    :param trace_id: 外部指定的链路标识；为 ``None`` 或空白时自动生成新标识。
    :returns: 由实际生效的 ``trace_id`` 与 ``ContextVar`` 令牌组成的二元组。
    """
    resolved = trace_id.strip() if trace_id and trace_id.strip() else new_trace_id()
    token = _TRACE_ID_VAR.set(resolved)
    return resolved, token


def reset_trace_id(token: contextvars.Token[str]) -> None:
    """根据令牌恢复上下文中先前的链路追踪标识。

    :param token: 由 :func:`set_trace_id` 返回的恢复令牌。
    """
    _TRACE_ID_VAR.reset(token)


def setup_logging(level: str = "INFO", *, log_file: Path | None = None) -> None:
    """初始化根日志记录器的格式、级别、文件轮转处理器与链路追踪过滤器。

    在 ``pythonw.exe`` 无控制台模式下 ``sys.stderr`` 为 ``None``，此时跳过标准流
    处理器，避免写入无效流并依赖 ``log_file`` 保留运行日志。

    :param level: 日志级别名称，例如 ``"DEBUG"``、``"INFO"``、``"WARNING"``。
    :param log_file: 可选日志文件路径；指定时自动创建父目录并挂载轮转文件处理器。
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    formatter = logging.Formatter(_DEFAULT_LOG_FORMAT)

    # 仅在存在有效 stderr 时挂载终端输出处理器
    if sys.stderr is not None and not any(
        type(handler) is logging.StreamHandler for handler in root_logger.handlers
    ):
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)

    if log_file is not None:
        resolved_log = str(log_file.resolve())
        already_attached = any(
            isinstance(handler, RotatingFileHandler)
            and getattr(handler, "baseFilename", None) == resolved_log
            for handler in root_logger.handlers
        )
        if not already_attached:
            log_file.parent.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                resolved_log,
                maxBytes=2 * 1024 * 1024,
                backupCount=3,
                encoding="utf-8",
            )
            file_handler.setFormatter(formatter)
            root_logger.addHandler(file_handler)

    for handler in root_logger.handlers:
        if not any(isinstance(flt, TraceIdFilter) for flt in handler.filters):
            handler.addFilter(TraceIdFilter())


def get_logger(name: str) -> logging.Logger:
    """获取带有 ``TraceIdFilter`` 的模块级日志记录器。

    :param name: 日志记录器名称，通常传入 ``__name__``。
    :returns: 配置好链路追踪过滤器的 :class:`logging.Logger` 实例。
    """
    logger = logging.getLogger(name)
    if not any(isinstance(flt, TraceIdFilter) for flt in logger.filters):
        logger.addFilter(TraceIdFilter())
    return logger
