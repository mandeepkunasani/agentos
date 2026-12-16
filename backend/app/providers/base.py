"""LLM provider abstraction.

Providers: `openai` (any OpenAI-compatible endpoint, incl. Ollama/Groq via OPENAI_BASE_URL), `anthropic`,
and `demo` — a deterministic local provider that NEVER calls a model. Every demo response is marked
as such, so nothing pretends a real model was used.
"""
import os
from dataclasses import dataclass, field

# USD per 1M tokens (input, output). List prices at time of writing — verify with your provider.
PRICING = {
    "gpt-4o-mini": (0.15, 0.60), "gpt-4o": (2.50, 10.00), "gpt-4.1-mini": (0.40, 1.60), "gpt-4.1": (2.00, 8.00),
    "claude-3-5-haiku-latest": (0.80, 4.00), "claude-3-5-sonnet-latest": (3.00, 15.00), "claude-sonnet-4-0": (3.00, 15.00),
    "demo-local": (0.0, 0.0),
}

MODELS = {
    "demo": ["demo-local"],
    # OPENAI_EXTRA_MODELS adds models served by OpenAI-compatible endpoints (e.g. "llama3.1,qwen2.5" for Ollama)
    "openai": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"] + [m.strip() for m in os.getenv("OPENAI_EXTRA_MODELS", "").split(",") if m.strip()],
    "anthropic": ["claude-3-5-haiku-latest", "claude-3-5-sonnet-latest", "claude-sonnet-4-0"],
}


class ProviderError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    usage_reported: bool = False
    provider: str = ""
    model: str = ""

    @property
    def cost_usd(self) -> float:
        pin, pout = PRICING.get(self.model, (0.0, 0.0))
        return round(self.tokens_in / 1e6 * pin + self.tokens_out / 1e6 * pout, 6)


def estimate_tokens(text: str) -> int:
    return max(1, len(text or "") // 4)


class Provider:
    name = "base"

    def available(self) -> bool:
        return True

    def chat(self, messages: list[dict], tools: list[dict], model: str, temperature: float, max_tokens: int, json_mode: bool = False) -> ChatResult:
        raise NotImplementedError
