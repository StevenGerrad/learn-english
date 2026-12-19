"""全局日志与链路追踪标识（trace_id）管理模块。

通过 ``contextvars`` 在同步与异步调用链中传递 ``trace_id``，并提供按天命名的
``{prefix}.{YYYY-MM-DD}.log`` 文件处理器与懒触发 30 天留存清理机制，
保证交互层、服务层与大模型完整输出都能按天留痕且不无限膨胀。
"""

from __future__ import annotations

from collections.abc import Callable
import contextvars
from datetime import datetime
import logging
from pathlib import Path
import re
import sys
from typing import TextIO
import uuid

#: 当前上下文中的链路追踪标识，未设置时默认为短横线占位
_TRACE_ID_VAR: contextvars.ContextVar[str] = contextvars.ContextVar(
    "learn_english_trace_id",
    default="-",
)

#: 默认日志输出格式，包含时间、级别、trace_id 与模块名
_DEFAULT_LOG_FORMAT = "%(asctime)s [%(levelname)s] [trace=%(trace_id)s] %(name)s: %(message)s"

#: 同类型按天日志文件默认最大保留天数
DEFAULT_LOG_RETENTION_DAYS = 30

#: 需要压低日志级别的第三方网络库（防止含 API Key 的完整请求 URL 明文落盘）
_QUIET_THIRD_PARTY_LOGGERS: tuple[str, ...] = ("httpx", "httpcore")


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


class DailyRetentionFileHandler(logging.Handler):
    """按自然日分文件写入（``{prefix}.{YYYY-MM-DD}.log``）并懒触发 30 天留存清理的日志处理器。

    设计要点：
    - 每日首次写入或跨天切换新文件时才扫描同前缀的历史日志文件；
    - 当同前缀日志总数超过 ``max_files``（默认 30）时，按日期从早到晚自动删除超出部分；
    - 最终扩展名始终保持 ``.log``，方便编辑器与系统日志工具直接打开。
    """

    def __init__(
        self,
        log_dir: Path,
        *,
        prefix: str = "learn-english",
        max_files: int = DEFAULT_LOG_RETENTION_DAYS,
        encoding: str = "utf-8",
        date_provider: Callable[[], str] | None = None,
    ) -> None:
        """初始化按天留存日志处理器。

        :param log_dir: 日志存放目录。
        :param prefix: 日志文件前缀（不含日期与扩展名）。
        :param max_files: 同前缀最多保留的按天日志文件数量（默认 30）。
        :param encoding: 文件编码（默认 ``utf-8``）。
        :param date_provider: 可选日期字符串提供函数（默认返回本地 ``YYYY-MM-DD``，便于测试注入）。
        """
        super().__init__()
        #: 日志目录绝对路径
        self.log_dir = log_dir.resolve()
        #: 同类型日志文件前缀
        self.prefix = prefix
        #: 最大保留文件数量
        self.max_files = max(1, max_files)
        #: 文件写入编码
        self.encoding = encoding
        #: 当前日期字符串提供器
        self._date_provider: Callable[[], str] = date_provider or (
            lambda: datetime.now().strftime("%Y-%m-%d")
        )
        #: 匹配同前缀按天日志的严格正则（如 ``learn-english.2026-12-20.log``）
        self._dated_pattern = re.compile(
            rf"^{re.escape(self.prefix)}\.(\d{{4}}-\d{{2}}-\d{{2}})\.log$"
        )
        #: 当前已打开日志对应的日期字符串
        self._current_date: str | None = None
        #: 当前活跃文件流句柄
        self._stream: TextIO | None = None
        #: 当前活跃日志绝对路径（兼容标准 FileHandler 属性约定）
        self.baseFilename: str = str((self.log_dir / f"{self.prefix}.log").resolve())

    def _prune_old_files(self) -> None:
        """扫描同前缀按天日志文件，超过 ``max_files`` 时删除最早的日志。"""
        if not self.log_dir.exists():
            return
        dated_files: list[tuple[str, Path]] = []
        for entry in self.log_dir.iterdir():
            if not entry.is_file():
                continue
            match = self._dated_pattern.match(entry.name)
            if match:
                dated_files.append((match.group(1), entry))

        if len(dated_files) <= self.max_files:
            return

        # YYYY-MM-DD 按字典序即时间先后序，优先删除最早的历史文件
        dated_files.sort(key=lambda item: item[0])
        excess_count = len(dated_files) - self.max_files
        for _date_str, old_path in dated_files[:excess_count]:
            try:
                old_path.unlink(missing_ok=True)
            except OSError:
                # 若旧文件被外部编辑器短暂占用，跳过等待下次懒清理
                pass

    def _ensure_stream_for_today(self) -> TextIO:
        """确保文件句柄指向当天的日志文件；跨天或首次建档时懒触发历史清理。

        :returns: 指向当天 ``{prefix}.{YYYY-MM-DD}.log`` 的可写文本流。
        """
        today = self._date_provider()
        if self._stream is not None and self._current_date == today:
            return self._stream

        if self._stream is not None:
            try:
                self._stream.close()
            except OSError:
                pass
            self._stream = None

        self.log_dir.mkdir(parents=True, exist_ok=True)
        target_path = (self.log_dir / f"{self.prefix}.{today}.log").resolve()
        self._stream = target_path.open("a", encoding=self.encoding)
        self._current_date = today
        self.baseFilename = str(target_path)
        # 在打开/创建当天最新日志时懒触发一次历史数量核查与清理
        self._prune_old_files()
        return self._stream

    def emit(self, record: logging.LogRecord) -> None:
        """格式化并将单条日志写入当天的按天日志文件。

        :param record: 待写入的日志记录对象。
        """
        try:
            msg = self.format(record)
            stream = self._ensure_stream_for_today()
            stream.write(msg + "\n")
            stream.flush()
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        """关闭当前打开的日志文件句柄并释放资源。"""
        self.acquire()
        try:
            if self._stream is not None:
                try:
                    self._stream.close()
                except OSError:
                    pass
                self._stream = None
            super().close()
        finally:
            self.release()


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


def setup_logging(
    level: str = "INFO",
    *,
    log_file: Path | None = None,
    retention_days: int = DEFAULT_LOG_RETENTION_DAYS,
) -> None:
    """初始化根日志记录器的格式、级别、按天留存文件处理器与链路追踪过滤器。

    在 ``pythonw.exe`` 无控制台模式下 ``sys.stderr`` 为 ``None``，此时跳过标准流
    处理器，避免写入无效流并依赖按天 ``{prefix}.{YYYY-MM-DD}.log`` 保留运行与模型输出日志。

    :param level: 日志级别名称，例如 ``"DEBUG"``、``"INFO"``、``"WARNING"``。
    :param log_file: 可选日志基础路径（例如 ``logs/learn-english.log``），自动取其目录与前缀生成按天日志。
    :param retention_days: 同前缀按天日志最大保留数量（默认 30）。
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root_logger = logging.getLogger()
    root_logger.setLevel(numeric_level)
    formatter = logging.Formatter(_DEFAULT_LOG_FORMAT)

    # 压低第三方 HTTP 客户端默认 INFO 日志，避免含 ?key=... 的查询参数明文落盘
    for noisy_name in _QUIET_THIRD_PARTY_LOGGERS:
        logging.getLogger(noisy_name).setLevel(logging.WARNING)

    # 仅在存在有效 stderr 时挂载终端输出处理器
    if sys.stderr is not None and not any(
        type(handler) is logging.StreamHandler for handler in root_logger.handlers
    ):
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        root_logger.addHandler(stream_handler)

    if log_file is not None:
        log_dir = log_file.parent.resolve()
        prefix = log_file.stem or "learn-english"
        already_attached = any(
            isinstance(handler, DailyRetentionFileHandler)
            and handler.log_dir == log_dir
            and handler.prefix == prefix
            for handler in root_logger.handlers
        )
        if not already_attached:
            file_handler = DailyRetentionFileHandler(
                log_dir,
                prefix=prefix,
                max_files=retention_days,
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
