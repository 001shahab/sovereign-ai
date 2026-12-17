"""Model invocation via LiteLLM (100+ providers behind one interface).

Supported out of the box:

* ``local``   — the built-in offline ``sovereign-echo`` model (no network, no keys)
* ``ollama``  — any model served by Ollama (``ollama_chat/<model>``)
* ``vllm``    — any OpenAI-compatible vLLM server (``hosted_vllm/<model>``)
* every cloud provider LiteLLM supports (OpenAI, Anthropic, Gemini, Mistral, …)

Adding a provider usually means adding a catalog row — no code changes.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any

# Privacy: never download LiteLLM's remote cost map or send telemetry.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
os.environ.setdefault("LITELLM_TELEMETRY", "False")

import litellm  # noqa: E402

from ..config import settings  # noqa: E402
from ..context import last_user_text  # noqa: E402
from ..foundry.catalog import Endpoint  # noqa: E402

litellm.telemetry = False
litellm.drop_params = True  # silently drop params a provider does not support
litellm.suppress_debug_info = True
if settings.litellm_callbacks:
    litellm.success_callback = list(settings.litellm_callbacks)
    litellm.failure_callback = list(settings.litellm_callbacks)

PASSTHROUGH_PARAMS = {
    "temperature", "top_p", "max_tokens", "max_completion_tokens", "stop", "n",
    "presence_penalty", "frequency_penalty", "tools", "tool_choice", "response_format",
    "seed", "logit_bias", "parallel_tool_calls", "user",
}


def echo_reply(messages: list[dict[str, Any]]) -> str:
    """Deterministic offline reply used by the built-in `sovereign-echo` model."""
    prompt = last_user_text(messages).strip()
    preview = prompt if len(prompt) <= 400 else prompt[:400] + "…"
    return (
        "Sovereign Echo (built-in offline model) received your message"
        + (f":\n\n> {preview}\n\n" if preview else ".\n\n")
        + "Connect Ollama, vLLM or a cloud provider to get real answers — "
        "this request was still traced, routed and policy-checked end to end."
    )


def _kwargs(endpoint: Endpoint, params: dict[str, Any]) -> dict[str, Any]:
    kwargs = {k: v for k, v in params.items() if k in PASSTHROUGH_PARAMS and v is not None}
    kwargs["timeout"] = settings.request_timeout
    if endpoint.api_base:
        kwargs["api_base"] = endpoint.api_base
    if endpoint.api_key_env and os.getenv(endpoint.api_key_env):
        kwargs["api_key"] = os.getenv(endpoint.api_key_env)
    if endpoint.provider == "vllm" and "api_key" not in kwargs:
        kwargs["api_key"] = os.getenv("VLLM_API_KEY", "not-needed")
    return kwargs


async def chat(
    endpoint: Endpoint,
    messages: list[dict[str, Any]],
    params: dict[str, Any],
    stream: bool = False,
) -> Any:
    """Call a chat model. Returns a LiteLLM ModelResponse or an async chunk stream."""
    kwargs = _kwargs(endpoint, params)
    if endpoint.provider == "local":
        kwargs.pop("tools", None)
        kwargs.pop("tool_choice", None)
        return await litellm.acompletion(
            model="openai/sovereign-echo",
            messages=messages,
            mock_response=echo_reply(messages),
            stream=stream,
            **kwargs,
        )
    if stream:
        kwargs["stream_options"] = {"include_usage": True}
    return await litellm.acompletion(model=endpoint.litellm_model, messages=messages, stream=stream, **kwargs)


async def embed(endpoint: Endpoint, inputs: list[str], params: dict[str, Any]) -> dict[str, Any]:
    """Create embeddings. The local model returns deterministic hash vectors."""
    if endpoint.provider == "local":
        data = []
        for index, text in enumerate(inputs):
            digest = hashlib.sha256(text.encode()).digest()
            vector = [(b - 128) / 128 for b in digest] * 8  # 256 dims
            data.append({"object": "embedding", "index": index, "embedding": vector})
        tokens = sum(max(1, len(t) // 4) for t in inputs)
        return {
            "object": "list",
            "data": data,
            "model": endpoint.name,
            "usage": {"prompt_tokens": tokens, "total_tokens": tokens},
        }
    kwargs = _kwargs(endpoint, params)
    resp = await litellm.aembedding(model=endpoint.litellm_model, input=inputs, **kwargs)
    return resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)


def response_cost(endpoint: Endpoint, response: Any, prompt_tokens: int, completion_tokens: int) -> float:
    """Catalog prices first (they reflect your contracts); LiteLLM's map as fallback."""
    if endpoint.input_cost_per_mtok or endpoint.output_cost_per_mtok or endpoint.is_private:
        return endpoint.cost(prompt_tokens, completion_tokens)
    try:
        return float(litellm.completion_cost(completion_response=response) or 0.0)
    except Exception:
        return 0.0
