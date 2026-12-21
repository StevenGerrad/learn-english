"""桌面交互通用层：跨平台进程命令行 ``--app-id`` 过滤工具（Windows / macOS 共用）。"""

from __future__ import annotations

from collections.abc import Sequence
import re


def filter_matching_pids(
    process_rows: Sequence[tuple[int, str]],
    app_id: str,
    exclude_pids: set[int],
) -> list[int]:
    """从进程列表中筛选携带指定 ``--app-id`` 唯一标识的目标 PID。

    精确匹配 ``--app-id <app_id>`` 或 ``--app-id=<app_id>``，并严格排除当前进程及其父进程，
    避免误伤同一台机器上运行的其他 Python 项目。

    :param process_rows: 由 ``(进程 PID, 命令行字符串)`` 组成的序列。
    :param app_id: 唯一应用标识名称（例如 ``"learn-english"``）。
    :param exclude_pids: 需要排除的 PID 集合（如当前进程与父壳进程）。
    :returns: 匹配到的待清理进程 PID 列表。
    """
    pattern = re.compile(rf"--app-id(?:=|\s+){re.escape(app_id)}(?:\s|$)")
    matched: list[int] = []
    for pid, cmdline in process_rows:
        if pid <= 0 or pid in exclude_pids or not cmdline:
            continue
        if pattern.search(cmdline):
            matched.append(pid)
    return matched
