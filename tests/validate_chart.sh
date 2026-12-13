#!/usr/bin/env bash
# Chart validation for charts/orders-api:
#   1. helm lint            (default values and single-node k3s values)
#   2. helm template        (rendered to a temp dir)
#   3. kubeconform --strict (local binary, or a pinned container image)
#   4. pytest tests/test_rendered_chart.py (securityContext, limits, exposure)
#
# Usage: bash tests/validate_chart.sh
# Env overrides: HELM, PYTHON, KUBECONFORM_IMAGE, K8S_VERSION
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CHART="$ROOT/charts/orders-api"
HELM="${HELM:-helm}"
PYTHON="${PYTHON:-python}"
K8S_VERSION="${K8S_VERSION:-1.34.0}"
KUBECONFORM_IMAGE="${KUBECONFORM_IMAGE:-ghcr.io/yannh/kubeconform:v0.6.7}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
failed=0

step() { printf '\n== %s\n' "$*"; }
run() { "$@" || { echo "FAILED: $*"; failed=1; }; }

step "helm lint (default values)"
run "$HELM" lint "$CHART"

step "helm lint (k3s values)"
run "$HELM" lint "$CHART" -f "$CHART/values-k3s.yaml" --set image.repository=example.invalid/orders-api

step "helm template"
run "$HELM" template orders-api "$CHART" > "$TMP/default.yaml"
run "$HELM" template orders-api "$CHART" -f "$CHART/values-k3s.yaml" \
  --set image.repository=example.invalid/orders-api > "$TMP/k3s.yaml"

step "kubeconform --strict (Kubernetes $K8S_VERSION)"
if command -v kubeconform >/dev/null 2>&1; then
  run kubeconform -strict -summary -kubernetes-version "$K8S_VERSION" "$TMP/default.yaml" "$TMP/k3s.yaml"
else
  MOUNT="$TMP"
  command -v cygpath >/dev/null 2>&1 && MOUNT="$(cygpath -m "$TMP")"
  run env MSYS_NO_PATHCONV=1 docker run --rm -v "$MOUNT:/work" "$KUBECONFORM_IMAGE" \
    -strict -summary -kubernetes-version "$K8S_VERSION" /work/default.yaml /work/k3s.yaml
fi

step "pytest (rendered security context, limits, exposure)"
run "$PYTHON" -m pytest "$ROOT/tests/test_rendered_chart.py" -q

echo
if [ "$failed" -eq 0 ]; then echo "chart validation: PASSED"; else echo "chart validation: FAILED"; fi
exit "$failed"
