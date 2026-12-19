"""桌面悬浮窗定位、启动提示浮窗位置与失焦自动隐藏逻辑的单元测试。"""

from __future__ import annotations

import time
import unittest

from backend.desktop.launcher import (
    DesktopJsApi,
    compute_expanded_window_geometry,
    compute_popup_position,
    compute_toast_position,
    physical_to_logical_popup_position,
)


class TestLauncherPosition(unittest.TestCase):
    """验证 DPI 换算、鼠标右下方弹出、右下角启动浮窗坐标及失焦自动隐藏。"""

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

    def test_js_api_blur_auto_hide_respects_grace_period_and_pin(self) -> None:
        """测试点击外部自动隐藏遵守宽限期防误关与固定锁（📌）开关。"""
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

        # 刚弹出的 350ms 宽限期内不误隐藏
        self.assertFalse(api.on_window_blur())
        self.assertEqual(len(hidden_calls), 0)

        # 超过宽限期且未固定时自动隐藏
        last_show[0] = time.monotonic() - 1.0
        self.assertTrue(api.on_window_blur())
        self.assertEqual(len(hidden_calls), 1)

        # 点亮固定开关（📌）后失焦不再自动隐藏
        api.set_pinned(True)
        self.assertFalse(api.on_window_blur())
        self.assertEqual(len(hidden_calls), 1)

        # 验证双屏展开与收回桥接接口返回值
        self.assertEqual(api.set_expanded_mode(True)["width"], 1200)
        self.assertEqual(api.set_expanded_mode(False)["width"], 600)

    def test_compute_expanded_window_geometry_doubles_width_and_clamps_right_edge(self) -> None:
        """测试主屏向右扩一倍打开并列子屏时保持纵坐标不变，且靠右边缘时自动左移防出屏。"""
        # 右侧空间充足：原地向右扩为 2 倍（600 -> 1200）
        nx, ny, nw = compute_expanded_window_geometry(400, 200, 600, 620, 0, 0, 2560, 1400)
        self.assertEqual((nx, ny, nw), (400, 200, 1200))

        # 靠屏幕右侧时：总宽仍为 1200，X 自动左移贴合右工作区边缘（2560 - 1200 - 8 = 1352）
        nx2, ny2, nw2 = compute_expanded_window_geometry(1900, 200, 600, 620, 0, 0, 2560, 1400)
        self.assertEqual((nx2, ny2, nw2), (1352, 200, 1200))


if __name__ == "__main__":
    unittest.main()
