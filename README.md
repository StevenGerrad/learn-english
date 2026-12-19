# learn-english

轻量级开源英语原生学习桌面划词助手：在阅读 PDF、网页或英文文档时按下全局热键（默认 `Alt+Q`），弹出可调节字号与宽度的悬浮卡片，实时流式渲染 **Markdown + `<speak>`** 学习笔记，并支持点击任意单词、同族词或完整例句即时朗读。

## 核心特性

- **极简无冗余**：无数据库、无卡片收藏去重、无 LLM 持久化缓存，每次划词实时流式生成。
- **流式 Markdown + 统一自定义标签协议**：由 `backend/common/tag_protocol.py` 统一维护 `<speak>` 标签规范（同步驱动提示词、后端并发预热与前端防闪烁渲染），支持边生成边渲染、点击任意英文词句即刻发音。
- **纯本地离线 Kokoro-82M 语音**：默认使用本地 `Kokoro-ONNX`（零网络波动、支持流式并发预热与单词本地落盘），同时保留 `EdgeSpeechEngine` 多态实现，可在 `config.toml` 按需切换。
- **密钥与配置彻底隔离**：支持多个提供方密钥（`<PROVIDER>_API_KEY`），统一存于本地被 Git 忽略的 `.env` 文件，偏好配置存于 `config.toml`。

## 快速开始

### 1. 环境准备

- Windows 10 / 11（含 Edge WebView2 运行时）
- Python 3.12+
- Node.js 20+ 与 `pnpm`（仅首次构建前端静态资源时需要）

### 2. 配置密钥与偏好

项目根目录的 `.env` 已被 `.gitignore`（`*.env`）排除，用于集中存放一个或多个私有访问密钥（例如 `DEEPSEEK_API_KEY`、`OPENAI_API_KEY`），使用 Python 标准库直接解析，**无需额外依赖**：

```powershell
# 若本地尚无 .env，可从模板复制；本仓库已为你预置空白 .env，直接填入 Key 即可
Copy-Item .env.example .env
```

如需自定义模型、Prompt、热键或默认口音，可复制模板：

```powershell
Copy-Item config.example.toml config.toml
```

### 3. 安装依赖并构建前端

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip.exe install -e .
pnpm --dir frontend install
pnpm --dir frontend run build
```

> 可选：如需启用本地离线 `Kokoro-ONNX` 语音，执行 `.\.venv\Scripts\pip.exe install -e ".[kokoro]"` 并将 `kokoro-v1.0.onnx` 与 `voices-v1.0.bin` 放入 `models/kokoro/`。

### 4. 启动应用

- **双击后台启动（推荐，无需记命令）**：
  直接双击项目根目录的 **[launch.vbs](launch.vbs)**，程序将以无黑框方式在后台启动：
  1. 启动完成后屏幕右下角弹出 **2.5 秒自动消失的迷你提示条**（`learn-english 已启动 · ALT+Q 划词`），主卡片默认静默待命。
  2. 选中任意英文按 `Alt+Q` 立即在鼠标右下方弹出卡片；点击卡片外部空白区域会自动隐藏回托盘（如需常驻对照，可点亮右上角 📌 固定开关）。
  3. 拖动顶部标题栏可移动位置，拖动右下角手柄可自由调节宽高度；右键右下角系统托盘图标可「显示学习卡片 / 隐藏窗口 / 退出」。
  4. 后台运行日志自动记录在 `logs/learn-english.log`（已被 `.gitignore` 排除）；再次双击会自动接管重启旧实例并重新注册热键。
- **仅启动本地 Web 服务模式（命令行调试备选，浏览器访问 `http://127.0.0.1:18765`）**：
  ```powershell
  .\.venv\Scripts\python.exe -m backend.main --server-only
  ```

## 运行单元测试

```powershell
$env:PYTHONPATH = "."
$tests = Get-ChildItem -Path backend/test -Recurse -Filter "test_*.py" | ForEach-Object { $_.FullName }
.\.venv\Scripts\python.exe -m unittest -v $tests
```

## 开源协议

[MIT License](LICENSE)
