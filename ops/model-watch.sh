#!/bin/bash
# model-watch.sh — daily retirement watch for the gateway's cloud models (ops/model-watch.py, pending D8).
#   ops/model-watch.sh install   create/refresh Secret llm-gateway-alerts (Telegram creds copied from
#                                market-data/telegram-bot, never printed), ConfigMap model-watch-script, CronJob
#   ops/model-watch.sh run       trigger one run now as a Job and print its log (sends Telegram only on problems)
#   ops/model-watch.sh local     run the script inside the gateway pod, print only (no Telegram)
set -euo pipefail
cd "$(dirname "$0")/.."
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"

case "${1:-}" in
  install)
    if ! kubectl -n llm get secret llm-gateway-alerts >/dev/null 2>&1; then
      # Copy only the two fields; values go pipe-to-pipe and are never echoed.
      kubectl -n market-data get secret telegram-bot -o json \
        | python3 -c 'import json,sys; s=json.load(sys.stdin); print(json.dumps({"apiVersion":"v1","kind":"Secret",
"metadata":{"name":"llm-gateway-alerts","namespace":"llm"},"type":"Opaque",
"data":{k:s["data"][k] for k in ("bot-token","chat-id")}}))' \
        | kubectl apply -f - >/dev/null
      echo "created Secret llm/llm-gateway-alerts (from market-data/telegram-bot)"
    fi
    kubectl -n llm create configmap model-watch-script --from-file=model-watch.py=ops/model-watch.py \
      --dry-run=client -o yaml | kubectl apply -f -
    kubectl apply -f manifests/model-watch.yaml
    ;;
  run)
    JOB="model-watch-manual-$(date +%s)"
    kubectl -n llm create job "$JOB" --from=cronjob/model-watch >/dev/null
    for _ in $(seq 360); do       # `kubectl wait` with two --for conditions waits for BOTH, so poll
      s=$(kubectl -n llm get job "$JOB" -o jsonpath='{.status.succeeded}{.status.failed}')
      [ -n "$s" ] && break
      sleep 5
    done
    kubectl -n llm logs "job/$JOB"
    kubectl -n llm delete job "$JOB" >/dev/null
    ;;
  local)
    kubectl -n llm exec -i deploy/llm-gateway -- env GATEWAY_URL=http://127.0.0.1:4000 python - < ops/model-watch.py
    ;;
  *) echo "usage: $0 install|run|local" >&2; exit 2 ;;
esac
