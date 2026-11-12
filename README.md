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
routing (a deployment at its `rpm` is skipped before the call), one retry on 429, no retry on timeout, a 60 s
cooldown, then the next model in the chain. *Config written and tested; deploy pending:
`~/Documents/passion_projects/ai/AI-PENDING-WORK.md`.*

Current models (NVIDIA free tier, re-probed live 2026-11-12 after retirements, see ADR 0002 update; bake-off pending):

| Capability | 1st | 2nd | 3rd | last resort |
|---|---|---|---|---|
| `fast-json` | nemotron-3.5-lightning-30b-a3b (thinking off) | laguna-xs-2.1 | gpt-oss-20b | |
| `general` | mistral-large-4-1t-a52b | nemotron-3.5-super-vl-120b-a12b | → `fast-json` | local Qwen3.8-27B |
| `reasoning` | nemotron-3-ultra-550b-a55b | mistral-large-4-1t-a52b | → `general` | local Qwen3.8-27B |
| `long-context` | mistral-large-4-1t-a52b | nemotron-3.5-super-vl-120b-a12b | | |
| `embed` (2048-dim) | nemotron-3-embed-1b | llama-nemotron-embed-vl-1b-v2 | | |
| `private` | local Qwen3.8-27B | local Gemma-4-E4B | **no cloud** | |

Live status: `ops/smoke.sh --live` → SMOKE-OK (2026-11-12): fast-json 0.4 s, general 1.2 s, reasoning 4.3 s,
long-context 0.9 s, embed OK. `private` correctly fails while the workstation's Ollama is not reachable.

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
| admin UI (keys, usage) | `http://<node>:30400/ui` — log in with the master key (Secret `llm/llm-gateway`, field `master-key`) |

Details, gotchas and recovery: `docs/operations.md`. Decisions: `docs/adr/`.
