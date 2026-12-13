# enterprise-gitops-platform

GitOps assets for the orders API and a status dashboard API.

## k3s single node (free tier EC2)

The orders API also runs on one EC2 instance (t3.micro, 1 GB RAM, Ubuntu 24.04) as a single-node
k3s cluster. The existing Docker container on port 80 is left running, so k3s runs alongside it.

Host setup (run on the instance as the `ubuntu` user, idempotent):

```bash
bash scripts/k3s/install-host.sh
```

It creates a 2 GB persistent swap file, installs k3s with `--disable traefik --disable servicelb`
(Traefik and ServiceLB would bind host port 80, which the Docker container already uses), copies
the kubeconfig to `~/.kube/config` (mode 600, never committed), installs Helm 3, and adds a cron job
that refreshes the `ecr-pull` image pull Secret every 6 hours (ECR tokens expire after 12 hours).

Deploy the orders API:

```bash
kubectl create namespace orders
printf '%s' "$DATABASE_URL" | bash scripts/k3s/create-db-secret.sh   # Secret orders-api-db, key DATABASE_URL
helm upgrade --install orders-api charts/orders-api -n orders \
  -f charts/orders-api/values-k3s.yaml \
  --set image.repository=<account-id>.dkr.ecr.ap-southeast-1.amazonaws.com/orders-api
```

The dashboard status API (read-only, cluster-internal) is built on the host and imported into k3s:

```bash
docker build -t dashboard-api:0.1.0 dashboard-api
docker save dashboard-api:0.1.0 | sudo k3s ctr -n k8s.io images import -
kubectl apply -f dashboard-api/k8s/dashboard-api.yaml
```

Its endpoints are `GET /api/health`, `/api/nodes`, `/api/namespaces`, and `/api/workloads`. Its
ServiceAccount can only get, list, and watch pods, deployments, services, nodes, and namespaces.
It is reachable only as `http://dashboard-api.dashboard-api.svc.cluster.local:8080` inside the
cluster. Nothing is exposed publicly yet.

Memory: 1 GB RAM plus a 2 GB swap file is tight. Under load the node swaps heavily, which is why
the probes use a 5 s timeout. Run one replica per workload.
