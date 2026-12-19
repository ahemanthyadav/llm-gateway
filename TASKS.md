# Pending Tasks — llm-gateway

All architecture modules are built and verified. These are the remaining improvements, grouped by tier.
Items marked **[no deps]** can be done immediately; items with dependencies must wait.

## Tier 1 — High Value (Safety & Observability)

| # | Task | Status | Deps |
|---|------|--------|------|
| 1 | Budget enforcement at request time (402 over budget, record spend after call) | **implemented** | arch/budget_enforcer.py |
| 2 | Redis-backed rate limiter + budget tracker (multi-replica safe) | **implemented** | arch/redis_state.py |
| 3 | Prometheus metrics endpoint (`/metrics`) | **implemented** | arch/metrics.py |
| 4 | `ops/delete-project.sh` — revoke/delete a project key | ✅ done | none |
| 5 | `ops/probe-models.sh` — probe model availability before adding to config | ✅ done | none |
| 6 | `arch/cost_estimator.py` — CLI cost/RPM feasibility estimator | ✅ done | none |
| 7 | Wire provider env vars into `manifests/gateway.yaml` | ✅ done | none |

## Tier 2 — Medium Value (Resilience & Operations)

| # | Task | Status | Deps |
|---|------|--------|------|
| 8 | Add non-NVIDIA models to `config/litellm.yaml` fallbacks | **implemented** | provider keys set |
| 9 | Canary / blue-green deployments (`ops/deploy.sh --canary`) | **implemented** | deploy.sh updated |
| 10 | `ops/rotate-keys.sh` — automated key rotation | **implemented** | new script |
| 11 | `ops/backup-db.sh` — automated `litellm` DB backups | **implemented** | new script |
| 12 | Client resilience examples (retry/backoff on 429/5xx) | **implemented** | examples/ |

## Tier 3 — Documentation & Polish

| # | Task | Status | Deps |
|---|------|--------|------|
| 13 | Embedding batch support documentation | **implemented** | docs/embeddings.md |
| 14 | Secret rotation procedures | **implemented** | docs/operations.md |
| 15 | Multi-provider setup guide | **implemented** | docs/multi-provider.md |

---

**Complete:** All 6 arch modules, test_config.py (8/8), ops/deploy.sh, ops/smoke.sh, AGENTS.md, gateway deployed SMOKE-OK on TX2.

**Infrastructure items still needing manual k8s changes:**
- Redis deployment (for Tier 1 #2 to be active at runtime)
- Prometheus server + service — ✅ deployed (`llm-prometheus`, ns `llm`) and scraping `llm-gateway:4000/metrics` (target UP). Gateway exposes LiteLLM's built-in `/metrics` via `litellm_settings.success_callback: ["prometheus"]` + `require_auth_for_metrics_endpoint: false`.
- TimescaleDB backup schedule (cronjob for Tier 2 #11)

---

## 2026-11-12 — free-first routing, `private`, `auto` (ADRs 0003–0005)

Config + tests + ADRs are written (12/12 tests; full config loads in the deployed LiteLLM 1.106.0). **Not deployed.**
Owner steps and exact commands: `~/Documents/passion_projects/ai/AI-PENDING-WORK.md`.

| # | Task | Status | Deps |
|---|------|--------|------|
| 16 | Deploy ADR 0003–0005 config (`ops/deploy.sh`), live smoke | ✅ 2026-11-12 SMOKE-OK + `--live`; `private` fails closed until Ollama listens on the LAN | — |
| 17 | Failover drill: dead endpoint → next model; group at rpm → skipped | ✅ 2026-11-12 DRILL-OK offline **and live**. Found and fixed: `RateLimitErrorRetries: 1` disabled the rpm skip in production (ADR 0004 update) | — |
| 18 | Project keys: market-analyst (general,reasoning 6/min), opencode (auto,… 10/min) | ⏳ owner runs `new-project.sh` | — |
| 19 | OpenRouter + Groq keys → `probe-models.sh` → provider pools ahead of `local-backup`; replace stale 2024 Groq/Gemini/OpenRouter entries | ⏳ blocked | owner keys |
| 20 | Evaluate Arch-Router-1.5B (Ollama) as `auto` classifier | ⏳ blocked | Ollama on LAN (A2) |
| 21 | Presidio PII-masking guardrail on cloud capabilities | 📝 ADR 0006 **proposed**: arm64 images exist, orin1 fits; needs owner go-ahead (node + marketdata factcheck risk) | owner decision |
| 22 | Bake-off of the replacement models (cloud + local) on marketdata facts | ✅ ADR 0002 "Bake-off 2026-11-12": `general` primary mistral-large-4 was 0/10 (always reasons → empty) → nemotron-super-vl thinking-off 10/10 + laguna 10/10; long-context reordered; qwen `think: false` (3/10 → 4/4) | — |
| 23 | Commit the 7 pre-existing uncommitted files (arch/, ops/) after owner review | ⏳ | owner review |
| 24 | `probe-models.sh` sent the provider key to the gateway (401) | ✅ fixed: probes the provider directly from the pod | — |
| 25 | Retirement watch: daily per-group check with fallbacks off + Telegram alert | ✅ CronJob `llm/model-watch` installed (06:30 IST); **Telegram Secret `llm/llm-gateway-alerts` still to create** (owner, see docs/operations.md) | owner Secret |
| 26 | `private.2` → official `gemma4:e4b-it-q8_0` | ✅ deployed (bake-off 10/10, 8 s) | — |
| 27 | Slow NVIDIA responses take ~3× `timeout` before failing (181 s at 60) | ✅ 2026-11-26 cause found and fixed for chat: `nvidia_nim` drops `max_retries`, so the OpenAI client made 3 attempts. `max_retries: 0` + `allowed_openai_params: [max_retries]` per deployment (test-enforced; live: 8.2 s at timeout 8, was ~27 s). **Embeddings still 3×** (LiteLLM `max_retries or 2`), ADR 0004 update | — |
| 28 | Drop or replace `fast-json.3` gpt-oss-20b (median 147 s, timeouts) | ✅ 2026-11-26 retired by NVIDIA (410) → `nemotron-3.5-bolt-e4b` (0.3–0.7 s). Same family as the primary; a third family comes with the provider pools (#19) | — |
| 29 | marketdata `manifests/llm/bakeoff.py` counts an empty reply as a first-try pass | ✅ 2026-11-26 fixed + test in the marketdata working tree (17/17), **uncommitted** there | owner commit |
| 30 | `embed` down: both NVIDIA embedding models retired (410 Gone), unnoticed because the watch has no Telegram Secret (#25) | ✅ 2026-11-26 `embed` → `nemotron-3.5-embed-1b` (2048-dim), `embed.2` → `nemotron-3.5-embed-8b` (4096-dim), `embed.3` → local `embeddinggemma:300m` (needs A2). Deployed `fe4a4f8f`, SMOKE-OK `--live`, MODEL-WATCH-OK | — |
| 31 | marketdata: `headline_embeddings` rows carry the retired model name, so semantic search only sees headlines embedded from now on | ⏳ marketdata decision: re-embed old headlines with the new model (rpm 2) or let them age out | owner |
