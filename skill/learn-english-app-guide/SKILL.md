---
name: learn-english-app-guide
description: >-
  Learn English 桌面划词学习助手的全生命周期使用与工程运维指南。当用户或代理需要安装环境、
  初始化或修改配置（.env / config.toml / prompts / grounding_sources.toml）、构建或启动应用、
  配置操作系统全局划词权限、启用可选扩展（本地 Kokoro 离线语音模型、韦氏词典 Key、Wiktionary 离线 StarDict 词库）、
  了解日常卡片与双屏延伸交互、在代码/提示词迭代后执行热更新，或排查无法取词、热键冲突、语音异常与日志时，激活并阅读本 Skill。
---

# Learn English App Guide

本 Skill 覆盖 `learn-english` 项目的**安装部署、配置分层、应用启动、日常操作交互、开发迭代热更新与故障排查**全流程（英语原生学习方法论本身详见仓库 `docs/learning-methodology.md`）。

---

## 1. 四层配置与资产职责总览

修改任何配置前，严格按以下四层边界定位文件，切勿混写：

| 层级 | 文件路径 | Git 跟踪 | 职责与典型修改场景 |
| :--- | :--- | :--- | :--- |
| **1. 本机私有凭证** | `.env`（模板 `.env.example`） | 否（已忽略） | 存放 `DEEPSEEK_API_KEY`（必填），以及可选的 `MERRIAM_WEBSTER_API_KEY` 和本机 StarDict 离线词典具体文件路径 `WIKTIONARY_OFFLINE_PATH`（留空自动走免密钥在线词典核验）。 |
| **2. 工程运行参数** | `config.toml`（模板 `config.example.toml`） | 否（仅模板入库） | 管理模型超时/温度、语音引擎（默认开箱即用的在线 `edge`，可按需切换本地离线 `kokoro`）、端口、悬浮窗尺寸，以及按平台隔离的热键 `[desktop.windows]`（默认 `alt+q`）与 `[desktop.macos]`（默认 `option+q`）。 |
| **3. 公开提示词资产** | `prompts/*.md` | **是** | 跨平台通用的纯 Markdown 系统提示词（`lookup_card.md` 首轮三模式学习卡片、`card_audit.md` 次轮防幻觉审校）；末尾 `{{TAG_PROTOCOL_RULES}}` 由加载器自动注入标签协议。 |
| **4. 公开词典渠道** | `grounding_sources.toml` | **是** | 声明 Wiktionary、Merriam-Webster、FreeDictionaryAPI 等外部权威词典接口模板与 `.env` 变量引用名，不含明文密钥。 |

---

## 2. 日常核心交互操作指南

1. **跨软件全局划词唤起**：
   - 在任意浏览器（Chrome / Edge / Safari）、对话软件（ChatGPT 等）、PDF 阅读器或代码编辑器中选中英文单词、短语或整句，按下当前平台配置的全局热键（macOS 默认 **`Option + Q`**，Windows 默认 **`Alt + Q`**）；
   - 悬浮卡片自动在鼠标右下方弹出（贴近屏幕边缘时自动翻转防出屏），并自动携带同段落前后最多 ±30 词的 `[[target]]` 上下文语境流式生成卡片。
2. **屏内向右 2x 双屏延伸查阅（递归深度严格为 1）**：
   - 阅读左侧主卡片英文释义时遇到生词，直接在主卡片中选中该词并**再次按下划词热键**；
   - 窗口原地向右扩宽一倍展开右侧只读延伸子屏（复用完整流式查词、发音与防幻觉核验）；
   - 按 `Esc` 键遵循分级收起：双屏状态下第一次按 `Esc` 仅收起右侧子屏，第二次按 `Esc` 隐藏整个悬浮窗。
3. **窗口控制与辅助交互**：
   - **点击发音**：点击卡片中任意高亮 `<speak>` 词句即时朗读，顶栏可一键切换 `US` / `UK` 口音与 `A-` / `A+` 字号；
   - **防幻觉审校反馈**：底栏细进度条完成后，若检测到事实/词源幻觉会弹出 5 秒倒计时自动替换条；若无幻觉但有权威补充则透出按需刷新按钮；
   - **固定锁与拖拽缩放**：默认点击卡片外部自动隐藏；点击顶栏图钉按钮可锁定常驻；按住顶栏空白处拖动位置，按住右下角斜纹手柄自由调节宽高。

---

## 3. 按操作系统进入平台子流程

请根据当前所在的操作系统，按需读取对应的子流程手册完成安装、打包、权限配置、启动与迭代更新：

- **macOS 平台（含 `Learn English.app` 薄原生宿主打包、macOS 27.3+ 全局权限配置、免重授权代码热更新与排障）**：
  👉 阅读 **[references/macos.md](./references/macos.md)**
- **Windows 平台（含 `.venv` 初始化、`launch.vbs` 静默单实例启动、系统托盘、UIPI 权限边界、迭代热更新与排障）**：
  👉 阅读 **[references/windows.md](./references/windows.md)**

---

## 4. 按需启用可选增强能力（Windows / macOS 通用）

首次安装只需在 `.env` 中配置 `DEEPSEEK_API_KEY` 即可开箱使用（默认在线 `edge` 语音 + 在线词典核验）。当用户需要进一步配置以下可选扩展时，请阅读跨平台通用指引：
- 切换纯本地离线 **Kokoro-ONNX** 神经语音（含 `.[kokoro]` 安装与权重文件下载放置）；
- 申请并配置免费 **Merriam-Webster（韦氏词典）** API Key；
- 下载并配置 **Wiktionary 本地离线 StarDict 词库**；
- 切换其他 OpenAI 兼容大模型。

👉 阅读 **[references/optional-extensions.md](./references/optional-extensions.md)**
