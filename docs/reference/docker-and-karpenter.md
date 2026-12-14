# Docker daemon settings and Karpenter installation

## Docker-in-Docker

[ARCRunnerScaleSet](../../packages/arc/apis/runner-scale-set/definition.yaml) accepts optional `spec.docker` settings when `spec.values.containerMode.type` is `dind`. The [Docker example](../../packages/arc/examples/runner-docker.yaml.tmpl) targets the native sidecar layout in ARC 0.15.1 on Kubernetes 1.29 and later. The generated patch checks the container name before changing it. A different chart layout fails the patch.

| Field under `spec.docker` | Effect |
| --- | --- |
| `image` | Required daemon image pinned by SHA-256 digest. |
| `args` | Additional daemon arguments appended to the chart's arguments. Supply one item per flag, for example `--registry-mirror=https://mirror.example.org`. |
| `command` | Optional entry point as a list of strings. For custom initialization, supply the executable in the pinned image. |
| `resources.requests`, `resources.limits` | Kubernetes quantities written as strings, including CPU, memory and ephemeral storage. |

The [Composition](../../packages/arc/apis/runner-scale-set/composition.yaml) manages a ConfigMap named `<scale-set-name>-docker` in the runner request namespace. The Helm provider reads its `patch.yaml` before applying any additional `spec.patchesFrom` entries in order. Omitting `spec.docker` leaves the chart and any user-supplied patch references in control of Docker settings.

Crossplane needs ConfigMap access through the [aggregate role](../../packages/arc/setup/rbac.yaml) or equivalent namespace permissions. The provider's service account needs `get` on each referenced ConfigMap in the Crossplane cluster. The ConfigMap contains non-sensitive settings. Runner credentials continue to come from the referenced GitHub Secret. Docker-in-Docker requires privileged admission and trusted jobs.

## Karpenter controller on EKS

The optional [eks-karpenter package](../../packages/eks-karpenter/crossplane.yaml) defines the namespaced [EKSKarpenterController](../../packages/eks-karpenter/apis/definition.yaml) API. Its [Composition](../../packages/eks-karpenter/apis/composition.yaml) installs the upstream Karpenter 1.14.1 chart by digest, including missing CRDs on initial installation. Helm skips upgrades to CRDs in the chart's `crds/` directory. Review [Karpenter upgrades](https://karpenter.sh/docs/upgrading/upgrade-guide/) before changing the version.

Use one controller installation per cluster. For clusters already running Karpenter, proceed directly to [EKS worker capacity](configurations.md#eks-worker-capacity). The controller can serve multiple node pools.

### Target and identity

The [controller example](../../packages/eks-karpenter/examples/controller.yaml.tmpl) uses a pre-existing `karpenter` namespace and the interruption queue from [the infrastructure example](../../packages/eks-karpenter-infrastructure/examples/infrastructure.yaml.tmpl). Omit `settings.interruptionQueue` if no queue is configured. Its name and namespace select the Helm release identity. The upstream deployment defaults to two replicas on separate hosts outside Karpenter capacity. Reserve suitable system nodes before installing the chart.

| Field | Meaning |
| --- | --- |
| `spec.providerConfigRef.name` | Helm ProviderConfig in the request namespace. Its credentials select the target cluster. |
| `spec.values.settings.clusterName` | Required, immutable EKS name matching the Helm target. |
| `spec.values.serviceAccount.name` | Dedicated controller service account. Set `create: false` to reference an existing account. |
| `spec.values.settings.interruptionQueue` | Existing SQS queue name with interruption event routing and controller access, when enabled. |
| `spec.values.settings.isolatedVPC` | Set for an isolated VPC with the required private service endpoints. |

Other chart values pass through to Helm. Reuse existing IAM and cluster access or provision them with [EKSKarpenterInfrastructure](eks-karpenter-infrastructure.md). Match the controller role and EKS Pod Identity association to the controller namespace and service account. With an existing IAM role for service accounts, use the chart's `serviceAccount.annotations` for the role and configure its trust policy. Authorize the worker node identity to join the EKS cluster separately. [Karpenter IAM and cluster prerequisites](https://karpenter.sh/docs/getting-started/getting-started-with-karpenter/)

The [Karpenter infrastructure package](eks-karpenter-infrastructure.md) can provision the controller identity, worker access and interruption queue independently.

### Kubernetes permissions and readiness

The Helm provider needs Helm Secret access, chart workload permissions, CRD and cluster RBAC management, and permission to grant the rights in the upstream roles. The chart also creates DNS RBAC in `kube-system`. Limit controller requests to platform administrators. Review the exact chart with `helm template --include-crds` for the selected values.

Wait for the Helm Release to report Ready and the Karpenter CRDs to be established before submitting `EKSARCCapacity`. Confirm that a test workload triggers a node launch to verify the AWS identity and node join path. Retire dependent node pools before removing their controller.

## Managing controller CRD upgrades

`ARCController` and `EKSKarpenterController` default to `spec.skipCRDs: false`. Helm installs absent CRDs at first install. It leaves existing schemas unchanged on upgrades. Runner releases always skip CRD installation.

For a platform that owns its cluster APIs separately, set `spec.skipCRDs: true` on the controllers. For an `ARCController` inside `ARCInstallation`, set it in that component's `spec`. Keep existing external CRD owners when possible. Use the following procedure for APIs managed by your deployment pipeline.

Before updating the controllers, render the CRDs from the **target** release of this repository. Run these commands from the repository root with Helm 4, Python 3 and PyYAML. Select only the controllers you operate.

```sh
python3 tools/render_crds.py arc > arc-crds.candidate.yaml
python3 tools/render_crds.py karpenter > karpenter-crds.candidate.yaml
```

The [renderer](../../tools/render_crds.py) reads each controller Composition's OCI digest. It rejects unexpected, duplicate or missing CRDs. Check its exit status and review the candidate output against the current schemas, storage versions and conversion requirements before replacing a deployment bundle.

### ARC upgrades

[GitHub's ARC upgrade procedure](https://docs.github.com/en/actions/tutorials/use-actions-runner-controller/deploy-runner-scale-sets#upgrading-arc) requires an ordered uninstall and reinstall. Schedule an interruption or move jobs to another installation first.

1. Drain jobs and remove all affected runner scale sets through their current owners. Wait for ARC to clean up dependent resources while the controller is still running.
1. Remove the controller through its owner. Preserve managed namespaces and service data. Keep reconcilers from recreating the old releases during this window.
1. When the `actions.github.com` schemas change, GitHub directs operators to remove the old CRDs. **Deleting a CRD deletes every custom resource of that type across the cluster.** Confirm that all consumers have been removed and get explicit approval before that destructive step. The renderer never deletes anything.
1. Sync the reviewed target CRDs, verify establishment, reinstall the controller and then restore the pools. Confirm a test job before resuming normal routing.

### Karpenter upgrades

Follow the version-specific [Karpenter upgrade guide](https://karpenter.sh/docs/upgrading/upgrade-guide/). Check controller compatibility with old and new versions. The bundle includes the shared `capacitybuffers.autoscaling.x-k8s.io` API. Coordinate updates with its owner. Sync the reviewed schemas before updating the controller, then check that a workload can trigger a node launch.

### Schema ownership and readiness

Sync CRDs to the target cluster as a separate, non-pruning stage using Kubernetes server-side apply. Large ARC schemas can exceed the client-side apply annotation limit. Resolve field ownership conflicts with the current owner. Wait for every selected CRD to have `Established=True` and `NamesAccepted=True`. Verify that served versions match the new controllers. The deployment pipeline must enforce this ordering.

Keep the schema stage separate from Helm rollback. A controller rollback requires compatible served API versions. Review persisted objects and storage migrations before reverting any CRD schema. Retain the CRDs when retiring a release unless an approved migration requires removal.

## Helm failure recovery

All three release APIs accept `spec.helm`. The following example uses the defaults. Place these settings alongside `providerConfigRef` and `values` in the child request, including when configuring a component in `ARCInstallation`.

```yaml
spec:
  helm:
    rollbackLimit: 3
    waitTimeout: 5m
    maxHistory: 20
```

| Field | Behavior |
| --- | --- |
| `rollbackLimit` | Maximum provider recovery attempts for an eligible failure. Set to zero for manual recovery. |
| `waitTimeout` | Helm wait timeout for the operation. Use a positive whole number with a single suffix, such as `90s`, `10m` or `1h`. |
| `maxHistory` | Retain at least two revisions, or use zero for unlimited history. |

[Helm provider v1.5.0](https://github.com/crossplane-contrib/provider-helm/blob/v1.5.0/pkg/controller/namespaced/release/release.go) recovers a failed release that matches desired configuration, or a pending install or upgrade. For revision one it uninstalls the failed release before retrying. For later revisions it rolls back to the previous revision. Crossplane continues reconciling the requested configuration. A deployed release matching the desired state resets the failure count.

Inspect the namespaced `Release` fields `status.atProvider.state`, `status.atProvider.revision`, `status.failed` and `status.conditions`. If recovery stops, correct the underlying error and restore a compatible desired configuration. For a pending operation at its limit, review Helm history and raise the limit above the recorded failure count to allow another recovery attempt. Reverting chart pins requires a compatible Composition revision. Chart fetch, RBAC and input errors before a Helm revision is created follow normal reconciliation retries. The rollback limit only bounds Helm recovery attempts.
