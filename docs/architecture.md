# learn-english 系统架构文档

## 1. 项目定位与演进策略

`learn-english` 是一个面向英语学习者的轻量级开源桌面划词助手，重点服务于 Windows 端阅读 PDF 电子书、网页文章与英文文档的场景。

项目遵循「**先本地个人助手快速验证，再演进扩展**」的工程策略：
- 一期聚焦于本地桌面闭环：直接依托本地 Python 3.12 + React (TSX) + WebView2 构建可每日高频使用的个人学习工具，不引入服务端部署、账号体系或高并发复杂性。
- 前后端通过清晰的 HTTP/SSE 契约解耦，未来如需迁移至 Tauri 等原生桌面壳，前端 TSX 组件可几乎零改动复用。

---

## 2. 一期功能边界（v0.1）

一期坚持做减法，只把 3 件核心事情做到极致：
1. **全局快捷键划词唤起**：在任意软件（如 Edge PDF 阅读器、浏览器、编辑器）中选中英文单词或整句，按下全局热键（默认 `Alt+Q`）呼出置顶悬浮卡片。
2. **流式 Markdown + 自定义标签渲染**：后端调用 `deepseek-chat` 实时流式输出 Markdown 笔记，前端边生成边渲染，支持字号与窗口宽度自由调节。
3. **点击即读的本地神经语音**：卡片内任意被 `<speak>` 包裹的单词、同族词或完整英文例句，点击后由本地 TTS 引擎快速合成并朗读（支持美音 `us` / 英音 `uk` 切换）。

**一期明确不做**：
- 不做 SQLite 等持久化数据库。
- 不做生词本收藏、去重更新或复习调度。
- 不做 LLM 响应持久化缓存——每次划词均实时流式生成。

---

## 3. 系统分层与模块依赖图

系统采用单向依赖的四层架构，严格避免循环依赖：

```mermaid
flowchart TD
    subgraph Interactive["交互层 (Presentation)"]
        FE["frontend/ (React + TSX + Tailwind)"]
        DSK["backend/desktop/ (热键 / 剪贴板 / 托盘 / WebView2)"]
    end

    subgraph Access["接入层 (API)"]
        API["backend/api/ (FastAPI SSE & TTS 路由)"]
    end

    subgraph Service["服务层 (Services & Contracts)"]
        LKP["backend/lookup/ (LookupService Protocol & 流式适配)"]
        SPH["backend/speech/ (SpeechService Protocol & 内存 LRU)"]
    end

    subgraph Common["公共层 (Common)"]
        COM["backend/common/ (config / vocab_key / logging / errors)"]
    end

    FE -->|"SSE / HTTP"| API
    DSK -->|"加载页面 & 触发查词"| FE
    DSK -->|"读取配置"| COM
    API --> LKP
    API --> SPH
    API --> COM
    LKP --> COM
    SPH --> COM
```

---

## 4. 模块职责划分与目录结构

```text
learn-english/
├── .gitignore                   # 排除 data/、*.env、vocab_key、config.toml、models/ 等
├── LICENSE                      # MIT 开源协议
├── .env.example                 # 多密钥配置模板（真实密钥存于本地被忽略的 .env）
├── config.example.toml          # 非敏感偏好配置模板（本地可覆写为 config.toml）
├── docs/
│   └── architecture.md          # 系统架构文档（本文档）
├── backend/                     # Python 3.12 后端
│   ├── common/                  # 公共层：配置加载、vocab_key 解析、trace_id 日志、统一异常
│   ├── lookup/                  # 划词解析域：LookupService Protocol、Param/DTO、LLM 适配器
│   ├── speech/                  # 语音合成域：SpeechService/SpeechEngine Protocol、Param/DTO、LRU 缓存
│   ├── api/                     # [阶段 4+] FastAPI 路由（SSE 流式查词、TTS 音频接口）
│   ├── desktop/                 # [阶段 5] Windows 全局热键、剪贴板取词、系统托盘、WebView2
│   └── test/                    # 镜像源码结构的 unittest 单元测试
├── frontend/                    # React + TypeScript (TSX) + Tailwind CSS v4
│   └── src/
│       ├── types/               # 前端契约类型定义
│       ├── utils/               # 流式 Markdown 与 <speak> 标签安全解析工具
│       ├── components/          # CardViewer、SpeakTag、CardHeader 等 UI 组件
│       └── services/            # 流式客户端与音频播放控制
└── data/                        # [已被 Git 忽略] 个人私有电子书与学习资料
```

各模块边界约定：
- `backend/common/`：零业务依赖，仅依赖 Python 标准库（如 `tomllib`、`logging`、`contextvars`）。
- `backend/lookup/` 与 `backend/speech/`：各自封装领域 `Protocol`、入参 `Param`、结果 `DTO` 以及外部适配器（DeepSeek / Kokoro / Edge），彼此不直接相互调用。
- `backend/api/`：仅负责 HTTP/SSE 协议编解码、参数转发与全局 `trace_id` 注入，不承载业务规则。
- `frontend/`：只依赖后端暴露的流式 Markdown 协议与 TTS 音频接口，可脱离桌面壳在浏览器中独立开发和验证。

---

## 5. 核心渲染协议与前后端接口契约

### 5.1 「Markdown 主体 + `<speak>` 标签」渲染协议

相比要求大模型输出整块闭合 JSON，流式 Markdown 能够做到真正的边生成边渲染；仅对需要音频交互的片段包裹极简自定义 XML 标签：

```markdown
### <speak text="remedial" accent="us">**remedial** `/rɪˈmiː.di.əl/`</speak> · `re-ME-di-al`

- **同族词**：<speak text="remedy" accent="us">remedy</speak>
- **例句**：<speak text="We took immediate remedial action." accent="us">We took immediate remedial action.</speak>
```

约定规则（由 [tag_protocol.py](file:///f:/research/study/learn-english/backend/common/tag_protocol.py) 作为单一事实来源统一维护）：
- `text` 属性必须为标准英文单词或完整英文句子（供 TTS 引擎朗读），**不可**将音标符号放入 `text`。
- `accent` 属性可选值：`us`（默认）或 `uk`。
- 提示词模板、后端流式预热扫描器 `SpeakTagExtractor`、`/api/config` 下发的 `supported_tags` 与前端 `CardViewer` 均从该契约对齐。
- 未来如需扩展 `<morpheme>`、`<quiz>` 等交互能力，只需在 `tag_protocol.py` 注册并在前端映射同名 React 组件即可。

### 5.2 服务契约（Python `typing.Protocol`）

- `LookupService.stream_lookup(param: LookupParam, *, trace_id: str | None = None) -> AsyncIterator[LookupChunkResult]`
- `SpeechService.synthesize(param: SpeakParam, *, trace_id: str | None = None) -> SpeechAudioResult`
- `SpeechEngine.synthesize(param: SpeakParam, *, trace_id: str | None = None) -> SpeechAudioResult`

### 5.3 HTTP / SSE 接入层接口

- `GET /api/health`：返回服务状态、模型名、语音引擎与 API Key 就绪状态。
- `GET /api/config`：返回前端初始化所需的字号、窗口尺寸、默认口音与全局热键。
- `POST /api/lookup/stream`：SSE 流式输出 `event: chunk` / `event: done` / `event: error`。
- `POST /api/speech`：合成英文词句语音并返回音频二进制流，附带 `X-Speech-Engine`、`X-Cache-Hit` 与 `X-Trace-Id` 响应头。

---

## 6. 配置、密钥隔离与内存 LRU 缓存

1. **配置与密钥分离**：
   - `.env`（被 `.gitignore` 中的 `*.env` 排除，兼容旧版 `vocab_key`）：按 `<PROVIDER>_API_KEY` 存放一个或多个敏感密钥；非空系统环境变量优先级高于 `.env`，由 Python 标准库直接解析，零额外依赖。
   - `config.toml`（被 `.gitignore` 忽略）：存放模型名、提示词、TTS 引擎、快捷键、窗口尺寸等非敏感偏好；未创建时自动回退读取 `config.example.toml` 及内置默认值。
2. **内存 LRU 音频缓存**：
   - `SpeechService` 仅在进程内存中维护一个轻量 LRU 缓存（默认上限 `64` 条，键为 `(text, accent, speed, engine)`）。
   - 作用是让学习者在同一张卡片中反复点击例句跟读时实现即时回放，软件退出后自动释放，不写入磁盘。

---

## 7. 架构质量自检

- **内聚性**：配置/日志/异常收口在 `common/`，查词流式生成收口在 `lookup/`，语音合成与内存缓存收口在 `speech/`，职责边界清晰。
- **可扩展性**：`SpeechEngine` 基于 `Protocol` 解耦，可平滑从 Kokoro-ONNX 扩展或切换至 Edge TTS / 系统 TTS；前端标签渲染通过组件映射表扩展。
- **整洁性**：按需创建文件与目录，无冗余数据库与占位文件；所有阶段均配套镜像路径的 `unittest` 单元测试与严格的类型检查。
