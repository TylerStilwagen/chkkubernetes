#!/usr/bin/env python3
"""
validation/watch_node_rollout.py

Supervises Karpenter's drift-driven node replacement after a control
plane upgrade. Karpenter does the work; this script exists because
Karpenter will happily wait forever on a pod that a misconfigured PDB
won't let it evict -- and "the pipeline hung for three days" is the
failure mode we're closing.

Exit codes:
  0 = all nodes at target version, all Ready
  1 = stall detected (no progress within --stall-timeout-minutes)
  2 = total time budget exceeded
  3 = cluster health regression (Ready-node count dropped below floor)

On any non-zero exit, the workflow's notify job pages a human. The
script does NOT try to force-evict or delete PDBs -- overriding
protections automatically defeats their purpose. It diagnoses (prints
the blocking pods/PDBs) and hands off.
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timedelta, timezone

from kubernetes import client, config


def node_minor_version(node) -> str:
    # kubelet version like "v1.32.1-eks-abc" -> "1.32"
    v = node.status.node_info.kubelet_version.lstrip("v")
    return ".".join(v.split(".")[:2])


def snapshot(v1: client.CoreV1Api, target: str) -> dict:
    nodes = v1.list_node().items
    on_target = [n for n in nodes if node_minor_version(n) == target]
    ready = [
        n
        for n in nodes
        if any(c.type == "Ready" and c.status == "True" for c in n.status.conditions)
    ]
    return {
        "total": len(nodes),
        "on_target": len(on_target),
        "ready": len(ready),
        "stale_names": [
            n.metadata.name for n in nodes if node_minor_version(n) != target
        ],
    }


def diagnose_blockers(v1: client.CoreV1Api, policy: client.PolicyV1Api) -> None:
    """Print PDBs with zero disruption allowance and pods stuck
    terminating -- the two usual suspects when a drain stalls."""
    print("\n--- Blocker diagnosis ---")
    for pdb in policy.list_pod_disruption_budget_for_all_namespaces().items:
        if (pdb.status.disruptions_allowed or 0) == 0:
            print(
                f"PDB {pdb.metadata.namespace}/{pdb.metadata.name}: "
                f"disruptionsAllowed=0 "
                f"(healthy={pdb.status.current_healthy}, "
                f"desired={pdb.status.desired_healthy})"
            )
    now = datetime.now(timezone.utc)
    for pod in v1.list_pod_for_all_namespaces(field_selector="status.phase=Running").items:
        if pod.metadata.deletion_timestamp:
            stuck_for = now - pod.metadata.deletion_timestamp
            if stuck_for > timedelta(minutes=10):
                print(
                    f"Pod {pod.metadata.namespace}/{pod.metadata.name}: "
                    f"terminating for {stuck_for}"
                )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target-version", required=True, help="e.g. 1.32")
    parser.add_argument("--stall-timeout-minutes", type=int, default=60)
    parser.add_argument("--max-total-hours", type=int, default=8)
    parser.add_argument("--poll-seconds", type=int, default=60)
    parser.add_argument(
        "--min-ready-fraction",
        type=float,
        default=0.85,
        help="abort if Ready nodes drop below this fraction of the "
        "starting count -- catches a rollout actively making things worse",
    )
    args = parser.parse_args()

    config.load_kube_config()
    v1 = client.CoreV1Api()
    policy = client.PolicyV1Api()

    start = time.monotonic()
    initial = snapshot(v1, args.target_version)
    ready_floor = int(initial["ready"] * args.min_ready_fraction)
    last_progress_count = initial["on_target"]
    last_progress_time = time.monotonic()

    print(
        f"Start: {initial['total']} nodes, {initial['on_target']} on "
        f"v{args.target_version}, {initial['ready']} Ready "
        f"(floor={ready_floor})"
    )

    while True:
        time.sleep(args.poll_seconds)
        s = snapshot(v1, args.target_version)
        elapsed = time.monotonic() - start
        print(
            f"[{elapsed/60:.0f}m] {s['on_target']}/{s['total']} on target, "
            f"{s['ready']} Ready"
        )

        if s["on_target"] == s["total"] and s["ready"] == s["total"]:
            print("All nodes on target version and Ready. Done.")
            return 0

        if s["ready"] < ready_floor:
            print(
                f"::error::Ready nodes ({s['ready']}) fell below floor "
                f"({ready_floor}) -- rollout is degrading the cluster"
            )
            diagnose_blockers(v1, policy)
            return 3

        if s["on_target"] > last_progress_count:
            last_progress_count = s["on_target"]
            last_progress_time = time.monotonic()

        stalled_min = (time.monotonic() - last_progress_time) / 60
        if stalled_min > args.stall_timeout_minutes:
            # Note: an intentional disruption-budget freeze window (the
            # business-hours schedule in the NodePool) also looks like a
            # stall. If your freeze window exceeds the stall timeout,
            # raise --stall-timeout-minutes or run this job outside the
            # freeze. Deliberate design tension, resolved per-org.
            print(
                f"::error::No node progressed to target in "
                f"{stalled_min:.0f} minutes -- likely PDB or stuck pod"
            )
            diagnose_blockers(v1, policy)
            return 1

        if elapsed > args.max_total_hours * 3600:
            print(f"::error::Rollout exceeded {args.max_total_hours}h budget")
            diagnose_blockers(v1, policy)
            return 2


if __name__ == "__main__":
    sys.exit(main())
