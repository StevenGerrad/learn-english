"""learn-english 跨平台命令行与桌面后台启动入口。

- Windows 下继续通过项目根目录 ``launch.vbs``（携带 ``--app-id learn-english``）双击无黑框启动；
- macOS 下未来接入 ``backend.desktop.macos`` 后共用同一启动主流程；
- ``--server-only`` 模式不依赖任何桌面原生模块，可在任意操作系统直接启动后端与前端页面。
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from backend.api.app import create_app
from backend.common.config import load_app_config
from backend.common.logging import get_logger, setup_logging
from backend.desktop.factory import create_desktop_platform
from backend.desktop.launcher import DesktopApp

_LOGGER = get_logger(__name__)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """解析命令行启动参数。

    :param argv: 可选参数列表；为 ``None`` 时读取 ``sys.argv``。
    :returns: 解析后的命名空间对象。
    """
    parser = argparse.ArgumentParser(description="learn-english 本地英语学习划词助手")
    parser.add_argument(
        "--server-only",
        action="store_true",
        help="仅启动本地 FastAPI 后端与静态页面服务，不启动桌面窗口与全局热键。",
    )
    parser.add_argument(
        "--app-id",
        default="learn-english",
        help="进程唯一命令行标识，用于在重启抢占时精准识别本应用实例。",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="日志级别（DEBUG / INFO / WARNING / ERROR），默认 INFO。",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """加载配置并按指定模式与当前操作系统多态启动 learn-english 应用。

    :param argv: 可选命令行参数列表。
    """
    args = _parse_args(argv)
    project_root = Path(__file__).resolve().parent.parent
    log_file = None if args.server_only else (project_root / "logs" / "learn-english.log")
    setup_logging(args.log_level, log_file=log_file)

    config = load_app_config(project_root, require_api_key=False)
    _LOGGER.info(
        "配置加载完成: model=%s, speech=%s (fallback=%s), server=%s:%d",
        config.llm.model,
        config.speech.engine,
        config.speech.fallback_engine,
        config.server.host,
        config.server.port,
    )

    if args.server_only:
        app = create_app(config)
        uvicorn.run(
            app,
            host=config.server.host,
            port=config.server.port,
            log_level=args.log_level.lower(),
        )
        return

    platform = create_desktop_platform(config)
    if not platform.single_instance.acquire_with_takeover(app_id=args.app_id):
        _LOGGER.error("抢占旧实例失败，严格拒绝启动重复进程")
        platform.single_instance.show_alert(
            "learn-english 启动失败",
            "无法结束此前正在运行的 learn-english 实例，为防止本机产生重复后台进程已中止启动。\n"
            "请在系统进程管理器中结束残留进程后重试。",
            is_error=True,
        )
        return

    try:
        DesktopApp(config, platform=platform).run()
    except Exception as exc:
        _LOGGER.exception("桌面端启动或运行发生未预期异常")
        platform.single_instance.show_alert(
            "learn-english 启动失败",
            f"启动或运行异常：{exc}\n\n详细日志目录：{project_root / 'logs'}",
            is_error=True,
        )
    finally:
        platform.single_instance.release()


if __name__ == "__main__":
    main()
