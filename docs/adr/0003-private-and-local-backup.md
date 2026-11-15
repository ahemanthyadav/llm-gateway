# 0003. Workstation GPU: `private` capability (local only) and `local-backup` (last resort for cloud chains)

- Date: 2026-11-12
- Status: accepted

## Context
Every chain runs on the NVIDIA free tier (≈ 40 rpm per account, capped at 30 in config). The RTX 3090 workstation
runs Ollama with Qwen3.8-27B (UD-Q5_K_M, fully on GPU, ~35 tok/s measured 2026-11-12). It costs nothing per call and
has no rate limit, but it is one GPU, not always on, and shared with ComfyUI.

Owner's policy (2026-11-12): **free cloud APIs (NVIDIA, OpenRouter, other free tiers) are the default for
everything. The local GPU is (a) the backup and (b) the only place sensitive or personal data may be processed.**

## Decision
1. **`private`** — new public capability for sensitive/personal data (notes, email, calendar, health, finances of
   people). Chain: `private` (qwen3.8-27b) → `private.2` (gemma-4-e4b), **both local**. There is **no cloud
   fallback**: if the workstation is off, the call fails. It fails closed by design. `tests/test_config.py` fails the
   build if any model in the `private` chain is not `gw_provider: ollama` + `gw_local: true`.
2. **`local-backup`** — internal group (not a capability) appended as the **last** member of `general` and
   `reasoning`. Cloud free tiers stay first (bake-off order of ADR 0002 unchanged), and NVIDIA 429s/outages degrade to the
   local GPU instead of failing. A test enforces "local is last".
3. Not added to `embed` (a different vector space would corrupt `headline_embeddings`) or to `fast-json` (its
   primary answers in 1.8 s; a cold local load is ~30 s).
4. The stale placeholder entries `ollama-llama3.2` / `ollama-llama3.1` (never installed) are removed.
5. New free cloud providers (OpenRouter `:free`, Groq, Gemini) are added **into the cloud chains, ahead of
   `local-backup`**, once their keys are set and `ops/probe-models.sh` confirms each model id. They are never added
   to `private`.

## Consequences
- Clients choose the data class: public/market data → `general`/`reasoning`/`fast-json`; anything personal →
  `private`. Getting this wrong is the main risk, so project keys for personal-data projects should be scoped to
  `private` only (`ops/new-project.sh <p> <ns> private <rpm>`). That way they cannot reach a cloud capability at all.
- Ollama must listen beyond localhost (`OLLAMA_HOST=0.0.0.0:11434`). It has no auth, so it relies on the home
  LAN/tailnet boundary. Personal data crosses the LAN in plain HTTP from gateway to workstation: acceptable on the
  home LAN, not acceptable over the public internet.
- `private`/`local-backup` quality is not part of the ADR 0002 bake-off. Re-run the bake-off before promoting local
  ahead of any cloud model.

## Update 2026-11-12 (pending E2)
`private.2` is now the official `gemma4:e4b-it-q8_0` (Ollama library build). It replaces the uncensored
community build `gemma-4-e4b:q8kp`. Same family and quant; the chain is still local only. Bake-off on 10 days of marketdata facts: see ADR 0002.
