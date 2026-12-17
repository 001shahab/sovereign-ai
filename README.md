<p align="center">
  <img src="static/img/logo-3s.png" width="120" alt="3S Holding OÜ">
</p>

<h1 align="center">Sovereign AI</h1>

<p align="center">
  <b>See, optimise and control every AI request in your organisation — on your own infrastructure.</b><br>
  Self-hosted · open source (MIT License) · privacy-first<br>
  by <b>Prof. Shahab Anbarjafari</b> (<a href="mailto:shb@3sholding.com">shb@3sholding.com</a>) · 3S Holding OÜ
</p>

---

Sovereign AI is a single platform that sits between your people, apps and agents and the models they use:

| Module | What it does |
|---|---|
| **Gateway** | One OpenAI-compatible endpoint (`/v1`) for every model — OpenAI, Anthropic, Gemini, Mistral, Ollama, vLLM and 100+ more via LiteLLM. |
| **Atlas** *(observe)* | Live view of sessions, users, agents, cost, latency and outcomes. Every prompt, response, tool call and policy decision is traced. |
| **Foundry** *(optimise)* | Rule-based smart routing (by task, cost, quality, latency), a model catalog, and an evaluation runner that feeds quality scores back into routing. |
| **Control** *(govern)* | Policy engine that can **allow, deny, steer, redact or warn** before a request reaches a model, plus an append-only audit log. |

---

## 1. Run it — one command

You need **Python 3.10+**. Optional but recommended: **Node.js 18+** (builds the dashboard) and **PostgreSQL** (`brew install postgresql@16`). Ollama is detected automatically if it is running.

```bash
cd sovereign-ai
source myenv/bin/activate        # your virtual environment
python app.py
```

Then open **http://127.0.0.1:8000**.

That single command starts **everything**:

| Step | What `app.py` does |
|---|---|
| Python packages | Installs anything missing from `requirements.txt` into the active environment (first run only). |
| Database | Uses `DATABASE_URL` if set. Otherwise it creates and starts a **private PostgreSQL cluster** in `./data/postgres` (port 5433, localhost only) and stops it again when you exit. Without PostgreSQL installed it falls back to SQLite (`./data/sovereign.db`). |
| Dashboard | Runs `npm install` + `npm run build` for the React app — only when the frontend sources changed. |
| AI | Probes **Ollama** (`localhost:11434`) and **vLLM**, registering every model found as a *private* model. A built-in offline model, `sovereign-echo`, means the whole pipeline works even with no models or API keys. Cloud models light up as soon as you set their API key. |
| Server | Serves the gateway, the admin API (`/api/*`), interactive API docs (`/docs`) and the dashboard on port 8000. |

On first run a week of realistic **demo traffic** is seeded so the dashboards are not empty. You can remove it any time in **Settings → Demo data** (or start with `python app.py --no-demo`).

Stop with `Ctrl+C`.

### Useful options

```bash
python app.py --port 9000        # different port
python app.py --sqlite           # skip PostgreSQL, use SQLite
python app.py --no-demo          # no sample data
python app.py --rebuild          # force a fresh dashboard build
python app.py --dev              # + Vite dev server with hot reload on :5173
python app.py --reload           # auto-restart the backend on code changes
python app.py --host 0.0.0.0     # listen on all interfaces (use with SOVEREIGN_ADMIN_TOKEN)
```

### Adding models

* **Local / private:** start Ollama (`ollama serve`) and pull a model — it appears in **Foundry → Model catalog** within a minute (or press *Discover local models*).
* **Cloud:** copy `.env.example` to `.env` and set e.g. `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `MISTRAL_API_KEY`, then restart.
* **Anything else:** *Add model* in the catalog with any [LiteLLM model string](https://docs.litellm.ai/docs/providers) and optional API base.

### Docker Compose (servers)

```bash
docker compose up -d                       # gateway + dashboard + PostgreSQL 16
docker compose --profile ollama up -d      # + private Ollama server
docker compose --profile vllm up -d        # + vLLM (NVIDIA GPU)
```

---

## 2. Send traffic

### Managed path — through the gateway

Any OpenAI SDK works; change only the base URL. Use `model="auto"` to let Foundry route, or name a catalog model.

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="sk-sov-...")  # key optional by default

reply = client.chat.completions.create(
    model="auto",
    messages=[{"role": "user", "content": "Summarise our Q3 report"}],
    extra_headers={
        "X-Sovereign-User": "alice",
        "X-Sovereign-Team": "research",
        "X-Sovereign-Project": "analytics",
        "X-Sovereign-Session": "s-42",
        "X-Sovereign-Agent": "research-assistant",   # optional
        "X-Sovereign-Task": "summarize",             # optional, otherwise inferred
    },
)
print(reply.model, reply.choices[0].message.content)
```

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" -H "X-Sovereign-User: alice" \
  -d '{"model": "auto", "messages": [{"role": "user", "content": "Hello"}]}'
```

Streaming (`"stream": true`), tool calling and `/v1/embeddings` are supported. Each response carries `x-sovereign-trace-id`, `x-sovereign-model` and `x-sovereign-route` headers, plus a `sovereign` block (route reason, policy actions, cost) in non-streaming JSON.

### Observe-only path — connectors

Report AI activity that does **not** go through the gateway (existing apps, agent frameworks, vendor logs). Nothing is changed or blocked; policies run in *shadow mode* and would-be interventions are recorded in the audit log.

| Connector | Endpoint | Payload |
|---|---|---|
| `generic` | `POST /v1/observe/generic` | Native trace schema (one, or a batch under `traces`) |
| `openai` | `POST /v1/observe/openai` | An OpenAI request + response pair |
| `agent-events` | `POST /v1/observe/agent-events` | An agent run as ordered `llm` / `tool` / `retrieval` steps |

Copy-paste `curl` examples for each connector are in **Settings**, and `examples/quickstart.py` exercises both paths.

---

## 3. What you get in the dashboard

**Atlas**
* **Live** — requests, spend, latency (avg / p95), success rate, active sessions, agents and users, policy interventions, satisfaction, a traffic chart, managed vs observe split and a real-time feed (Server-Sent Events).
* **Sessions** — active-now and historical sessions with a per-session timeline.
* **Traces** — searchable, filterable list; the trace inspector shows route reason, every policy decision, a span waterfall (route → policy → LLM → tools), the conversation, tool calls, and 👍 / 👎 feedback.
* **Cost & usage** — spend, tokens and errors by team, user, project, model, agent or provider.
* **Model performance** — p50 / p95 latency, time-to-first-token, error rate, $ per 1K tokens, $ per request, satisfaction and evaluation score, side by side.

**Foundry**
* **Routing** — ordered rules (*when* task / team / project / size / keywords match, *then* use strategy `cheapest`, `fastest`, `best_quality`, `balanced` or a `fixed` model, optionally private-only) and a **route simulator**.
* **Evaluations** — datasets (hand-written JSONL or sampled from production traces), runs that compare models with `exact_match`, `contains`, `similarity`, `regex`, `json_valid` and `llm_judge` scorers, and **Apply scores to routing**.
* **Model catalog** — prices, quality, region, privacy, context window, availability; enable / disable; auto-discovery of local models.

**Control**
* **Policies** — before-model and after-model guardrails, each in *enforce* or *monitor* mode, scoped to users / teams / projects / agents, created from templates, with a dry-run **policy tester**.
* **Audit log** — every enforced, monitored and observed intervention and every configuration change.

**Workspace**
* **Playground** — chat with any model through the gateway, set attribution headers, see the routing and policy outcome of each message.
* **Settings** — effective privacy configuration, virtual API keys, connector snippets, demo data.

The UI is a light, responsive React app: a sidebar on desktop and a bottom tab bar on phones.

---

## 4. How a managed request flows

```mermaid
flowchart LR
    C[Client / agent] -->|/v1/chat/completions| G[Gateway]
    G --> R[Foundry router<br/>task → rule → strategy]
    R --> P1[Control: pre-policies<br/>allow · deny · steer · redact · warn]
    P1 -->|steer| R
    P1 -->|deny| X[403 + audit]
    P1 --> M[LiteLLM<br/>cloud · Ollama · vLLM · echo]
    M -->|fallbacks| M
    M --> P2[Control: post-policies]
    P2 --> T[(Atlas traces<br/>PostgreSQL)]
    T --> D[Dashboard · live SSE]
    T -.->|optional OTLP| L[Langfuse / OpenLIT]
    O[Connectors<br/>/v1/observe/*] -->|shadow policies| T
```

Every step is recorded as a span; every policy hit is written to the audit log.

---

## 5. Built-in policies

| Rule type | Matches when … | Typical action |
|---|---|---|
| `prompt_injection` | jailbreak / injection phrases are present | deny |
| `secrets` | API keys, tokens or private keys are present | deny |
| `pii` | email, phone, card (Luhn-checked), IBAN, Estonian ID code, US SSN, IP address | redact · steer to private |
| `data_residency` | the chosen model is not private / not in an allowed region | steer `{"private_only": true}` |
| `model_allowlist` / `model_denylist` | the model is (not) on a list | deny |
| `subject` | the user / team / project / agent is listed | deny · allow |
| `keyword` | a keyword or regex matches (input or output) | deny · warn |
| `max_tokens` | the prompt is too large; also caps output tokens | deny |
| `budget` | spend for a user / team / project / everyone reached a limit this day / week / month | steer `{"strategy": "cheapest"}` · deny |

All detectors run locally. No prompt is ever sent to a third party for classification.

---

## 6. Privacy and data residency defaults

* Binds to **127.0.0.1** only; Docker publishes the port on localhost only.
* **PII is redacted before traces are written** (`SOVEREIGN_REDACT_PII=true`).
* `SOVEREIGN_CAPTURE_CONTENT=false` stores metadata only, with no prompts or responses.
* Traces are **deleted after 30 days** (`SOVEREIGN_RETENTION_DAYS`).
* LiteLLM telemetry and remote cost-map downloads are **disabled**; token estimates are computed offline.
* Fallbacks for explicitly requested private models only go to other private models.
* Local models are tagged *private / on-prem* so policies can keep sensitive work on your hardware.
* Optional `SOVEREIGN_ADMIN_TOKEN` protects the dashboard. `SOVEREIGN_REQUIRE_API_KEY=true` requires virtual keys whose identity cannot be spoofed by headers.

All settings are listed in [`.env.example`](.env.example).

---

## 7. Tracing foundation: Langfuse and OpenLIT

Atlas stores traces in PostgreSQL as the source of truth, and can stream them to any OpenTelemetry backend using the GenAI semantic conventions:

```bash
# Langfuse v3
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:3000/api/public/otel
OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20<base64(public_key:secret_key)>

# OpenLIT
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

You can also enable LiteLLM's native callbacks for managed traffic, for example `SOVEREIGN_LITELLM_CALLBACKS=langfuse` with `pip install langfuse` and the `LANGFUSE_*` variables.

---

## 8. Project structure

```
sovereign-ai/
├── app.py                    # one-command launcher (deps, PostgreSQL, dashboard build, server)
├── requirements.txt
├── docker-compose.yml        # PostgreSQL + Sovereign (+ optional Ollama / vLLM profiles)
├── Dockerfile
├── .env.example
├── static/img/               # 3S Holding brand assets
├── examples/quickstart.py    # managed + observe traffic example
├── sovereign/
│   ├── main.py               # FastAPI app, lifespan, dashboard serving
│   ├── config.py             # settings (env / .env), privacy-first defaults
│   ├── db.py · models.py     # SQLAlchemy engine + ORM models
│   ├── context.py            # request identity + offline token estimates
│   ├── security.py           # admin token + virtual API keys
│   ├── seed.py               # default catalog, rules, policies, demo traffic
│   ├── gateway/              # /v1 API, managed pipeline, LiteLLM providers
│   ├── atlas/                # tracing, analytics, live SSE, OTLP export
│   ├── foundry/              # catalog, routing, evaluation runner
│   ├── control/              # policy engine, guardrails, audit log
│   └── connectors/           # observe-only adapters (generic, openai, agent-events)
└── frontend/                 # React + TypeScript (Vite), no UI framework
    └── src/{pages,components}
```

---

## 9. Extending

| To add … | Do this |
|---|---|
| **A model or provider** | Add it in *Model catalog* (or `DEFAULT_MODELS` in `sovereign/seed.py`). Any LiteLLM model string works; set `api_base` for self-hosted servers. |
| **A connector** | Subclass `Connector` in `sovereign/connectors/`, implement `parse(payload) -> list[ObservedTrace]`, and decorate it with `@register`. It is served at `/v1/observe/<name>` and listed in Settings. |
| **A policy rule type** | Write `_match_<type>(policy, inp, db) -> _Match \| None` in `sovereign/control/policy.py` and add it to `MATCHERS`. Allow / deny / steer / warn then work automatically. |
| **A guardrail detector** | Add a pattern to `PII_DETECTORS`, `SECRET_PATTERNS` or `INJECTION_PATTERNS` in `sovereign/control/guardrails.py`. |
| **A routing strategy** | Extend `_rank()` in `sovereign/foundry/routing.py` and add the name to `STRATEGIES`. |
| **An evaluation scorer** | Write `async def _score_<name>(output, expected, item, run)` in `sovereign/foundry/evaluation.py` and register it in `SCORERS` / `SCORER_INFO`. |
| **A dashboard page** | Add a component in `frontend/src/pages/` and one entry in `NAV` in `frontend/src/App.tsx`. |
| **A tracing backend** | Point `OTEL_EXPORTER_OTLP_ENDPOINT` at it, or extend `sovereign/atlas/exporters.py`. |

Frontend development: `python app.py --dev` runs the backend on :8000 and Vite with hot reload on :5173 (proxying `/api`, `/v1` and `/static`).

API reference: **http://127.0.0.1:8000/docs** (OpenAPI, generated from the code).

---

## 10. Production notes

* Put a TLS reverse proxy (Caddy, nginx, Traefik) in front, and set `SOVEREIGN_ADMIN_TOKEN` and `SOVEREIGN_REQUIRE_API_KEY=true`.
* Use a managed or replicated PostgreSQL via `DATABASE_URL`. Tables are created on start-up; adopt Alembic migrations as the schema evolves.
* The live feed uses in-process pub/sub. For several replicas, switch `atlas/live.py` to Redis or PostgreSQL `LISTEN/NOTIFY`.
* Analytics aggregate up to 50,000 recent rows per query. For larger volumes move percentiles into SQL (`percentile_cont`) or TimescaleDB continuous aggregates.

---

## License

Released under the **MIT License**. See [LICENSE](LICENSE).

Copyright © 2026 **Prof. Shahab Anbarjafari** ([shb@3sholding.com](mailto:shb@3sholding.com)), 3S Holding OÜ.
Author and sole contributor: Prof. Shahab Anbarjafari ([@001shahab](https://github.com/001shahab)).
