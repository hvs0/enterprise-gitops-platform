"""Asserts security context, resources and exposure of the rendered orders-api chart.

Runs `helm template` for the default values and the single-node k3s values, then checks
the rendered objects. Requires helm on PATH (or HELM env var) and PyYAML.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
CHART = Path(os.environ.get("CHART_DIR") or ROOT / "charts" / "orders-api")
HELM = os.environ.get("HELM") or shutil.which("helm") or "helm"

VALUE_SETS = {
    "default": [],
    "k3s": [
        "-f",
        str(CHART / "values-k3s.yaml"),
        "--set",
        "image.repository=example.invalid/orders-api",
    ],
}


def render(name):
    cmd = [HELM, "template", "orders-api", str(CHART), *VALUE_SETS[name]]
    out = subprocess.run(cmd, check=True, capture_output=True, text=True).stdout
    return [doc for doc in yaml.safe_load_all(out) if doc]


def by_kind(docs, kind):
    found = [d for d in docs if d.get("kind") == kind]
    assert len(found) == 1, f"expected exactly one {kind}, found {len(found)}"
    return found[0]


@pytest.fixture(params=sorted(VALUE_SETS))
def docs(request):
    return render(request.param)


@pytest.fixture
def pod_spec(docs):
    return by_kind(docs, "Deployment")["spec"]["template"]["spec"]


@pytest.fixture
def container(pod_spec):
    assert len(pod_spec["containers"]) == 1
    return pod_spec["containers"][0]


def test_pod_does_not_mount_service_account_token(pod_spec):
    assert pod_spec["automountServiceAccountToken"] is False


def test_pod_security_context(pod_spec):
    sc = pod_spec["securityContext"]
    assert sc["runAsNonRoot"] is True
    assert sc["runAsUser"] != 0
    assert sc["seccompProfile"] == {"type": "RuntimeDefault"}


def test_container_security_context(container):
    sc = container["securityContext"]
    assert sc["runAsNonRoot"] is True
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["capabilities"] == {"drop": ["ALL"]}


def test_container_has_cpu_and_memory_limits(container):
    res = container["resources"]
    for section in ("requests", "limits"):
        assert "cpu" in res[section], f"{section}.cpu missing"
        assert "memory" in res[section], f"{section}.memory missing"


def test_container_has_probes(container):
    assert container["readinessProbe"]["httpGet"]["path"] == "/healthz"
    assert container["livenessProbe"]["httpGet"]["path"] == "/healthz"


def test_replicas_spread_across_nodes(pod_spec, docs):
    anti = pod_spec["affinity"]["podAntiAffinity"]["preferredDuringSchedulingIgnoredDuringExecution"]
    assert any(t["podAffinityTerm"]["topologyKey"] == "kubernetes.io/hostname" for t in anti)


def test_secret_comes_from_secret_ref_not_literal(container):
    env = {e["name"]: e for e in container["env"]}
    assert "valueFrom" in env["DATABASE_URL"]
    assert "value" not in env["DATABASE_URL"]


def test_no_secret_object_is_rendered(docs):
    assert not [d for d in docs if d.get("kind") == "Secret"]


def test_service_is_cluster_ip_only(docs):
    svc = by_kind(docs, "Service")
    assert svc["spec"]["type"] == "ClusterIP"


def test_no_ingress_or_public_service_is_rendered(docs):
    kinds = {d["kind"] for d in docs}
    assert "Ingress" not in kinds
    assert "IngressRoute" not in kinds
    for d in docs:
        if d["kind"] == "Service":
            assert d["spec"]["type"] not in ("LoadBalancer", "NodePort")


def test_network_policy_allows_only_api_port_ingress(docs):
    np = by_kind(docs, "NetworkPolicy")
    ingress = np["spec"]["ingress"]
    assert len(ingress) == 1
    assert ingress[0]["ports"] == [{"protocol": "TCP", "port": 8000}]
    assert "from" not in ingress[0]
