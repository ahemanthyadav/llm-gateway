#!/bin/bash
# rotate-keys.sh <project> <k8s-namespace> [<capabilities,comma> <rpm> [max-budget-usd]] [--all] [--dry-run]
#   Rotates a project's API key:
#   - When capabilities and rpm are given, delegates to `ops/new-project.sh ... --rotate`
#     for zero-downtime replacement (new key stored in Secret before old key is revoked in LiteLLM).
#   - Otherwise revokes the key in LiteLLM (/key/delete) and removes the Secret.
#   The key is never printed to stdout.
#   e.g.  ops/rotate-keys.sh marketdata market-data fast-json,general,embed 10 0
#   e.g.  ops/rotate-keys.sh marketdata market-data
#   e.g.  ops/rotate-keys.sh --all
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"

SECRET=${SECRET_NAME:-llm-gateway-key}

revoke_secret_key() {
  local ns=$1
  local sec=$2
  local old_key
  old_key=$(kubectl -n "$ns" get secret "$sec" -o jsonpath='{.data.api-key}' 2>/dev/null | base64 -d || true)
  if [ -n "$old_key" ]; then
    kubectl -n llm exec -i deploy/llm-gateway -- python3 - "$old_key" <<'PYEOF' >/dev/null 2>&1 || true
import json, os, sys, urllib.request
old_key = sys.argv[1]
req = urllib.request.Request(
    "http://127.0.0.1:4000/key/delete",
    data=json.dumps({"keys": [old_key]}).encode(),
    headers={
        "Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"],
        "Content-Type": "application/json",
    },
)
urllib.request.urlopen(req, timeout=15).read()
PYEOF
  fi
}

if [ "${1:-}" = "--all" ] || [ "${3:-}" = "--all" ]; then
  echo "Rotating all project keys..."
  for ns in $(kubectl get secrets --all-namespaces -o jsonpath='{range .items[*]}{@.metadata.namespace}{"\t"}{@.metadata.name}{"\n"}{end}' \
              | awk '$2=="llm-gateway-key"{print $1}'); do
    echo "  Revoking key in namespace: $ns"
    revoke_secret_key "$ns" "llm-gateway-key"
    kubectl -n "$ns" delete secret llm-gateway-key >/dev/null 2>&1 || true
  done
  echo "All llm-gateway-key secrets revoked in gateway and deleted. Projects must re-run ops/new-project.sh to recreate keys."
  exit 0
fi

PROJECT=${1:-}
TARGET_NS=${2:-}

if [ -z "$PROJECT" ] || [ -z "$TARGET_NS" ]; then
  echo "Usage: $0 <project> <k8s-namespace> [<capabilities,comma> <rpm> [budget]] [--all] [--dry-run]" >&2
  exit 2
fi

if ! kubectl -n "$TARGET_NS" get secret "$SECRET" >/dev/null 2>&1; then
  echo "Secret $TARGET_NS/$SECRET does not exist — nothing to rotate"; exit 0
fi

for arg in "$@"; do
  if [ "$arg" = "--dry-run" ]; then
    echo "[dry-run] Would revoke and rotate $TARGET_NS/$SECRET for project $PROJECT"
    exit 0
  fi
done

# Zero-downtime rotation when capabilities and RPM are supplied
if [ $# -ge 4 ] && [[ "${3:-}" != --* ]] && [[ "${4:-}" != --* ]]; then
  MODELS=$3
  RPM=$4
  BUDGET=${5:-0}
  exec ops/new-project.sh "$PROJECT" "$TARGET_NS" "$MODELS" "$RPM" "$BUDGET" --rotate
fi

# Immediate revocation when capabilities/RPM are not supplied
revoke_secret_key "$TARGET_NS" "$SECRET"
kubectl -n "$TARGET_NS" delete secret "$SECRET" >/dev/null
echo "project $PROJECT: old key revoked in gateway and deleted from $TARGET_NS/$SECRET"
echo ""
echo "Next steps:"
echo "  1. Re-create the key:  ops/new-project.sh $PROJECT $TARGET_NS <caps> <rpm> [budget]"
echo "  2. Distribute the new key to clients (never printed by this script)"
echo "  3. Clients using the old key will receive 401/403 immediately"
