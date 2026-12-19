"""Windows 单实例互斥锁保护器的单元测试。"""

from __future__ import annotations

import unittest
import uuid

from backend.desktop.single_instance import SingleInstanceGuard


class TestSingleInstanceGuard(unittest.TestCase):
    """验证 ``SingleInstanceGuard`` 的加锁、互斥拦截与释放后重入行为。"""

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


if __name__ == "__main__":
    unittest.main()
