# 0006. Presidio PII masking on cloud capabilities (safety net)

- Date: 2026-11-12
- Status: **deferred** (2026-12-26: owner decided not needed for now; `private` local-only capability handles sensitive data). Revisit if an interactive multi-user chat UI is added later.

## Context
`private` (ADR 0003) is the real control for personal data: it is local only and fails closed. The cloud
capabilities (`fast-json`, `general`, `reasoning`, `long-context`, `auto`) send prompts to free third-party APIs. A
client that sends personal data to a cloud capability by mistake currently leaks it with nothing to stop it. This is
most likely from `auto` and the OpenCode agents (pending B3). LiteLLM 1.106 has a built-in `presidio` guardrail that
masks PII before the provider call (`pre_call`) and can restore the originals in the response (`output_parse_pii`).

Checked 2026-11-12:
- `mcr.microsoft.com/presidio-analyzer` and `presidio-anonymizer` publish **arm64** images, so no build is needed.
  They are retagged as `local/presidio-*:<ver>` and imported as tarballs (marketdata ADR 0004: no registry).
- Memory: the analyzer loads spaCy `en_core_web_lg` (~1–1.5 GB RSS). The TX2 is at ~72 % of 7.7 GB with the gateway
  plus TimescaleDB, which is too tight. **orin1** (arm64, ~3.5 GB free, taint `gpu`) fits. The Pis (1 GB) do not.

## Proposal
1. Deploy `presidio-analyzer` and `presidio-anonymizer` as two Deployments + ClusterIP Services in namespace `llm`
   on orin1 (toleration `gpu`, `imagePullPolicy: Never`, analyzer limit 2 Gi).
2. In `config/litellm.yaml`:
   ```yaml
   guardrails:
     - guardrail_name: pii-mask-cloud
       litellm_params:
         guardrail: presidio
         mode: pre_call
         presidio_analyzer_api_base: os.environ/PRESIDIO_ANALYZER_API_BASE
         presidio_anonymizer_api_base: os.environ/PRESIDIO_ANONYMIZER_API_BASE
         pii_entities_config: {EMAIL_ADDRESS: MASK, PHONE_NUMBER: MASK, CREDIT_CARD: MASK, IBAN_CODE: MASK,
                               IN_AADHAAR: MASK, IN_PAN: MASK, PERSON: MASK}
         default_on: false
   ```
   It is turned on **per key** (`guardrails: [pii-mask-cloud]` in `/key/generate` metadata) and is not global. It starts
   with the opencode key and any future chat UI. `private` never gets it (it stays local and needs no masking).
3. Tests: `test_config.py` asserts that the guardrail is never attached to the `private` chain and that its entity list
   contains no number-only recognisers beyond the ones above.

## Risk that blocks a global switch-on
marketdata's daily note (`fast-json`) is accepted only if **every number in the reply appears in the facts**
(`factcheck.py`). If a recogniser such as `PHONE_NUMBER` masks a long figure (e.g. an FII flow of 12345 crore),
the model never sees it and the note fails as `invalid`. That is why the guardrail is per key, and why the
marketdata key does not get it. Before any wider use, run `ops/bakeoff.py` through a guardrailed key and require an
unchanged pass rate.

## Consequences
- A safety net only: masking is probabilistic (NER) and will miss things. `private` remains the rule for personal data.
- +1 hop and ~50–200 ms per guarded call (analyzer on arm64 CPU). 2 more images to keep pinned.
- Unblocks: B3 (OpenCode) and F2 (Open WebUI) can use cloud chains with less risk.
