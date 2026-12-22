"""macOS 桌面适配层：辅助功能（Accessibility）权限启动自检、解释器真实路径提取与防遗忘配置引导。"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

#: macOS 系统设置 -> 隐私与安全性 -> 辅助功能 Deep Link
_ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
_PRIVACY_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security"


def get_resolved_python_executable() -> str:
    """获取当前运行虚拟环境解析软链后的真实 Python 二进制绝对路径。

    macOS TCC 在校验命令行 Python 进程权限时通常关联解析后的真实二进制（及启动终端）。

    :returns: 解析后的真实二进制路径字符串。
    """
    try:
        return str(Path(sys.executable).resolve())
    except Exception:
        return sys.executable


def supports_app_scoped_accessibility() -> bool:
    """检测当前 macOS 是否提供按目标 App 授权的辅助功能接口。"""
    import ApplicationServices as AS

    return hasattr(AS, "kAXTrustedCheckOptionTargetBundleIdentifier")


def is_accessibility_trusted(
    *, prompt_system: bool = False, target_pid: int | None = None,
) -> bool:
    """检查当前进程是否已获得 macOS 辅助功能（Accessibility）跨应用取词权限。

    :param prompt_system: 为 ``True`` 时请求系统将当前进程注册到辅助功能列表并弹出系统提示。
    :param target_pid: 可选目标进程。较新的 macOS 可以单独授权该进程对应的 App。
    :returns: 已获授权返回 ``True``，未获授权返回 ``False``。
    """
    try:
        import ApplicationServices as AS

        target_key = getattr(AS, "kAXTrustedCheckOptionTargetBundleIdentifier", None)
        if target_key is None:
            if prompt_system:
                return bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
            return bool(AS.AXIsProcessTrusted())

        if target_pid is None:
            target = AS.kAXTrustedCheckTargetAllApplications
        else:
            from AppKit import NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(target_pid)
            target = app.bundleIdentifier() if app is not None else None
            if not target:
                return False

        return bool(AS.AXIsProcessTrustedWithOptions({
            AS.kAXTrustedCheckOptionPrompt: prompt_system,
            target_key: target,
        }))
    except Exception:
        _LOGGER.debug("检查 macOS AXIsProcessTrusted 状态失败", exc_info=True)
        return False


def open_accessibility_settings() -> dict[str, Any]:
    """打开权限设置，并在旧版 macOS 上复制 Python 解释器路径。

    :returns: 包含当前 ``trusted`` 状态与已复制 ``executablePath`` 的字典。
    """
    scoped_access = supports_app_scoped_accessibility()
    real_exec = "" if scoped_access else get_resolved_python_executable()
    if real_exec:
        try:
            subprocess.run(
                ["/usr/bin/pbcopy"],
                input=real_exec,
                text=True,
                timeout=2.0,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            real_exec = ""
            _LOGGER.debug("通过 pbcopy 复制 Python 解释器路径失败", exc_info=True)

    trusted = is_accessibility_trusted(prompt_system=not scoped_access)

    try:
        subprocess.run(
            ["/usr/bin/open", _PRIVACY_SETTINGS_URL if scoped_access else _ACCESSIBILITY_SETTINGS_URL],
            capture_output=True,
            timeout=3.0,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        _LOGGER.warning("打开 macOS 系统辅助功能设置页面失败", exc_info=True)
        raise

    return {"trusted": trusted, "executablePath": real_exec}


def show_accessibility_guide_dialog(*, startup: bool = False) -> None:
    """在后台线程显示 macOS 辅助功能授权指引。

    :param startup: ``True`` 表示应用启动自检发现未授权时主动弹出；``False`` 表示用户从菜单栏主动打开。
    """

    def _run_dialog() -> None:
        trusted = is_accessibility_trusted(prompt_system=False)
        if startup and trusted:
            return

        scoped_access = supports_app_scoped_accessibility()
        button_label = "打开系统设置" if scoped_access else "复制路径并打开系统设置"
        if scoped_access:
            guide_text = (
                "1. 打开「隐私与安全 → 系统与App保护覆盖」。\n"
                "2. 点击「添加」，从「最近请求」选择启动脚本的「终端」。\n"
                "3. 点击「选取App」，添加需要划词的阅读应用，完成验证并允许随时控制该应用。\n"
                "4. 双击 launch.command，然后在已授权的应用中选中文字并按划词热键。"
            )
        else:
            guide_text = (
                "1. 打开「隐私与安全 → 辅助功能」。\n"
                "2. 开启启动脚本所用的终端，然后双击 launch.command。\n"
                "3. 如果重启后仍提示缺少权限，点击列表的「+」，按 Command+Shift+G，"
                "粘贴下方的解释器路径，再开启解释器权限并重启。\n"
                f"   {get_resolved_python_executable()}"
            )

        if trusted:
            header = "✅ 当前 macOS 辅助功能权限已就绪，跨应用划词可正常使用。"
        elif scoped_access:
            header = "按阅读应用配置划词权限"
        else:
            header = "⚠️ 当前尚未开启 macOS 辅助功能权限（跨软件读取选中词会被系统拦截）。"

        apple_script = (
            "on run argv\n"
            "  set dlgTitle to item 1 of argv\n"
            "  set dlgMsg to item 2 of argv\n"
            "  set actionLabel to item 3 of argv\n"
            "  set res to display dialog dlgMsg with title dlgTitle "
            'buttons {"关闭", actionLabel} default button actionLabel\n'
            "  return button returned of res\n"
            "end run"
        )
        try:
            completed = subprocess.run(
                [
                    "/usr/bin/osascript",
                    "-e",
                    apple_script,
                    "--",
                    "learn-english · macOS 辅助功能权限指引",
                    f"{header}\n\n{guide_text}",
                    button_label,
                ],
                capture_output=True,
                text=True,
                timeout=120.0,
                check=False,
            )
            if completed.stdout.strip() == button_label:
                open_accessibility_settings()
        except Exception:
            _LOGGER.debug("展示 macOS 辅助功能引导弹窗时忽略异常", exc_info=True)

    threading.Thread(
        target=_run_dialog,
        name="learn-english-ax-guide",
        daemon=True,
    ).start()


def handle_permission_guide_action(startup: bool = False) -> dict[str, Any]:
    """统一响应平台端口的权限引导请求。

    - ``startup=True``：较早版本在启动自检未授权时弹出授权指引；
    - ``startup=False``：打开系统设置页，较早版本同时复制解释器路径。

    :param startup: 是否为启动期主动引导。
    :returns: 包含当前 ``trusted`` 状态与 ``executablePath`` 的字典。
    """
    if startup:
        trusted = is_accessibility_trusted(prompt_system=False)
        if not trusted and not supports_app_scoped_accessibility():
            _LOGGER.warning("启动自检：当前尚未授予 macOS 辅助功能权限，正在显示授权指引")
            show_accessibility_guide_dialog(startup=True)
        return {
            "trusted": trusted,
            "executablePath": get_resolved_python_executable(),
        }
    return open_accessibility_settings()
