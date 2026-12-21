# llm-gateway — Open-Source Comparison & Adoption Plan

**Project**: llm-gateway (LiteLLM 1.106.0 on TX2, k3s `llm` namespace)

---

## ✅ ADOPT NOW

| Tool | Why | Integration Point |
|------|-----|-------------------|
| **OpenBB SDK** | Data source for market data enrichment | Add as provider in LiteLLM for market data capabilities |
| **OpenBB Provider Abstraction** | Pattern for normalizing multi-provider data | Already similar pattern in `config/litellm.yaml` |

---

## ❌ SKIP

| Tool | Reason |
|------|--------|
| **FinRobot** | Replaces LiteLLM router; SourceForge risk |
| **FinGPT** | Model-centric; real-time feeds = write risk |
| **Kronos** | Wrong layer (price prediction) |
| **FinRobot/FinGPT (core)** | SourceForge risk; replaces LiteLLM |

---

## 🎯 Integration Roadmap

| Week | Action |
|------|--------|
| **1** | `pipx install openbb` on admin workstation → configure TimescaleDB |
| **2** | Add `/openbb` command to Telegram bot via `stocks.py` (marketdata) |
| **3** | Add OpenBB as a provider in LiteLLM for market data capabilities |

---

## 🎯 Current Status

- Test config: 12/12 tests passing
- 10 providers configured: NVIDIA, Gemini, Groq, Cloudflare, GitHub, Cerebras, OpenAI, Anthropic, OpenRouter, Ollama
- NVIDIA free tier: RPM sum ≤ 30
- DB: TimescaleDB in `llm` namespace (separate from marketdata)
- Remaining items tracked in `TASKS.md` (12 items)

---

*See ARCHITECTURE_COMPARISON.md for full cross-project analysis.*