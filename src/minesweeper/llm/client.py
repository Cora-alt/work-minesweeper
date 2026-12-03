"""统一 LLM 客户端抽象层：默认支持 DeepSeek API，同时预留 Gemini Interactions API 插件。"""

from __future__ import annotations

import json
import re
import time
from abc import ABC, abstractmethod
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from minesweeper.config import AppSettings
from minesweeper.models import UsageStats

T = TypeVar("T", bound=BaseModel)

_JSON_BLOCK_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json_object(raw: str) -> str:
    """容错提取模型输出中的 JSON 对象字符串。"""
    text = raw.strip()
    m = _JSON_BLOCK_RE.search(text)
    if m:
        return m.group(1).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end != -1 and end > start:
        return text[start : end + 1]
    return text


class BaseLLMClient(ABC):
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.usage = UsageStats()

    @abstractmethod
    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model_override: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ) -> T:
        """调用模型并返回严格通过 Pydantic 校验的结构化对象。"""

    @abstractmethod
    def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        model_override: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str:
        """调用模型并返回纯文本结果。"""

    def test_connection(self) -> str:
        """执行一次极简连通性测试（消耗 <20 tokens）。"""
        return self.complete_text(
            system_prompt="Reply with OK only.",
            user_prompt="ping",
            temperature=0.0,
            max_tokens=16,
        )


class DeepSeekLLMClient(BaseLLMClient):
    """基于 OpenAI 兼容协议的 DeepSeek 客户端，自动优化前缀缓存命中并统计缓存用量。"""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__(settings)
        if not settings.deepseek_api_key:
            raise ValueError(
                "未检测到 DEEPSEEK_API_KEY。请在项目根目录 .env 中配置 DEEPSEEK_API_KEY。"
            )
        from openai import OpenAI

        self._client = OpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
            timeout=150.0,
            max_retries=2,
        )

    def _record_usage(self, usage_obj: object) -> None:
        if usage_obj is None:
            return
        prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        cache_hit = int(getattr(usage_obj, "prompt_cache_hit_tokens", 0) or 0)
        cache_miss = int(getattr(usage_obj, "prompt_cache_miss_tokens", 0) or 0)
        # OpenAI 风格 prompt_tokens_details 兼容
        details = getattr(usage_obj, "prompt_tokens_details", None)
        if details is not None and cache_hit == 0:
            cache_hit = int(getattr(details, "cached_tokens", 0) or 0)
        self.usage.add(
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cache_hit_tokens=cache_hit,
            cache_miss_tokens=cache_miss,
        )

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model_override: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ) -> T:
        model = model_override or self.settings.model_text
        schema_json = json.dumps(response_model.model_json_schema(), ensure_ascii=False)
        # 固定前缀放在 system message，最大化 DeepSeek Prefix Cache 命中
        full_system = (
            f"{system_prompt}\n\n"
            "【严格输出要求】\n"
            "你必须且只能返回一个合法的 JSON 对象（不要输出任何 Markdown 解释文字），"
            "字段结构必须完全符合以下 JSON Schema：\n"
            f"{schema_json}"
        )

        is_reasoner = "reasoner" in model.lower()
        last_error: Exception | None = None
        messages: list[dict[str, str]] = [
            {"role": "system", "content": full_system},
            {"role": "user", "content": user_prompt},
        ]

        for attempt in range(1, 4):
            try:
                kwargs: dict[str, object] = {
                    "model": model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                }
                if not is_reasoner:
                    kwargs["temperature"] = temperature
                    kwargs["response_format"] = {"type": "json_object"}

                resp = self._client.chat.completions.create(**kwargs)  # type: ignore[arg-type]
                self._record_usage(resp.usage)
                content = (resp.choices[0].message.content or "").strip()
                json_str = _extract_json_object(content)
                return response_model.model_validate_json(json_str)
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < 3:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"你刚才返回的 JSON 校验失败：{exc}\n"
                                "请严格按照上述 JSON Schema 重新输出合法 JSON 对象，只输出 JSON。"
                            ),
                        }
                    )
                    time.sleep(0.8 * attempt)
                    continue
                raise
            except Exception as exc:
                last_error = exc
                if attempt < 3:
                    time.sleep(2.0 * attempt)
                    continue
                raise

        raise RuntimeError(f"DeepSeek JSON 调用失败: {last_error}")

    def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        model_override: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str:
        model = model_override or self.settings.model_text
        is_reasoner = "reasoner" in model.lower()
        kwargs: dict[str, object] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "max_tokens": max_tokens,
        }
        if not is_reasoner:
            kwargs["temperature"] = temperature

        for attempt in range(1, 4):
            try:
                resp = self._client.chat.completions.create(**kwargs)  # type: ignore[arg-type]
                self._record_usage(resp.usage)
                return (resp.choices[0].message.content or "").strip()
            except Exception:
                if attempt < 3:
                    time.sleep(2.0 * attempt)
                    continue
                raise
        return ""


class GeminiLLMClient(BaseLLMClient):
    """基于 google-genai >= 3.5.0 Interactions API 的插件化 Gemini 客户端。"""

    def __init__(self, settings: AppSettings) -> None:
        super().__init__(settings)
        if not settings.gemini_api_key:
            raise ValueError("未检测到 GEMINI_API_KEY。请在 .env 中配置或切换 LLM_PROVIDER=deepseek。")
        from google import genai

        self._client = genai.Client(api_key=settings.gemini_api_key)

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        model_override: str | None = None,
        temperature: float = 0.1,
        max_tokens: int = 4096,
    ) -> T:
        model = model_override or self.settings.model_text
        interaction = self._client.interactions.create(
            model=model,
            system_instruction=system_prompt,
            input=user_prompt,
            generation_config={"temperature": temperature, "max_output_tokens": max_tokens},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": response_model.model_json_schema(),
            },
            store=False,
        )
        self.usage.add()
        raw = _extract_json_object(interaction.output_text or "{}")
        return response_model.model_validate_json(raw)

    def complete_text(
        self,
        system_prompt: str,
        user_prompt: str,
        model_override: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
    ) -> str:
        model = model_override or self.settings.model_text
        interaction = self._client.interactions.create(
            model=model,
            system_instruction=system_prompt,
            input=user_prompt,
            generation_config={"temperature": temperature, "max_output_tokens": max_tokens},
            store=False,
        )
        self.usage.add()
        return (interaction.output_text or "").strip()

    def search_grounded_text(
        self,
        system_prompt: str,
        user_prompt: str,
        model_override: str | None = None,
    ) -> tuple[str, list[dict[str, str]]]:
        """调用 Gemini 原生 Google Search Grounding 并提取 URL 引用。"""
        model = model_override or self.settings.model_web
        interaction = self._client.interactions.create(
            model=model,
            system_instruction=system_prompt,
            input=user_prompt,
            tools=[{"type": "google_search"}],
            store=False,
        )
        self.usage.add()
        citations: list[dict[str, str]] = []
        for step in getattr(interaction, "steps", []) or []:
            content_list = getattr(step, "content", None) or []
            for block in content_list:
                for ann in getattr(block, "annotations", None) or []:
                    url = getattr(ann, "url", None)
                    title = getattr(ann, "title", None) or ""
                    if url:
                        citations.append({"title": str(title), "url": str(url)})
        return (interaction.output_text or "").strip(), citations


def create_llm_client(settings: AppSettings) -> BaseLLMClient:
    if settings.llm_provider == "gemini":
        return GeminiLLMClient(settings)
    return DeepSeekLLMClient(settings)
