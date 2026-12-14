# Deploy runner pools with Crossplane

Start with the row that describes the target cluster. Each resource has its own lifecycle. Create a resource only for a component you want Crossplane to own.

| Starting point | Resources to create in order |
| --- | --- |
| Existing Kubernetes cluster with ARC and suitable workers | `ARCRunnerScaleSet` |
| Existing Kubernetes cluster with suitable workers | `ARCController`, `ARCRunnerScaleSet` |
| Existing EKS with ARC and Karpenter, needs CI workers | `EKSARCCapacity`, `ARCRunnerScaleSet` |
| Existing EKS with Karpenter, needs ARC and CI workers | `EKSARCCapacity`, `ARCController`, `ARCRunnerScaleSet` |
| New private EKS with dedicated CI workers | `EKSARCCluster` on a management cluster, target bootstrap, then the preceding EKS steps |

## Prepare the target

For a new cluster, follow the [EKS requirements](../reference/eks-arc.md) and [EKS package guide](build-and-render-eks-arc.md). Wait for `EKSARCCluster` to become Ready. Bootstrap Crossplane v2 on the target through its private endpoint. If using dedicated Karpenter workers, install Karpenter with its AWS permissions and authorize the worker IAM role to join the cluster. [Karpenter getting started](https://karpenter.sh/docs/getting-started/)

For an existing cluster, start with Crossplane v2 on that cluster. The examples use a Helm provider that acts on the cluster where it runs.

## Install the selected APIs

Install the [arc package](../../packages/arc/crossplane.yaml) for controllers and runner pools. Add [eks-arc-capacity](../../packages/eks-arc-capacity/crossplane.yaml) only to manage Karpenter resources.

To use local source without a registry, install the provider and function versions in each package's `crossplane.yaml` as Crossplane packages. Reuse compatible installations. Wait for the dependencies to become Healthy. Sync the selected `definition.yaml` and `composition.yaml` pairs from the [API reference](../reference/configurations.md). The files named `crossplane.yaml` contain build metadata.

To build distributable artifacts instead, run these commands from the repository root. Install each published artifact through a Crossplane `Configuration` with its OCI reference in `spec.package`.

```sh
crossplane xpkg build --package-root packages/arc \
  --ignore 'render/*.yaml' --package-file arc.xpkg
crossplane xpkg build --package-root packages/eks-arc-capacity \
  --ignore 'render/*.yaml,setup/*.yaml' --package-file eks-arc-capacity.xpkg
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

Grant the Helm provider service account the [permissions for the selected chart](../reference/configurations.md#helm-access). A provider running on a management cluster with `InjectedIdentity` would install the chart on that management cluster.

## Add dedicated EKS workers when needed

1. Confirm the target has the Karpenter v1 APIs. Grant Crossplane [capacity permissions](../../packages/eks-arc-capacity/setup/rbac.yaml) through its RBAC manager.
1. Copy the [capacity example](../../packages/eks-arc-capacity/examples/capacity.yaml.tmpl). Choose an unused name and supply the node identity, AMI, subnet and security group selectors for your EKS cluster. Review the instance requirements and CPU and memory limits.
1. Sync it on the target cluster and wait for both Karpenter resources to report Ready. Karpenter launches instances when matching pods need capacity.

## Install or reuse the controller

For an existing controller, confirm it watches the runner namespace and matches the scale-set chart version. Record its service account name and namespace.

For a new controller, sync the [controller example](../../packages/arc/examples/controller.yaml.tmpl). Check the `ARCController` and its Helm `Release` for readiness, then verify the controller Deployment is available and the ARC CRDs are established. Keep the controller and listener on workers that are available when the runner pool is idle.

## Register the pool

1. Have your secret manager deliver the [GitHub App Secret](install-arc.md) to the runner namespace.
1. Copy the [runner example](../../packages/arc/examples/runner-scale-set.yaml.tmpl). Set the GitHub URL, Secret name, controller service account, runner limits and a unique scale-set name. Use the same name in `metadata.name` and `spec.values.runnerScaleSetName`.
1. Match `template.spec.nodeSelector` and `tolerations` to your workers. The example targets `workload=ci`. Remove the placement block for unrestricted scheduling or replace it with your cluster's placement policy. Docker-in-Docker requires privileged pod admission and trusted jobs.
1. Sync the runner request. Verify the Helm release, the `AutoscalingRunnerSet` and its listener. Run the [Docker smoke workflow](install-arc.md#verify-docker-on-a-runner) against the new runner label.

For a pool another reconciler already manages, use a [separate canary pool](migrate-arc.md) or arrange an explicit release handoff. A second owner can upgrade or uninstall the same release.

## Check the examples locally

From the repository root, use the Crossplane CLI 2.5.1, Docker, Helm, Python 3 and PyYAML. The tests fetch public charts and images and render the resources locally.

```sh
python3 tests/test_compositions.py -v
```
