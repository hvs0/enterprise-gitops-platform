#!/usr/bin/env bash
# Prepares a 1 GB Ubuntu EC2 host for a single-node k3s cluster. Idempotent.
#
#   1. 2 GB swap file (persistent)
#   2. k3s with Traefik and ServiceLB disabled (port 80 is already used by the
#      Docker orders-api container; ServiceLB would bind it as a hostPort)
#   3. kubeconfig for the ubuntu user (stays on the host, never committed)
#   4. Helm 3
#   5. cron job that refreshes the ECR pull Secret every 6 hours
#
# Run on the instance as the ubuntu user (sudo required):
#   bash scripts/k3s/install-host.sh
set -euo pipefail

SWAP_SIZE="${SWAP_SIZE:-2G}"
HERE="$(cd "$(dirname "$0")" && pwd)"

echo "== 1. swap"
if ! swapon --show | grep -q '^/swapfile'; then
  sudo fallocate -l "$SWAP_SIZE" /swapfile
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile >/dev/null
  sudo swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab >/dev/null
echo 'vm.swappiness=60' | sudo tee /etc/sysctl.d/99-swap.conf >/dev/null
sudo sysctl -q -p /etc/sysctl.d/99-swap.conf
swapon --show

echo "== 2. k3s"
if ! command -v k3s >/dev/null 2>&1; then
  curl -sfL https://get.k3s.io | INSTALL_K3S_EXEC="server --disable traefik --disable servicelb --write-kubeconfig-mode 600" sh -
fi
sudo systemctl is-active k3s
for _ in $(seq 1 30); do
  sudo k3s kubectl get nodes 2>/dev/null | grep -q ' Ready ' && break
  sleep 5
done

echo "== 3. kubeconfig for ubuntu user"
mkdir -p "$HOME/.kube"
sudo install -m 600 -o "$(id -u)" -g "$(id -g)" /etc/rancher/k3s/k3s.yaml "$HOME/.kube/config"

echo "== 4. helm"
if ! command -v helm >/dev/null 2>&1; then
  curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash
fi
helm version --short

echo "== 5. ECR pull secret refresh (cron, every 6 hours)"
ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
AWS_REGION="${AWS_REGION:-ap-southeast-1}"
ECR_REGISTRY="${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
sudo install -m 755 "$HERE/refresh-ecr-pull-secret.sh" /usr/local/bin/refresh-ecr-pull-secret
sudo tee /etc/cron.d/ecr-pull >/dev/null <<EOF
# Managed by scripts/k3s/install-host.sh. ECR tokens last 12 hours.
SHELL=/bin/bash
0 */6 * * * root ECR_REGISTRY=${ECR_REGISTRY} AWS_REGION=${AWS_REGION} NAMESPACES="orders" KUBECTL="k3s kubectl" /usr/local/bin/refresh-ecr-pull-secret >> /var/log/ecr-pull.log 2>&1
EOF
sudo chmod 644 /etc/cron.d/ecr-pull
sudo touch /var/log/ecr-pull.log
sudo env ECR_REGISTRY="$ECR_REGISTRY" AWS_REGION="$AWS_REGION" NAMESPACES="orders" KUBECTL="sudo k3s kubectl" /usr/local/bin/refresh-ecr-pull-secret >/dev/null 2>&1 || true

echo "== done"
