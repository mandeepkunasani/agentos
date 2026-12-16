"""OpenAI-compatible and Anthropic chat providers (real API calls; require keys)."""
import json

import httpx

from ..config import get_settings
from .base import ChatResult, Provider, ProviderError, ToolCall

settings = get_settings()


def _raise_for(r: httpx.Response, name: str):
    if r.status_code >= 400:
        retry = r.status_code in (408, 409, 429) or r.status_code >= 500
        try:
            detail = r.json().get("error", {})
            msg = detail.get("message") if isinstance(detail, dict) else str(detail)
        except Exception:
            msg = r.text[:200]
        raise ProviderError(f"{name} API error {r.status_code}: {msg}", retryable=retry)


class OpenAIProvider(Provider):
    name = "openai"

    def available(self) -> bool:
        base = settings.openai_base_url
        return bool(settings.openai_api_key) or any(h in base for h in ("localhost", "127.0.0.1", "host.docker.internal", "ollama"))

    def chat(self, messages, tools, model, temperature, max_tokens, json_mode=False) -> ChatResult:
        if not self.available():
            raise ProviderError("OpenAI provider not configured (set OPENAI_API_KEY)")
        body = {"model": model, "messages": [self._msg(m) for m in messages], "temperature": temperature, "max_tokens": max_tokens}
        if tools:
            body["tools"] = [{"type": "function", "function": {"name": t["name"], "description": t["description"], "parameters": t["parameters"]}} for t in tools]
        if json_mode and not tools:
            body["response_format"] = {"type": "json_object"}
        try:
            r = httpx.post(f"{settings.openai_base_url.rstrip('/')}/chat/completions", json=body, timeout=120,
                           headers={"Authorization": f"Bearer {settings.openai_api_key}"} if settings.openai_api_key else {})
        except httpx.HTTPError as e:
            raise ProviderError(f"OpenAI request failed: {type(e).__name__}", retryable=True)
        _raise_for(r, "OpenAI")
        data = r.json()
        msg = data["choices"][0]["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_raw": tc["function"].get("arguments")}
            calls.append(ToolCall(tc["id"], tc["function"]["name"], args))
        u = data.get("usage") or {}
        return ChatResult(msg.get("content") or "", calls, u.get("prompt_tokens", 0), u.get("completion_tokens", 0), bool(u), "openai", model)

    @staticmethod
    def _msg(m: dict) -> dict:
        if m["role"] == "tool":
            return {"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]}
        if m["role"] == "assistant" and m.get("tool_calls"):
            return {"role": "assistant", "content": m.get("content") or None,
                    "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["arguments"])}} for c in m["tool_calls"]]}
        return {"role": m["role"], "content": m["content"]}


class AnthropicProvider(Provider):
    name = "anthropic"

    def available(self) -> bool:
        return bool(settings.anthropic_api_key)

    def chat(self, messages, tools, model, temperature, max_tokens, json_mode=False) -> ChatResult:
        if not self.available():
            raise ProviderError("Anthropic provider not configured (set ANTHROPIC_API_KEY)")
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if json_mode:
            system += "\n\nRespond with a single valid JSON object and nothing else."
        conv = []
        for m in messages:
            if m["role"] == "system":
                continue
            if m["role"] == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"]}
                if conv and conv[-1]["role"] == "user" and isinstance(conv[-1]["content"], list):
                    conv[-1]["content"].append(block)
                else:
                    conv.append({"role": "user", "content": [block]})
            elif m["role"] == "assistant" and m.get("tool_calls"):
                blocks = ([{"type": "text", "text": m["content"]}] if m.get("content") else []) + [{"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]} for c in m["tool_calls"]]
                conv.append({"role": "assistant", "content": blocks})
            else:
                conv.append({"role": m["role"], "content": m["content"]})
        body = {"model": model, "system": system, "messages": conv, "temperature": temperature, "max_tokens": max_tokens}
        if tools:
            body["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        try:
            r = httpx.post("https://api.anthropic.com/v1/messages", json=body, timeout=120,
                           headers={"x-api-key": settings.anthropic_api_key, "anthropic-version": "2023-06-01"})
        except httpx.HTTPError as e:
            raise ProviderError(f"Anthropic request failed: {type(e).__name__}", retryable=True)
        _raise_for(r, "Anthropic")
        data = r.json()
        text = "".join(b.get("text", "") for b in data.get("content", []) if b["type"] == "text")
        calls = [ToolCall(b["id"], b["name"], b.get("input") or {}) for b in data.get("content", []) if b["type"] == "tool_use"]
        u = data.get("usage") or {}
        return ChatResult(text, calls, u.get("input_tokens", 0), u.get("output_tokens", 0), bool(u), "anthropic", model)
