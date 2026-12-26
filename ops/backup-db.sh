#!/bin/bash
# backup-db.sh [--namespace <ns>] [--output-dir <dir>] [--retention-days <days>]
#   Backs up the llm-gateway TimescaleDB database (owner role `litellm`) on the
#   marketdata TimescaleDB server.
#   The backup is NOT part of marketdata's daily pg-backup (that dumps the `postgres`
#   DB), so this script ensures the `litellm` DB is backed up separately.
#   Reads the `litellm` role password from Secret `llm/llm-gateway` (`database-url`)
#   and pipes it via stdin so no password appears on process argv.
#   Backup files are named: litellm-<date>-<time>.sql.gz
#   Old backups beyond --retention-days are deleted.
#   e.g.  ops/backup-db.sh --output-dir /mnt/tx2-ssd/backups --retention-days 30
set -euo pipefail
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/pi-cluster.yaml}"

NAMESPACE="market-data"
GATEWAY_NS="llm"
OUTPUT_DIR="/mnt/tx2-ssd/backups"
RETENTION_DAYS=30
DBUSER="litellm"
DBNAME="litellm"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --namespace) NAMESPACE="$2"; shift 2 ;;
    --output-dir) OUTPUT_DIR="$2"; shift 2 ;;
    --retention-days) RETENTION_DAYS="$2"; shift 2 ;;
    *) echo "Unknown arg: $1" >&2; exit 2 ;;
  esac
done

DBHOST="timescaledb.${NAMESPACE}.svc.cluster.local"

mkdir -p "$OUTPUT_DIR"

TIMESTAMP=$(date +%Y%m%d-%H%M%S)
BACKUP_FILE="${OUTPUT_DIR}/litellm-${TIMESTAMP}.sql.gz"
TMP_FILE="${BACKUP_FILE}.tmp"
trap 'rm -f "$TMP_FILE"' EXIT

echo "Backing up litellm DB from ${DBHOST}:5432 ..."

# Extract the `litellm` role password from Secret llm/llm-gateway (not timescaledb-auth, which is `postgres`)
DBPW=$(kubectl -n "$GATEWAY_NS" get secret llm-gateway -o jsonpath='{.data.database-url}' \
  | base64 -d \
  | python3 -c 'import sys, urllib.parse; print(urllib.parse.urlparse(sys.stdin.read().strip()).password or "", end="")')
[ -n "$DBPW" ] || { echo "ERROR: could not extract litellm DB password from Secret ${GATEWAY_NS}/llm-gateway" >&2; exit 1; }

# Pass PGPASSWORD over stdin so it never appears on argv, and write atomically via TMP_FILE
printf '%s\n' "$DBPW" | kubectl -n "$NAMESPACE" exec -i timescaledb-0 -- \
  sh -c 'IFS= read -r PGPASSWORD; export PGPASSWORD; exec pg_dump -U "$1" -d "$2" -h "$3" -p 5432' \
  _ "$DBUSER" "$DBNAME" "$DBHOST" \
  | gzip > "$TMP_FILE"
unset DBPW

mv "$TMP_FILE" "$BACKUP_FILE"
trap - EXIT

BACKUP_SIZE=$(du -h "$BACKUP_FILE" | cut -f1)
echo "Backup complete: $BACKUP_FILE ($BACKUP_SIZE)"

# Delete old backups beyond retention
if [ "$RETENTION_DAYS" -gt 0 ]; then
  DELETED=$(find "$OUTPUT_DIR" -name "litellm-*.sql.gz" -mtime +"$RETENTION_DAYS" -delete -print 2>/dev/null || true)
  if [ -n "$DELETED" ]; then
    echo "Deleted old backups:"
    echo "$DELETED"
  fi
fi

echo "Backup retention: $RETENTION_DAYS days"
