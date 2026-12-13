"""Read-only status API for the cluster dashboard.

Reads nodes, namespaces, pods, deployments and services through the in-cluster
ServiceAccount. Only GET routes are defined, and the ServiceAccount's RBAC
(k8s/dashboard-api.yaml) grants only get/list/watch on the five resources used here.
The API is cluster-internal: it is exposed through a ClusterIP Service only.
"""

import hashlib
import hmac
import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
API_BASE = "https://kubernetes.default.svc"
TIMEOUT_SECONDS = 10.0

# Access control for every /api route except /api/health.
# DASHBOARD_API_KEY: per-client API key (Kubernetes Secret, compared in constant time).
# ORIGIN_VERIFY_SECRET: shared secret that CloudFront adds as X-Origin-Verify. Requests
# without it are rejected before the key is checked. Both fail closed when unset.
ORIGIN_HEADER = "x-origin-verify"
API_KEY_HEADER = "x-api-key"
RATE_LIMIT_WINDOW_SECONDS = 60.0

# Interactive docs and the OpenAPI schema are off so only the four endpoints below are served.
app = FastAPI(
    title="dashboard-api",
    version="0.1.0",
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

_client: httpx.Client | None = None


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


def _matches(provided: str, expected: str) -> bool:
    # Compare fixed-length SHA-256 digests so the comparison time does not depend on the secret.
    return hmac.compare_digest(_digest(provided), _digest(expected))


class _SlidingWindowLimiter:
    """Per-client request limit: at most `limit` requests in any 60 second window."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, client_id: str, limit: int) -> float | None:
        """Return None if allowed, otherwise the seconds to wait before retrying."""
        now = time.monotonic()
        with self._lock:
            hits = self._hits[client_id]
            while hits and now - hits[0] >= RATE_LIMIT_WINDOW_SECONDS:
                hits.popleft()
            if len(hits) >= limit:
                return RATE_LIMIT_WINDOW_SECONDS - (now - hits[0])
            hits.append(now)
            return None


_limiter = _SlidingWindowLimiter()


def require_access(request: Request) -> None:
    expected_key = os.environ.get("DASHBOARD_API_KEY", "")
    expected_origin = os.environ.get("ORIGIN_VERIFY_SECRET", "")
    if not expected_key or not expected_origin:
        # Misconfiguration must never open the API.
        raise HTTPException(status_code=503, detail="access control is not configured")

    if not _matches(request.headers.get(ORIGIN_HEADER, ""), expected_origin):
        raise HTTPException(status_code=403, detail="origin verification failed")

    provided_key = request.headers.get(API_KEY_HEADER, "")
    if not _matches(provided_key, expected_key):
        raise HTTPException(status_code=401, detail="invalid or missing API key")

    try:
        limit = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "60"))
    except ValueError:
        limit = 0
    if limit < 1:
        # A bad limit is a misconfiguration: fail closed rather than crash or allow everything.
        raise HTTPException(status_code=503, detail="access control is not configured")
    # Identify the client by a digest of its key, never by the key itself.
    retry_after = _limiter.check(hashlib.sha256(provided_key.encode()).hexdigest(), limit)
    if retry_after is not None:
        raise HTTPException(
            status_code=429,
            detail="rate limit exceeded",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )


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
    try:
        token = (SA_DIR / "token").read_text().strip()
    except OSError:
        # Not running in a pod with the ServiceAccount mounted: no cluster data is available.
        raise HTTPException(status_code=503, detail="kubernetes service account token not found") from None
    try:
        resp = _kube_client().get(path, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        # Unreachable or timed-out API server: report it as an upstream failure, not a crash.
        raise HTTPException(
            status_code=502,
            detail=f"kubernetes API unreachable: {type(exc).__name__}",
        ) from None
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


@app.get("/api/nodes", dependencies=[Depends(require_access)])
def nodes() -> dict:
    items = _kube_get("/api/v1/nodes")["items"]
    return {"items": [_node_summary(n) for n in items]}


@app.get("/api/namespaces", dependencies=[Depends(require_access)])
def namespaces() -> dict:
    items = _kube_get("/api/v1/namespaces")["items"]
    return {
        "items": [
            {"name": ns["metadata"]["name"], "phase": ns.get("status", {}).get("phase")}
            for ns in items
        ]
    }


@app.get("/api/workloads", dependencies=[Depends(require_access)])
def workloads() -> dict:
    deployments = _kube_get("/apis/apps/v1/deployments")["items"]
    pods = _kube_get("/api/v1/pods")["items"]
    services = _kube_get("/api/v1/services")["items"]
    return {
        "deployments": [_deployment_summary(d) for d in deployments],
        "pods": [_pod_summary(p) for p in pods],
        "services": [_service_summary(s) for s in services],
    }
