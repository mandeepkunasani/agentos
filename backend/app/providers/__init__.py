from .base import MODELS, PRICING, ChatResult, Provider, ProviderError, ToolCall, estimate_tokens
from .demo import DemoProvider
from .remote import AnthropicProvider, OpenAIProvider

_PROVIDERS: dict[str, Provider] = {"demo": DemoProvider(), "openai": OpenAIProvider(), "anthropic": AnthropicProvider()}


def get_provider(name: str) -> Provider:
    if name not in _PROVIDERS:
        raise ProviderError(f"Unknown provider '{name}'")
    return _PROVIDERS[name]


def provider_catalog() -> list[dict]:
    return [{"name": n, "available": p.available(), "models": MODELS[n], "is_demo": n == "demo",
             "note": "Local rules, no LLM is called. Use for offline demos and tests." if n == "demo" else ("Configured" if p.available() else f"Set the {n.upper()}_API_KEY environment variable to enable")}
            for n, p in _PROVIDERS.items()]
