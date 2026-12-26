#!/bin/bash
# new-project.sh <project> <k8s-namespace> <capabilities,comma> <rpm> [max-budget-usd] [--rotate]
#   Creates a gateway key for one project (allowed capabilities, request limit, optional budget)
#   and stores it — never printed — as Secret <namespace>/llm-gateway-key with fields
#   `api-key` and `base-url`. Projects outside the cluster: see README "Clients outside the cluster".
#   e.g.  ops/new-project.sh marketdata market-data fast-json,general,embed 10 0
#   SECRET_NAME=<name> stores it under another Secret name (e.g. a temporary bake-off key);
#   DURATION=<e.g. 2h> makes the key expire by itself.
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"
PROJECT=$1 TARGET_NS=$2 MODELS=$3 RPM=$4 BUDGET=${5:-0} ROTATE=${6:-}
SECRET=${SECRET_NAME:-llm-gateway-key}
DURATION=${DURATION:-}

OLD_KEY=""
if kubectl -n "$TARGET_NS" get secret "$SECRET" >/dev/null 2>&1; then
  if [ "$ROTATE" != "--rotate" ]; then
    echo "Secret $TARGET_NS/$SECRET exists — keeping it (pass --rotate to replace)"
    exit 0
  fi
  OLD_KEY=$(kubectl -n "$TARGET_NS" get secret "$SECRET" -o jsonpath='{.data.api-key}' 2>/dev/null | base64 -d || true)
fi

# 1. Validate capabilities/limits locally against config/litellm.yaml and expand fallback chains
EXPANDED_MODELS=$(python3 - "$PROJECT" "$MODELS" "$RPM" "$BUDGET" <<'PYEOF'
import json, sys
sys.path.insert(0, ".")
from arch.capability_router import CapabilityRouter
from arch.project_key import KeyScoper, ProjectKeyConfig, generate_project_key

project, models, rpm, budget = (
    sys.argv[1],
    [m.strip() for m in sys.argv[2].split(",") if m.strip()],
    int(sys.argv[3]),
    float(sys.argv[4]),
)
router = CapabilityRouter("config/litellm.yaml")
key_config = ProjectKeyConfig(
    key_alias=project,
    api_key=generate_project_key(),
    base_url="http://llm-gateway.llm.svc.cluster.local:4000/v1",
    capabilities=models,
    rpm_limit=rpm,
    max_budget_usd=budget,
    budget_duration="30d",
    metadata={"project": project},
)
scoper = KeyScoper(router, key_config)
if not scoper.is_valid():
    print(json.dumps({"error": f"Key validation failed: {scoper.errors}"}), file=sys.stderr)
    sys.exit(1)
print(",".join(scoper.expanded_models()), end="")
PYEOF
)

# 2. Generate the key inside the gateway container
KEY=$(kubectl -n llm exec -i deploy/llm-gateway -- python3 - "$PROJECT" "$MODELS" "$EXPANDED_MODELS" "$RPM" "$BUDGET" "$DURATION" <<'PYEOF'
import json, os, sys, urllib.request
project = sys.argv[1]
caps = [m for m in sys.argv[2].split(",") if m]
expanded_models = [m for m in sys.argv[3].split(",") if m]
rpm = int(sys.argv[4])
budget = float(sys.argv[5])
duration = sys.argv[6]

payload = {
    "key_alias": project,
    "models": expanded_models,
    "rpm_limit": rpm,
    "metadata": {"project": project, "capabilities": caps},
}
if budget > 0:
    payload["max_budget"] = budget
    payload["budget_duration"] = "30d"
if duration:
    payload["duration"] = duration

req = urllib.request.Request(
    "http://127.0.0.1:4000/key/generate",
    data=json.dumps(payload).encode(),
    headers={
        "Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"],
        "Content-Type": "application/json",
    },
)
resp = json.load(urllib.request.urlopen(req, timeout=30))
print(resp["key"], end="")
PYEOF
)
[ -n "$KEY" ] || { echo "key generation failed" >&2; exit 1; }

# 3. Store the new key in the target namespace Secret
kubectl -n "$TARGET_NS" create secret generic "$SECRET" \
  --from-literal=api-key="$KEY" \
  --from-literal=base-url="http://llm-gateway.llm.svc.cluster.local:4000/v1" \
  --dry-run=client -o yaml | kubectl apply -f - >/dev/null
unset KEY

# 4. If rotating an existing key, revoke the old key in LiteLLM (pass key via stdin, never argv)
if [ -n "$OLD_KEY" ]; then
  printf '%s' "$OLD_KEY" | kubectl -n llm exec -i deploy/llm-gateway -- python3 -c '
import json, os, sys, urllib.request
old_key = sys.stdin.read().strip()
if not old_key:
    sys.exit(0)
req = urllib.request.Request(
    "http://127.0.0.1:4000/key/delete",
    data=json.dumps({"keys": [old_key]}).encode(),
    headers={
        "Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"],
        "Content-Type": "application/json",
    },
)
urllib.request.urlopen(req, timeout=15).read()
' >/dev/null 2>&1 || true
  unset OLD_KEY
fi

echo "project $PROJECT: key stored in $TARGET_NS/$SECRET (capabilities: $MODELS, rpm: $RPM, budget: \$$BUDGET)"
