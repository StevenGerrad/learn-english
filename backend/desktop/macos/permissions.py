"""macOS 桌面适配层：``Learn English.app`` 全局划词权限自检、热重启与防遗忘配置引导。"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Any

from backend.common.logging import get_logger

_LOGGER = get_logger(__name__)

#: 旧版 macOS 系统设置 -> 隐私与安全性 -> 辅助功能 Deep Link
_ACCESSIBILITY_SETTINGS_URL = (
    "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
)
#: macOS 27.3+ 系统设置 -> 隐私与安全性（系统与 App 保护覆盖所在页）
_PRIVACY_SETTINGS_URL = "x-apple.systempreferences:com.apple.preference.security"

#: 标准本地薄原生宿主应用包名称
_APP_BUNDLE_NAME = "Learn English.app"


def get_project_root() -> Path:
    """返回当前项目根目录绝对路径。

    :returns: 项目根目录 :class:`Path`。
    """
    return Path(__file__).resolve().parents[3]


def get_app_bundle_path() -> Path:
    """返回当前运行或项目根目录下的 ``Learn English.app`` 路径。

    :returns: ``Learn English.app`` 路径对象。
    """
    env_bundle = os.environ.get("LEARN_ENGLISH_APP_BUNDLE", "").strip()
    if env_bundle:
        return Path(env_bundle)
    return get_project_root() / _APP_BUNDLE_NAME


def get_resolved_python_executable() -> str:
    """获取当前运行虚拟环境解析软链后的真实 Python 二进制绝对路径。

    :returns: 解析后的真实二进制路径字符串。
    """
    try:
        return str(Path(sys.executable).resolve())
    except Exception:
        return sys.executable


def supports_app_scoped_accessibility() -> bool:
    """检测当前 macOS 是否启用了 macOS 27.3+ 的「系统与 App 保护覆盖」权限模型。

    :returns: 支持新版权限接口返回 ``True``，否则返回 ``False``。
    """
    import ApplicationServices as AS

    return hasattr(AS, "kAXTrustedCheckOptionTargetBundleIdentifier")


def is_accessibility_trusted(
    *,
    prompt_system: bool = False,
    target_pid: int | None = None,
) -> bool:
    """检查当前进程是否已获得跨应用取词权限。

    - ``target_pid=None``：检查是否已获得全局跨应用权限（macOS 27.3+ 对应「覆盖系统保护」）；
    - ``target_pid=<pid>``：检查是否至少对当前前台目标进程拥有取词权限（同时兼容全局授权与按应用授权）。

    :param prompt_system: 为 ``True`` 时请求系统弹出权限提示。
    :param target_pid: 可选前台目标应用 PID。
    :returns: 已获授权返回 ``True``，否则返回 ``False``。
    """
    try:
        import ApplicationServices as AS

        target_key = getattr(AS, "kAXTrustedCheckOptionTargetBundleIdentifier", None)
        if target_key is None:
            if prompt_system:
                return bool(AS.AXIsProcessTrustedWithOptions({AS.kAXTrustedCheckOptionPrompt: True}))
            return bool(AS.AXIsProcessTrusted())

        # 全局权限已开启时直接放行一切应用（含无 bundleIdentifier 的命令行窗口）
        global_trusted = bool(
            AS.AXIsProcessTrustedWithOptions(
                {
                    AS.kAXTrustedCheckOptionPrompt: False,
                    target_key: AS.kAXTrustedCheckTargetAllApplications,
                }
            )
        )
        if global_trusted:
            return True

        if target_pid is None:
            if prompt_system:
                return bool(
                    AS.AXIsProcessTrustedWithOptions(
                        {
                            AS.kAXTrustedCheckOptionPrompt: True,
                            target_key: AS.kAXTrustedCheckTargetAllApplications,
                        }
                    )
                )
            return False

        from AppKit import NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(target_pid)
        target_bundle_id = app.bundleIdentifier() if app is not None else None
        if not target_bundle_id:
            return False

        return bool(
            AS.AXIsProcessTrustedWithOptions(
                {
                    AS.kAXTrustedCheckOptionPrompt: prompt_system,
                    target_key: target_bundle_id,
                }
            )
        )
    except Exception:
        _LOGGER.debug("检查 macOS AXIsProcessTrusted 状态失败", exc_info=True)
        return False


def restart_macos_application() -> None:
    """免重新编译热重启 ``Learn English.app``，自动由单实例接管机制平滑替换当前进程。

    在修改了 ``backend/`` 代码、``prompts/*.md`` 提示词、``config.toml`` 或完成系统权限配置后，
    调用本函数可在保持 ``.app`` 签名不变的前提下于 0.2s 内热重载全部变更。
    """
    app_bundle = get_app_bundle_path()
    try:
        if app_bundle.is_dir():
            subprocess.Popen(
                [
                    "/usr/bin/open",
                    "-n",
                    str(app_bundle),
                    "--args",
                    "--app-id",
                    "learn-english",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return

        subprocess.Popen(
            [sys.executable, "-m", "backend.main", "--app-id", "learn-english"],
            cwd=str(get_project_root()),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        _LOGGER.error("触发 macOS 应用热重启失败", exc_info=True)


def open_accessibility_settings() -> dict[str, Any]:
    """在访达中定位 ``Learn English.app``（方便拖入或点选）并打开对应的系统隐私与安全性设置页。

    :returns: 包含 ``trusted`` 状态与目标路径 ``executablePath`` 的字典。
    """
    scoped_access = supports_app_scoped_accessibility()
    app_bundle = get_app_bundle_path()
    target_path = str(app_bundle if app_bundle.is_dir() else Path(get_resolved_python_executable()))

    try:
        subprocess.run(
            ["/usr/bin/pbcopy"],
            input=target_path,
            text=True,
            timeout=2.0,
            check=False,
        )
    except Exception:
        _LOGGER.debug("复制应用路径到剪贴板时忽略异常", exc_info=True)

    # 若 Learn English.app 已生成，在 Finder 中高亮定位该 .app，用户可直接拖进系统设置列表
    if app_bundle.is_dir():
        try:
            subprocess.run(
                ["/usr/bin/open", "-R", str(app_bundle)],
                capture_output=True,
                timeout=3.0,
                check=False,
            )
        except Exception:
            pass

    trusted = is_accessibility_trusted(prompt_system=not scoped_access)
    settings_url = _PRIVACY_SETTINGS_URL if scoped_access else _ACCESSIBILITY_SETTINGS_URL
    try:
        subprocess.run(
            ["/usr/bin/open", settings_url],
            capture_output=True,
            timeout=3.0,
            check=False,
        )
    except Exception:
        _LOGGER.warning("打开 macOS 系统隐私设置页面失败", exc_info=True)

    return {"trusted": trusted, "executablePath": target_path}


def show_accessibility_guide_dialog(*, startup: bool = False) -> None:
    """在后台守护线程展示针对 ``Learn English.app`` 一次性全局授权的配置指引弹窗。

    :param startup: ``True`` 表示启动自检未获全局权限时主动弹出；``False`` 表示用户从菜单栏主动查看。
    """

    def _run_dialog() -> None:
        trusted = is_accessibility_trusted(prompt_system=False)
        if startup and trusted:
            return

        scoped_access = supports_app_scoped_accessibility()
        app_bundle = get_app_bundle_path()
        button_label = "定位 App 并打开系统设置"

        if trusted:
            header = "✅ Learn English 已拥有全局跨应用划词权限，可在全电脑任意软件中按热键划词。"
        else:
            header = "⚠️ Learn English 尚未配置全局跨应用划词权限（仅需首次配置一次）。"

        if scoped_access:
            guide_text = (
                "【macOS 27.3+ 一次性全局授权步骤】\n"
                "1. 点击下方按钮，会自动打开「隐私与安全性」并在访达中高亮 Learn English.app；\n"
                "2. 进入「系统与 App 保护覆盖」，点击「+」添加项目目录下的 Learn English.app（也可直接从访达拖入）；\n"
                "3. 在授权方式中选择「覆盖系统保护」（不要选“选取 App”，选全局覆盖即可在 Chrome / Edge / ChatGPT / PDF / IDE 等任意软件通用，且无需给终端授权）；\n"
                "4. 完成验证后，点击屏幕顶部菜单栏图标的「重启应用」即可永久生效。\n\n"
                f"应用位置：{app_bundle}"
            )
        else:
            guide_text = (
                "【macOS 辅助功能一次性授权步骤】\n"
                "1. 点击下方按钮打开「隐私与安全性 → 辅助功能」并在访达中高亮 Learn English.app；\n"
                "2. 点击列表左下角「+」添加 Learn English.app（或直接拖入列表）并开启开关；\n"
                "3. 完成后点击顶部菜单栏图标的「重启应用」即可永久生效。\n\n"
                f"应用位置：{app_bundle}"
            )

        apple_script = (
            "on run argv\n"
            "  set dlgTitle to item 1 of argv\n"
            "  set dlgMsg to item 2 of argv\n"
            "  set actionLabel to item 3 of argv\n"
            "  set res to display dialog dlgMsg with title dlgTitle "
            'buttons {"稍后配置", actionLabel} default button actionLabel\n'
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
                    "Learn English · macOS 全局划词权限指引",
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
            _LOGGER.debug("展示 macOS 权限引导弹窗时忽略异常", exc_info=True)

    threading.Thread(
        target=_run_dialog,
        name="learn-english-ax-guide",
        daemon=True,
    ).start()


def handle_permission_guide_action(startup: bool = False) -> dict[str, Any]:
    """统一响应平台端口的权限自检与引导请求。

    :param startup: ``True`` 表示启动期主动自检；``False`` 表示用户在卡片横幅主动点击跳转。
    :returns: 包含当前 ``trusted`` 状态与 ``executablePath`` 的字典。
    """
    if startup:
        trusted = is_accessibility_trusted(prompt_system=False)
        if not trusted:
            _LOGGER.warning("启动自检：Learn English 尚未获得全局划词权限，已弹出配置引导框")
            show_accessibility_guide_dialog(startup=True)
        return {
            "trusted": trusted,
            "executablePath": str(get_app_bundle_path()),
        }
    return open_accessibility_settings()
