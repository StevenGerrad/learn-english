# learn-english 系统架构文档

## 1. 项目定位与双平台演进策略

`learn-english` 是一个面向英语原生思维培养的轻量级开源桌面划词学习助手，核心服务于阅读 PDF 电子书、网页文章与英文技术文档的场景（完整学习方法论见 [learning-methodology.md](learning-methodology.md)）。

项目遵循「**先本地个人助手快速验证，跨平台共享核心，薄适配多操作系统**」的工程策略：
- **核心完全跨平台**：接入层（FastAPI/SSE）、服务层（流式查词、多源词典证据、防幻觉审校、本地神经语音）、存储层（单词音频文件仓储、纯标准库 StarDict 随机块仓储）、公共层（三层配置、按天留存日志、统一标签协议）与前端（React 19 + TypeScript + Tailwind）在 Windows 与 macOS 上 **100% 共享零改动**。
- **桌面交互层采用「通用编排主控 + 多态系统端口」**：抽离 `DesktopPlatform` 五大系统端口（热键、外部选区、托盘/状态栏、单实例抢占、原生窗口坐标与钩子），Windows 由 `backend/desktop/windows/` 实现并保留 `launch.vbs` 无黑框启动，macOS 由 `backend/desktop/macos/` 按同一端口契约实现。

---

## 2. 系统五层架构与依赖方向

系统采用严格单向依赖的五层架构，严禁跨层反向调用或跨系统原生模块污染：

```mermaid
flowchart TD
    subgraph L1["1. 交互层 (Presentation & OS Shell)"]
        FE["frontend/ (React + TSX + Tailwind)"]
        DSK_CORE["backend/desktop/ 通用编排层<br/>(launcher / js_api / geometry / process_utils / platform_port / factory)"]
        DSK_WIN["backend/desktop/windows/<br/>(Win32 热键 / UIA+无痕剪贴板 / pystray / 互斥体 / DPI&WinForms)"]
        DSK_MAC["backend/desktop/macos/ [Mac端适配扩展位]<br/>(Carbon 热键 / AX+NSPasteboard / NSStatusBar / flock / AppKit)"]
    end

    subgraph L2["2. 接入层 (HTTP / SSE API)"]
        API["backend/api/ (FastAPI SSE 查词流 / 后台审校流 / TTS 音频路由)"]
    end

    subgraph L3["3. 服务层 (Domain Services & External Adapters)"]
        LKP["backend/lookup/ (流式查词 / 标签预热提取 / 跨平台 ±30词语境提取)"]
        GRD["backend/grounding/ (多源并发编排 / 词句分类 / 在线词典适配 / HTML证据提炼)"]
        AUD["backend/audit/ (防幻觉核验与高价值内容补充审校)"]
        SPH["backend/speech/ (优先级并发调度 / 内存LRU / 单词落盘策略 / Kokoro & Edge)"]
    end

    subgraph L4["4. 存储层 (Storage & Repositories)"]
        STR["backend/storage/<br/>(WordAudioRepository / OfflineDictionaryRepository & StarDict实现)"]
    end

    subgraph L5["5. 公共层 (Cross-Cutting Common)"]
        COM["backend/common/ (配置与 .env / 按天30天日志 / 统一标签协议 / 异常)"]
    end

    DSK_CORE --> DSK_WIN
    DSK_CORE -.->|"sys.platform == darwin"| DSK_MAC
    DSK_WIN -->|"复用通用语境提取"| LKP
    DSK_MAC -.->|"复用通用语境提取"| LKP
    FE -->|"HTTP / SSE"| API
    DSK_CORE --> FE
    API --> LKP & GRD & AUD & SPH
    GRD --> STR
    SPH --> STR
    LKP & GRD & AUD & SPH & STR --> COM
```

---

## 3. 目录结构与模块边界

```text
learn-english/
├── .gitignore                        # 排除 data/、*.env、config.toml、models/、audio_cache/、logs/ 等
├── LICENSE                           # MIT 开源协议
├── launch.vbs                        # Windows 双击无黑框后台启动与平滑重启入口（纯 ASCII）
├── launch.command                    # macOS 双击/命令行后台启动与平滑重启入口
├── .env.example                      # 敏感凭证与本机离线词典文件路径模板（真实配置存于 .env）
├── config.example.toml               # 工程运行配置模板（支持 [desktop.windows] 与 [desktop.macos] 平台隔离）
├── grounding_sources.toml            # 公开的外部权威词典业务渠道配置（直接纳入 Git 版本控制）
├── prompts/                          # 公开跨平台/多场景系统提示词资产目录（直接纳入 Git 版本控制）
│   ├── lookup_card.md                #   首轮三模式（单词 / 词组 / 整句）English-First 学习卡片提示词
│   └── card_audit.md                 #   次轮多源权威词典防幻觉核验与高价值补充审校提示词
├── docs/
│   ├── architecture.md               # 系统架构文档（本文档）
│   └── learning-methodology.md       # 英语原生学习方法论与分阶段设计
├── backend/                          # Python 3.12+ 后端与桌面宿主
│   ├── main.py                       # 跨平台统一启动入口（支持桌面模式与 --server-only 模式）
│   ├── common/                       # [公共层] 配置加载、.env 解析、按天30天日志、统一标签协议、异常
│   ├── storage/                      # [存储层] 单词音频仓储 (WordAudioRepository)、离线词典仓储 (StarDict)
│   ├── lookup/                       # [服务层-查词] LookupService、DeepSeek 流式适配、标签提取、±30词语境提取
│   ├── grounding/                    # [服务层-词典] 多源并发检索、词组/整句分类、Wiktionary/韦氏/FreeDict 适配
│   ├── audit/                        # [服务层-审校] CardAuditService、幻觉判定与增量补充修订生成
│   ├── speech/                       # [服务层-语音] 优先级并发调度、内存LRU、单词落盘准入策略、Kokoro/Edge 引擎
│   ├── api/                          # [接入层] FastAPI 路由与 SSE 事件帧编解码
│   ├── desktop/                      # [交互层]
│   │   ├── platform_port.py          #   跨操作系统五大原生端口 Protocol 定义
│   │   ├── geometry.py               #   跨平台窗口定位与 1x/2x 双屏扩屏纯数学几何计算
│   │   ├── process_utils.py          #   跨平台 --app-id 进程命令行筛选
│   │   ├── js_api.py                 #   WebView2 / WKWebView 通用前端控制桥接
│   │   ├── factory.py                #   按 sys.platform 延迟导入对应系统适配器的路由工厂
│   │   ├── launcher.py               #   跨平台 DesktopApp 桌面主控编排
│   │   ├── windows/                  #   Windows 原生适配实现（热键 / UIA+无痕剪贴板 / 托盘 / 互斥体 / DPI）
│   │   └── macos/                    #   macOS 原生适配实现（Carbon 热键 / AX+菜单&剪贴板 / 状态栏 / flock / AppKit）
│   └── test/                         # 严格镜像源码相对路径的 unittest 单元测试（跨平台测试与系统测试分离）
└── frontend/                         # React 19 + TypeScript (TSX) + Tailwind CSS v4
    └── src/
        ├── types/                    # 前后端契约与卡片状态类型定义
        ├── hooks/                    # useLookupCardSession（主屏与右侧延伸子屏共用的流式+审校核心会话）
        ├── utils/                    # 流式自定义标签安全截断、主屏 DOM 选区与语境提取
        ├── components/               # CardPane、CardViewer、SpeakTag、TierBadge、AuditBanner、CardHeader
        └── services/                 # SSE 流式查词客户端、SSE 审校客户端、TTS 音频请求客户端
```

---

## 4. 核心协议与关键工程设计

### 4.1 统一自定义标签协议（Single Source of Truth）
由 `backend/common/tag_protocol.py` 集中注册全部 Markdown 内嵌交互标签，统一驱动系统提示词生成、后端流式语音预热、`/api/config` 下发的 `supported_tags` 与前端组件映射：
- **`<speak text="..." accent="us|uk">...</speak>`**：可点击即时发音的内联语音组件（`text` 仅放纯英文词句）。
- **`<tier level="1|2|3">Tier X</tier>`**：与学习阶段 1–3 耦合的三层词汇枚举徽章组件（支持悬停查看阶段学习策略）。

### 4.2 四层配置与公开资产彻底解耦
1. **`.env`（Git 忽略，模板 `.env.example`）**：集中存放两类不可公开的本机私有项——
   - 敏感访问密钥（`DEEPSEEK_API_KEY`、`MERRIAM_WEBSTER_API_KEY` 等）；
   - 本机离线词典**具体文件**路径（`WIKTIONARY_OFFLINE_PATH=F:\dicts\en-en\en-en.ifo`，精确到 `.ifo` 或 `.dict.dz` 具体文件，禁止模糊传文件夹）。
2. **`prompts/*.md`（公开提示词资产目录，直接纳入 Git）**：独立维护跨 Windows / macOS / Web 共享的各阶段与各场景系统提示词（`lookup_card.md`、`card_audit.md` 等），通过 `backend/common/prompt_loader.py` 自动注入 `tag_protocol.py` 标签规则，避免在代码或 TOML 中重复硬编码。
3. **`grounding_sources.toml`（公开配置，直接纳入 Git）**：声明外部权威词典渠道、公开 API 地址模板，以及 `.env` 中的变量引用名（`offline_path_env`、`api_key_name`），零私密信息。
4. **`config.example.toml` / `config.toml`（纯粹的工程运行参数）**：管理模型推理超时/温度、提示词文件引用、语音并发/超时、后台核验开关，并通过 `[desktop.windows]`（默认 `alt+q`）与 `[desktop.macos]`（默认 `option+q`）隔离不同操作系统的默认键位习惯。

### 4.3 存储层抽象与跨平台离线词典读取
- `WordAudioRepository`（`backend/storage/word_audio_repository.py`）：仅对符合 `extract_persistable_word()` 准入策略的**单个英文单词**做临时文件 + `os.replace` 原子落盘，短语与句子仅保留在进程内存 LRU 缓存中。
- `OfflineDictionaryRepository`（`backend/storage/dictionary_repository.py`）：`StarDictDictionaryRepository` 纯标准库解析 RFC 1952 `dictzip` 随机访问块头并构建 2 字节前缀桶偏移索引，81 万词条总内存约 40 MB、单次查询 < 1 ms，在 Windows 与 macOS 上无需任何第三方 C 扩展即可运行。

### 4.4 两阶段流式出卡 + 多源并发防幻觉审校
- **第一阶段（`POST /api/lookup/stream`）**：实时流式推送三模式（单词 / 词组逐词拆解 / 整句）学习卡片，同时由 `SpeakTagExtractor` 边流式解析边按卡片出现顺序投递后台 TTS 并发预热。
- **第二阶段（`POST /api/lookup/audit`）**：首轮流式完成后后台隐式触发；`CompositeGroundingService` 先通过 `classify_lookup_scope` 区分词/词组与无标点整句，再并发调用各权威词典渠道（多词搭配整条未命中时自动剔除虚词并发查核心实词），交由单次 `CardAuditService` 统一核验幻觉与高价值补充内容。

### 4.5 桌面多态端口与屏内双栏延伸查阅
- `DesktopPlatform`（`backend/desktop/platform_port.py`）将系统差异收敛在 5 个 `Protocol` 端口内，`pyproject.toml` 通过 PEP 508 `sys_platform` 环境标记隔离 Windows（`comtypes`/`pystray`）与 macOS（`pyobjc`）原生包。
- 热键触发时通过 `WindowNativePort.is_own_window_foreground()` 区分外部划词与应用内主屏划词：应用内触发时在原窗口向右扩一倍打开只读延伸子屏（复用 `useLookupCardSession` 完整流程，深度严格限制为 1）。
