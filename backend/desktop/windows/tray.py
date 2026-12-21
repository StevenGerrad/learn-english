"""Windows 桌面适配层：基于 ``pystray`` 与内存绘制图标的系统托盘实现。"""

from __future__ import annotations

from collections.abc import Callable
import threading

from PIL import Image, ImageDraw
import pystray

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)


def _create_tray_icon_image() -> Image.Image:
    """在内存中绘制 64x64 的 indigo 风格托盘图标，无需外部图标文件。

    :returns: RGBA 格式的 PIL 图像对象。
    """
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=(79, 70, 229, 255))
    draw.rounded_rectangle((16, 18, 48, 25), radius=3, fill=(255, 255, 255, 255))
    draw.rounded_rectangle((16, 30, 40, 37), radius=3, fill=(224, 231, 255, 255))
    draw.rounded_rectangle((16, 42, 48, 49), radius=3, fill=(199, 210, 254, 255))
    return image


class WindowsTrayAdapter:
    """Windows 系统托盘控制器（遵守 :class:`TrayPort` 协议）。"""

    def __init__(
        self,
        *,
        hotkey_label: str,
        on_show: Callable[[], None],
        on_hide: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        """初始化 Windows 系统托盘适配器。

        :param hotkey_label: 配置的划词热键描述（展示于托盘悬停提示）。
        :param on_show: 点击「显示学习卡片」时的回调。
        :param on_hide: 点击「隐藏窗口」时的回调。
        :param on_quit: 点击「退出」时的回调。
        """
        #: 悬停提示中的热键名称
        self._hotkey_label = hotkey_label
        #: 显示窗口回调
        self._on_show = on_show
        #: 隐藏窗口回调
        self._on_hide = on_hide
        #: 退出应用回调
        self._on_quit = on_quit
        #: pystray 图标实例
        self._icon: pystray.Icon | None = None
        #: 托盘运行线程
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """在后台守护线程中启动 Windows 系统托盘图标。"""
        if self._icon is not None:
            return

        menu = pystray.Menu(
            pystray.MenuItem("显示学习卡片", lambda _icon, _item: self._on_show(), default=True),
            pystray.MenuItem("隐藏窗口", lambda _icon, _item: self._on_hide()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", lambda _icon, _item: self._on_quit()),
        )
        self._icon = pystray.Icon(
            name="learn-english",
            icon=_create_tray_icon_image(),
            title=f"learn-english · {self._hotkey_label.upper()} 划词",
            menu=menu,
        )
        self._thread = threading.Thread(
            target=self._icon.run,
            name="learn-english-tray-win",
            daemon=True,
        )
        self._thread.start()
        _LOGGER.info("Windows 系统托盘已启动")

    def stop(self) -> None:
        """停止系统托盘图标并释放线程资源。"""
        if self._icon is not None:
            try:
                self._icon.stop()
            except Exception:
                _LOGGER.debug("停止系统托盘时忽略异常", exc_info=True)
            self._icon = None
