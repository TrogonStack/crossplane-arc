# Deploy runner pools with Crossplane

Start with the row that describes the target cluster. Each resource has its own lifecycle. Create a resource only for a component you want Crossplane to own.

| Starting point | Resources to create in order |
| --- | --- |
| Existing Kubernetes cluster with ARC and suitable workers | `ARCRunnerPool` |
| Existing Kubernetes cluster with suitable workers | `ARCController`, `ARCRunnerPool` |
| Existing EKS with ARC and Karpenter, needs CI workers | `EKSARCCapacity`, `ARCRunnerPool` |
| Existing EKS with Karpenter, needs ARC and CI workers | `EKSARCCapacity`, `ARCController`, `ARCRunnerPool` |
| New private EKS with dedicated CI workers | `EKSARCCluster` on a management cluster, target bootstrap, then the preceding EKS steps |

## Manage a complete installation on an existing cluster

Use [one ARCInstallation request](../../packages/arc-installation/examples/installation.yaml.tmpl) to group the controller, services and runner pools. Keep the cluster, worker capacity and AWS cache storage independent so they can outlive pools. Skip the individual controller and pool steps below for components in this request.

1. [Install the Crossplane ARC package](install-package.md) once or select individual APIs as described below. Review the [installation permissions and ownership rules](../reference/arc-installation.md). Configure the Helm provider's service account before creating any releases.
1. Reuse Karpenter or install [EKSKarpenterController](../reference/docker-and-karpenter.md#karpenter-controller-on-eks) with [existing or managed IAM access and interruption handling](../reference/eks-karpenter-infrastructure.md). Add [dedicated capacity](#add-dedicated-eks-workers-when-needed) only if needed. The example expects workers labeled and tainted for `workload=ci`.
1. For a new cache bucket, pre-create the cache namespace through the platform, select `mode: Existing` for it and provision [EKSARCActionsCache](../reference/eks-arc-cache.md). Wait for storage and the Pod Identity association before starting the cache. For existing storage, match the bucket, region, service account name and namespace to the current association.
1. Edit the installation example. Choose namespace ownership, API and endpoint CIDRs, a public CA source, a secret store reference, the GitHub URL and an unused runner label. Set the storage class for each PVC. Remove optional blocks for integrations you do not use, including their associated mounts, network rules and runner settings.
1. Sync only the selected requests. Verify the managed namespaces, Secret readiness, service deployments, ARC controller, listener and pool. Run a [Docker job](install-arc.md#verify-docker-on-a-runner), check mirror access, repeat a BuildKit build on one node, and save and restore a cache across two jobs. Check the ARC metrics and monitor status in Datadog.

For a shared controller, omit its component and reference its service account in each pool. To reuse an existing builder, mirror or cache server, omit its component and retain the corresponding connection settings. For a pool alone, use [ARCRunnerPool](../../packages/arc/examples/runner-pool.yaml.tmpl) directly.

## Prepare the target

For a new cluster, follow the [EKS requirements](../reference/eks-arc.md) and [EKS package guide](build-and-render-eks-arc.md). Wait for `EKSARCCluster` to become Ready. Bootstrap Crossplane v2 on the target through its private endpoint. If using dedicated Karpenter workers, install Karpenter with its AWS permissions and authorize the worker IAM role to join the cluster. [Karpenter getting started](https://karpenter.sh/docs/getting-started/)

For an existing cluster, start with Crossplane v2 on that cluster. The examples use a Helm provider that acts on the cluster where it runs.

## Install the selected APIs

The [bundle](install-package.md) installs all portable ARC APIs. Skip the individual ARC packages below when using it. For local source, [render the required bootstrap manifests](bootstrap.md) from the requests.

Install the [arc package](../../packages/arc/crossplane.yaml) for controllers and runner pools. Add [eks-arc-capacity](../../packages/eks-arc-capacity/crossplane.yaml) only to manage Karpenter resources.

To use local source without a registry, install the provider and function versions in each package's `crossplane.yaml` as Crossplane packages. Reuse compatible installations. Wait for the dependencies to become Healthy. Sync the selected `definition.yaml` and `composition.yaml` pairs from each package's `apis/` directory. Review the [API reference](../reference/configurations.md) and separately grant the permissions in the selected packages' `setup/rbac.yaml` files where present. The files named `crossplane.yaml` contain build metadata.

To build distributable artifacts instead, run these commands from the repository root. Install each published artifact through a Crossplane `Configuration` with its OCI reference in `spec.package`.

```sh
for package in arc arc-installation arc-services eks-arc-capacity eks-arc-cache eks-karpenter eks-karpenter-infrastructure
do
  crossplane xpkg build --package-root "packages/$package" \
    --ignore 'render/*.yaml,setup/*.yaml' --package-file "$package.xpkg"
done
```

## Configure Helm access

Create the runner namespace and, when installing a controller, the controller namespace. In each namespace where you create an ARC resource, provide a namespaced Helm `ProviderConfig`. For example, use the following for the runner pool and change the namespace to `arc-systems` for a new controller.

```yaml
apiVersion: helm.m.crossplane.io/v1beta1
kind: ProviderConfig
metadata:
  name: in-cluster
  namespace: arc-runners
spec:
  credentials:
    source: InjectedIdentity
```

Use [namespace-scoped provider access](../reference/runner-pool-rbac.md) for a typed pool. For other releases, grant the Helm provider service account the [permissions for the selected chart](../reference/configurations.md#helm-access). A provider running on a management cluster with `InjectedIdentity` would install the chart on that management cluster.

## Add dedicated EKS workers when needed

1. Confirm the target has the Karpenter v1 APIs. Grant Crossplane [capacity permissions](../../packages/eks-arc-capacity/setup/rbac.yaml) through its RBAC manager.
1. Copy the [capacity example](../../packages/eks-arc-capacity/examples/capacity.yaml.tmpl). Choose an unused name and supply the node identity, AMI, subnet and security group selectors for your EKS cluster. Review the instance requirements and CPU and memory limits.
1. Sync it on the target cluster and wait for both Karpenter resources to report Ready. Karpenter launches instances when matching pods need capacity.

## Install or reuse the controller

For an existing controller, confirm it watches the runner namespace and matches the scale-set chart version. Record its service account name and namespace.

For a new controller, sync the [controller example](../../packages/arc/examples/controller.yaml.tmpl). Check the `ARCController` and its Helm `Release` for readiness, then verify the controller Deployment is available and the ARC CRDs are established. Keep the controller and listener on workers that are available when the runner pool is idle.

## Register the pool

1. Have your secret manager deliver the [GitHub App Secret](install-arc.md) to the runner namespace.
1. Copy the [restricted pool example](../../packages/arc/examples/runner-pool.yaml.tmpl). Set the controller and GitHub references, approved image digest and capacity ceiling. The resource name becomes the scale set name.
1. Enforce restricted Pod Security in the runner namespace. For jobs that need Docker, use the [trusted Docker example](../../packages/arc/examples/runner-pool-docker.yaml.tmpl) in a separate privileged namespace. Check [worker, group and image requirements](../reference/runner-pool.md) before enabling it.
1. Validate your manifest with `kubectl apply --dry-run=server --validate=strict`. Sync the pool and verify the Release is Ready and Synced. Check that the AutoscalingRunnerSet and listener are running.
1. Route a representative job to the new pool. Check token mounts, network isolation and resource usage. Run the [Docker smoke workflow](install-arc.md#verify-docker-on-a-runner) only on a trusted Docker pool.

Existing [ARCRunnerScaleSet](../../packages/arc/examples/runner-scale-set.yaml.tmpl) requests remain supported for deployments that need raw Helm settings.

For a pool another reconciler already manages, use a [separate canary pool](migrate-arc.md) or arrange an explicit release handoff. A second owner can upgrade or uninstall the same release.

## Check the examples locally

From the repository root, use the Crossplane CLI 2.5.1, Docker, Helm, Kustomize, Python 3.11+ and PyYAML. The tests fetch public charts and images and render the resources locally. To include Prometheus alert behavior, export `PROMTOOL` with the absolute path to the promtool executable.

```sh
python3 -m unittest discover -s tests -v
```
