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

**Complete:** All 6 arch modules, test_config.py (18/18), test_arch.py (10/10), ops/deploy.sh, ops/smoke.sh, AGENTS.md, gateway deployed SMOKE-OK on TX2.

**Infrastructure status (k8s namespace `llm`):**
- Redis deployment — ✅ deployed (`llm-redis`, ns `llm`, 1/1 Running, `manifests/redis.yaml`)
- Prometheus server + service — ✅ deployed (`llm-prometheus`, ns `llm`, persistent TX2 SSD storage, `manifests/prometheus.yaml`) and scraping `llm-gateway:4000/metrics` (target UP). Gateway exposes LiteLLM's built-in `/metrics` via `litellm_settings.success_callback: ["prometheus"]` + `require_auth_for_metrics_endpoint: false`.
- TimescaleDB backup CronJob — ✅ deployed (`cronjob/litellm-timescaledb-backup`, ns `llm`, 02:00 IST daily to `/mnt/tx2-ssd/backups` with 30-day retention, `manifests/timescaledb-backup.yaml`; verified `Complete`)

---

## 2026-11-12 — free-first routing, `private`, `auto` (ADRs 0003–0005)

Config + tests + ADRs are deployed and verified (18/18 `test_config.py`, 10/10 `test_arch.py`).
Owner steps and cross-project status: `~/Documents/passion_projects/ai/AI-PENDING-WORK.md`.

| # | Task | Status | Deps |
|---|------|--------|------|
| 16 | Deploy ADR 0003–0005 config (`ops/deploy.sh`), live smoke | ✅ 2026-11-12 SMOKE-OK + `--live`; 2026-12-26 A2 applied (Ollama on `*:11434`) — `private`, `private.2`, `local-backup` all verified OK via gateway | — |
| 17 | Failover drill: dead endpoint → next model; group at rpm → skipped | ✅ 2026-11-12 DRILL-OK offline **and live**. Found and fixed: `RateLimitErrorRetries: 1` disabled the rpm skip in production (ADR 0004 update) | — |
| 18 | Project keys: market-analyst (general,reasoning 6/min), opencode (auto,… 10/min) | ✅ 2026-12-26 created `market-data/llm-gateway-key-analyst` and `market-data/llm-gateway-key-opencode` via `ops/new-project.sh` | — |
| 19 | Non-NVIDIA provider keys → `probe-models.sh` → provider pools ahead of `local-backup`; replace stale Groq/Gemini/OpenRouter entries | ✅ 2026-12-26 Cloudflare, Groq, Google free-tier, and OpenRouter keys set; active chains use Cloudflare + Groq + Google free-tier (`gemini-3.5-flash-lite`, `gemini-3-flash-preview`) ahead of `local-backup`; retired 404 OpenRouter entries removed | — |
| 20 | Evaluate Arch-Router-1.5B (Ollama) as `auto` classifier | ✅ 2026-12-26 evaluated (ADR 0005): Arch-Router-1.5B scored **10/10** (50 ms warm / 2.86 s cold) vs **5/10** for LiteLLM `heuristic` & `heuristic_v2` (both 0/4 on reasoning). Wiring it into `auto` needs a LiteLLM `ClassifierPlugin` with `classifier_fallback: heuristic` for when workstation is off | optional follow-up |
| 21 | Presidio PII-masking guardrail on cloud capabilities | 📝 ADR 0006 **proposed**: note `orin1` is standalone (not a k3s node — cluster nodes are `minipc`, `ahytx2-desktop`, `pi1–pi3`); needs owner go-ahead on placement (standalone Docker on `orin1` vs `pve2` vs workstation) | owner decision |
| 22 | Bake-off of the replacement models (cloud + local) on marketdata facts | ✅ ADR 0002 "Bake-off 2026-11-12": `general` primary mistral-large-4 was 0/10 (always reasons → empty) → nemotron-super-vl thinking-off 10/10 + laguna 10/10; long-context reordered; qwen `think: false` (3/10 → 4/4) | — |
| 23 | Commit the 7 pre-existing uncommitted files (arch/, ops/) after owner review | ✅ committed on `main` | — |
| 24 | `probe-models.sh` sent the provider key to the gateway (401) | ✅ fixed: probes the provider directly from the pod | — |
| 25 | Retirement watch: daily per-group check with fallbacks off + Telegram alert | ✅ CronJob `llm/model-watch` installed (06:30 IST) and Secret `llm/llm-gateway-alerts` present; `MODEL-WATCH-OK` (17/17 active cloud models) | — |
| 26 | `private.2` → official `gemma4:e4b-it-q8_0` | ✅ deployed (bake-off 10/10, 8 s; verified 4.0 s via gateway 2026-12-26) | — |
| 27 | Slow NVIDIA responses take ~3× `timeout` before failing (181 s at 60) | ✅ 2026-11-26 cause found and fixed for chat: `nvidia_nim` drops `max_retries`, so the OpenAI client made 3 attempts. `max_retries: 0` + `allowed_openai_params: [max_retries]` per deployment (test-enforced; live: 8.2 s at timeout 8, was ~27 s). **Embeddings still 3×** (LiteLLM `max_retries or 2`), ADR 0004 update | — |
| 28 | Drop or replace `fast-json.3` gpt-oss-20b (median 147 s, timeouts) | ✅ 2026-11-26 retired by NVIDIA (410) → `nemotron-3.5-bolt-e4b` (0.3–0.7 s); later updated 2026-12-23 to `nemotron-3-nano-omni-30b-a3b-reasoning` | — |
| 29 | marketdata `manifests/llm/bakeoff.py` counts an empty reply as a first-try pass | ✅ fixed and committed (`../marketdata` working tree clean on `main`) | — |
| 30 | `embed` down: both NVIDIA embedding models retired (410 Gone) | ✅ 2026-11-26 fixed on NVIDIA; 2026-12-25 migrated to Cloudflare Workers AI `@cf/baai/bge-m3` (1024-dim, 3000 RPM free tier, OpenAI-compat endpoint) | — |
| 31 | marketdata: `headline_embeddings` rows carry the retired model name | ✅ 2026-12-26 verified in TimescaleDB: all 8,640 rows are now `@cf/baai/bge-m3` (0 retired-model rows remain) | — |
