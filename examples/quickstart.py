"""Send traffic to a running Sovereign AI instance through both paths.

    python examples/quickstart.py

1. Managed path   — a chat completion through the gateway (routed, policy-checked, traced).
2. Observe path   — report an LLM call your app made elsewhere (recorded, never changed).

Uses plain HTTP so it has no extra dependencies; the official `openai` SDK
works the same way with `base_url="http://127.0.0.1:8000/v1"`.
"""

import time

import httpx

BASE = "http://127.0.0.1:8000"
IDENTITY = {
    "X-Sovereign-User": "alice",
    "X-Sovereign-Team": "research",
    "X-Sovereign-Project": "analytics",
    "X-Sovereign-Session": f"quickstart-{int(time.time())}",
    "X-Sovereign-Agent": "quickstart-script",
}


def managed() -> None:
    resp = httpx.post(
        f"{BASE}/v1/chat/completions",
        headers=IDENTITY,
        json={"model": "auto", "messages": [{"role": "user", "content": "Summarize why data sovereignty matters."}]},
        timeout=180,
    )
    body = resp.json()
    if resp.status_code != 200:
        print("Blocked or failed:", body["error"]["message"])
        return
    print("Model:", body["model"])
    print("Route:", body["sovereign"]["route"])
    print("Answer:", body["choices"][0]["message"]["content"][:300])


def observe() -> None:
    resp = httpx.post(
        f"{BASE}/v1/observe/openai",
        json={
            "request": {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hello from my own app"}]},
            "response": {
                "choices": [{"message": {"role": "assistant", "content": "Hi! This call never touched the gateway."}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 10},
            },
            "latency_ms": 640,
            "user_id": "bob",
            "team": "engineering",
            "project": "copilot",
        },
    )
    print("Observed:", resp.json())


if __name__ == "__main__":
    managed()
    observe()
