# Bootstrap ARC from source on an existing cluster

Use [the manifest renderer](../../tools/bootstrap.py) to prepare GitOps inputs for a cluster running Crossplane 2.5 or later. It writes YAML to standard output. It has no cluster client and never pushes a package. Use Python 3.11+, PyYAML and Helm with OCI support. Chart rendering needs access to the public registries.

For clusters using the [bundle Configuration](install-package.md), use the package guide to render only the necessary permissions and configuration. The package manager owns dependencies and APIs.

## Choose ownership

Start with one of these requests and edit a local copy.

- [Controller and restricted pool with a dedicated Collector](../../packages/arc-installation/examples/managed-telemetry.yaml.tmpl) creates a controller, pool and dedicated Collector in existing namespaces. Supply the OTLP endpoint, GitHub repository and Secret reference. Verify the controller name, service account and pool name are unused.
- [Restricted runner pool](../../packages/arc/examples/runner-pool.yaml.tmpl) uses a shared controller and a dedicated runner namespace. Start here for new pools.
- [Shared controller](../../packages/arc-installation/examples/shared-controller.yaml.tmpl) adds one pool with a distinct name and a maximum of one runner. The namespace, controller, Secret and worker capacity already exist.
- [Complete installation](../../packages/arc-installation/examples/installation.yaml.tmpl) creates dedicated namespaces, a controller and services. Replace the example network ranges, certificate source, storage, GitHub settings and monitoring inputs. Remove integrations you do not use. [Installation reference](../reference/arc-installation.md)

Use a distinct owner for each resource. Inventory Helm releases, cluster APIs, service accounts, namespaces, PVCs and AWS identifiers before choosing names. An existing Helm release can be modified or removed by a second reconciler.

The shared controller example uses the default [existing Collector](../reference/arc-telemetry.md#existing-collector)
mode. Have the controller owner enable listener metrics. Configure your
Collector to scrape ARC and allow access on TCP 8080. The installation
leaves network access unchanged unless you supply scraper selectors.

If you need a [dedicated Collector](../reference/arc-telemetry.md#managed-collector),
set `mode: Managed` and `endpoint` under `spec.opentelemetry`. For the shared
controller example, also add `{name: arc-systems, mode: Existing}` to
`spec.namespaces`. The complete example uses Datadog and explicitly opts
out with `opentelemetry: {mode: Disabled}`. Remove its `datadog` block if
you plan to send the same metrics to Datadog over OTLP.

## Render the platform inputs

Run from the repository root. The example writes only to a new local directory. Substitute your edited request path. Each phase accepts multiple request files and multi-document YAML.

```sh
request=packages/arc/examples/runner-pool.yaml.tmpl
mkdir arc-bootstrap
for phase in dependencies apis crds configs access
do
  python3 tools/bootstrap.py "$phase" "$request" > "arc-bootstrap/$phase.yaml" || exit 1
done
```

Keep the platform inputs under a single administrative owner. Include the union of requests sharing the same platform when generating permissions. Store the reviewed output separately from the individual workload requests. Keep platform resources and CRDs out of automatic pruning. Keep a stable copy of the full platform inputs during upgrades. Removing components from those inputs can revoke the permissions needed to handle finalizers.

| Phase | Contents and when to sync |
| --- | --- |
| `dependencies` | Pinned providers and functions with a named Helm service account. Reuse compatible existing packages. Wait for Healthy and verify the service account identity. |
| `apis` | Crossplane RBAC, selected XRDs and Compositions. With custom RBAC grant the equivalent permissions. Wait for the APIs to become established. |
| `crds` | Pinned upstream CRDs for selected controllers with `skipCRDs: true`. Leave empty output out of sync. For existing external CRD owners, use this output for comparison only. Follow the [controller upgrade procedure](../reference/docker-and-karpenter.md#managing-controller-crd-upgrades) before replacing schemas. |
| `configs` | Namespaced `in-cluster` Helm ProviderConfigs using InjectedIdentity, excluding those created by the installation. Omit those already owned elsewhere. Supply any custom ProviderConfig, AWS identity and credentials through your platform. |
| `access` | Permissions for the provider service account based on the pinned charts, including their roles, Helm storage and patch references. Review the bindings before granting them. |

When reusing packages, pass `--reuse` for each existing package object name in the dependencies phase. For example, use `--reuse crossplane-contrib-provider-helm`. This also suppresses its runtime configuration. Use `--helm-account` and `--system-namespace` in the access phase to target the actual Helm provider service account. When creating a provider with a custom account, pass the same account to both phases. Use `--owner` for a stable permission set name when combining inputs.

The access phase supports local InjectedIdentity and the chart resources in the examples. Controller installations need cluster-wide rights. Karpenter can manage nodes and evict pods. Use a dedicated provider identity and restrict permission to create Helm releases. The renderer rejects unsupported object kinds and wildcard role grants. Review permissions for custom chart hooks, post-render patches and alternate provider identities separately. Platform-specific scheduling, CA mounts and egress rules for the provider and functions remain part of the platform configuration.

For [typed pools](../reference/runner-pool.md), the access phase emits the [reviewed namespace rules](../reference/runner-pool-rbac.md) for the pinned chart. It grants no patch ConfigMap access.

## Sync the workloads

1. For existing namespaces, install the selected configs and access grants before the requests. For managed namespaces, submit the installation after the APIs are ready, wait for the namespaces to become Active, then sync the namespaced grants. The Helm provider can report permission errors until the bindings arrive. Do not wait for the whole installation before granting access.
1. For new EKS workers, prepare the Karpenter namespace and AWS provider. Include the [infrastructure](../../packages/eks-karpenter-infrastructure/examples/infrastructure.yaml.tmpl), [controller](../../packages/eks-karpenter/examples/controller.yaml.tmpl) and [capacity](../../packages/eks-arc-capacity/examples/capacity.yaml.tmpl) requests in the corresponding platform renders. Sync infrastructure first. Match the service account, queue, cluster and node role across the requests. Wait for the controller and CRDs before creating capacity. Reuse any of these layers independently.
1. For new cache storage, use [EKSARCActionsCache](../reference/eks-arc-cache.md) and verify the identity association before starting the cache server. Use separate renders per target cluster when AWS requests live on a management cluster.
1. Sync the edited installation. Check `status.components`, then verify the listener, a real job and the [selected services](../reference/arc-services.md). Inspect [Helm recovery status](../reference/docker-and-karpenter.md#helm-failure-recovery) if a child stalls.

If you use OpenTelemetry, verify that the Collector discovers the
listener. Run a job long enough to span a scrape interval and check
`cicd.worker.count` in the destination for the expected installation and
scale set. Confirm that the busy count rises and returns to zero on an
otherwise idle pool. Check for duplicate series after changing scrapers.

## Upgrade or retire a pool

Pause job routing and wait for running jobs to finish. Remove pools before their controller. To keep namespaces, policies and other bootstrap resources when removing the last component, set `allowEmptyComponents: true` with `components: []`. This removes **all** component requests. Keep any services that should survive in the list instead. Reconcile and check cleanup before changing CRDs or retiring the provider. Keep the permissions and APIs in place until finalizers have completed.
