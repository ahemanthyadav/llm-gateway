# CLAUDE.md

This file provides guidance to Claude Code when working with this repository.

## What this is

llm-gateway: Shared LiteLLM gateway for all home-lab projects.
LiteLLM 1.106.0 on TX2 (k3s, `llm` namespace). Routes via capability chains.

## Commands

```bash
# Validate config & arch tests
python3 tests/test_config.py
python3 -m unittest tests/test_arch.py

# Deploy
./ops/deploy.sh

# Smoke test
./ops/smoke.sh

# New project key
./ops/new-project.sh <project> <namespace> <caps,comma> <rpm> [budget]

# Rotate keys
./ops/rotate-keys.sh <project> <namespace> [<caps,comma> <rpm> [budget]] [--all] [--dry-run]
```

## Architecture

- **Config**: `config/litellm.yaml` (git-tracked, never edit in UI)
- **Routing**: `arch/capability_router.py` — capability → fallback chains
- **Budget**: `arch/rpm_budget.py` (NVIDIA free tier ≤30 RPM), `arch/budget_enforcer.py`
- **Keys**: `arch/project_key.py` — `sk-` + 48 chars, scoped per namespace
- **Providers**: 10 (NVIDIA, Gemini, Groq, Cloudflare, GitHub, Cerebras, OpenAI, Anthropic, OpenRouter, Ollama)
- **DB**: `litellm` database (role `litellm`) on TimescaleDB in the `market-data` namespace (separate DB/role from marketdata)

## Rules

1. **Never print secrets** — Provider keys, master key, salt in k8s Secrets only
2. **Config in git** — `config/litellm.yaml` only; never edit in UI
3. **Capability contract** — `fast-json`, `general`, `reasoning`, `long-context`, `embed`, `private`, `auto` (never rename/remove)
4. **`private` = local-only** — Never add cloud model; never cloud fallback; `auto` never routes to `private`
5. **NVIDIA free tier** — Per-deployment RPM sum ≤ 30
6. **Cluster rules from marketdata apply** — pi2 fragile, no registry, TX2 config load-bearing