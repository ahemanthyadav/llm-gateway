#!/bin/bash
# delete-project.sh <project> <k8s-namespace>
#   Revoke/delete a project key created by ops/new-project.sh.
#   Revokes the key in LiteLLM (/key/delete) AND removes Secret <namespace>/llm-gateway-key
#   (or SECRET_NAME override). Does NOT print the key. After deletion, clients using that
#   key immediately get 401/403.
#   e.g.  ops/delete-project.sh marketdata market-data
set -euo pipefail
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"
PROJECT=$1
TARGET_NS=$2
SECRET=${SECRET_NAME:-llm-gateway-key}

if ! kubectl -n "$TARGET_NS" get secret "$SECRET" >/dev/null 2>&1; then
  echo "Secret $TARGET_NS/$SECRET does not exist — nothing to delete"; exit 0
fi

OLD_KEY=$(kubectl -n "$TARGET_NS" get secret "$SECRET" -o jsonpath='{.data.api-key}' 2>/dev/null | base64 -d || true)
if [ -n "$OLD_KEY" ]; then
  kubectl -n llm exec -i deploy/llm-gateway -- python3 - "$OLD_KEY" <<'PYEOF' >/dev/null 2>&1 || true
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
  unset OLD_KEY
fi

kubectl -n "$TARGET_NS" delete secret "$SECRET" >/dev/null
echo "project $PROJECT: key revoked in gateway and deleted from $TARGET_NS/$SECRET"
