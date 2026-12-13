"""Read-only status API for the cluster dashboard.

Reads nodes, namespaces, pods, deployments and services through the in-cluster
ServiceAccount. Only GET routes are defined, and the ServiceAccount's RBAC
(k8s/rbac.yaml) grants only get/list/watch on the five resources used here.
The API is cluster-internal: it is exposed through a ClusterIP Service only.
"""

from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
API_BASE = "https://kubernetes.default.svc"
TIMEOUT_SECONDS = 10.0

# Interactive docs and the OpenAPI schema are off so only the four endpoints below are served.
app = FastAPI(
    title="dashboard-api",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

_client: httpx.Client | None = None


def _kube_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            base_url=API_BASE,
            verify=str(SA_DIR / "ca.crt"),
            timeout=TIMEOUT_SECONDS,
        )
    return _client


def _kube_get(path: str) -> dict:
    # Read the token on each call: projected service account tokens rotate.
    token = (SA_DIR / "token").read_text().strip()
    resp = _kube_client().get(path, headers={"Authorization": f"Bearer {token}"})
    if resp.status_code != 200:
        raise HTTPException(
            status_code=502,
            detail=f"kubernetes API returned {resp.status_code} for {path}",
        )
    return resp.json()


def _node_summary(node: dict) -> dict:
    meta = node["metadata"]
    status = node.get("status", {})
    conditions = {c["type"]: c["status"] for c in status.get("conditions", [])}
    roles = sorted(
        k.removeprefix("node-role.kubernetes.io/")
        for k in meta.get("labels", {})
        if k.startswith("node-role.kubernetes.io/")
    )
    return {
        "name": meta["name"],
        "ready": conditions.get("Ready") == "True",
        "roles": roles,
        "kubeletVersion": status.get("nodeInfo", {}).get("kubeletVersion"),
        "osImage": status.get("nodeInfo", {}).get("osImage"),
        "capacity": status.get("capacity", {}),
        "allocatable": status.get("allocatable", {}),
    }


def _pod_summary(pod: dict) -> dict:
    meta = pod["metadata"]
    status = pod.get("status", {})
    statuses = status.get("containerStatuses", [])
    return {
        "namespace": meta["namespace"],
        "name": meta["name"],
        "phase": status.get("phase"),
        "node": pod.get("spec", {}).get("nodeName"),
        "ready": bool(statuses) and all(s.get("ready") for s in statuses),
        "restarts": sum(s.get("restartCount", 0) for s in statuses),
    }


def _deployment_summary(dep: dict) -> dict:
    meta = dep["metadata"]
    spec = dep.get("spec", {})
    status = dep.get("status", {})
    return {
        "namespace": meta["namespace"],
        "name": meta["name"],
        "replicas": spec.get("replicas", 0),
        "readyReplicas": status.get("readyReplicas", 0),
        "availableReplicas": status.get("availableReplicas", 0),
    }


def _service_summary(svc: dict) -> dict:
    meta = svc["metadata"]
    spec = svc.get("spec", {})
    return {
        "namespace": meta["namespace"],
        "name": meta["name"],
        "type": spec.get("type"),
        "clusterIP": spec.get("clusterIP"),
        "ports": [
            {"port": p.get("port"), "protocol": p.get("protocol")}
            for p in spec.get("ports", [])
        ],
    }


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/nodes")
def nodes() -> dict:
    items = _kube_get("/api/v1/nodes")["items"]
    return {"items": [_node_summary(n) for n in items]}


@app.get("/api/namespaces")
def namespaces() -> dict:
    items = _kube_get("/api/v1/namespaces")["items"]
    return {
        "items": [
            {"name": ns["metadata"]["name"], "phase": ns.get("status", {}).get("phase")}
            for ns in items
        ]
    }


@app.get("/api/workloads")
def workloads() -> dict:
    deployments = _kube_get("/apis/apps/v1/deployments")["items"]
    pods = _kube_get("/api/v1/pods")["items"]
    services = _kube_get("/api/v1/services")["items"]
    return {
        "deployments": [_deployment_summary(d) for d in deployments],
        "pods": [_pod_summary(p) for p in pods],
        "services": [_service_summary(s) for s in services],
    }
