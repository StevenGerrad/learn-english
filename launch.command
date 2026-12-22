#!/usr/bin/env bash
# learn-english macOS 后台静默启动与平滑重启入口（支持 Finder 双击或终端直接运行）
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "$0")" && pwd)"
PYTHON_BIN="$PROJECT_ROOT/.venv/bin/python"

if [[ ! -x "$PYTHON_BIN" ]]; then
    MSG="未找到 Python 虚拟环境：$PYTHON_BIN\n\n请先按 README.md 创建 .venv 并安装项目依赖。"
    /usr/bin/osascript -e "display alert \"learn-english 启动失败\" message \"$MSG\" as warning" >/dev/null 2>&1 || true
    printf "%b\n" "$MSG" >&2
    exit 1
fi

cd "$PROJECT_ROOT"
nohup "$PYTHON_BIN" -m backend.main --app-id learn-english >/dev/null 2>&1 &
disown 2>/dev/null || true

echo "learn-english 已在后台启动（右下角将弹出启动提示，重复运行本脚本可平滑重启）。"
