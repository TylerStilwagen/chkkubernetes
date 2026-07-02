# eks-upgrade-automation

End-to-end automated EKS upgrades where Terraform is the single source
of truth. Total human effort per upgrade: read one email, review one PR
containing a one-line diff (plus a bot commit), click merge.

## The flow

```
version-watch.yml (weekly cron)
  └─ new stable hop past soak window?
       └─ opens PR: cluster_version "1.31" → "1.32"  + sends notice email   [HUMAN TOUCHPOINT 1: reads email]
            │
upgrade-plan.yml (on PR)
  ├─ resolve_addon_versions.py → commits addon_versions.auto.tfvars.json to same PR
  ├─ pluto detect-files against manifests repo @ target version
  ├─ kubent/popeye live-cluster scan (--fail-on-critical blocks merge)
  └─ terraform plan posted as PR comment
            │
            └─ engineer reviews & merges                                     [HUMAN TOUCHPOINT 2: merge]
                 │
upgrade-apply.yml (on merge to main)
  ├─ Velero backup (gate: must complete)
  ├─ terraform apply → control plane upgrade + pinned addon updates
  ├─ Karpenter drift detection replaces nodes automatically
  │    └─ watch_node_rollout.py supervises with circuit breaker
  ├─ smoke_tests.py + sonobuoy quick conformance
  └─ notify (Slack/SES): success summary or failure page
```

## Key design decisions

**Pinned addon versions committed to git, not `most_recent = true`.**
The resolver writes `addon_versions.auto.tfvars.json` and the bot
commits it to the upgrade PR. Reviewers see the exact addon deltas in
the plan; two applies from the same commit produce the same cluster.
A Terraform precondition refuses to apply if the pinned versions were
resolved for a different k8s version than `cluster_version` — catching
rebases that drop the bot commit.

**Karpenter AMI alias (`al2023@latest`), not pinned AMI IDs.** The
control plane bump itself is the node-upgrade trigger: nodes drift, and
Karpenter replaces them. Blast radius is controlled by NodePool
disruption budgets (max 10% concurrent, business-hours freeze window)
rather than by pipeline logic. If a bad AMI ever burns you, switch to
pinned aliases + an AMI-bump bot; nothing else changes.

**Single-hop enforcement.** The plan workflow rejects PRs jumping more
than one minor version. The version-watch bot only ever proposes one
hop, so a badly-behind cluster gets upgraded via a sequence of PRs, each
with its own preflight — matching the earlier analysis that each hop
needs its own compatibility check.

**The circuit breaker doesn't fix, it diagnoses.**
`watch_node_rollout.py` detects stalls (usually a zero-allowance PDB)
and health regressions, prints the blocking PDBs/pods, and pages. It
never force-evicts or deletes PDBs — auto-overriding safety protections
defeats their purpose.

## Files

| Path | Role |
|---|---|
| `.github/workflows/version-watch.yml` | Weekly hop proposal + notice email |
| `.github/workflows/upgrade-plan.yml` | PR-time addon resolution + preflight + plan |
| `.github/workflows/upgrade-apply.yml` | Merge-time backup/apply/rollout/validate |
| `scripts/resolve_addon_versions.py` | AWS-recommended addon versions → tfvars |
| `terraform/main.tf` | EKS module; `cluster_version` is the human edit |
| `terraform/karpenter.tf` | NodePool/EC2NodeClass with drift + budgets |
| `validation/watch_node_rollout.py` | Rollout supervisor / circuit breaker |
| `validation/smoke_tests.py` + `smoke_config.yaml` | Post-upgrade validation |

## Setup checklist

1. Two AWS IAM roles via GitHub OIDC: a read/plan role
   (`AWS_PLAN_ROLE_ARN`: eks:Describe*, terraform state read) and an
   apply role (`AWS_APPLY_ROLE_ARN`: full upgrade perms). Never one role
   for both — PRs from branches shouldn't be able to mutate the cluster.
2. Secrets: the two role ARNs, `SLACK_WEBHOOK_URL`,
   `MANIFESTS_READ_TOKEN` (read-only PAT/app token for the manifests repo).
3. Branch protection on `main` requiring the `preflight` and `plan`
   checks — this is what makes "merge = informed approval" real.
4. Adjust `smoke_config.yaml` to your actual critical workloads and
   public endpoints before trusting the validate stage.
5. The `environment: production` gate in upgrade-apply.yml adds a manual
   approval on apply. Keep it until the pipeline has succeeded on
   staging several times; remove it when you're ready for true
   two-touchpoint automation.
6. Velero must already be installed and configured with a backup
   location; the pipeline gates on backup completion but doesn't
   install Velero.

## What still needs a human (unchanged from the earlier analysis)

- Control plane upgrades are irreversible — validation failure pages a
  human; there is no automated rollback of step "apply".
- Stateful operators with CRD schema changes need per-operator runbooks
  before their managing cluster is hopped.
- The business-hours disruption freeze can look like a "stall" to the
  supervisor if the timing overlaps — tune `--stall-timeout-minutes`
  against your freeze window.
