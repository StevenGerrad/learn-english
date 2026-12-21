"""桌面交互通用层：跨平台纯数学窗口几何定位与双屏扩屏计算（Windows / macOS 共用）。

本模块统一使用左上角为原点的逻辑像素坐标系（与 ``pywebview`` 的 ``move(x, y)`` 和
``resize(width, height)`` 约定一致）；不同操作系统的物理 DPI 换算或左下角坐标系翻转
均由各自平台适配层完成后再转换为本模块的数据结构。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScreenRect:
    """左上角原点的逻辑工作区矩形（不含任务栏 / Dock / 顶部菜单栏）。"""

    #: 左边界逻辑 X 坐标
    left: int
    #: 上边界逻辑 Y 坐标
    top: int
    #: 右边界逻辑 X 坐标
    right: int
    #: 下边界逻辑 Y 坐标
    bottom: int


@dataclass(frozen=True)
class CursorMonitorSnapshot:
    """鼠标当前逻辑坐标及所在显示器的逻辑可用工作区快照。"""

    #: 鼠标逻辑 X 坐标
    cursor_x: int
    #: 鼠标逻辑 Y 坐标
    cursor_y: int
    #: 鼠标所在显示器的逻辑可用工作区
    work_area: ScreenRect


def compute_popup_position(
    cursor_x: int,
    cursor_y: int,
    width: int,
    height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    margin_x: int = 14,
    margin_y: int = 18,
) -> tuple[int, int]:
    """根据鼠标逻辑坐标与所在显示器逻辑工作区计算悬浮窗左上角位置（默认鼠标右下方）。

    若鼠标右侧空间不足则自动翻转至鼠标左侧，下方空间不足则自动翻转至鼠标上方，
    并最终严格限制在当前显示器可用工作区内。

    :param cursor_x: 鼠标当前 X 逻辑坐标。
    :param cursor_y: 鼠标当前 Y 逻辑坐标。
    :param width: 悬浮窗逻辑宽度。
    :param height: 悬浮窗逻辑高度。
    :param work_left: 显示器逻辑工作区左边界。
    :param work_top: 显示器逻辑工作区上边界。
    :param work_right: 显示器逻辑工作区右边界。
    :param work_bottom: 显示器逻辑工作区下边界。
    :param margin_x: 水平方向与鼠标的逻辑间距。
    :param margin_y: 垂直方向与鼠标的逻辑间距。
    :returns: 计算后的窗口左上角逻辑坐标 ``(x, y)``。
    """
    edge_pad = 8
    x = cursor_x + margin_x
    if x + width > work_right - edge_pad:
        x = cursor_x - width - margin_x

    y = cursor_y + margin_y
    if y + height > work_bottom - edge_pad:
        y = cursor_y - height - margin_y

    min_x = work_left + edge_pad
    max_x = max(min_x, work_right - width - edge_pad)
    min_y = work_top + edge_pad
    max_y = max(min_y, work_bottom - height - edge_pad)

    return max(min_x, min(x, max_x)), max(min_y, min(y, max_y))


def compute_toast_position(
    width: int,
    height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    margin: int = 18,
) -> tuple[int, int]:
    """计算主屏幕右下角迷你启动提示浮窗的逻辑左上角坐标。

    :param width: 提示浮窗逻辑宽度。
    :param height: 提示浮窗逻辑高度。
    :param work_left: 主屏逻辑工作区左边界。
    :param work_top: 主屏逻辑工作区上边界。
    :param work_right: 主屏逻辑工作区右边界。
    :param work_bottom: 主屏逻辑工作区下边界。
    :param margin: 距离右下角工作区边缘的留白（逻辑像素）。
    :returns: 提示浮窗逻辑坐标 ``(x, y)``。
    """
    x = max(work_left + margin, work_right - width - margin)
    y = max(work_top + margin, work_bottom - height - margin)
    return x, y


def compute_expanded_window_geometry(
    current_x: int,
    current_y: int,
    primary_width: int,
    height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
) -> tuple[int, int, int]:
    """计算主屏向右扩一倍打开并列延伸子屏后的逻辑位置与总宽度。

    尽量保持当前左上角 ``(current_x, current_y)`` 不跳动；若右侧空间不足以容纳 2 倍宽，
    则将窗口向左平移至刚好贴合当前显示器右工作区边缘，且不超过工作区可用总宽度。

    :param current_x: 当前窗口左上角逻辑 X 坐标。
    :param current_y: 当前窗口左上角逻辑 Y 坐标。
    :param primary_width: 单屏（主屏）逻辑宽度。
    :param height: 当前窗口逻辑高度。
    :param work_left: 显示器逻辑工作区左边界。
    :param work_top: 显示器逻辑工作区上边界。
    :param work_right: 显示器逻辑工作区右边界。
    :param work_bottom: 显示器逻辑工作区下边界。
    :returns: ``(new_x, new_y, expanded_width)`` 逻辑几何三元组。
    """
    edge_pad = 8
    avail_width = max(primary_width, work_right - work_left - edge_pad * 2)
    expanded_width = min(primary_width * 2, avail_width)

    min_x = work_left + edge_pad
    max_x = max(min_x, work_right - expanded_width - edge_pad)
    new_x = max(min_x, min(current_x, max_x))

    min_y = work_top + edge_pad
    max_y = max(min_y, work_bottom - height - edge_pad)
    new_y = max(min_y, min(current_y, max_y))
    return new_x, new_y, expanded_width


def physical_to_logical_popup_position(
    cursor_x: int,
    cursor_y: int,
    logical_width: int,
    logical_height: int,
    work_left: int,
    work_top: int,
    work_right: int,
    work_bottom: int,
    scale: float,
) -> tuple[int, int]:
    """将物理像素坐标按显示器 DPI 缩放比换算为逻辑坐标后再计算弹出位置。

    :param cursor_x: 鼠标物理 X 坐标。
    :param cursor_y: 鼠标物理 Y 坐标。
    :param logical_width: 悬浮窗逻辑宽度。
    :param logical_height: 悬浮窗逻辑高度。
    :param work_left: 显示器物理工作区左边界。
    :param work_top: 显示器物理工作区上边界。
    :param work_right: 显示器物理工作区右边界。
    :param work_bottom: 显示器物理工作区下边界。
    :param scale: 显示器有效 DPI 缩放系数（例如 150% 缩放对应 ``1.5``）。
    :returns: 可直接传给 ``window.move(x, y)`` 的逻辑坐标 ``(x, y)``。
    """
    safe_scale = scale if scale > 0 else 1.0
    return compute_popup_position(
        round(cursor_x / safe_scale),
        round(cursor_y / safe_scale),
        logical_width,
        logical_height,
        round(work_left / safe_scale),
        round(work_top / safe_scale),
        round(work_right / safe_scale),
        round(work_bottom / safe_scale),
    )
