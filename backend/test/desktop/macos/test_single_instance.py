"""macOS 桌面适配层：``flock`` 单实例文件锁与 Unix Domain Socket 优雅退出信号的单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
import unittest
import uuid


@unittest.skipUnless(sys.platform == "darwin", "macOS 专属 flock 单实例锁与 Unix Socket 测试")
class TestMacosSingleInstance(unittest.TestCase):
    """验证 macOS 单实例文件排他锁与 Unix Socket 优雅重启通信。"""

    def test_acquire_blocks_duplicate_and_allows_after_release(self) -> None:
        """测试同一锁文件在未释放前阻止第二个实例，释放后可立即重新获取。"""
        from backend.desktop.macos.single_instance import SingleInstanceGuard

        lock_path = Path(tempfile.gettempdir()) / f"le-test-{uuid.uuid4().hex[:10]}.lock"
        first = SingleInstanceGuard(lock_path)
        second = SingleInstanceGuard(lock_path)

        try:
            self.assertTrue(first.acquire())
            self.assertFalse(second.acquire())
        finally:
            second.release()
            first.release()

        third = SingleInstanceGuard(lock_path)
        try:
            self.assertTrue(third.acquire())
        finally:
            third.release()
            lock_path.unlink(missing_ok=True)

    def test_shutdown_socket_listener_receives_external_signal(self) -> None:
        """测试外部新实例发送 Socket 退出信号时旧实例优雅触发清理回调。"""
        from backend.desktop.macos.single_instance import (
            ShutdownSocketListener,
            signal_existing_instance_shutdown,
        )

        # macOS AF_UNIX 路径长度上限为 104 字节，使用 /tmp 下短文件名确保稳定绑定
        sock_path = Path("/tmp") / f"le-evt-{uuid.uuid4().hex[:10]}.sock"
        triggered = threading.Event()
        listener = ShutdownSocketListener(sock_path)
        listener.start(triggered.set)
        try:
            self.assertTrue(signal_existing_instance_shutdown(sock_path))
            self.assertTrue(triggered.wait(timeout=1.5))
        finally:
            listener.stop()


if __name__ == "__main__":
    unittest.main()
