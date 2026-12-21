# 0002. NVIDIA models are provisional until a bake-off with a real key

- Date: 2026-10-18
- Status: accepted

## Context
The capability chains were filled from NVIDIA's public model list (81 models, 2026-10-18) by family diversity and size,
without any real call (no key yet). Model quality for our tasks (short JSON, numbers copied faithfully) is unmeasured.

## Decision
Once the NVIDIA key is set, run a bake-off per capability: each candidate on the same real prompts (for `fast-json`:
10 days of marketdata facts), scored by the client's validator pass rate, latency and refusal rate. The winner becomes
the primary, the next two from other families the fallbacks. Model ids stay pinned (no `latest` aliases — tested).

## Update 2026-10-19
Key placed. A live probe replaced every model the account cannot reach (404 "not found for account") and set
`enable_thinking: false` on the `fast-json` primary (see operations.md). `ops/smoke.sh --live` → SMOKE-OK.

## Bake-off result (2026-10-19, fast-json quality)
10 trading days of marketdata facts × 5 candidate groups, scored by the client's full number+direction check:

| group (model) | first-try pass | final pass | median latency |
|---|---|---|---|
| fast-json.2 (gemma-4-31b-it) | 100 % | 100 % | 11.7 s |
| general.2 (gemma-4-31b-it) | 100 % | 100 % | 11.7 s |
| general (gpt-oss-20b) | 100 % | 90 % | 9.9 s |
| fast-json (nemotron-3.5-lightning, thinking off) | 90 % | 100 % | 1.8 s |
| fast-json.3 (gpt-oss-20b) | 90 % | 90 % | 15.0 s |

**Order kept as-is.** After the built-in retry the top four all reach 100 % final quality, and the current primary is
~6× faster with no JSON-fence quirk; 10 runs is too small a sample to pay that latency for one first-try difference.
Revisit only if narrative quality regresses; re-run the bake-off when a model is retired or added.

## Consequences
- Until then failover works but the order is a guess. `ops/smoke.sh --live` proves reachability, not quality.
- Re-run the bake-off when a provider retires a model or a new provider is added.

## Update 2026-11-12: retirements found by `ops/smoke.sh --live`
NVIDIA retired `z-ai/glm-5.3` (410 Gone, end of life 2026-10-28). `nemotron-3-super-120b-a12b` and `gemma-4-31b-it` now
return 404 for this account, and `gpt-oss-20b` answers in 53–75 s. Effect since ~late October: `reasoning` silently fell
through to `general`, and `long-context` failed. Replaced from a direct live probe of the account (all answered in < 2 s):

| group | before | now |
|---|---|---|
| fast-json.2 | gemma-4-31b-it | poolside/laguna-xs-2.1 |
| general / general.2 | gpt-oss-20b / gemma-4-31b-it | mistral-large-4-1t-a52b / nemotron-3.5-super-vl-120b-a12b |
| reasoning / reasoning.2 | nemotron-3-super-120b / glm-5.3 | nemotron-3-ultra-550b-a55b / mistral-large-4-1t-a52b |
| long-context / long-context.2 | glm-5.3 / nemotron-3-super-120b | mistral-large-4-1t-a52b / nemotron-3.5-super-vl-120b-a12b |

`fast-json` primary and both `embed` models are unchanged. Live smoke after the change: fast-json 0.4 s, general 1.2 s,
reasoning 4.3 s, long-context 0.9 s, embed OK. **The bake-off for the new models is still owed** (pending list C5).
`ops/probe-models.sh` sends the provider key to the gateway instead of the provider (401), so it needs a fix (pending D7).
Probes were done directly from the pod.

## Bake-off 2026-11-12 (pending C5): replacements + local models
`ops/bakeoff.py`: same method and the same `narrate()` + factcheck as marketdata's `bakeoff.py`, 10 trading days
(2026-10-26 … 11-11), per group with `disable_fallbacks`, rpm-aware pacing, and an empty reply counted as a **fail**
(marketdata's script counted `""` as a first-try pass, because it contains no bad numbers).

| group (model) | final pass | median | finding |
|---|---|---|---|
| fast-json (nemotron-3.5-lightning, thinking off) | 10/10 | 1.7 s | unchanged primary, confirmed |
| fast-json.2 (laguna-xs-2.1) | 10/10 | 1.2 s | |
| fast-json.3 (gpt-oss-20b) | 6/10 | **147 s** | NVIDIA queue; 3 timeouts. Last in its chain, so rarely reached; drop candidate |
| general, old (mistral-large-4-1t) | **0/10** | **83 s** | always reasons (`enable_thinking` ignored, `reasoning_effort` → 400) → **empty content**, which is not an error, so no fallback |
| general.2, old (nemotron-3.5-super-vl, thinking on) | 3/10 | 9 s | empty content (thinking ate the budget) |
| nemotron-3.5-super-vl, **thinking off** | 4/4 direct → **10/10** via gateway | **1.2 s** | **new `general` primary** |
| reasoning (nemotron-3-ultra) | 5/10 | 24 s | short-note task only; thinking is expected here, kept |
| local qwen3.8-27b (default) | 3/10 | 40 s | empty content; with `think: false` 4/4 at ~4 s (litellm 1.106 `ollama_chat`) → set on `private` + `local-backup` |
| local gemma4:e4b-it-q8_0 | 10/10 | 8 s | new `private.2` (E2) |

**Changes (deployed config `0cf55c3a`):** `general` = nemotron-super-vl (thinking off) → `general.2` = laguna-xs-2.1;
`long-context` = nemotron-super-vl (thinking off) → mistral-large-4; qwen `think: false`; `num_retries: 0` (ADR 0004
update). Live smoke after: fast-json 0.4 s, general 0.4 s, reasoning 0.8 s, long-context 0.3 s, embed OK.
**Lesson:** a reasoning model under a fixed `max_tokens` fails *silently* (empty 200), and fallbacks do not catch
that. Turn thinking off for every non-`reasoning` group, and score empty replies as failures.

## Update 2026-11-26: three more retirements
`ops/model-watch.py` reported 410 Gone for `embed` (nemotron-3-embed-1b), `embed.2` (llama-nemotron-embed-vl-1b-v2) and
`fast-json.3` (gpt-oss-20b); `embed` had no working model. Replaced from a live direct probe of NVIDIA's catalogue:
- `embed` → nemotron-3.5-embed-1b (2048-dim, 0.3 s); `embed.2` → nemotron-3.5-embed-8b (4096-dim, 1.6–14 s). The other
  five embedding ids in the catalogue return 404 for this account. `embed.3` → local embeddinggemma:300m.
- `fast-json.3` → nemotron-3.5-bolt-e4b (0.7 s, exact JSON). Too slow for this slot: step-5-preview (5–8 s, one
  truncated reply), minimax-m3.1-flash and kimi-k3.1-pro (30–40 s). glm-5.3-flash timed out; gemma-3 ids 404.
- Not bake-off scored on marketdata facts yet: `fast-json.3` is last in its chain and embeddings are not part of it.

