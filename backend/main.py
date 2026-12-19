"""learn-english 命令行与桌面后台启动入口。

支持通过项目根目录 ``launch.vbs``（携带唯一 ``--app-id learn-english`` 标识）
双击静默拉起桌面悬浮窗模式；重复启动时通过内核命名事件与 ``--app-id`` 唯一标识
安全接管旧实例，若接管失败则严格报错退出，绝不产生重复后台进程。
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import os
from pathlib import Path
import time

import uvicorn

from backend.api.app import create_app
from backend.common.config import load_app_config
from backend.common.logging import get_logger, setup_logging
from backend.desktop.launcher import DesktopApp
from backend.desktop.single_instance import (
    SingleInstanceGuard,
    show_info_dialog,
    signal_existing_instance_shutdown,
    terminate_instances_by_app_id,
)

_LOGGER = get_logger(__name__)

#: 默认命名退出事件名称
_SHUTDOWN_EVENT_NAME = "Local\\learn-english-shutdown-event"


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


def _acquire_with_takeover(guard: SingleInstanceGuard, *, app_id: str) -> bool:
    """获取单实例锁；若已有旧实例运行，依次尝试优雅信号与 ``--app-id`` 强杀接管。

    :param guard: 单实例互斥锁保护器。
    :param app_id: 唯一命令行标识（默认 ``"learn-english"``）。
    :returns: 成功独占主实例锁返回 ``True``；任何阶段抢占失败均返回 ``False``。
    """
    if guard.acquire():
        return True

    # 1. 优先通过 Win32 命名事件通知旧实例优雅注销热键/托盘并释放互斥锁
    if signal_existing_instance_shutdown(_SHUTDOWN_EVENT_NAME):
        _LOGGER.info("已向旧实例发送优雅退出信号，等待互斥锁释放")
        deadline = time.monotonic() + 2.5
        while time.monotonic() < deadline:
            if guard.acquire():
                return True
            time.sleep(0.1)

    # 2. 若旧实例未响应或未监听事件，则按 --app-id 唯一命令行标识精准终止旧进程
    _LOGGER.info("准备按唯一标识 --app-id=%s 清理旧后台实例", app_id)
    killed = terminate_instances_by_app_id(
        app_id,
        exclude_pids={os.getpid(), os.getppid()},
        timeout_seconds=2.0,
    )
    if killed > 0:
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if guard.acquire():
                return True
            time.sleep(0.1)

    return False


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
    if not _acquire_with_takeover(guard, app_id=args.app_id):
        _LOGGER.error("抢占旧实例失败，严格拒绝启动重复进程")
        show_info_dialog(
            "learn-english 启动失败",
            "无法结束此前正在运行的 learn-english 实例，为防止本机产生重复后台进程已中止启动。\n"
            "请在任务管理器中结束残留的 pythonw.exe 后重试。",
            is_error=True,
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
