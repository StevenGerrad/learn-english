"""日志与链路追踪标识模块的单元测试。"""

from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
import tempfile
import unittest

from backend.common.logging import (
    DailyRetentionFileHandler,
    TraceIdFilter,
    get_logger,
    get_trace_id,
    new_trace_id,
    reset_trace_id,
    set_trace_id,
    setup_logging,
)


class TestLogging(unittest.TestCase):
    """验证 ``trace_id`` 上下文管理与日志过滤器行为。"""

    def test_new_trace_id_format(self) -> None:
        """测试生成的 ``trace_id`` 为非空 12 位十六进制字符串。"""
        tid = new_trace_id()
        self.assertEqual(len(tid), 12)
        int(tid, 16)

    def test_set_and_reset_trace_id(self) -> None:
        """测试设置与恢复上下文 ``trace_id`` 不污染外层状态。"""
        before = get_trace_id()
        resolved, token = set_trace_id("req-abc-001")
        try:
            self.assertEqual(resolved, "req-abc-001")
            self.assertEqual(get_trace_id(), "req-abc-001")
        finally:
            reset_trace_id(token)
        self.assertEqual(get_trace_id(), before)

    def test_trace_id_filter_injects_attribute(self) -> None:
        """测试 ``TraceIdFilter`` 为日志记录自动填充 ``trace_id``。"""
        flt = TraceIdFilter()
        record = logging.LogRecord(
            name="test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello",
            args=(),
            exc_info=None,
        )
        _, token = set_trace_id("trace-999")
        try:
            passed = flt.filter(record)
        finally:
            reset_trace_id(token)

        self.assertTrue(passed)
        self.assertEqual(getattr(record, "trace_id", None), "trace-999")

    def test_setup_logging_writes_daily_log_file_and_quiets_httpx(self) -> None:
        """测试 ``setup_logging(..., log_file=...)`` 按当天日期写入 ``.log`` 文件并抑制 ``httpx`` 明文日志。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_dir = Path(tmp_dir) / "logs"
            log_path = log_dir / "test-daily.log"
            setup_logging("INFO", log_file=log_path)
            today_str = datetime.now().strftime("%Y-%m-%d")
            expected_file = log_dir / f"test-daily.{today_str}.log"
            try:
                logger = get_logger("test.file")
                _, token = set_trace_id("file-trace-1")
                try:
                    logger.info("后台启动日志测试")
                finally:
                    reset_trace_id(token)
                self.assertGreaterEqual(logging.getLogger("httpx").level, logging.WARNING)
            finally:
                # 清理挂到 root_logger 上的文件句柄，避免 Windows 无法删除临时目录
                root_logger = logging.getLogger()
                for handler in list(root_logger.handlers):
                    if (
                        isinstance(handler, DailyRetentionFileHandler)
                        and handler.log_dir == log_dir.resolve()
                        and handler.prefix == "test-daily"
                    ):
                        root_logger.removeHandler(handler)
                        handler.close()

            self.assertTrue(expected_file.exists())
            content = expected_file.read_text(encoding="utf-8")
            self.assertIn("trace=file-trace-1", content)
            self.assertIn("后台启动日志测试", content)

    def test_daily_retention_handler_lazily_prunes_oldest_over_30_files(self) -> None:
        """测试按天新建日志时懒触发扫描，同前缀超过 30 个文件自动删除最早文件且不误删其他前缀。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_dir = Path(tmp_dir)
            # 预先构造 30 个历史按天日志文件与 1 个不同前缀文件
            for day in range(1, 31):
                (log_dir / f"learn-english.2026-11-{day:02d}.log").write_text("old\n", encoding="utf-8")
            unrelated = log_dir / "other-service.2026-10-01.log"
            unrelated.write_text("keep\n", encoding="utf-8")

            current_day = ["2026-12-01"]
            handler = DailyRetentionFileHandler(
                log_dir,
                prefix="learn-english",
                max_files=30,
                date_provider=lambda: current_day[0],
            )
            handler.setFormatter(logging.Formatter("%(message)s"))
            try:
                rec = logging.LogRecord(
                    name="test",
                    level=logging.INFO,
                    pathname=__file__,
                    lineno=1,
                    msg="day 31 log",
                    args=(),
                    exc_info=None,
                )
                handler.emit(rec)
            finally:
                handler.close()

            remaining = sorted(p.name for p in log_dir.glob("learn-english.*.log"))
            self.assertEqual(len(remaining), 30)
            self.assertNotIn("learn-english.2026-11-01.log", remaining)
            self.assertIn("learn-english.2026-11-02.log", remaining)
            self.assertIn("learn-english.2026-12-01.log", remaining)
            self.assertTrue(unrelated.exists())


if __name__ == "__main__":
    unittest.main()
