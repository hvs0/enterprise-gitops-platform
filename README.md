# enterprise-gitops-platform

## Hosted dashboard

No public hosted dashboard. The dashboard API runs inside the cluster (ClusterIP only) and is not exposed outside it. A public status API is planned but not built or deployed.

## What it does

- GitOps assets for orders-api: a Helm chart and an ArgoCD Application that deploys from this repository.
- A read-only dashboard API (FastAPI) that reports cluster status, with no write access.
- Test clusters are small, personal environments, not production.

## Technologies

Kubernetes, Helm, ArgoCD, Docker, Python, FastAPI, Uvicorn, Pydantic, PostgreSQL (psycopg), Mangum (AWS Lambda adapter), Prometheus client, pytest.


GitOps assets for the orders API and a read-only status dashboard API. Commands and their
outputs behind these claims are in [docs/K8S_AUDIT.md](docs/K8S_AUDIT.md).

## Cluster environments

Neither cluster is managed or production. Both are small, personal test environments.

| Environment | Type | Versions | Nodes | What runs | Managed by |
|---|---|---|---|---|---|
| `kind-gitops` | Local kind on the PC (Docker Desktop) | kind CLI v0.30.0, node `kindest/node:v1.37.0` | 1 control-plane, Ready | ArgoCD, orders-api (3 replicas), monitoring stack | ArgoCD (`orders-api` Application) |
| EC2 k3s | Single-node k3s on one t3.micro (1 GB RAM + 2 GB swap) | k3s v1.37.3+k3s1, Ubuntu 24.04 | 1, Ready | orders-api (1 replica), dashboard-api (1 replica) | Helm (`helm upgrade --install`), not ArgoCD |

The EC2 k3s cluster has no ArgoCD. ArgoCD was not installed there because the instance has
1 GB of RAM and is already swapping. Installing it needs approval.

## GitOps flow (kind only)

1. A change to `charts/orders-api` is committed on a branch and merged to `main` through a PR.
2. ArgoCD (`gitops/argocd/orders-api.yaml`) tracks `https://github.com/hvs0/enterprise-gitops-platform.git`,
   target `main`, path `charts/orders-api`, with automated sync, prune and self-heal.
3. ArgoCD renders the chart and applies it to namespace `orders` on the kind cluster.

Proof run on 2026-12-13 (UTC): replicas 3 to 4 (merged 17:24:38Z, Synced 17:25:06Z, 4 ready at
17:25:40Z), then a revert to 3 (merged 17:30:12Z, Synced 17:30:30Z, 3/3 ready at 17:30:31Z).
The `orders-api` Application reports Synced and Healthy at `main`.

The EC2 k3s cluster is not part of this flow. It is applied by hand with Helm using
`charts/orders-api/values-k3s.yaml` (see below).

## RBAC matrix (dashboard-api)

ServiceAccount `dashboard-api/dashboard-api`, bound to ClusterRole `dashboard-api-read`.

| Resource | Verbs granted | Checked with `kubectl auth can-i` (EC2 k3s) |
|---|---|---|
| pods, services, nodes, namespaces (core) | get, list, watch | get/list/watch: yes |
| deployments (apps) | get, list, watch | get/list/watch: yes |
| secrets | none | get, list: no |
| pods/exec, pods/log | none | exec: no; log: no |
| create / delete pods | none | no / no |
| patch deployments, get configmaps | none | no / no |

No Role or RoleBinding exists for this ServiceAccount, and no ServiceAccount has secret access.

## What is NOT public

- The Kubernetes API server (both clusters), ArgoCD UI and API, Prometheus, Grafana, and Alertmanager are not exposed outside the cluster or the PC.
- The dashboard-api Service is `ClusterIP` on port 8080. No Ingress, IngressRoute, NodePort or LoadBalancer exists for it. Traefik and ServiceLB are disabled on k3s.
- On EC2 the only public port is 80, served by the existing Docker container running orders-api. SSH is limited to the admin CIDR.
- kind is not reachable from outside the PC.
- The orders-api NetworkPolicy allows ingress only on TCP 8000. Enforcement was confirmed on kind (see K8S_AUDIT.md). The EC2 k3s policy is applied but its enforcement is not tested.

### Status API public exposure (not done)

A public status API through CloudFront is planned but not built or deployed:

- Branch `feature/k8s-status-api-auth` (commit `a1ec797`, not merged) adds an origin-secret check
  (`X-Origin-Verify`), per-client API keys in constant time, fail-closed on missing config, and
  a per-client rate limit returning 429. `main` has none of these checks.
- Branch `feature/k8s-status-origin-sg` in `aws-infrastructure-automation` (commit `5e66bcb`, not
  applied) adds an ingress rule for TCP 8080 from the CloudFront origin-facing prefix list only.
- Until both are merged and applied, nothing about the status API is reachable from the internet.

## Deploy steps

Orders API on EC2 k3s (run on the instance as `ubuntu`):

```bash
bash scripts/k3s/install-host.sh          # swap, k3s (no Traefik/ServiceLB), Helm, ECR pull Secret cron
kubectl create namespace orders
printf '%s' "$DATABASE_URL" | bash scripts/k3s/create-db-secret.sh   # Secret orders-api-db, key DATABASE_URL
helm upgrade --install orders-api charts/orders-api -n orders \
  -f charts/orders-api/values-k3s.yaml \
  --set image.repository=<account-id>.dkr.ecr.ap-southeast-1.amazonaws.com/orders-api
```

The dashboard status API (cluster-internal only, on `main` without the auth branch):

```bash
docker build -t dashboard-api:0.1.0 dashboard-api
docker save dashboard-api:0.1.0 | sudo k3s ctr -n k8s.io images import -
kubectl apply -f dashboard-api/k8s/dashboard-api.yaml
```

Endpoints: `GET /api/health`, `/api/nodes`, `/api/namespaces`, `/api/workloads`.

## Chart checks

```bash
bash tests/validate_chart.sh     # helm lint, helm template, kubeconform --strict, pytest
```

Access tests for the status API (on branch `feature/k8s-status-api-auth`):
`python -m pytest tests/test_dashboard_api_access.py`.

## Memory

1 GB RAM plus a 2 GB swap file is tight. Under load the node swaps heavily (736 MB of swap was in
use at the last check), which is why the probes use a 5 s timeout. Run one replica per workload on
EC2 k3s.
