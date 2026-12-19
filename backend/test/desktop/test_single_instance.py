"""Windows 单实例互斥锁、命名退出事件与 ``--app-id`` 进程过滤器的单元测试。"""

from __future__ import annotations

import threading
import unittest
import uuid

from backend.desktop.single_instance import (
    ShutdownEventListener,
    SingleInstanceGuard,
    filter_matching_pids,
    signal_existing_instance_shutdown,
)


class TestSingleInstanceGuard(unittest.TestCase):
    """验证单实例互斥锁、命名退出事件信号与 ``--app-id`` 精确过滤行为。"""

    def test_acquire_blocks_duplicate_and_allows_after_release(self) -> None:
        """测试同一互斥体名称在未释放前阻止第二个实例，释放后可重新获取。"""
        mutex_name = f"Local\\learn-english-test-{uuid.uuid4().hex}"
        first = SingleInstanceGuard(mutex_name)
        second = SingleInstanceGuard(mutex_name)

        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
        finally:
            second.release()
            first.release()

        third = SingleInstanceGuard(mutex_name)
        try:
            self.assertTrue(third.acquire())
        finally:
            third.release()

    def test_shutdown_event_listener_receives_external_signal(self) -> None:
        """测试命名退出事件被外部激活时触发优雅退出回调。"""
        event_name = f"Local\\learn-english-evt-{uuid.uuid4().hex}"
        triggered = threading.Event()
        listener = ShutdownEventListener(event_name)
        listener.start(triggered.set)
        try:
            self.assertTrue(signal_existing_instance_shutdown(event_name))
            self.assertTrue(triggered.wait(timeout=1.5))
        finally:
            listener.stop()

    def test_filter_matching_pids_only_matches_exact_app_id(self) -> None:
        """测试仅匹配携带指定 ``--app-id`` 的进程，并排除自身及无关 Python 进程。"""
        rows = [
            (1001, r'"F:\learn-english\.venv\Scripts\pythonw.exe" -m backend.main --app-id learn-english'),
            (1002, r'"C:\Python312\pythonw.exe" -m backend.main --app-id=learn-english'),
            (1003, r'"F:\avatar-agent\.venv\Scripts\python.exe" -m core.main'),
            (1004, r'"F:\other\python.exe" -m app --app-id learn-english-other'),
            (1005, r'"F:\learn-english\.venv\Scripts\pythonw.exe" -m backend.main --app-id learn-english'),
        ]
        matched = filter_matching_pids(rows, "learn-english", exclude_pids={1001})
        self.assertEqual(matched, [1002, 1005])


if __name__ == "__main__":
    unittest.main()
