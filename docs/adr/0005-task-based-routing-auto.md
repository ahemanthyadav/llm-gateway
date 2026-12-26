# 0005. Task-based routing: `auto` capability (complexity router) + per-agent capabilities in coding agents

- Date: 2026-11-12
- Status: accepted (classifier behaviour measured with mock deployments in the gateway pod, LiteLLM 1.106.0)

## Context
Callers that know their task (marketdata jobs, market-analyst) already name a capability. Chat UIs and coding
agents send a mix of trivial and hard requests. Sending all of them to `reasoning` exhausts its NVIDIA rpm
(3 + 2/min), and sending all of them to `fast-json` gives weak answers on hard ones.

## Decision
1. New capability **`auto`** = LiteLLM `auto_router/complexity_router` (rule-based, local, <1 ms, no API call).
   Tiers forward to capabilities, so each target keeps its own fallback chain and the ADR 0004 rpm-aware switching:
   `SIMPLE → fast-json`, `MEDIUM → general`, `COMPLEX → reasoning`, `REASONING → reasoning`.
2. **Default tier boundaries.** Measured 2026-11-12 (mocks): greeting/summary/rename → fast-json; a code-writing
   task → general; an explicit step-by-step *finance* reasoning prompt → general. The scorer keys on code/technical
   vocabulary. Lowering `medium_complex` to ≤ 0.30 sent ordinary code requests to `reasoning`, which would drain its rpm.
3. `auto` **never** targets `private` or `embed` (test-enforced). Personal data must ask for `private` explicitly.
4. **Coding agents** map their sub-agents to capabilities instead of relying only on `auto`, e.g. in OpenCode:
   main agent `auto`, planner `reasoning`, explorer and titles/summaries `fast-json`, compaction `long-context`.
   Plus a local-only `private` agent that talks to Ollama directly.

## Consequences
- A known-type task should name its capability. `auto` is for unknown or mixed traffic.
- An LLM classifier (`classifier_type: llm` / `capability`, NVIDIA Switchyard prompt) would judge non-code reasoning
  better, but it costs one extra model call per request against the shared free rpm. Revisit when OpenRouter/Groq
  capacity exists.
- An agentic coding loop makes many calls per minute. On the NVIDIA free tier alone it will spill into
  `local-backup` often. More free providers (ADR 0004 pools) are the fix, not a different router.

## Evaluation 2026-12-26: Arch-Router-1.5B (Ollama) vs LiteLLM heuristics (C3)
Measured from inside `deploy/llm-gateway` against Ollama over LAN (`hf.co/mradermacher/Arch-Router-1.5B-GGUF:Q4_K_M`,
986 MB VRAM) on 10 prompts (3 `fast-json`, 3 `general`, 4 `reasoning` covering finance derivation, distributed systems,
induction proof, and subtle asyncio debugging):

| Classifier | Accuracy | Reasoning (4) | Median latency | Offline workstation behavior |
|---|---|---|---|---|
| LiteLLM `heuristic` (v1, active) | 5/10 | 0/4 (3 → `fast-json`, 1 → `general`) | 7.1 ms | Always available (in-process) |
| LiteLLM `heuristic_v2` | 5/10 | 0/4 (same misses) | 1.4 ms | Always available (in-process) |
| `Arch-Router-1.5B` (Ollama Q4_K_M) | **10/10** | **4/4** | 50 ms warm / 2.86 s cold | Raises `URLError` in 3 ms; LiteLLM `classifier_type: custom` supports `classifier_fallback: heuristic` + `classifier_plugin_timeout_ms: 3000` |

**Takeaway:** Arch-Router-1.5B clearly beats both built-in heuristics on non-code reasoning and multi-step prompts with
minimal warm latency (50 ms). Because it expects Katanemo's `<routes>` XML prompt and returns `{'route': '<name>'}`,
wiring it into `auto` requires a small LiteLLM `ClassifierPlugin` (`classifier_type: custom`,
`classifier_fallback: heuristic`, `classifier_plugin_timeout_ms: 3000`) so `auto` falls back cleanly to the in-process
heuristic whenever the workstation is off. Kept rule-based for now until we decide to ship that plugin.
