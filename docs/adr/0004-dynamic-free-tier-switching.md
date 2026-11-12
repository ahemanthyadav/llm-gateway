# 0004. Dynamic switching between free providers: proactive rpm routing, fast failover, provider pools

- Date: 2026-11-12
- Status: accepted (router settings verified to construct on the deployed LiteLLM 1.106.0)

## Context
Owner policy (ADR 0003): free cloud tiers first, local GPU last. The gateway used `simple-shuffle`,
`num_retries: 2` and a 300 s cooldown. A 429 or a hung free endpoint was therefore retried up to 3× on the same
provider before moving on, and a recovered provider stayed excluded for 5 minutes. Free tiers reset per minute.

## Decision
1. **Proactive:** `routing_strategy: usage-based-routing-v2`. The router tracks each deployment's rpm/tpm against its
   configured `rpm` and skips a deployment at its limit before calling it, so there is no 429 to recover from.
2. **Reactive:** `retry_policy` with one retry on 429 (honours `retry-after`) and none on timeout, plus
   `allowed_fails_policy` (1 rate-limit / 2 timeouts → cooldown) and `cooldown_time: 60`. The call then moves down
   the fallback chain. `enable_pre_call_checks` skips deployments whose context window is too small.
3. **Provider pools (when keys exist):** list the *same model* under several providers with the *same
   `model_name`* (e.g. `general` = gpt-oss-20b on NVIDIA + Groq + OpenRouter `:free`). Inside a group the router
   load-balances by headroom, and the free tiers add up. *Across* groups the fallback chain still switches model family
   (ADR 0001 diversification).
4. **Every deployment has a `timeout`** (test-enforced): a hung free endpoint must cost bounded time.

## Consequences
- NVIDIA's limit is **per account across all models**. Two NVIDIA groups in a row share one budget, so a 429 on the
  first usually means a 429 on the second. Real headroom comes from *other* providers in the pools and from
  `local-backup`. Until OpenRouter/Groq keys exist, 429 bursts land on the local GPU faster than before.
- Counters are in-memory (one replica). Scaling to >1 replica needs Redis (`arch/redis_state.py`, pending infra).
- Clients still see one endpoint and capability names. Nothing changes for them.
