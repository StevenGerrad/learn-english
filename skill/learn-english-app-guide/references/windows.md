# Windows 版安装、启动、迭代更新与排障子流程

本子流程适用于 Windows 10 / 11 桌面环境。

---

## 一、首次环境初始化与最小可用配置

在项目根目录（PowerShell）执行以下步骤（仅首次拉取仓库或重建虚拟环境时需要）：

### 1. 环境准备
- **操作系统**：Windows 10 / 11（内置或已安装 Microsoft Edge WebView2 运行时）
- **Python**：3.12 及以上（可通过 `py -3.12 --version` 确认）
- **Node.js & pnpm**：Node.js 20+ 与 `pnpm`（仅首次或修改前端代码后构建静态资源时需要）

### 2. 创建 Python 虚拟环境并构建前端
```powershell
# 1) 创建并安装基础运行依赖（默认使用零下载开箱即用的在线 Edge TTS）
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -e .

# 2) 构建前端静态资源至 frontend/dist/
pnpm --dir frontend install
pnpm --dir frontend run build
```

> **提示**：如果你计划使用纯本地离线神经语音（Kokoro-ONNX），需要额外安装 `.[kokoro]` 可选依赖并放置模型文件；详见 **[可选增强能力与离线数据准备](./optional-extensions.md)**。

### 3. 初始化 `.env` 与可选 `config.toml`（最小配置即可运行）
1. **`.env`**（复制自 `.env.example`）：
   ```powershell
   Copy-Item .env.example .env
   ```
   - **必填**：`DEEPSEEK_API_KEY=sk-...`；
   - **可选留空**：`MERRIAM_WEBSTER_API_KEY=` 与 `WIKTIONARY_OFFLINE_PATH=` 保持留空即可（系统会自动跳过韦氏，并使用免密钥的 Wiktionary 在线接口 + FreeDictionaryAPI 完成防幻觉核验）。
2. **`config.toml`**（可选，复制自 `config.example.toml`）：
   - 不复制时默认直接采用 `config.example.toml`（默认 `[speech] engine = "edge"`，无需下载本地语音模型即可开箱朗读）；
   - Windows 默认全局划词热键位于 `[desktop.windows]` 下的 `hotkey = "alt+q"`（界面自动展示为 `Alt + Q`；如需更换热键如 `ctrl+shift+q`，复制为 `config.toml` 后修改此项并重启生效）。

> **需要启用本地离线语音（Kokoro）、韦氏权威词典 Key 或 Wiktionary 本地离线 StarDict 词库？**
> 👉 请按需阅读跨平台通用扩展指南：**[optional-extensions.md](./optional-extensions.md)**

---

## 二、日常启动、系统托盘与开机自启

1. **推荐启动方式（无黑框后台静默启动）**：
   - 直接双击项目根目录的 **[launch.vbs](../../../launch.vbs)**（底层调用 `.venv\Scripts\pythonw.exe -m backend.main --app-id learn-english`）；
   - 启动后屏幕右下角弹出 **2.5 秒迷你启动提示**（`learn-english 已启动 · Alt + Q 划词`），主卡片静默待命；
   - **平滑接管重启**：已在后台运行时再次双击 `launch.vbs`，程序会通过内核命名事件与 `--app-id learn-english` 自动优雅关闭旧实例并重启，绝不残留重复后台进程。
2. **系统托盘菜单控制**：
   - 常驻 Windows 系统托盘（任务栏右下角），右键或点击托盘图标支持：**显示学习卡片**（默认双击动作）、**隐藏窗口**、**退出**。
3. **可选：设置开机自启**：
   - 右键 `launch.vbs` → **创建快捷方式**；
   - 按 `Win + R` 输入 `shell:startup` 打开启动文件夹，将快捷方式移入其中即可实现登录自动静默启动。
4. **仅启动本地 Web 服务（调试模式）**：
   ```powershell
   .\.venv\Scripts\python.exe -m backend.main --server-only
   ```
   浏览器访问 `http://127.0.0.1:18765` 即可独立调试前端与后端接口（不启动桌面窗口与全局热键）。

---

## 三、划词取词机制与权限边界

1. **混合取词策略（`selection_mode = "hybrid"`）**：
   - 默认优先通过 Windows UI Automation（UIA）直接读取选中文本及同段前后 ±30 词语境；
   - 在浏览器 PDF 阅读器或部分未暴露 UIA 选区的软件中，自动降级为**无痕剪贴板还原**（读取后自动恢复原剪贴板内容）；
   - 如在特定软件中遇到取词异常，可在 `config.toml` 的 `[desktop]` 下将 `selection_mode` 切换为 `"uia"` 或 `"clipboard"`。
2. **UIPI 跨权限隔离边界**：
   - Windows 不像 macOS 需要系统隐私白名单，常规软件均可直接全局取词；
   - 但如果**目标软件以「以管理员身份运行」启动**，而 `launch.vbs` 以普通用户权限运行，Windows 安全机制（UIPI）会拦截跨权限热键与取词。如需在管理员窗口中划词，请保持同一权限级别。

---

## 四、持续开发迭代与更新生效对照表

| 你修改的内容 | 如何让更新生效 | 是否产生多余文件 |
| :--- | :--- | :--- |
| **后端 Python 代码** (`backend/**/*.py`) | 再次双击 `launch.vbs` 自动平滑接管重启 | 否 |
| **提示词资产** (`prompts/*.md`) | 再次双击 `launch.vbs` 自动平滑接管重启 | 否 |
| **配置文件** (`config.toml` / `.env` / `grounding_sources.toml`) | 再次双击 `launch.vbs` 自动平滑接管重启 | 否 |
| **前端界面代码** (`frontend/src/**`) | 执行 `pnpm --dir frontend run build` 更新 `frontend/dist/`，随后重新唤起卡片或双击 `launch.vbs` | 否（原地覆盖 `frontend/dist/`） |
| **在 `.venv` 中新增了 pip 依赖** | `.\.venv\Scripts\pip.exe install ...` 后双击 `launch.vbs` | 否 |

---

## 五、运行状态自检与故障排查

1. **一键检查服务配置与健康状态**（应用运行期间在 PowerShell 执行）：
   ```powershell
   Invoke-RestMethod http://127.0.0.1:18765/api/config
   Invoke-RestMethod http://127.0.0.1:18765/api/health
   ```
   - `hotkey`: `"alt+q"`，`hotkey_label`: `"Alt + Q"`，`hotkey_active`: `true` → 热键监听正常；
   - `api_key_configured`: `true` → `.env` 中的大模型密钥已正常加载；
   - `speech_engine` → 当前生效语音引擎（`"edge"` 或 `"kokoro"`）。
2. **热键无响应或冲突**：
   - 常见于输入法、QQ/微信或显卡控制面板占用了 `Alt + Q`；
   - 在 `config.toml` 的 `[desktop.windows]` 下更换 `hotkey`（如改为 `"ctrl+shift+q"`），保存后双击 `launch.vbs` 重启。
3. **PDF 或特定编辑器中划词为空**：
   - 尝试在 `config.toml` 的 `[desktop]` 下将 `selection_mode` 改为 `"clipboard"`，重启后重试。
4. **查看按天留存日志**（最多自动保留 30 天，含完整模型输出、取词通道命中日志与审校记录）：
   ```powershell
   Get-Content -Tail 50 "logs\learn-english.$(Get-Date -Format 'yyyy-MM-dd').log"
   ```
5. **运行全量单元测试**：
   ```powershell
   $env:PYTHONPATH = "."
   $tests = Get-ChildItem -Path backend/test -Recurse -Filter "test_*.py" | ForEach-Object { $_.FullName }
   .\.venv\Scripts\python.exe -m unittest -v $tests
   ```
