# 可选增强能力与离线数据准备指南（Windows / macOS 通用）

开源仓库默认仅包含程序源码与公开配置模板，**不包含**私有 API Key、离线语音模型权重与离线词典数据包。

即使不配置本指南中的任何扩展，只要在 `.env` 中填入 `DEEPSEEK_API_KEY`，即可使用**在线 Edge 语音 + 在线 Wiktionary / FreeDictionaryAPI 防幻觉核验**完整运行全部功能。你可以根据自身需要，按需启用以下任意扩展：

| 扩展项 | 默认未配置时的行为 | 启用后的收益 | 配置位置 |
| :--- | :--- | :--- | :--- |
| **1. 本地离线 Kokoro 语音** | 使用在线 Microsoft Edge 神经语音（零下载、音质接近） | 零网络波动、纯本地离线合成、单词音频自动落盘复用 | `config.toml` + `models/kokoro/` |
| **2. Merriam-Webster 免费 Key** | 自动跳过该渠道，仅用 Wiktionary + FreeDictionaryAPI | 增加韦氏美式权威释义与 Etymology 词源交叉核验 | `.env` |
| **3. Wiktionary 离线 StarDict 词库** | 自动走在线 Wiktionary API 兜底 | 亚毫秒级本地查词与完整词源核验，不受外网波动影响 | `.env` + 本机词库目录 |
| **4. 切换其他兼容大模型** | 默认使用 DeepSeek（`deepseek-chat`） | 按需接入 OpenAI / Gemini 等兼容接口 | `config.toml` + `.env` |

---

## 扩展一：语音引擎选择与本地 Kokoro-ONNX 模型配置

### 1. 如何决策：`edge`（默认）还是 `kokoro`（本地离线）？
- **`edge`（默认推荐首装使用）**：基于 `edge-tts` 调用微软在线神经语音（美音 `en-US-AriaNeural` / 英音 `en-GB-SoniaNeural`）。实测自然度与本地模型接近，无需下载百兆权重文件，安装完即可直接朗读。
- **`kokoro`（推荐高频离线/低波动需求使用）**：基于 `Kokoro-82M` ONNX 本地推理（美音 `af_heart` / 英音 `bf_emma`），完全脱离网络依赖，且单个单词音频会自动缓存在 `audio_cache/words/` 长期复用。

### 2. 启用本地 Kokoro 语音的完整步骤

#### 第一步：安装 `kokoro` 可选依赖
- **Windows (PowerShell)**：
  ```powershell
  .\.venv\Scripts\pip.exe install -e ".[kokoro]"
  ```
- **macOS (终端)**：
  ```bash
  ./.venv/bin/pip install -e ".[kokoro]"
  ```

#### 第二步：下载模型权重与音色文件
前往 `kokoro-onnx` 官方发布页下载以下 **2 个文件**：
- **官方下载页面**：`https://github.com/thewh1teagle/kokoro-onnx/releases/tag/model-files-v1.0`
- **必下文件清单**：
  1. **模型权重文件（三选一，推荐 INT8 量化版）**：
     - 推荐 **`kokoro-v1.0.int8.onnx`**（约 88 MB，CPU 推理速度快、体积小，日常学习完全够用）；
     - 也可下载 `kokoro-v1.0.onnx` 或 `kokoro-v1.0.fp16.onnx`（程序按 `onnx` > `int8` > `fp16` 自动识别）。
  2. **音色向量文件（必需）**：
     - **`voices-v1.0.bin`**（约 27 MB）。

#### 第三步：放置到指定目录
在项目根目录创建 `models/kokoro/`（已被 `.gitignore` 排除），将上述 2 个文件放入其中，最终目录结构如下：
```text
learn-english/
└── models/
    └── kokoro/
        ├── kokoro-v1.0.int8.onnx
        └── voices-v1.0.bin
```

#### 第四步：修改 `config.toml` 切换引擎
如果项目根目录还没有 `config.toml`，先从 `config.example.toml` 复制一份，然后修改 `[speech]` 节：
```toml
[speech]
engine = "kokoro"
# 可选：若希望本地推理异常时自动回退在线语音，可设为 "edge"；默认留空保持纯本地
fallback_engine = ""
model_dir = "models/kokoro"
```

#### 第五步：重启并验收
1. 重启应用（Windows 双击 `launch.vbs`；macOS 点击菜单栏「重启应用」）；
2. 访问或请求 `http://127.0.0.1:18765/api/health`，确认返回 `"speech_engine": "kokoro"`；
3. 划词并点击卡片中的任意单词 `<speak>` 标签，确认能够正常发音，且项目目录下 `audio_cache/words/us/`（或 `uk/`）生成了对应 `.wav` 缓存文件。

---

## 扩展二：Merriam-Webster（韦氏权威词典）免费 API Key 申请与配置

Merriam-Webster 为非商用个人学习提供免费的开发者 Key（1,000 次/天），接入后会在后台并发参与防幻觉交叉核验，并提供权威的美式词源信息。

### 配置步骤
1. **注册开发者账号并申请 Key**：
   - 打开韦氏开发者注册页：`https://dictionaryapi.com/register/index`
   - 填写注册信息时，在 API 选择中勾选 **`Collegiate® Dictionary`**（免费非商用层级即可）。
2. **获取 Key 并写入 `.env`**：
   - 注册/审核通过后，在个人控制台复制 **Collegiate Dictionary** 对应的 API Key；
   - 打开项目根目录 `.env`，填入：
     ```env
     MERRIAM_WEBSTER_API_KEY=你的韦氏API_Key
     ```
3. **重启并验收**：
   - 重启应用后任意划词一个英文单词；
   - 查看当天日志 `logs/learn-english.<YYYY-MM-DD>.log`，可观察到 `Merriam-Webster` 参与后台并发核验且无密钥报错。

---

## 扩展三：Wiktionary 本地离线 StarDict 词库下载与配置

未配置本地词库时，程序会自动调用在线 Wiktionary MediaWiki API；配置本地 StarDict 词库后，程序会优先在本地实现**亚毫秒级读取**（包含完整词源 Etymology 与词形还原索引 `.syn`），仅在本地未命中或文件异常时才回退在线接口。

### 配置步骤
1. **下载开源 StarDict 英英词库**：
   - 推荐来源：`https://xxyzz.github.io/wiktionary_stardict/`（基于 Wiktionary 的 StarDict 转换词库，CC BY-SA 4.0 协议，包含约 81 万词条及 `.syn` 词形还原索引）；
   - 下载其中的 **English-English (`en-en`)** StarDict 压缩包。
2. **解压到项目外的固定目录**：
   - 建议放在项目仓库之外的固定路径，避免移动或重装仓库时重复拷贝：
     - Windows 示例：`D:\dicts\en-en\` 或 `F:\dicts\en-en\`
     - macOS 示例：`~/dicts/en-en/`（即 `/Users/<你的用户名>/dicts/en-en/`）
   - 解压后确认该目录下包含同前缀的核心文件：`.ifo`、`.idx`、`.dict.dz`（或未压缩 `.dict`），以及推荐保留 `.syn`（词形还原索引）。
3. **在 `.env` 中填入精确到文件的绝对路径**：
   - ⚠️ **关键注意**：`WIKTIONARY_OFFLINE_PATH` 必须**精确指向具体的 `.ifo` 或 `.dict.dz` 文件路径，不能只填文件夹路径**。
   - 打开项目根目录 `.env`，按当前系统填入：
     - **Windows 示例**：
       ```env
       WIKTIONARY_OFFLINE_PATH=F:\dicts\en-en\en-en.ifo
       ```
     - **macOS 示例**：
       ```env
       WIKTIONARY_OFFLINE_PATH=/Users/<你的用户名>/dicts/en-en/en-en.ifo
       ```
4. **重启并验收**：
   - 重启应用后任意划词一个英文单词；
   - 查看当天日志 `logs/learn-english.<YYYY-MM-DD>.log`，确认 Wiktionary 命中本地离线词库且耗时在毫秒级（首次查词加载索引会占用约 40 MB 内存并常驻复用）。

---

## 扩展四：切换其他 OpenAI 兼容大模型（DeepSeek / 混元 TokenHub 等）

项目支持在 `config.toml` 中预先登记多个 OpenAI 兼容供应商档案（`[llm.providers.<name>]`），实现**改一行即可切换**：

1. **在 `config.toml` 中登记并切换供应商**（默认已在 `config.example.toml` 内置 `deepseek` 与 `tokenhub` 两个档案）：
   ```toml
   [llm]
   # 改这一行即可在已登记渠道间切换：deepseek / tokenhub
   provider = "tokenhub"

   [llm.providers.deepseek]
   base_url = "https://api.deepseek.com"
   model = "deepseek-chat"
   api_key_env = "DEEPSEEK_API_KEY"

   [llm.providers.tokenhub]
   base_url = "https://tokenhub.tencentmaas.com/v1"
   model = "hy4-flash"
   api_key_env = "TOKENHUB_API_KEY"
   extra_body = { reasoning_effort = "no_think" }
   ```
   - 如需临时覆盖而不改 `config.toml`，可在 `.env` 或环境变量中设置 `LLM_PROVIDER=tokenhub`；
   - 若某兼容网关不支持 `response_format = {"type": "json_object"}`，可在其 `[llm.providers.<name>]` 下设置 `supports_json_mode = false`。
2. **在 `.env` 中存放对应密钥**：
   - 按 `api_key_env`（或默认 `<PROVIDER>_API_KEY`）在 `.env` 中并存多份密钥，例如 `DEEPSEEK_API_KEY=...` 与 `TOKENHUB_API_KEY=...`；
3. **重启应用生效**（Windows 双击 `launch.vbs`，macOS 点击菜单栏「重启应用」）。
