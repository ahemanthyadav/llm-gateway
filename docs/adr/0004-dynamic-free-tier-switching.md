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

## Update 2026-11-12: timeouts cost more than one `timeout`
Measured by the bake-off and `ops/model-watch.py`: a timed-out NVIDIA deployment took ~3× its `timeout` before failing
(`general` on mistral-large-4: 271 s at 90; `fast-json.3` on gpt-oss-20b: 181 s at 60), even with `TimeoutErrorRetries: 0`.
- An in-pod Router test against a **hung** socket showed that `num_retries: 2` added a timeout retry (2× cost), and that
  `retry_policy`'s 429/5xx retries apply whatever `num_retries` is. `litellm_settings.num_retries` is now **0**.
- That did **not** fix the real case. Against slow (not hung) NVIDIA responses it is still ~3× with `num_retries: 0`,
  and also with `max_retries: 0` (tested with timeout 8 → ~26–29 s). Cause still unknown (likely httpx per-phase/read
  timeouts on a slowly answering upstream). Mitigations in place: slow models moved out of primary slots (ADR 0002
  bake-off 2026-11-12) and `ops/model-watch.py` flags SLOW/FAIL daily. Open question for a later session.

## Update 2026-11-26: the 3× timeout cause, and the fix
Client logging in the pod showed three HTTP attempts per call ("Retrying request … 1 retry left"), each running the full
`timeout`. In LiteLLM 1.106.0 the `nvidia_nim` provider does not list `max_retries` as a supported parameter, so the
value is dropped before the OpenAI-compatible handler, which then uses a hard-coded default of 2 retries
(`inference_params.pop("max_retries", 2)`). That is why neither `num_retries` nor `max_retries: 0` changed anything.
A hung local socket confirmed it: `nvidia_nim/` always made 3 attempts, `openai/` made 1.
- **Fix:** every NVIDIA chat deployment has `max_retries: 0` and `allowed_openai_params: [max_retries]`, which lets the
  parameter through (hung socket: 1 attempt; real slow model at timeout 8: 8.2 s, was ~27 s). `tests/test_config.py`
  enforces both keys. Retries on 5xx still come from `retry_policy`.
- **Not fixed: embeddings.** The embedding handler computes `max_retries or DEFAULT_MAX_RETRIES`, so 0 becomes 2 and
  `allowed_openai_params` has no effect (measured: 3 attempts). A timed-out `embed` call still costs 3× `timeout`.
- Re-check both after a LiteLLM upgrade.

## Update 2026-11-12: layer 1 (proactive rpm skip) was not working in production
`ops/failover-drill.sh --live`: 9 paced calls inside one minute to `fast-json` (rpm 5) were all served by the capped
deployment, with 0 fallbacks. In-pod bisection of `router_settings` (litellm 1.106.0) found the cause:
`retry_policy.RateLimitErrorRetries: 1`. The rpm skip raises a RateLimitError ("No deployments available"), and its
retry is served by the same deployment. With `RateLimitErrorRetries: 0` the full live settings spill over at the cap.
Now 0. A real provider 429 goes straight down the chain instead of being retried once, and the deployment is cooled
(`RateLimitErrorAllowedFails: 1`). The drill's live check now guards this.
