#!/usr/bin/env python3
"""
validation/smoke_tests.py

Post-upgrade validation driven by smoke_config.yaml. Checks:
  1. Named Deployments/StatefulSets are fully Ready
  2. Synthetic HTTP requests through the real ingress return expected
     status codes (proves DNS -> LB -> ingress -> service -> pod
     end to end, not just that pods are green)
  3. No pods crash-looping cluster-wide above a threshold

Exit non-zero on any failure -- the workflow's notify job handles paging.
"""
from __future__ import annotations

import argparse
import sys

import requests
import yaml
from kubernetes import client, config


def check_workloads(apps: client.AppsV1Api, workloads: list[dict]) -> list[str]:
    failures = []
    for w in workloads:
        ns, name, kind = w["namespace"], w["name"], w.get("kind", "Deployment")
        try:
            if kind == "Deployment":
                obj = apps.read_namespaced_deployment(name, ns)
            else:
                obj = apps.read_namespaced_stateful_set(name, ns)
            desired = obj.spec.replicas or 0
            ready = obj.status.ready_replicas or 0
            if ready < desired:
                failures.append(f"{kind} {ns}/{name}: {ready}/{desired} ready")
        except client.ApiException as e:
            failures.append(f"{kind} {ns}/{name}: API error {e.status}")
    return failures


def check_endpoints(endpoints: list[dict]) -> list[str]:
    failures = []
    for ep in endpoints:
        url, expect = ep["url"], ep.get("expect_status", 200)
        try:
            r = requests.get(url, timeout=ep.get("timeout_seconds", 10))
            if r.status_code != expect:
                failures.append(f"{url}: got {r.status_code}, expected {expect}")
        except requests.RequestException as e:
            failures.append(f"{url}: {type(e).__name__}")
    return failures


def check_crashloops(v1: client.CoreV1Api, max_crashlooping: int) -> list[str]:
    crashing = []
    for pod in v1.list_pod_for_all_namespaces().items:
        for cs in pod.status.container_statuses or []:
            waiting = cs.state.waiting
            if waiting and waiting.reason == "CrashLoopBackOff":
                crashing.append(f"{pod.metadata.namespace}/{pod.metadata.name}")
    if len(crashing) > max_crashlooping:
        return [
            f"{len(crashing)} crash-looping pods (threshold {max_crashlooping}): "
            + ", ".join(crashing[:10])
        ]
    return []


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    args = parser.parse_args()

    cfg = yaml.safe_load(open(args.config))
    config.load_kube_config()
    v1 = client.CoreV1Api()
    apps = client.AppsV1Api()

    failures = []
    failures += check_workloads(apps, cfg.get("workloads", []))
    failures += check_endpoints(cfg.get("endpoints", []))
    failures += check_crashloops(v1, cfg.get("max_crashlooping_pods", 0))

    if failures:
        print("SMOKE TESTS FAILED:")
        for f in failures:
            print(f"  - {f}")
        return 1
    print("All smoke tests passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
