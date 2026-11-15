#!/bin/bash
# probe-models.sh --provider <nvidia|groq|openrouter|google|cerebras|github|ollama> --models <id1,id2,...>
#   Probes each model DIRECTLY at the provider (not through the gateway) with one tiny call, from inside the gateway
#   pod so it uses the pod's egress and the provider key already in its env (Secret llm-gateway). The key is read
#   from the pod's environment by the probe itself: it is never fetched to this machine, printed, or put on argv.
#   404 "not found for account" / 410 Gone mean unusable — do not add such a model to config/litellm.yaml.
#   Model ids are the provider's own (no litellm prefix): e.g. nvidia → mistralai/mistral-large-4-1t-a52b.
#   Ids containing "embed" are probed on /embeddings instead of /chat/completions.
#   Exit 1 if any model is unreachable, 2 on usage error.
#   e.g.  ops/probe-models.sh --provider nvidia --models nvidia/nemotron-3.5-lightning-30b-a3b,poolside/laguna-xs-2.1
#
# Fixed 2026-11-12 (pending D7): it used to send the provider key to the gateway (401 "Virtual Key expected").
set -euo pipefail
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"

PROVIDER=""
MODELS=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --provider) PROVIDER="$2"; shift 2 ;;
    --models)   MODELS="$2"; shift 2 ;;
    --key-field) echo "note: --key-field is obsolete (the key comes from the pod env); ignored" >&2; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done
[ -n "$PROVIDER" ] || { echo "ERROR: --provider required" >&2; exit 2; }
[ -n "$MODELS" ]   || { echo "ERROR: --models required" >&2; exit 2; }

kubectl -n llm exec -i deploy/llm-gateway -- python - "$PROVIDER" "$MODELS" <<'PYEOF'
import json, os, sys, time, urllib.error, urllib.request

provider, models = sys.argv[1], [m for m in sys.argv[2].split(",") if m]
# provider -> (OpenAI-compatible base URL, env var holding the key). Env names match manifests/gateway.yaml.
PROVIDERS = {
    "nvidia":     ("https://integrate.api.nvidia.com/v1", "NVIDIA_NIM_API_KEY"),
    "groq":       ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "google":     ("https://generativelanguage.googleapis.com/v1beta/openai", "GOOGLE_AI_API_KEY"),
    "cerebras":   ("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    "github":     ("https://models.github.ai/inference", "GITHUB_API_KEY"),
    "ollama":     ((os.environ.get("OLLAMA_BASE_URL") or "").rstrip("/") + "/v1", None),
}
if provider not in PROVIDERS:
    print(f"ERROR: unknown provider {provider!r}; known: {', '.join(PROVIDERS)}"); sys.exit(2)
base, key_env = PROVIDERS[provider]
key = os.environ.get(key_env, "") if key_env else "unused"
if not key:
    print(f"ERROR: {key_env} is not set in the gateway pod (ops/set-provider-key.sh first)"); sys.exit(2)
if base == "/v1":
    print("ERROR: OLLAMA_BASE_URL is not set in the gateway pod"); sys.exit(2)

failed = 0
for model in models:
    embed = "embed" in model
    if embed:
        path, body = "/embeddings", {"model": model, "input": ["hi"]}
        if provider == "nvidia":
            body["input_type"] = "query"
    else:
        path, body = "/chat/completions", {"model": model, "messages": [{"role": "user", "content": "Reply with: OK"}],
                                           "max_tokens": 16}
    req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    t = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            r.read()
            print(f"OK    {model}  (HTTP {r.status}, {time.time() - t:.1f}s)")
    except urllib.error.HTTPError as e:
        text = (e.read() or b"").decode(errors="replace")[:160].replace("\n", " ")
        why = {404: "not found for this account", 410: "retired (Gone)", 401: "bad key", 403: "forbidden",
               429: "rate limited (retry later; not proof of absence)"}.get(e.code, "error")
        print(f"FAIL  {model}  HTTP {e.code} {why} — {text}")
        failed += 1
    except Exception as e:
        print(f"FAIL  {model}  {type(e).__name__}: {e}")
        failed += 1
    time.sleep(2)   # stay well inside free-tier rpm

print("All probed models are reachable" if not failed else f"{failed} model(s) unreachable — do not add them")
sys.exit(1 if failed else 0)
PYEOF
