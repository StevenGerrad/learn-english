"""Windows 桌面适配层：单实例互斥锁与内核命名退出事件的单元测试。"""

from __future__ import annotations

import sys
import threading
import unittest
import uuid


@unittest.skipUnless(sys.platform == "win32", "Windows 专属内核互斥锁与命名事件测试")
class TestWindowsSingleInstance(unittest.TestCase):
    """验证 Win32 单实例互斥锁与命名退出事件信号。"""

    def test_acquire_blocks_duplicate_and_allows_after_release(self) -> None:
        """测试同一互斥体名称在未释放前阻止第二个实例，释放后可重新获取。"""
        from backend.desktop.windows.single_instance import SingleInstanceGuard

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
        from backend.desktop.windows.single_instance import (
            ShutdownEventListener,
            signal_existing_instance_shutdown,
        )

        event_name = f"Local\\learn-english-evt-{uuid.uuid4().hex}"
        triggered = threading.Event()
        listener = ShutdownEventListener(event_name)
        listener.start(triggered.set)
        try:
            self.assertTrue(signal_existing_instance_shutdown(event_name))
            self.assertTrue(triggered.wait(timeout=1.5))
        finally:
            listener.stop()


if __name__ == "__main__":
    unittest.main()
