"""learn-english 命令行与桌面后台启动入口。

支持通过项目根目录 ``launch.vbs`` 双击静默拉起桌面悬浮窗模式，或通过
``--server-only`` 参数以纯本地 HTTP 服务模式运行。
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from backend.api.app import create_app
from backend.common.config import load_app_config
from backend.common.logging import get_logger, setup_logging
from backend.desktop.launcher import DesktopApp
from backend.desktop.single_instance import SingleInstanceGuard, show_info_dialog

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
        "--log-level",
        default="INFO",
        help="日志级别（DEBUG / INFO / WARNING / ERROR），默认 INFO。",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    """加载配置并按指定模式启动 learn-english 应用。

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

    guard = SingleInstanceGuard()
    if not guard.acquire():
        _LOGGER.info("检测到 learn-english 已在后台运行，忽略重复启动")
        show_info_dialog(
            "learn-english",
            f"learn-english 已在后台运行，请选中英文后按 {config.desktop.hotkey.upper()} 划词，"
            "或在右下角系统托盘中打开卡片。",
        )
        return

    try:
        DesktopApp(config).run()
    except Exception as exc:
        _LOGGER.exception("桌面端启动或运行发生未预期异常")
        show_info_dialog(
            "learn-english 启动失败",
            f"启动或运行异常：{exc}\n\n详细日志已保存至：{log_file}",
            is_error=True,
        )
    finally:
        guard.release()


if __name__ == "__main__":
    main()
