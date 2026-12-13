#!/usr/bin/env bash
# Creates or updates the orders-api-db Secret (key DATABASE_URL) from a value on stdin.
#
#   printf '%s' "$DATABASE_URL" | bash scripts/k3s/create-db-secret.sh
#
# The value is read from stdin so it never appears in shell history, process arguments,
# or the repository. Only one line is read; the trailing newline is not stored.
set -euo pipefail

NAMESPACE="${NAMESPACE:-orders}"
SECRET_NAME="${SECRET_NAME:-orders-api-db}"
KUBECTL="${KUBECTL:-sudo k3s kubectl}"

IFS= read -r DATABASE_URL || true
if [ -z "${DATABASE_URL}" ]; then
  echo "no DATABASE_URL received on stdin" >&2
  exit 1
fi

$KUBECTL create namespace "$NAMESPACE" --dry-run=client -o yaml | $KUBECTL apply -f - >/dev/null
printf '%s' "$DATABASE_URL" \
  | $KUBECTL -n "$NAMESPACE" create secret generic "$SECRET_NAME" \
      --from-file=DATABASE_URL=/dev/stdin \
      --dry-run=client -o yaml \
  | $KUBECTL apply -f - >/dev/null
unset DATABASE_URL

echo "secret ${SECRET_NAME} ready in namespace ${NAMESPACE} (keys: $($KUBECTL -n "$NAMESPACE" get secret "$SECRET_NAME" -o go-template='{{range $k, $v := .data}}{{$k}} {{end}}'))"
