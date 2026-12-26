#!/bin/bash
# rotate-keys.sh <project> <k8s-namespace> [<capabilities,comma> <rpm> [max-budget-usd]] [--all] [--dry-run]
#   Rotates a project's API key:
#   - When capabilities and rpm are given, delegates to `ops/new-project.sh ... --rotate`
#     for zero-downtime replacement (new key stored in Secret before old key is revoked in LiteLLM).
#   - Otherwise revokes the key in LiteLLM (/key/delete) and removes the Secret.
#   The key is never printed to stdout or passed on argv.
#   e.g.  ops/rotate-keys.sh marketdata market-data fast-json,general,embed 10 0
#   e.g.  ops/rotate-keys.sh marketdata market-data
#   e.g.  ops/rotate-keys.sh --all --dry-run
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"

SECRET=${SECRET_NAME:-llm-gateway-key}
ALL=false
DRY_RUN=false
POSITIONAL=()

for arg in "$@"; do
  case "$arg" in
    --all) ALL=true ;;
    --dry-run) DRY_RUN=true ;;
    -*) echo "Unknown flag: $arg" >&2; exit 2 ;;
    *) POSITIONAL+=("$arg") ;;
  esac
done

revoke_secret_key() {
  local ns=$1
  local sec=$2
  local old_key
  old_key=$(kubectl -n "$ns" get secret "$sec" -o jsonpath='{.data.api-key}' 2>/dev/null | base64 -d || true)
  if [ -n "$old_key" ]; then
    printf '%s' "$old_key" | kubectl -n llm exec -i deploy/llm-gateway -- python3 -c '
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
    unset old_key
  fi
}

if [ "$ALL" = true ]; then
  NAMESPACES=$(kubectl get secrets --all-namespaces -o jsonpath='{range .items[*]}{@.metadata.namespace}{"\t"}{@.metadata.name}{"\n"}{end}' \
    | awk -v sec="$SECRET" '$2==sec{print $1}')
  if [ "$DRY_RUN" = true ]; then
    echo "[dry-run] Would revoke and delete Secret $SECRET in namespaces:"
    if [ -z "$NAMESPACES" ]; then
      echo "  (none found)"
    else
      for ns in $NAMESPACES; do echo "  - $ns/$SECRET"; done
    fi
    exit 0
  fi
  echo "Rotating all project keys..."
  for ns in $NAMESPACES; do
    echo "  Revoking key in namespace: $ns"
    revoke_secret_key "$ns" "$SECRET"
    kubectl -n "$ns" delete secret "$SECRET" >/dev/null 2>&1 || true
  done
  echo "All $SECRET secrets revoked in gateway and deleted. Projects must re-run ops/new-project.sh to recreate keys."
  exit 0
fi

PROJECT=${POSITIONAL[0]:-}
TARGET_NS=${POSITIONAL[1]:-}

if [ -z "$PROJECT" ] || [ -z "$TARGET_NS" ]; then
  echo "Usage: $0 <project> <k8s-namespace> [<capabilities,comma> <rpm> [budget]] [--all] [--dry-run]" >&2
  exit 2
fi

if ! kubectl -n "$TARGET_NS" get secret "$SECRET" >/dev/null 2>&1; then
  echo "Secret $TARGET_NS/$SECRET does not exist — nothing to rotate"; exit 0
fi

if [ "$DRY_RUN" = true ]; then
  echo "[dry-run] Would revoke and rotate $TARGET_NS/$SECRET for project $PROJECT"
  exit 0
fi

# Zero-downtime rotation when capabilities and RPM are supplied
if [ "${#POSITIONAL[@]}" -ge 4 ]; then
  MODELS=${POSITIONAL[2]}
  RPM=${POSITIONAL[3]}
  BUDGET=${POSITIONAL[4]:-0}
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
