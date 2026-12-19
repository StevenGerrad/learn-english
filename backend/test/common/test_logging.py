"""日志与链路追踪标识模块的单元测试。"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import tempfile
import unittest

from backend.common.logging import (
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

    def test_setup_logging_writes_rotating_log_file(self) -> None:
        """测试 ``setup_logging(..., log_file=...)`` 能够向文件写入带 ``trace_id`` 的日志。"""
        with tempfile.TemporaryDirectory() as tmp_dir:
            log_path = Path(tmp_dir) / "logs" / "test.log"
            setup_logging("INFO", log_file=log_path)
            resolved_path = str(log_path.resolve())
            try:
                logger = get_logger("test.file")
                _, token = set_trace_id("file-trace-1")
                try:
                    logger.info("后台启动日志测试")
                finally:
                    reset_trace_id(token)
            finally:
                # 清理挂到 root_logger 上的文件句柄，避免 Windows 无法删除临时目录
                root_logger = logging.getLogger()
                for handler in list(root_logger.handlers):
                    if (
                        isinstance(handler, RotatingFileHandler)
                        and getattr(handler, "baseFilename", None) == resolved_path
                    ):
                        root_logger.removeHandler(handler)
                        handler.close()

            content = log_path.read_text(encoding="utf-8")
            self.assertIn("trace=file-trace-1", content)
            self.assertIn("后台启动日志测试", content)


if __name__ == "__main__":
    unittest.main()
