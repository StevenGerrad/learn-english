"""桌面交互通用层：跨平台几何定位、JS 桥接、进程标识筛选与平台路由工厂的单元测试。

本测试完全不依赖任何 Windows 或 macOS 原生 API，可在任意操作系统运行。
"""

from __future__ import annotations

from pathlib import Path
import time
import unittest

from backend.common.config import (
    AppConfig,
    DesktopConfig,
    LlmConfig,
    ServerConfig,
    SpeechConfig,
)
from backend.common.errors import ConfigError
from backend.desktop.factory import create_desktop_platform
from backend.desktop.geometry import (
    compute_expanded_window_geometry,
    compute_popup_position,
    compute_toast_position,
    physical_to_logical_popup_position,
)
from backend.desktop.js_api import DesktopJsApi
from backend.desktop.process_utils import filter_matching_pids


class TestDesktopCore(unittest.TestCase):
    """验证跨平台窗口几何计算、JS 桥接契约与进程 ``--app-id`` 过滤。"""

    def test_compute_popup_position_default_bottom_right(self) -> None:
        """测试鼠标周围空间充足时默认弹出在鼠标右下方。"""
        x, y = compute_popup_position(300, 200, 600, 620, 0, 0, 1920, 1040)
        self.assertEqual((x, y), (314, 218))

    def test_compute_popup_position_flips_left_and_above_near_edges(self) -> None:
        """测试鼠标靠近右下角时自动翻转到鼠标左上方并留在工作区内。"""
        x, y = compute_popup_position(1850, 980, 600, 620, 0, 0, 1920, 1040)
        self.assertEqual((x, y), (1850 - 600 - 14, 980 - 620 - 18))

    def test_compute_popup_position_supports_secondary_monitor(self) -> None:
        """测试副屏工作区左边界不为 0 时坐标依然精准落在副屏内部。"""
        x, y = compute_popup_position(2100, 200, 600, 620, 1920, 0, 3840, 1040)
        self.assertEqual((x, y), (2114, 218))

    def test_physical_to_logical_popup_position_at_150_percent_dpi(self) -> None:
        """测试 4K 屏 150% 缩放下换算后的逻辑坐标乘以 1.5 精准贴合鼠标右下方。"""
        lx, ly = physical_to_logical_popup_position(
            cursor_x=1920,
            cursor_y=1080,
            logical_width=600,
            logical_height=620,
            work_left=0,
            work_top=0,
            work_right=3840,
            work_bottom=2100,
            scale=1.5,
        )
        self.assertEqual((lx, ly), (1294, 738))
        self.assertEqual((int(lx * 1.5), int(ly * 1.5)), (1941, 1107))

    def test_compute_toast_position_bottom_right_corner(self) -> None:
        """测试迷你启动提示浮窗精准定位在主屏工作区右下角。"""
        tx, ty = compute_toast_position(280, 48, 0, 0, 2560, 1400, margin=18)
        self.assertEqual((tx, ty), (2560 - 280 - 18, 1400 - 48 - 18))

    def test_compute_expanded_window_geometry_doubles_width_and_clamps_right_edge(self) -> None:
        """测试主屏向右扩一倍打开并列子屏时保持纵坐标不变，且靠右边缘时自动左移防出屏。"""
        nx, ny, nw = compute_expanded_window_geometry(400, 200, 600, 620, 0, 0, 2560, 1400)
        self.assertEqual((nx, ny, nw), (400, 200, 1200))

        nx2, ny2, nw2 = compute_expanded_window_geometry(1900, 200, 600, 620, 0, 0, 2560, 1400)
        self.assertEqual((nx2, ny2, nw2), (1352, 200, 1200))

    def test_js_api_blur_auto_hide_pin_and_expand(self) -> None:
        """测试点击外部自动隐藏遵守宽限期与固定锁，并验证双屏扩展桥接接口。"""
        hidden_calls: list[bool] = []
        last_show = [time.monotonic()]
        api = DesktopJsApi(
            on_hide=lambda: hidden_calls.append(True),
            on_resized=lambda _w, _h: None,
            on_set_expanded=lambda exp: {"expanded": exp, "width": 1200 if exp else 600, "height": 620},
            get_last_show_time=lambda: last_show[0],
            initial_pinned=False,
            get_window=lambda: None,
        )

        self.assertFalse(api.on_window_blur())
        self.assertEqual(len(hidden_calls), 0)

        last_show[0] = time.monotonic() - 1.0
        self.assertTrue(api.on_window_blur())
        self.assertEqual(len(hidden_calls), 1)

        api.set_pinned(True)
        self.assertFalse(api.on_window_blur())
        self.assertEqual(len(hidden_calls), 1)

        self.assertEqual(api.set_expanded_mode(True)["width"], 1200)
        self.assertEqual(api.set_expanded_mode(False)["width"], 600)

    def test_filter_matching_pids_only_matches_exact_app_id(self) -> None:
        """测试跨平台 ``--app-id`` 过滤仅命中精确匹配进程并排除自身。"""
        rows = [
            (1001, r'"F:\learn-english\.venv\Scripts\pythonw.exe" -m backend.main --app-id learn-english'),
            (1002, "/Users/dev/learn-english/.venv/bin/python -m backend.main --app-id=learn-english"),
            (1003, "/Users/dev/avatar-agent/.venv/bin/python -m core.main"),
            (1004, "python -m app --app-id learn-english-other"),
            (1005, "pythonw.exe -m backend.main --app-id learn-english"),
        ]
        matched = filter_matching_pids(rows, "learn-english", exclude_pids={1001})
        self.assertEqual(matched, [1002, 1005])

    def test_factory_raises_clean_config_error_for_unimplemented_platform(self) -> None:
        """测试尚未接入的平台标识在工厂层优雅抛出 ``ConfigError``，不触发非法原生导入。"""
        cfg = AppConfig(
            project_root=Path("."),
            llm=LlmConfig(),
            speech=SpeechConfig(),
            desktop=DesktopConfig(),
            server=ServerConfig(),
        )
        with self.assertRaises(ConfigError):
            create_desktop_platform(cfg, platform_key="linux")


if __name__ == "__main__":
    unittest.main()
