#!/usr/bin/env bash
# Refreshes the `ecr-pull` image pull Secret in each namespace listed in NAMESPACES.
#
# ECR authorization tokens expire after 12 hours, so run this from cron (see
# scripts/k3s/install-host.sh). It needs the AWS CLI and an instance role with
# ecr:GetAuthorizationToken plus read access to the repository.
#
# Environment:
#   ECR_REGISTRY  required, e.g. <account-id>.dkr.ecr.<region>.amazonaws.com
#   AWS_REGION    default ap-southeast-1
#   NAMESPACES    space-separated list, default "orders"
#   KUBECTL       default "sudo k3s kubectl"
#
# The token is never placed on a command line or printed: it is piped to kubectl on stdin.
set -euo pipefail

REGION="${AWS_REGION:-ap-southeast-1}"
REGISTRY="${ECR_REGISTRY:?set ECR_REGISTRY to <account-id>.dkr.ecr.<region>.amazonaws.com}"
NAMESPACES="${NAMESPACES:-orders}"
KUBECTL="${KUBECTL:-sudo k3s kubectl}"

TOKEN="$(aws ecr get-login-password --region "$REGION")"
AUTH="$(printf 'AWS:%s' "$TOKEN" | base64 -w0)"
DOCKER_CONFIG_JSON="$(printf '{"auths":{"%s":{"username":"AWS","password":"%s","auth":"%s"}}}' "$REGISTRY" "$TOKEN" "$AUTH")"

for ns in $NAMESPACES; do
  if ! $KUBECTL get namespace "$ns" >/dev/null 2>&1; then
    echo "skipping ${ns}: namespace does not exist yet"
    continue
  fi
  printf '%s' "$DOCKER_CONFIG_JSON" \
    | $KUBECTL -n "$ns" create secret generic ecr-pull \
        --type=kubernetes.io/dockerconfigjson \
        --from-file=.dockerconfigjson=/dev/stdin \
        --dry-run=client -o yaml \
    | $KUBECTL apply -f - >/dev/null
  echo "ecr-pull refreshed in namespace ${ns}"
done
