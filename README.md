# learn-english

面向**原生英语思维培养**的轻量级桌面划词学习助手。阅读 PDF、网页或英文文档时，按下全局热键（Windows 默认 `Alt+Q`，macOS 默认 `Option+Q`）即可在鼠标旁打开 **English-First** 学习卡片。卡片支持流式渲染、后台词典核验和语音预热。

> 📖 **延伸阅读**：
> - **[英语原生学习方法论与分阶段设计](docs/learning-methodology.md)** —— 详细介绍本项目的分阶段学习路线、三层词汇体系（Tier 1 / 2 / 3）、词素与熟词锚定原理、有序语义演变链设计。
> - **[系统架构与接口契约](docs/architecture.md)** —— 后端分层架构、协议设计与模块边界说明。

---

## 核心特色设计

### 1. 原生优先（English-First）三模式智能卡片
- **自动区分三类学习粒度**：
  - **单词模式**：核心英文画面 + 熟词词素锚定（拒绝孤立背拉丁词根）+ 2–4 步有序语义演变链 + 高频搭配/同族词列表 + 职场与日常双场景例句。
  - **词组 / 搭配模式**：同时讲透**整组画面**与**逐个核心实词拆解**（自动跳过虚词，为每个核心词给出音标、层级与词素/词源锚点），解决“连续两个词都不认识”的痛点。
  - **整句模式**：简明英文改写 + 可复用语块拆解 + 口语连读/弱读提示 + 职场平行复用例句。
- **先英后中**：上半段使用平实高频英文建立直接语感，Markdown 虚线下方紧跟精简「中文速查」兜底。
- **自动语境感知**：划词时自动捕获同段前后最多 30 词语境（以 `[[target]]` 锚定），优先结合当下段落精准释义。

### 2. 两阶段多源防幻觉核验与权威内容补充
- **首轮极速流式，次轮后台静默审校**：首轮流式出卡不受外部检索拖慢；生成完毕后，后台自动并发检索已配置的多源权威词典：
  - **同源离线优先 + 在线兜底**：如 Wiktionary 配置了本地 StarDict 词库后亚毫秒级读取，本地不可用或未命中时自动降级在线接口；
  - **多源并发交叉核验**：支持接入 Merriam-Webster（韦氏权威词典）、FreeDictionaryAPI 等多态渠道；
  - **词组分词并发核验**：多词搭配整条未命中词典时，自动过滤虚词并发查核心实词，合并为单一审校流程。
- **分级交互反馈**：
  - 底栏顶缘细进度条实时呈现检索与核验进度，单源异常自动弹出短时报错飘条并记录日志；
  - **发现事实/词源幻觉**：弹出醒目偏差提示条，**5 秒倒计时自动替换为权威核验版**（支持点击按钮提前替换）；
  - **无幻觉但有高价值补充**：不打断阅读，透出按需刷新按钮由用户自主决定是否补充。

### 3. 屏内向右扩一倍延伸查阅（深度严格为 1）
- 阅读英文释义时遇到生词，直接在左侧主卡片中选中该词并再按 `Alt+Q`：
  - 窗口原地**向右扩一倍**展开并列延伸子屏（靠屏幕右边缘时自动左移防出屏）；
  - 右侧子屏**完全复用**流式出卡、点击发音与多源防幻觉核验流程，并自动携带左侧卡片的释义原句作为语境；
  - 右侧子屏禁止再次划选，严格控制递归深度为 1；按 `Esc` 先收起右侧子屏、再按收起整体，也可点击子屏独立关闭按钮或主屏关闭按钮（连带收起双屏）。

### 4. 统一自定义标签协议（`<speak>` + `<tier>`）
- 由 `backend/common/tag_protocol.py` 作为单一事实来源，同步驱动系统提示词、后端流式音频预热与前端防闪烁组件渲染：
  - **`<speak>`**：卡片内任意主词、搭配、同族词与完整例句均可点击即读；
  - **`<tier level="1|2|3">`** ：分色枚举徽章附带圆圈 `i` 悬停卡片，随时解释当前词汇层级对应的阶段 1–3 学习策略（详见 [学习方法论专篇](docs/learning-methodology.md)）。

### 5. 双引擎神经语音（开箱即用 Edge + 可选纯本地 Kokoro-82M）与优先级调度
- 默认开箱采用 `EdgeSpeechEngine`（微软在线神经语音，零模型下载即可朗读），同时支持一键切换为纯本地离线 `Kokoro-ONNX`（零网络波动），两者实现同一多态 `SpeechEngine` 协议。
- 支持流式阶段按卡片出现顺序并发预热、用户点击朗读即时插队抢占、单个单词音频异步落盘长期复用、3 秒超时告警与朗读中防重入轻提示。

### 6. 三层解耦配置与按天留存日志
- **本机私有环境变量**（`.env`：存放敏感 API Key 与本机离线词典**具体文件路径**）、**工程运行参数**（`config.toml`）、**公开词典业务渠道**（`grounding_sources.toml`，直接纳入版本控制）彻底分离，业务地址与本地路径零硬编码。
- 日志按 `{prefix}.{YYYY-MM-DD}.log` 分天记录（包含完整模型卡片输出与后台审校结果，便于学习复盘），新建当天日志时懒触发扫描并最多保留 **30 天**，同时自动屏蔽含密钥的第三方请求参数。

### 7. 轻量无感桌面交互
- Windows 双击 [launch.vbs](launch.vbs)，macOS 双击 [launch.command](launch.command)。右下角弹出 2.5 秒启动提示，重复双击会重启后台实例。
- 支持鼠标右下方跟随弹出、点击外部自动隐藏至系统托盘、右上角 📌 固定锁、标题栏拖动与右下角自由调节宽高。

---

## Windows 快速开始

完整安装、托盘操作、迭代更新、排障指引详见 **[Learn English App Guide (Windows)](skill/learn-english-app-guide/references/windows.md)**；可选扩展（本地离线 Kokoro 语音模型、韦氏 Key、Wiktionary 离线词库）详见 **[可选增强能力与离线数据准备](skill/learn-english-app-guide/references/optional-extensions.md)**。

### 1. 环境准备

- Windows 10 / 11（含 Edge WebView2 运行时）
- Python 3.12+
- Node.js 20+ 与 `pnpm`（仅首次或修改前端后构建静态资源时需要）

### 2. 初始化配置文件

公开的外部词典渠道已直接内置于受 Git 跟踪的 [grounding_sources.toml](grounding_sources.toml) 中；本地仅需准备被 `.gitignore` 排除的 `.env`（及可选 `config.toml`）：

```powershell
# 1) 本机私有凭证与离线词典文件路径配置：填入 DEEPSEEK_API_KEY（必填），以及可选的韦氏 Key 与离线词典具体文件路径
Copy-Item .env.example .env

# 2) 工程运行配置（可选，不复制则直接采用 config.example.toml 默认值：默认在线 edge 语音 + Alt+Q 热键）
Copy-Item config.example.toml config.toml
```

> **可选免费权威词源增强（均在 `.env` 中填写，详见 [optional-extensions.md](skill/learn-english-app-guide/references/optional-extensions.md)）**：
> - **本地离线 StarDict**：将具体的词典文件路径（精确到 `.ifo` 或 `.dict.dz` 文件，例如 `WIKTIONARY_OFFLINE_PATH=F:\dicts\en-en\en-en.ifo`）填入 `.env`，即可启用亚毫秒级本地查词与词源核验；
> - **Merriam-Webster（韦氏词典）**：可在 [dictionaryapi.com](https://dictionaryapi.com/register/index) 免费注册非商用 Collegiate Dictionary Key（1,000 次/天），填入 `.env` 中的 `MERRIAM_WEBSTER_API_KEY=` 后自动参与并发核验。

### 3. 安装依赖并构建前端

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\pip.exe install -e .
pnpm --dir frontend install
pnpm --dir frontend run build
```

> **可选：启用纯本地离线 Kokoro 语音**（默认已配置开箱即用的在线 `edge` 语音，可按需切换）：
> 1. 安装可选依赖：`.\.venv\Scripts\pip.exe install -e ".[kokoro]"`
> 2. 按 [optional-extensions.md](skill/learn-english-app-guide/references/optional-extensions.md) 下载 `kokoro-v1.0.int8.onnx` 与 `voices-v1.0.bin` 放入 `models/kokoro/`，并将 `config.toml` 中 `[speech] engine` 改为 `"kokoro"`。

### 4. 启动应用

- **双击后台启动（推荐）**：
  直接双击项目根目录的 **[launch.vbs](launch.vbs)**：
  1. 屏幕右下角弹出 **2.5 秒迷你启动提示**，主卡片静默待命；
  2. 在任意阅读软件中选中英文按 `Alt+Q` 唤起卡片；在卡片英文释义中选中生词再按 `Alt+Q` 向右扩一倍延伸查阅；
  3. 日志自动按天保存在 `logs/learn-english.YYYY-MM-DD.log`（最多保留 30 天）。
- **仅启动本地 Web 服务（调试模式，浏览器访问 `http://127.0.0.1:18765`）**：
  ```powershell
  .\.venv\Scripts\python.exe -m backend.main --server-only
  ```

---

## macOS 快速开始

完整安装、App 打包、全局授权、日常使用与免重授权代码热更新指南详见 **[Learn English App Guide (macOS)](skill/learn-english-app-guide/references/macos.md)**。

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -e .
pnpm --dir frontend install
pnpm --dir frontend run build
chmod +x launch.command
```

1. **初始化配置**：将 `.env.example` 复制为 `.env` 并填写 `DEEPSEEK_API_KEY`（默认在线 `edge` 语音与在线词典核验即可开箱使用；如需启用本地 Kokoro 语音、韦氏 Key 或离线 StarDict 词库，详见 **[optional-extensions.md](skill/learn-english-app-guide/references/optional-extensions.md)**）。
2. **构建并启动独立 App**：双击 [launch.command](launch.command)（首次运行会在 1 秒内自动于项目根目录生成薄原生宿主 **`Learn English.app`** 并启动；之后可直接双击 **`Learn English.app`** 启动，或点顶部菜单栏「重启应用」热重载代码变更）。
3. **一次性全局划词授权（每台 Mac 仅首次需要）**：
   - **macOS 27.3+**：打开 **系统设置 → 隐私与安全性 → 系统与 App 保护覆盖**，点击 `+` 添加项目根目录下的 **`Learn English.app`**，选择 **「覆盖系统保护」**（一次授权覆盖全电脑任意浏览器、PDF 阅读器与编辑器，无需给终端授权）；
   - **较早版本 macOS**：打开 **系统设置 → 隐私与安全性 → 辅助功能**，添加并开启 **`Learn English.app`**；
   - 授权完成后，点击顶部菜单栏图标的 **「重启应用」** 即可在任意软件中选中英文按 `Option + Q` 划词。

## 运行单元测试

```powershell
$env:PYTHONPATH = "."
$tests = Get-ChildItem -Path backend/test -Recurse -Filter "test_*.py" | ForEach-Object { $_.FullName }
.\.venv\Scripts\python.exe -m unittest -v $tests
```

## 开源协议

[MIT License](LICENSE)
