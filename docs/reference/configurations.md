# Crossplane configurations

All resources use `arc.trogonstack.github.io/v1alpha1`. Each row describes what one request manages. [Deployment guide](../how-to/deploy-with-crossplane.md)

| Package | API | Scope | Composed resources |
| --- | --- | --- | --- |
| `arc-installation` | [ARCInstallation](arc-installation.md) | Cluster | [Namespaces, policies, trust, ExternalSecret, monitors and selected components](../../packages/arc-installation/apis/composition.yaml) |
| `arc-services` | [ARCBuildKit](arc-services.md#arcbuildkit) | Namespaced | [Per-node builder and configuration](../../packages/arc-services/apis/buildkit/composition.yaml) |
| `arc-services` | [ARCRegistryMirror](arc-services.md) | Namespaced | [Docker Hub mirror and storage](../../packages/arc-services/apis/registry-mirror/composition.yaml) |
| `arc-services` | [ARCActionsCache](arc-services.md) | Namespaced | [Cache server, identity and storage](../../packages/arc-services/apis/actions-cache/composition.yaml) |
| `eks-arc-cache` | [EKSARCActionsCache](eks-arc-cache.md) | Namespaced | [S3, KMS, IAM and optional Pod Identity association](../../packages/eks-arc-cache/apis/composition.yaml) |
| `eks-karpenter-infrastructure` | [EKSKarpenterInfrastructure](eks-karpenter-infrastructure.md) | Namespaced | [Controller and worker IAM, EKS access, Pod Identity, SQS and EventBridge](../../packages/eks-karpenter-infrastructure/apis/composition.yaml) |
| `eks-karpenter` | [EKSKarpenterController](docker-and-karpenter.md) | Namespaced | [Karpenter Helm release and initial CRDs](../../packages/eks-karpenter/apis/composition.yaml) |
| `arc` | [ARCController](../../packages/arc/apis/controller/definition.yaml) | Namespaced | [Helm release for the controller](../../packages/arc/apis/controller/composition.yaml) |
| `arc` | [ARCRunnerPool](runner-pool.md) | Namespaced | [Helm release with a typed runner profile](../../packages/arc/apis/runner-pool/composition.yaml) |
| `arc` | [ARCRunnerScaleSet](../../packages/arc/apis/runner-scale-set/definition.yaml) | Namespaced | [Helm release and optional Docker patch for one pool](../../packages/arc/apis/runner-scale-set/composition.yaml) |
| `eks-arc-capacity` | [EKSARCCapacity](../../packages/eks-arc-capacity/apis/definition.yaml) | Cluster | [EC2NodeClass and NodePool](../../packages/eks-arc-capacity/apis/composition.yaml) |
| `eks-arc` | [EKSARCCluster](eks-arc.md) | Namespaced | [EKS cluster, access entry and policy, system node group and Pod Identity Agent](../../packages/eks-arc/apis/composition.yaml) |

## ARC releases

ARC releases use the request name and namespace as the Helm release name and target namespace. `spec.providerConfigRef.name` selects a Helm `ProviderConfig` in the request namespace. Namespaces must exist. The charts are pinned by digest at version 0.15.1.

- `ARCController` accepts optional chart overrides under `spec.values`. Helm installs missing ARC CRDs on initial install. See [controller upgrades](docker-and-karpenter.md#managing-controller-crd-upgrades) and [Helm failure recovery](docker-and-karpenter.md#helm-failure-recovery). [Helm CRD lifecycle](https://helm.sh/docs/chart_best_practices/custom_resource_definitions/)
- [ARCRunnerPool](runner-pool.md) defaults to restricted execution. Docker requires explicit opt-in, a dedicated runner group and dedicated workers.
- `ARCRunnerScaleSet` requires `spec.values.githubConfigUrl`, a Secret name in `githubConfigSecret`, `controllerServiceAccount.name` and `.namespace`, `runnerScaleSetName`, `minRunners` and `maxRunners`. The pool name must match the request name and fit in 45 characters. Limits satisfy `0 <= minRunners <= maxRunners`. Additional chart values pass through to Helm.
- [`ARCRunnerScaleSet.spec.docker`](docker-and-karpenter.md) manages daemon overrides for the Docker sidecar.
- `ARCRunnerScaleSet.spec.patchesFrom` optionally lists `configMapKeyRef` entries with `name` and `key`. Each key contains a Kustomize `patches` list. The provider reads the ConfigMap in the release namespace on the Crossplane cluster. [Provider patch format](https://github.com/crossplane-contrib/provider-helm/blob/v1.5.0/examples/namespaced/sample/release-with-patch.yaml)

## Helm access

The provider needs access to Helm storage Secrets in each target namespace. Kubernetes also checks that an installer can grant the permissions in chart-managed roles and bindings. Review the rendered chart for the selected values.

- For new pools, use the [namespace grant for ARCRunnerPool](runner-pool-rbac.md).
- The runner chart in Docker mode manages a ServiceAccount, Role, RoleBinding and AutoscalingRunnerSet in the runner namespace. The installer needs the permissions granted by that Role, including access to pods, Secrets, service accounts and namespaced RBAC. Allow reads of any patch ConfigMaps.
- The controller chart also manages a Deployment, cluster-wide RBAC and ARC CRDs. Restrict who can submit controller requests and configure the Helm provider. [Provider configuration](https://github.com/crossplane-contrib/provider-helm/tree/v1.5.0)

## EKS worker capacity

`EKSARCCapacity` manages native Karpenter resources on the cluster hosting the request. Both objects use `metadata.name`. The optional [ClusterRole](../../packages/eks-arc-capacity/setup/rbac.yaml) aggregates into Crossplane's permissions when its RBAC manager is enabled. With custom RBAC, grant equivalent access.

| Field under `spec` | Meaning |
| --- | --- |
| `workload` | Value for the `workload` label and matching `NoSchedule` taint. Defaults to `ci`. |
| `nodeClass` | EC2NodeClass spec with AMI, subnet and security group selectors and either `role` or `instanceProfile`. |
| `nodePool.requirements` | Karpenter instance requirements for runner nodes. |
| `nodePool.limits` | Aggregate CPU and memory limits as Kubernetes quantity strings. |
| `nodePool.expireAfter` | Optional maximum node lifetime. |
| `nodePool.disruption` | Optional disruption policy. Defaults to consolidation after five minutes empty. |

Before adding capacity, use the existing Karpenter controller and AWS access or provision [Karpenter infrastructure](eks-karpenter-infrastructure.md) and the [controller](docker-and-karpenter.md#karpenter-controller-on-eks). Karpenter validates the selectors and instance requirements against its installed version. Deleting the capacity request can drain and terminate workers. Drain jobs and retire dependent runner pools before removing capacity or their shared controller.
