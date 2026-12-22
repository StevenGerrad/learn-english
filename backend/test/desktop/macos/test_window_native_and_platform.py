"""macOS 桌面适配层：左下角坐标系翻转、实机屏幕工作区读取与平台路由工厂的单元测试。"""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

from backend.common.config import (
    AppConfig,
    DesktopConfig,
    LlmConfig,
    ServerConfig,
    SpeechConfig,
)
from backend.desktop.factory import create_desktop_platform
from backend.desktop.geometry import ScreenRect


@unittest.skipUnless(sys.platform == "darwin", "macOS 专属坐标系转换与 AppKit 屏幕探测测试")
class TestMacosWindowNativeAndPlatform(unittest.TestCase):
    """验证 macOS 左下角原点逻辑点到左上角原点坐标系的数学转换与平台工厂装配。"""

    def test_cocoa_coordinate_conversion_primary_and_secondary_screens(self) -> None:
        """测试主屏（扣除菜单栏与 Dock）及右侧更高副屏的 Y 轴翻转精度。"""
        from backend.desktop.macos.window_native import (
            cocoa_point_to_top_left,
            cocoa_rect_to_screen_rect,
        )

        # 主屏 1512x982，顶部菜单栏 38pt，底部 Dock 70pt -> visibleFrame=(0, 70, 1512, 874)
        primary_h = 982.0
        work = cocoa_rect_to_screen_rect(0.0, 70.0, 1512.0, 874.0, primary_h)
        self.assertEqual(work, ScreenRect(left=0, top=38, right=1512, bottom=912))

        cx, cy = cocoa_point_to_top_left(400.0, 682.0, primary_h)
        self.assertEqual((cx, cy), (400, 300))

        # 右侧外接 2560x1440 显示器 -> visibleFrame=(1512, 0, 2560, 1415)
        ext_work = cocoa_rect_to_screen_rect(1512.0, 0.0, 2560.0, 1415.0, primary_h)
        self.assertEqual(ext_work, ScreenRect(left=1512, top=-433, right=4072, bottom=982))

    def test_live_window_native_queries_and_darwin_factory(self) -> None:
        """测试实机读取主屏工作区、鼠标快照与 ``create_desktop_platform('darwin')`` 装配。"""
        cfg = AppConfig(
            project_root=Path("."),
            llm=LlmConfig(),
            speech=SpeechConfig(),
            desktop=DesktopConfig(),
            server=ServerConfig(),
        )
        platform = create_desktop_platform(cfg, platform_key="darwin")
        self.assertEqual(platform.platform_name, "macos")

        primary_work = platform.window_native.get_primary_work_area()
        self.assertGreater(primary_work.right, primary_work.left)
        self.assertGreater(primary_work.bottom, primary_work.top)

        snap = platform.window_native.get_cursor_and_work_area()
        self.assertGreater(snap.work_area.right, snap.work_area.left)
        self.assertIsInstance(platform.window_native.is_own_window_foreground(), bool)


if __name__ == "__main__":
    unittest.main()
