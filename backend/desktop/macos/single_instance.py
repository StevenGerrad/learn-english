"""macOS 桌面适配层：基于 ``fcntl.flock`` 文件锁、Unix Domain Socket 优雅退出信号、``--app-id`` 清理与原生提示弹窗实现。"""

from __future__ import annotations

from collections.abc import Callable
import fcntl
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import threading
import time

from backend.common.logging import get_logger
from backend.desktop.macos.dispatch import dispatch_to_worker
from backend.desktop.process_utils import filter_matching_pids

_LOGGER = get_logger(__name__)


def _resolve_runtime_tmp_dir() -> Path:
    """返回短路径临时目录（优先 ``/tmp`` 以避免 macOS ``AF_UNIX`` 104 字节路径上限）。

    :returns: 可写的本地临时目录路径。
    """
    short_tmp = Path("/tmp")
    if short_tmp.is_dir() and os.access(short_tmp, os.W_OK):
        return short_tmp
    return Path(tempfile.gettempdir())


def _default_lock_path() -> Path:
    """生成当前系统登录用户专属的单实例文件锁路径。

    :returns: 临时目录下的 ``.lock`` 文件路径。
    """
    return _resolve_runtime_tmp_dir() / f"learn-english-{os.getuid()}.lock"


def _default_socket_path() -> Path:
    """生成当前系统登录用户专属的优雅重启通信 Unix Socket 路径。

    :returns: 临时目录下的 ``.sock`` 文件路径。
    """
    return _resolve_runtime_tmp_dir() / f"learn-english-{os.getuid()}.sock"


def show_info_dialog(title: str, message: str, *, is_error: bool = False) -> None:
    """通过 ``osascript`` 安全传递命令行参数弹出 macOS 原生提示对话框。

    采用 ``on run argv`` 传参避免任何引号转义问题，且不依赖当前进程 ``NSApplication``
    是否已初始化或是否已退出主循环。

    :param title: 弹窗标题。
    :param message: 弹窗正文内容。
    :param is_error: 为 ``True`` 时使用 ``critical`` 告警级别，否则使用 ``informational``。
    """
    alert_kind = "critical" if is_error else "informational"
    apple_script = (
        "on run argv\n"
        f"  display alert (item 1 of argv) message (item 2 of argv) as {alert_kind}\n"
        "end run"
    )
    try:
        subprocess.run(
            ["/usr/bin/osascript", "-e", apple_script, "--", title, message],
            capture_output=True,
            text=True,
            timeout=30.0,
        )
    except Exception:
        _LOGGER.error("弹出 macOS 原生对话框失败: %s - %s", title, message, exc_info=True)


def signal_existing_instance_shutdown(
    socket_path: Path | None = None,
) -> bool:
    """向正在运行的旧实例发送 Unix Domain Socket 退出指令，请求其优雅释放资源并退出。

    :param socket_path: 目标 Unix Socket 路径；默认取当前用户标准路径。
    :returns: 旧实例接收并确认信号返回 ``True``；未连接成功返回 ``False``。
    """
    target = socket_path or _default_socket_path()
    if not target.exists():
        return False

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(0.8)
            client.connect(str(target))
            client.sendall(b"SHUTDOWN")
            ack = client.recv(16)
            return ack.startswith(b"ACK")
    except OSError:
        return False


def _query_processes() -> list[tuple[int, str]]:
    """查询本机所有进程的 ``(PID, 完整命令行)`` 列表。

    :returns: ``(pid, command_line)`` 元组列表；查询失败时返回空列表。
    """
    try:
        completed = subprocess.run(
            ["/bin/ps", "-axo", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=3.0,
        )
    except Exception:
        _LOGGER.debug("通过 ps 枚举 macOS 进程列表失败", exc_info=True)
        return []

    rows: list[tuple[int, str]] = []
    for raw_line in completed.stdout.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        parts = stripped.split(None, 1)
        if len(parts) < 2:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        rows.append((pid, parts[1]))
    return rows


def _is_pid_alive(pid: int) -> bool:
    """检测指定 PID 的进程是否仍然存活。

    :param pid: 目标进程 PID。
    :returns: 进程存在返回 ``True``，已退出返回 ``False``。
    """
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def terminate_instances_by_app_id(
    app_id: str,
    *,
    exclude_pids: set[int] | None = None,
    timeout_seconds: float = 2.0,
) -> int:
    """按唯一命令行标识 ``--app-id`` 终止无响应的旧后台实例（先 ``SIGTERM`` 后 ``SIGKILL``）。

    :param app_id: 唯一应用标识名称。
    :param exclude_pids: 需要排除的 PID 集合；默认排除当前进程与父进程。
    :param timeout_seconds: 等待进程响应 ``SIGTERM`` 退出的最长秒数。
    :returns: 成功终止的旧进程数量。
    """
    resolved_excludes = (
        set(exclude_pids)
        if exclude_pids is not None
        else {os.getpid(), os.getppid()}
    )
    rows = _query_processes()
    target_pids = filter_matching_pids(rows, app_id, resolved_excludes)
    if not target_pids:
        return 0

    terminated = 0
    for pid in target_pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            terminated += 1
            continue
        except PermissionError:
            continue

        deadline = time.monotonic() + max(0.2, timeout_seconds)
        while time.monotonic() < deadline:
            if not _is_pid_alive(pid):
                break
            time.sleep(0.05)

        if _is_pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
                time.sleep(0.05)
            except OSError:
                pass

        if not _is_pid_alive(pid):
            terminated += 1

    return terminated


class ShutdownSocketListener:
    """基于 Unix Domain Socket 监听来自后续新实例发起的优雅重启信号。"""

    def __init__(self, socket_path: Path | None = None) -> None:
        """初始化退出信号 Socket 监听器。

        :param socket_path: 监听的 Unix Socket 文件路径。
        """
        #: Unix Socket 文件路径
        self._socket_path = socket_path or _default_socket_path()
        #: 服务端监听套接字
        self._server_sock: socket.socket | None = None
        #: 后台监听守护线程
        self._thread: threading.Thread | None = None
        #: 主动停止标志
        self._stopping = False

    def start(self, on_shutdown: Callable[[], None]) -> None:
        """绑定 Unix Socket 并在后台守护线程等待新实例重启请求。

        :param on_shutdown: 收到 ``SHUTDOWN`` 请求时触发的清理回调。
        """
        if self._server_sock is not None:
            return

        try:
            self._socket_path.unlink(missing_ok=True)
        except OSError:
            pass

        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(self._socket_path))
            os.chmod(self._socket_path, 0o600)
            srv.listen(2)
            srv.settimeout(0.3)
        except OSError:
            srv.close()
            _LOGGER.warning("无法绑定单实例退出监听 Socket: %s", self._socket_path, exc_info=True)
            return

        self._server_sock = srv
        self._stopping = False

        def _accept_loop() -> None:
            """循环等待外部连接并响应 ``SHUTDOWN`` 指令。"""
            while not self._stopping:
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break

                with conn:
                    try:
                        payload = conn.recv(32)
                        if payload.startswith(b"SHUTDOWN") and not self._stopping:
                            conn.sendall(b"ACK")
                            _LOGGER.info("收到新实例重启信号，正在优雅退出旧实例")
                            dispatch_to_worker(on_shutdown, name="learn-english-shutdown-mac")
                            break
                    except OSError:
                        continue

        self._thread = threading.Thread(
            target=_accept_loop,
            name="learn-english-shutdown-sock",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        """关闭监听套接字并清理 Socket 文件。"""
        self._stopping = True
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        try:
            self._socket_path.unlink(missing_ok=True)
        except OSError:
            pass


class SingleInstanceGuard:
    """基于 POSIX ``fcntl.flock`` 非阻塞排他文件锁的单实例保护器。"""

    def __init__(self, lock_path: Path | None = None) -> None:
        """初始化单实例文件锁保护器。

        :param lock_path: 锁文件路径；默认取当前用户标准临时目录路径。
        """
        #: 排他锁文件路径
        self._lock_path = lock_path or _default_lock_path()
        #: 当前进程持有的已加锁文件描述符
        self._fd: int | None = None

    def acquire(self) -> bool:
        """尝试以非阻塞方式获取全局排他文件锁。

        :returns: 成功获取主实例锁返回 ``True``；已有实例持有锁时返回 ``False``。
        """
        if self._fd is not None:
            return True

        try:
            fd = os.open(str(self._lock_path), os.O_CREAT | os.O_RDWR, 0o600)
        except OSError:
            return False

        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False

        try:
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except OSError:
            pass

        self._fd = fd
        return True

    def release(self) -> None:
        """释放已持有的排他文件锁并关闭文件描述符。"""
        if self._fd is not None:
            try:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def __enter__(self) -> bool:
        """支持 ``with`` 上下文进入时获取锁。"""
        return self.acquire()

    def __exit__(self, _exc_type: object, _exc_val: object, _exc_tb: object) -> None:
        """退出上下文时释放文件锁。"""
        self.release()


class MacosSingleInstanceAdapter:
    """组合 ``flock`` 文件锁、Unix Socket 优雅退出与 ``--app-id`` 清理的 macOS 单实例端口实现。"""

    def __init__(
        self,
        *,
        lock_path: Path | None = None,
        socket_path: Path | None = None,
    ) -> None:
        """初始化 macOS 单实例适配器。

        :param lock_path: 可选自定义文件锁路径。
        :param socket_path: 可选自定义退出监听 Socket 路径。
        """
        #: 文件锁保护器
        self._guard = SingleInstanceGuard(lock_path)
        #: 退出通信 Socket 路径
        self._socket_path = socket_path or _default_socket_path()
        #: 退出通信 Socket 监听器
        self._listener = ShutdownSocketListener(self._socket_path)

    def acquire_with_takeover(self, *, app_id: str) -> bool:
        """获取单实例锁；若检测到旧实例正在运行，依次通过优雅 Socket 信号与 ``--app-id`` 清理接管。

        :param app_id: 唯一命令行标识（默认 ``"learn-english"``）。
        :returns: 成功独占主实例锁返回 ``True``，抢占失败返回 ``False``。
        """
        if self._guard.acquire():
            return True

        if signal_existing_instance_shutdown(self._socket_path):
            _LOGGER.info("已向旧实例发送优雅退出请求，等待文件锁释放")
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline:
                if self._guard.acquire():
                    return True
                time.sleep(0.1)

        _LOGGER.info("准备按唯一标识 --app-id=%s 清理旧后台实例", app_id)
        killed = terminate_instances_by_app_id(
            app_id,
            exclude_pids={os.getpid(), os.getppid()},
            timeout_seconds=2.0,
        )
        if killed > 0:
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                if self._guard.acquire():
                    return True
                time.sleep(0.1)

        return False

    def start_shutdown_listener(self, on_shutdown: Callable[[], None]) -> None:
        """开始监听来自后续新实例的优雅重启信号。

        :param on_shutdown: 收到退出信号时的清理回调。
        """
        self._listener.start(on_shutdown)

    def stop_shutdown_listener(self) -> None:
        """停止退出信号监听器。"""
        self._listener.stop()

    def release(self) -> None:
        """释放单实例文件锁。"""
        self._guard.release()

    def show_alert(self, title: str, message: str, *, is_error: bool = False) -> None:
        """弹出 macOS 原生提示对话框。

        :param title: 对话框标题。
        :param message: 对话框正文。
        :param is_error: 是否使用严重错误级别图标。
        """
        show_info_dialog(title, message, is_error=is_error)
