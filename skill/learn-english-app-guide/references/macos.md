# macOS 版安装、打包、全局权限、启动与迭代更新子流程

本子流程适用于 macOS（含引入「系统与 App 保护覆盖」的 **macOS 27.3+** 及使用传统「辅助功能」的较早 macOS 版本）。

---

## 一、首次环境初始化与最小可用配置

在项目根目录执行以下步骤（仅首次拉取仓库或重建虚拟环境时需要）：

### 1. 创建 Python 3.12+ 虚拟环境并构建前端
```bash
# 1) 使用本机 Python 3.12+（如 3.12 / 3.13）创建虚拟环境并安装依赖（自动安装 pywebview 与 pyobjc）
python3 -m venv .venv
./.venv/bin/pip install --upgrade pip
./.venv/bin/pip install -e .

# 2) 构建前端静态资源至 frontend/dist/
pnpm --dir frontend install
pnpm --dir frontend run build

# 3) 确保启动脚本具备可执行权限
chmod +x launch.command
```

### 2. 初始化 `.env` 与 `config.toml`（最小配置即可运行）
1. **`.env`**（复制自 `.env.example`）：
   - 必填：`DEEPSEEK_API_KEY=sk-...`；
   - 可选留空：`MERRIAM_WEBSTER_API_KEY=` 与 `WIKTIONARY_OFFLINE_PATH=` 保持留空即可（系统会自动跳过韦氏，并使用免密钥的 Wiktionary 在线接口 + FreeDictionaryAPI 完成防幻觉核验）。
2. **`config.toml`**（可选，复制自 `config.example.toml`）：
   - 默认配置即使用在线 `edge` 语音（`[speech] engine = "edge"`），无需下载本地模型即可开箱朗读；如需启用纯本地离线 Kokoro 语音、韦氏 Key 或 Wiktionary 本地离线词库，见 **[optional-extensions.md](./optional-extensions.md)**；
   - macOS 默认热键位于 `[desktop.macos]` 下的 `hotkey = "option+q"`（界面自动展示为 `Option + Q`；如需更换双键热键如 `option+d`，修改此项后重启应用即可全界面联动生效）。

---

## 二、`Learn English.app` 薄原生宿主打包

项目提供 `scripts/build_macos_app.py`，在项目根目录生成唯一一个约 **60KB** 的独立原生宿主包 **`Learn English.app`**（已被 `.gitignore` 排除，不在工作区留下任何编译临时文件）：

```bash
./.venv/bin/python scripts/build_macos_app.py
```

- **设计原理**：`Learn English.app` 拥有独立应用身份（`CFBundleIdentifier = com.learn-english.desktop`），运行时通过 `dlopen` 动态加载当前目录 `.venv` 并直接运行工作区内的实时代码与配置，**不拷贝 `.venv` 或业务源码**。
- **幂等保护**：当 `Learn English.app` 已存在且签名完好时，重复运行该脚本（或运行 `launch.command`）会直接打印 `[skip]` 并复用现有 `.app`，绝不重写二进制签名。

---

## 三、一次性全局划词权限配置（每台 Mac 仅需首次做一次）

为了让 `Option + Q` 能在全电脑**任意软件**（Chrome、Edge、Safari、ChatGPT、Preview/Skim PDF、VS Code、未来新安装的任何软件）中直接读取选中词及前后 ±30 词语境，且**不给 `Terminal（终端）` 开启高危全局权限**，请直接对 **`Learn English.app`** 单独授予一次全局权限：

### 场景 A：macOS 27.3 及更新版本（「系统与 App 保护覆盖」）
1. 启动一次 `Learn English.app`（未授权时会自动弹出指引框，点击 **「定位 App 并打开系统设置」**；也可手动打开 **系统设置 → 隐私与安全性 → 系统与 App 保护覆盖**）。
2. 点击列表左下角的 **`+`**（添加），选择项目根目录下的 **`Learn English.app`**（也可直接从访达把 `Learn English.app` 拖进列表）。
3. 在弹出的授权范围选项中，选择 **「覆盖系统保护」**（**注意：不要选“选取 App”**，选“覆盖系统保护”才能一次配置覆盖全电脑所有软件，无需逐个添加阅读器）。
4. 按系统提示完成密码或触控 ID 验证。
5. 点击屏幕顶部菜单栏中的 `Learn English` 图标 → 选择 **「重启应用（热加载配置/代码）」**（或双击 `launch.command`），让新权限立即生效。

> *注：如果此前测试时曾在「系统与 App 保护覆盖」中给 `终端 (Terminal)` 添加过临时权限，可在列表中将 `终端` 移除，保持终端权限干净。*

### 场景 B：macOS 26 及更早版本（「辅助功能」）
1. 打开 **系统设置 → 隐私与安全性 → 辅助功能**。
2. 点击 **`+`** 添加项目根目录下的 **`Learn English.app`** 并打开右侧开关。
3. 点击顶部菜单栏图标的 **「重启应用（热加载配置/代码）」** 即可生效。

---

## 四、日常启动与操作方式（支持纯 App 直接启动）

完成首次构建与授权后，日常可任选以下方式使用：

1. **直接以 App 方式启动（推荐日常使用）**：
   - 在访达（Finder）项目根目录直接双击 **`Learn English.app`**（也可将其替身/快捷方式拖到 Dock 栏，或用 Spotlight 聚焦搜索 `Learn English` 回车启动）；
   - 启动后不占用 Dock 栏，常驻屏幕右上角**顶部状态菜单栏**，屏幕右下角会弹出 2.5 秒绿色 `learn-english 已启动 · Option + Q 划词` 提示；
   - **已在后台运行时再次双击 `Learn English.app`**：会自动唤出并显示学习卡片主窗口。
2. **通过顶部菜单栏图标控制**：
   - 点击右上角菜单栏卡片图标，可随时执行：**显示学习卡片**、**隐藏窗口**、**重启应用（热加载配置/代码）**、**全局划词权限指引...**、**退出**。
3. **通过 `launch.command` 脚本启动或热重启**：
   - 在 Finder 双击 `launch.command` 或终端执行 `./launch.command`：若本地还没有 `Learn English.app` 会自动先构建，随后以 `Learn English.app` 身份启动（若已在运行则在 0.2 秒内平滑接管重启）。

---

## 五、持续开发迭代与更新机制（零冗余文件 & 免重新添加权限）

得益于「薄原生宿主 + 外挂工作区源码」设计，**99% 的日常开发迭代完全不需要重新打包 `.app`，因此 `.app` 签名哈希（`cdhash`）不会改变，macOS 系统权限永久保持有效，绝不需要重新授权**：

| 你修改的内容 | 如何让更新生效 | 是否产生多余文件 | 是否需要重新配置 macOS 权限 |
| :--- | :--- | :--- | :--- |
| **后端 Python 代码** (`backend/**/*.py`) | 点击顶部菜单栏 **「重启应用」**（或运行 `./launch.command`） | 否 | **不需要**（`.app` 签名未变） |
| **提示词资产** (`prompts/*.md`) | 点击顶部菜单栏 **「重启应用」**（或运行 `./launch.command`） | 否 | **不需要** |
| **配置文件** (`config.toml` / `.env` / `grounding_sources.toml`) | 点击顶部菜单栏 **「重启应用」**（或运行 `./launch.command`） | 否 | **不需要** |
| **前端界面代码** (`frontend/src/**`) | 执行 `pnpm --dir frontend run build` 更新 `frontend/dist/`（窗口下次加载或点「重启应用」即生效） | 否（原地覆盖 `frontend/dist/`） | **不需要** |
| **在 `.venv` 中新增了 pip 依赖** | `./.venv/bin/pip install ...` 后点菜单栏 **「重启应用」** | 否 | **不需要** |
| **修改了 App 图标、`Info.plist` 或更换了底层 Python 大版本环境** | 执行 `./.venv/bin/python scripts/build_macos_app.py --rebuild` 原地覆盖重建同一个 `Learn English.app` | 否（原地替换同一个 `.app`） | **需要 1 次**（因 `--rebuild` 重签了宿主二进制，在系统设置重新确认一次即可） |

---

## 六、运行状态自检与故障排查

1. **一键检查运行与权限状态**：
   应用运行期间在终端执行：
   ```bash
   curl -fsS http://127.0.0.1:18765/api/config
   ```
   - `hotkey`: `"option+q"`，`hotkey_label`: `"Option + Q"`，`hotkey_active`: `true` → 热键正常监听；
   - `accessibility_trusted`: `true` → 全局跨应用划词权限已就绪（若刚在系统设置开完权限仍显示 `false`，说明尚未重启进程刷新 macOS 权限缓存，点一次菜单栏「重启应用」即可变为 `true`）；
   - `api_key_configured`: `true` → `.env` 中的大模型密钥已正常加载。
2. **核查进程是否确以独立 `Learn English.app` 身份运行**：
   ```bash
   PID=$(ps -axo pid=,command= | grep "Learn English.app/Contents/MacOS/LearnEnglish" | grep -v grep | awk '{print $1}' | head -n 1)
   lsappinfo info "$PID"
   ```
   输出应包含 `bundleID="com.learn-english.desktop"`。
3. **查看按天留存日志**（最多自动保留 30 天，含完整模型输出、取词通道命中日志与审校记录）：
   ```bash
   tail -n 50 logs/learn-english.$(date +%Y-%m-%d).log
   ```
4. **运行全量单元测试**：
   ```bash
   PYTHONPATH=. ./.venv/bin/python -m unittest -v $(find backend/test -name "test_*.py" | sort)
   ```
