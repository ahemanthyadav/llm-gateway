# llm-gateway

One shared, OpenAI-compatible LLM endpoint for every project on the home lab — many AI providers
behind stable **capability names**, automatic failover, per-project keys/limits/budgets, usage
logging. Runs on the k3s cluster (TX2), built on [LiteLLM](https://docs.litellm.ai) 1.106.0.

```
projects (any language / OS) ──OpenAI API + project key──▶ llm-gateway ──▶ NVIDIA (now) · any provider (later)
```

## Use it from a project

| Where the client runs | Base URL |
|---|---|
| inside the cluster | `http://llm-gateway.llm.svc.cluster.local:4000/v1` |
| LAN / tailnet machine | `http://<any-cluster-node>:30400/v1` |

Ask for a **capability**, never a vendor model:

| Capability | For | Failover chain (see `config/litellm.yaml`) |
|---|---|---|
| `fast-json` | short structured output: summaries, extraction | 3 models, 3 families |
| `general` | everyday chat / writing | 2 models → `fast-json` → **local GPU (last resort)** |
| `reasoning` | harder multi-step questions | 2 models → `general` → **local GPU (last resort)** |
| `long-context` | big inputs | 2 models |
| `embed` | embeddings (`/v1/embeddings`) | 2 models |
| `private` | **sensitive / personal data** | workstation GPU only (Qwen3.8-27B → Gemma-4-E4B). **No cloud fallback: fails closed** (ADR 0003) |
| `auto` | mixed traffic (chat UIs, coding agents) | complexity router → `fast-json` / `general` / `reasoning`, then their chains (ADR 0005) |

**Routing policy (ADRs 0003–0005, 2026-11-12):** free cloud tiers first, the local GPU only as the last resort
(`local-backup`) and as the only route for personal data (`private`). Free-tier limits are handled by rpm-aware
routing (a deployment at its `rpm` is skipped before the call, proven live by `ops/failover-drill.sh --live`), no retry
on 429 or timeout (straight to the next model), a 60 s cooldown. Deployed (config `49322850`).

Current models (`config/litellm.yaml` is the single source of truth; order per ADR 0002 bake-off and live probes):

| Capability | Primary | Cloud fallbacks | Last resort |
|---|---|---|---|
| `fast-json` | nemotron-3.5-lightning-30b-a3b (thinking off) | cloudflare-gpt-oss-20b → laguna-xs-2.1 → nemotron-3-nano-omni → groq-gpt-oss-20b → gemini-3.5-flash-lite | — |
| `general` | nemotron-3.5-super-vl-120b-a12b (thinking off) | cloudflare-llama-3.1-8b → laguna-xs-2.1 → `fast-json` → groq-gpt-oss-120b → gemini-3.8-flash | local Qwen3.8-27B |
| `reasoning` | qwen4-35b-a3b | cloudflare-gpt-oss-120b → laguna-xs-2.1 → `general` → gemini-3.8-flash | local Qwen3.8-27B |
| `long-context` | nemotron-3.5-super-vl-120b-a12b (thinking off) | laguna-xs-2.1 → gemini-3.5-flash-lite | — |
| `embed` | local Ollama `embeddinggemma:300m` (768-dim, single vector space) | — | — |
| `private` | local Qwen3.8-27B (think off) | **no cloud** (`turn_off_message_logging: true` keeps payloads off cloud tracers) | local Gemma 4 E4B (official q8_0) |

Live status: `ops/smoke.sh --live` → SMOKE-OK (2026-11-12, after the reorder): fast-json 0.4 s, general 0.3 s,
reasoning 0.7 s, long-context 0.4 s, embed OK. `private` fails closed while the workstation's Ollama listens only on
localhost (pending A2). Daily check: CronJob `llm/model-watch`.

The response's `model` field says which model actually answered. Examples: `examples/` (curl, Python,
Node, OpenCode). Any OpenAI-compatible SDK or tool works — that is the whole client contract.

**Your project is responsible for:** what data it sends (no personal data to free providers), validating
answers, and behaving well when the gateway or every provider is down (degrade, never block).
Give `max_tokens` room (≥ 800 on `general`/`reasoning`): reasoning models think first, and a small limit returns
**empty** content.

## Projects
| Project | Namespace / Secret | Capabilities | Limit | Budget | Uses |
|---|---|---|---|---|---|
| marketdata | `market-data/llm-gateway-key` | fast-json, general, embed | 10 req/min | $0 (free only) | ML-7a daily note, forgiving `/stock` lookup |
| market-analyst *(pending key)* | `market-data/llm-gateway-key-analyst` | general, reasoning | 6 req/min | $0 | `../market-analyst` research memos |
| opencode *(pending key)* | `market-data/llm-gateway-key-opencode` | auto, fast-json, general, reasoning, long-context | 10 req/min | $0 | coding agent on the workstation (ADR 0005) |

## Add a project
```bash
ops/new-project.sh <project> <k8s-namespace> fast-json,general 10 0     # capabilities, req/min, $ budget (0 = free only)
```
Stores the key (never printed) as Secret `<namespace>/llm-gateway-key` (`api-key`, `base-url`). For a client
outside the cluster, read it from that Secret into the client's own secret store.

## Add a provider or change models
1. Key: `ops/set-provider-key.sh <field> <env-file> <VAR>` (+ an `env` entry in `manifests/gateway.yaml`).
2. Models: edit `config/litellm.yaml` — new deployments, fallback chains. Free tiers first; paid models only in
   chains used by projects with a budget.
3. `python3 tests/test_config.py && ops/deploy.sh && ops/smoke.sh` (`--live` once a key exists).

Clients change nothing.

## Operate
| Task | Command |
|---|---|
| first install | `ops/bootstrap.sh` (DB + Secret) → `ops/deploy.sh` → `ops/smoke.sh` |
| deploy config/manifest change | `ops/deploy.sh` |
| prove it works (no key needed) | `ops/smoke.sh` — failover, key scoping, rate limit |
| real calls | `ops/smoke.sh --live` |
| is any model retired / slow? | `ops/model-watch.sh local` (CronJob `llm/model-watch` runs it daily 06:30 IST) |
| prove failover mechanics | `ops/failover-drill.sh` (offline, no provider call) · `--live` adds an rpm spill-over burst |
| probe a new model id | `ops/probe-models.sh --provider nvidia --models <id,...>` (direct to the provider) |
| score models on marketdata's task | `python3 ops/bakeoff.py` (ADR 0002 method; cloud + local; writes nothing) |
| admin UI (keys, usage) | `http://<node>:30400/ui` — log in with the master key (Secret `llm/llm-gateway`, field `master-key`) |

Details, gotchas and recovery: `docs/operations.md`. Decisions: `docs/adr/`.
