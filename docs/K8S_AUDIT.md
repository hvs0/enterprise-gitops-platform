# Kubernetes audit (2026-12-13, UTC)

Commands run and their results. Secrets, kubeconfig contents, the DATABASE_URL and the SSH key are
never printed here. Tool versions: kubectl 1.34.1 (client), helm 3.18.6, kind 0.30.0, Terraform 1.9.8,
kubeconform v0.6.7, kube-linter 0.7.4, checkov 3.2.430 (pinned container images for the last three).

## 1. Clusters

### kind (local)

```
$ kind version
kind v0.30.0 go1.24.6 windows/amd64
$ docker ps -a --format '{{.Names}} | {{.Image}} | {{.Status}}'
gitops-control-plane | kindest/node:v1.37.0 | Up 6 hours
$ kubectl --context kind-gitops get nodes -o wide
NAME                   STATUS   ROLES           VERSION   OS-IMAGE                       CONTAINER-RUNTIME
gitops-control-plane   Ready    control-plane   v1.37.0   Debian GNU/Linux 13 (trixie)   containerd://2.3.4
```

Kubernetes server v1.37.0; the kubectl client is 1.34.1, which is outside the +/-1 minor skew
(kubectl warns about this). The kind cluster is a single control-plane node. Type: local kind, not
managed, not production.

### EC2 k3s

Instance IP from the Terraform state output (`public_ip`), not from memory: 54.179.181.226.

```
$ sudo k3s --version
k3s version v1.37.3+k3s1 (77c47460)
$ sudo k3s kubectl get nodes -o wide
NAME            STATUS   ROLES           VERSION        OS-IMAGE             CONTAINER-RUNTIME
ip-10-20-1-58   Ready    control-plane   v1.37.3+k3s1   Ubuntu 24.04.5 LTS   containerd://2.3.7-k3s1
$ free -m | head -2   (after the status check below)
Mem: 909 total, 659 used, 89 free, 249 available
Swap: 2047 total, 749 used, 1298 free
```

Type: single-node k3s on a t3.micro (1 GB RAM) with a 2 GB swap file. Not managed, not production.
Helm releases present: `orders-api` (ns orders, revision 2) and `gateway-api-crd`. No ArgoCD namespace.

## 2. GitOps (kind)

```
$ kubectl -n argocd get applications.argoproj.io
NAME         SYNC     HEALTH    REPO                                                     REV    PATH
orders-api   Synced   Healthy   https://github.com/hvs0/enterprise-gitops-platform.git   main   charts/orders-api
```

Sync proof, merged through PRs (#2 and #3):

| Step | UTC time | Result |
|---|---|---|
| PR #2 merged (replicaCount 3 to 4) | 17:24:38 | merge `3c5663e` |
| ArgoCD reports Synced at `3c5663e` | 17:25:06 | Synced |
| Deployment `spec.replicas` 4, 4th pod ready | 17:25:40 | readyReplicas 4 |
| PR #3 merged (revert to 3) | 17:30:12 | merge `12ed0c6` |
| ArgoCD reports Synced at `12ed0c6` | 17:30:30 | Synced |
| Deployment 3/3 ready | 17:30:31 | replicas 3, ready 3 |

Refresh was forced with `argocd.argoproj.io/refresh=hard` after each merge, so the timings reflect
the sync loop, not the default poll interval.

The EC2 k3s cluster is not managed by ArgoCD. It is applied with Helm (`values-k3s.yaml`,
`replicaCount: 1`). ArgoCD was not installed there (1 GB RAM, approval needed).

## 3. Chart checks

### helm lint and template

```
$ helm lint charts/orders-api
1 chart(s) linted, 0 chart(s) failed        (default values)
1 chart(s) linted, 0 chart(s) failed        (values-k3s.yaml)
```

Only INFO: `Chart.yaml: icon is recommended`.

### kubeconform (strict, Kubernetes 1.34.0)

```
Summary: 6 resources found in 2 files - Valid: 6, Invalid: 0, Errors: 0, Skipped: 0
```

The same 6 resources also validated after the anti-affinity change (default and k3s renders).
The dashboard-api manifest (on branch `feature/k8s-status-api-auth`) also passed: 6 valid, 0 invalid.

### kube-linter 0.7.4

Before the fix:

```
/work/rendered-default.yaml: (object: orders/orders-api apps/v1, Kind=Deployment) object has 3 replicas but does not specify inter pod anti-affinity (check: no-anti-affinity)
```

After adding a preferred podAntiAffinity on `kubernetes.io/hostname` (required anti-affinity would be
unschedulable on single-node clusters):

```
No lint errors found!
```

### checkov 3.2.430 (kubernetes framework, final render)

```
kubernetes scan results:
Passed checks: 174, Failed checks: 0, Skipped checks: 6
```

The six skipped checks are the annotated skips in `deployment.yaml`:

- CKV_K8S_43 (image digest): kind loads a local tag, so no digest. ECR deployments on EC2 also use tags today.
- CKV_K8S_15 (imagePullPolicy Always): IfNotPresent avoids re-pulling a loaded image.
- CKV_K8S_35 (secrets as files, not env): DATABASE_URL is read from the environment. This is a known residual risk.

### pytest (tests/test_rendered_chart.py) and the validation script

```
$ bash tests/validate_chart.sh
helm lint: 0 failed (x2)
kubeconform: Valid 6, Invalid 0
pytest: 22 passed in 13.10s     (11 tests x 2 value sets)
chart validation: PASSED
```

Negative test: a copy of the chart with `readOnlyRootFilesystem: false` and
`automountServiceAccountToken: true` gave `4 failed, 18 passed`, so the assertions detect the change.

## 4. NetworkPolicy (kind)

kindnet (`docker.io/kindest/kindnetd:v20260820-69b56db7`) is the CNI. The NetworkPolicy
`orders/orders-api` allows ingress only on TCP 8000. Test: a probe pod (no labels, default
namespace) connected to the orders-api pod IP.

```
--- probe 10.244.0.43:8000 (allowed port)      CONNECTED 0.0 s
--- probe 10.244.0.43:9999 (blocked port)      RESULT TimeoutError timed out 4.0 s
control: probe to a pod with no NetworkPolicy, port 9999
                                               CONTROL RESULT ConnectionRefusedError  0.0 s
```

Interpretation: a closed port on a pod with no policy refuses in 0.0 s. The orders-api pod drops
9999 silently while still accepting 8000, so ingress is enforced on this cluster. This result is
for ingress only. Egress was not tested. The EC2 k3s NetworkPolicy is applied but its enforcement was not tested.

## 5. securityContext on running pods

```
kind  orders-api (3 pods): pod  {"fsGroup":10001,"runAsGroup":10001,"runAsNonRoot":true,"runAsUser":10001,"seccompProfile":{"type":"RuntimeDefault"}}
kind  orders-api:          ctr  {"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true,"runAsNonRoot":true}
kind  orders-api:          automountServiceAccountToken: false
k3s   orders-api:          pod/ctr/automount identical to kind; automount false
k3s   dashboard-api:       pod  {"runAsGroup":10001,"runAsNonRoot":true,"runAsUser":10001,"seccompProfile":{"type":"RuntimeDefault"}}
k3s   dashboard-api:       ctr  {"allowPrivilegeEscalation":false,"capabilities":{"drop":["ALL"]},"readOnlyRootFilesystem":true,"runAsNonRoot":true}
k3s   dashboard-api:       automountServiceAccountToken unset (expected; the status API calls the Kubernetes API)
```

Every orders-api pod has runAsNonRoot, readOnlyRootFilesystem, drop ALL, seccomp RuntimeDefault, and automount false.

## 6. RBAC (dashboard-api)

Before and after: the live ClusterRole `dashboard-api-read` already matched the requirement, so no permission was removed.

```
$ kubectl get clusterrole dashboard-api-read  (rules)
[""] ["pods","services","nodes","namespaces"] ["get","list","watch"]
["apps"] ["deployments"] ["get","list","watch"]
binding subjects: ServiceAccount dashboard-api/dashboard-api

$ kubectl auth can-i <verb> --as=system:serviceaccount:dashboard-api:dashboard-api
get pods                      yes
list pods                     yes
watch deployments             yes
get nodes                     yes
get namespaces                yes
get services                  yes
create pods                   no
delete pods                   no
get secrets                   no
list secrets                  no
create pods --subresource=exec   no
get pods --subresource=log    no
patch deployments             no
get configmaps               no
```

The `can-i` results are identical before and after (no change needed). The requested
create / delete / secrets get / pods/exec checks are all "no".

## 7. Exposure

- Services: `dashboard-api` ClusterIP 10.43.145.200:8080; `orders-api` ClusterIP 10.43.198.16:80. No NodePort or LoadBalancer.
- Ingress: `No resources found` (Traefik disabled, ServiceLB disabled).
- The EC2 security group on `main` (not changed by this work): 22 from admin CIDR, 80 from 0.0.0.0/0 (orders-api Docker container), limited egress.

## 8. Status API security (branches, not merged or applied)

- `feature/k8s-status-api-auth`, commit `a1ec797`: origin-secret header check (403), API key in constant time (401), fail-closed (503), rate limit per key (429 with Retry-After). Based on an older `main`; it lacks PR #3 and #4.
- `feature/completion-audit`, commit `ff86e89`: the same change cherry-picked onto current `main`, plus: invalid `RATE_LIMIT_PER_MINUTE` fails closed (503, was a 500 or IndexError), Kubernetes API unreachable returns 502 (was an unhandled 500), missing ServiceAccount token returns 503. `tests/test_dashboard_api_access.py`: 19 passed in 7.97 s (Python 3.12.10, fastapi 0.136.0, pytest 8.3.4). Kubernetes calls are stubbed; no cluster was used.
- `feature/k8s-status-origin-sg` in aws-infrastructure-automation, commit `5e66bcb`: one ingress rule for TCP 8080 from prefix list `pl-31a34658` (`com.amazonaws.global.cloudfront.origin-facing`).
  `terraform plan`: 0 to add, 1 to change (`aws_security_group.app`, in place), 0 to destroy, 0 replace. Not applied.

## 9. Remaining risks

- The EC2 host has 1 GB RAM and was swapping heavily (749 MB of the 2 GB swap in use). Any extra proxy or NodePort for the status API needs approval for memory impact first.
- The EC2 k3s cluster is not ArgoCD-managed. Drift from `main` is possible until someone reapplies the chart.
- Residual CKV_K8S_35: DATABASE_URL is an env var, not a file.
- Status API origin secret: the manifest serves plain HTTP on 8080. `X-Origin-Verify` is only confidential if the CloudFront-to-origin hop uses TLS. It does not today.
- Status API key: a browser page cannot keep `X-API-Key` secret. A public page needs a different design (for example, a server-side proxy). No frontend exists in this repository.
- The `dashboard-api` Deployment on EC2 (if still running the pre-auth image) will not start with the auth manifest until the `dashboard-api-auth` Secret exists. Applying it is an EC2 change and was not done here.
- kind has leftover `orders-loadgen-*` pods that this work did not create. They are not part of the chart.
- The kind orders-api image is `orders-api:local`, so the chart's image can drift from ECR on EC2.
- Egress NetworkPolicy and EC2 NetworkPolicy enforcement are untested.
- kubectl 1.34 client against a 1.37 server is outside the supported version skew.
