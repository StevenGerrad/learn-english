"""基于通用 OpenAI 兼容 Chat Completions 接口的流式划词解析服务实现。"""

from __future__ import annotations

from collections.abc import AsyncIterator
import json

import httpx

from backend.common.config import AppConfig, resolve_chat_completions_url
from backend.common.errors import ConfigError, ExternalServiceError
from backend.common.logging import get_logger, reset_trace_id, set_trace_id
from backend.lookup.dto.lookup_service_dto import LookupChunkResult, LookupParam

_LOGGER = get_logger(__name__)


def _build_user_prompt(param: LookupParam) -> str:
    """将划词参数与前后语境组装为发送给大模型的用户提示词。

    :param param: 已通过校验的划词解析请求参数。
    :returns: 包含目标文本、带 ``[[目标词]]`` 标记的同段语境、来源提示与口音偏好的提示词文本。
    """
    lines = [
        f"Default `<speak>` accent attribute: `{param.accent}`",
        f"Target selection: {param.text.strip()}",
    ]
    if param.context_sentence and param.context_sentence.strip():
        lines.append(
            "Context (same paragraph, up to 30 words before/after; `[[...]]` marks the exact selected target): "
            f"{param.context_sentence.strip()}"
        )
    if param.source_hint and param.source_hint.strip():
        lines.append(f"Source window: {param.source_hint.strip()}")
    return "\n".join(lines)


class OpenAICompatLookupService:
    """调用 OpenAI 兼容流式对话接口实现 :class:`LookupService` 协议。"""

    def __init__(
        self,
        config: AppConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        """初始化 OpenAI 兼容划词解析服务。

        :param config: 应用全局配置对象。
        :param transport: 可选 HTTP 传输层（主要用于单元测试注入 Mock 响应）。
        """
        #: 应用全局配置对象
        self._config = config
        #: 可选自定义 HTTPX 异步传输层
        self._transport = transport

    async def stream_lookup(
        self,
        param: LookupParam,
        *,
        trace_id: str | None = None,
    ) -> AsyncIterator[LookupChunkResult]:
        """流式生成划词学习卡片内容。

        :param param: 划词解析业务参数。
        :param trace_id: 调用方透传的链路追踪标识；为 ``None`` 时自动生成。
        :returns: 异步迭代器，按顺序产出 :class:`LookupChunkResult` 分片，末尾分片 ``done=True``。
        :raises ValidationError: 当 ``param`` 校验不通过时抛出。
        :raises ConfigError: 当未配置当前提供方对应 API 密钥时抛出。
        :raises ExternalServiceError: 当上游接口返回非 2xx、网络异常或响应格式非法时抛出。
        """
        param.validate()
        api_key = self._config.llm_api_key
        if not api_key:
            key_name = self._config.llm_api_key_name
            raise ConfigError(f"未配置 {key_name}，请在项目根目录 .env 中填入后再试。")

        provider = self._config.llm.provider
        resolved_trace_id, token = set_trace_id(trace_id)
        try:
            endpoint = resolve_chat_completions_url(self._config.llm.base_url)
            payload = dict(self._config.llm.extra_body)
            payload.update(
                {
                    "model": self._config.llm.model,
                    "messages": [
                        {"role": "system", "content": self._config.llm.system_prompt},
                        {"role": "user", "content": _build_user_prompt(param)},
                    ],
                    "temperature": self._config.llm.temperature,
                    "max_tokens": self._config.llm.max_tokens,
                    "stream": True,
                }
            )
            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }

            _LOGGER.info(
                "开始流式划词解析: provider=%s, model=%s, accent=%s, text=%r",
                provider,
                self._config.llm.model,
                param.accent,
                param.text.strip(),
            )
            collected_chunks: list[str] = []

            async with httpx.AsyncClient(
                timeout=self._config.llm.timeout_seconds,
                transport=self._transport,
            ) as client:
                async with client.stream("POST", endpoint, headers=headers, json=payload) as resp:
                    if resp.status_code < 200 or resp.status_code >= 300:
                        body = (await resp.aread()).decode("utf-8", errors="replace")
                        _LOGGER.error(
                            "%s 接口返回错误状态码: status=%d, body=%s",
                            provider,
                            resp.status_code,
                            body[:300],
                        )
                        raise ExternalServiceError(
                            f"{provider} 接口调用失败（HTTP {resp.status_code}）。"
                        )

                    async for raw_line in resp.aiter_lines():
                        line = raw_line.strip()
                        # 跳过 SSE 空行与心跳注释行
                        if not line or line.startswith(":"):
                            continue
                        if not line.startswith("data:"):
                            continue

                        data_str = line[5:].strip()
                        if data_str == "[DONE]":
                            break

                        try:
                            chunk_obj = json.loads(data_str)
                        except json.JSONDecodeError as exc:
                            _LOGGER.error("%s SSE 分片 JSON 解析失败: %s", provider, data_str[:200])
                            raise ExternalServiceError(
                                f"{provider} 返回了无法解析的流式分片。"
                            ) from exc

                        choices = chunk_obj.get("choices") or []
                        if not choices:
                            continue
                        delta_obj = choices[0].get("delta") or {}
                        content = delta_obj.get("content")
                        if content:
                            delta_text = str(content)
                            collected_chunks.append(delta_text)
                            yield LookupChunkResult(
                                delta=delta_text,
                                done=False,
                                trace_id=resolved_trace_id,
                            )

            # 统一在流正常结束后发出结束标记分片，并记录完整模型卡片输出供事后复盘排查
            full_output = "".join(collected_chunks)
            yield LookupChunkResult(delta="", done=True, trace_id=resolved_trace_id)
            _LOGGER.info(
                "流式划词解析完成: provider=%s, text=%r, chars=%d\n--- LLM_OUTPUT_START ---\n%s\n--- LLM_OUTPUT_END ---",
                provider,
                param.text.strip(),
                len(full_output),
                full_output,
            )
        except httpx.HTTPError as exc:
            _LOGGER.error("%s 网络请求异常: %s", provider, exc)
            raise ExternalServiceError(f"{provider} 网络请求失败: {exc}") from exc
        finally:
            reset_trace_id(token)


#: 向后兼容旧版导出别名
DeepSeekLookupService = OpenAICompatLookupService
