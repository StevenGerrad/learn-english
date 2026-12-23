#!/usr/bin/env bash
# learn-english macOS 启动与热重启入口（首次运行自动生成本地 Learn English.app 薄宿主，后续直接复用签名）
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON_BIN="$PROJECT_ROOT/.venv/bin/python"
APP_BUNDLE="$PROJECT_ROOT/Learn English.app"

if [[ ! -x "$PYTHON_BIN" ]]; then
    MSG="未找到 Python 虚拟环境：$PYTHON_BIN\n\n请先按 README.md 或 skill/learn-english-app-guide 创建 .venv 并安装项目依赖。"
    /usr/bin/osascript -e "display alert \"Learn English 启动失败\" message \"$MSG\" as warning" >/dev/null 2>&1 || true
    printf "%b\n" "$MSG" >&2
    exit 1
fi

cd "$PROJECT_ROOT"

# 若本地尚未生成 Learn English.app（或签名损坏），自动在 1 秒内就地构建；已存在则绝不重编以保护系统权限
"$PYTHON_BIN" "$PROJECT_ROOT/scripts/build_macos_app.py"

# 以独立 Learn English.app 身份拉起新实例（若已有旧实例运行，内部单实例机制将在 0.2s 内平滑接管并热重载最新代码）
/usr/bin/open -n "$APP_BUNDLE" --args --app-id learn-english

echo "Learn English.app 已在后台启动（重复运行本脚本或点击菜单栏「重启应用」可免重编热重载最新代码）。"
