# Observability & Current State

**Updated:** 2026-12-25  
**Scope:** `llm-gateway` observability architecture and current routing state

---

## 1. Observability Strategy

| Component | Service / Manifest | Notes |
|---|---|---|
| LLM trace metadata (latency, tokens, model, status) | Langfuse Cloud (`us.cloud.langfuse.com`) | `turn_off_message_logging: true` in `config/litellm.yaml` so prompts/responses (including `private`) never leave the cluster (ADR 0003) |
| Gateway Prometheus metrics (`/metrics`) | Local `llm-prometheus` (`manifests/prometheus.yaml`, pinned to TX2) | Scrapes `llm-gateway:4000/metrics`, `llm-redis:9121`, and `llm-node-exporter:9100`; alerts use LiteLLM's `litellm_*` metric names |
| Cloud dashboards / long-term metrics (optional) | Grafana Cloud (Free tier) | Can add `remote_write` from Prometheus or direct export without adding heavy local stacks (Grafana/Loki/self-hosted Langfuse) to N100 or 1 GB Pis |
| Retirement watch | CronJob `llm/model-watch` (`manifests/model-watch.yaml`) | Daily 06:30 IST check with `disable_fallbacks: true` + Telegram alert via `Secret llm/llm-gateway-alerts` |

### Why Lightweight Local Scraping + Cloud Tracing
- **N100/minipc** is the k3s control plane — avoid heavy observability stacks (self-hosted Langfuse, Loki, full `kube-prometheus-stack`).
- **Pis** have 1 GB RAM (`pi2` cordoned) — workloads are pinned to TX2 (`ahytx2-desktop`) with the `gpu=true:NoSchedule` toleration.
- **CGNAT** — outbound-only cloud telemetry (Langfuse Cloud / Grafana Cloud) works with no inbound ports.

---

## 2. Langfuse Tracing Setup

1. Populate Langfuse keys in `Secret llm/llm-gateway` without echoing values:
   ```bash
   ops/set-provider-key.sh langfuse-public-key ~/.secrets.ai LANGFUSE_PUBLIC_KEY
   ops/set-provider-key.sh langfuse-secret-key ~/.secrets.ai LANGFUSE_SECRET_KEY
   ```
2. `manifests/gateway.yaml` injects `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY` (`optional: true`), plus `LANGFUSE_HOST` and `LANGFUSE_BASE_URL` set to `https://us.cloud.langfuse.com` (US region; EU `cloud.langfuse.com` returns 401 for US-region keys).
3. `config/litellm.yaml` enables:
   ```yaml
   litellm_settings:
     turn_off_message_logging: true
     success_callback: ["prometheus", "langfuse"]
     failure_callback: ["prometheus", "langfuse"]
   ```

---

## 3. Current Routing Summary (`config/litellm.yaml`)

| Capability | Primary | Cloud Fallbacks | Last Resort |
|---|---|---|---|
| `fast-json` | `nemotron-3.5-lightning-30b-a3b` (NVIDIA, think off) | `cloudflare-gpt-oss-20b` → `laguna-xs-2.1` → `nemotron-3-nano-omni` → `groq-gpt-oss-20b` → `gemini-3.5-flash-lite` | — |
| `general` | `nemotron-3.5-super-vl-120b-a12b` (NVIDIA, think off) | `cloudflare-llama-3.1-8b` → `laguna-xs-2.1` → `fast-json` → `groq-gpt-oss-120b` → `gemini-3.8-flash` | `local-backup` (Qwen3.8-27B) |
| `reasoning` | `qwen4-35b-a3b` (NVIDIA) | `cloudflare-gpt-oss-120b` → `laguna-xs-2.1` → `general` → `gemini-3.8-flash` | `local-backup` (Qwen3.8-27B) |
| `long-context` | `nemotron-3.5-super-vl-120b-a12b` (NVIDIA, think off) | `laguna-xs-2.1` → `gemini-3.5-flash-lite` | — |
| `embed` | `ollama/embeddinggemma:300m` (768-dim, local) | — (single vector space for RAG compatibility) | — |
| `private` | `ollama_chat/qwen3.8-27b` (think off, local) | **none (fails closed, ADR 0003)** | `ollama_chat/gemma4:e4b-it-q8_0` |
| `auto` | `auto_router/complexity_router` | Routes to `fast-json` / `general` / `reasoning` (never `private` or `embed`) | — |

---

## 4. Verification Commands

```bash
# 1. Config + architecture tests
python3 tests/test_config.py && python3 -m unittest tests/test_arch.py

# 2. Cluster health
kubectl -n llm get pods

# 3. End-to-end smoke test (add --live for real provider calls)
ops/smoke.sh

# 4. Prometheus metrics endpoint (NodePort on any cluster node)
curl -s http://<cluster-node>:30400/metrics | head -20
```
