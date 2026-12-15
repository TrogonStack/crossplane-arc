# ARC metrics and OpenTelemetry

New `ARCInstallation` requests that include a controller or runner pool
require `spec.opentelemetry`. The default mode is `Managed`. Give it the
OTLP endpoint of your gateway or backend, or choose a different mode.

| Setting under `spec` | Who scrapes ARC? |
| --- | --- |
| `opentelemetry: {endpoint: "collector.example.org:4317"}` | A dedicated Collector created by the installation |
| `opentelemetry: {mode: Existing}` | A Collector you configure and operate |
| `opentelemetry: {mode: Disabled}` | No OpenTelemetry scraper from this installation |

To opt out, set `mode: Disabled` as the only field in the block. Datadog
and Prometheus Operator settings are independent.

Service-only and empty installations can omit the block. Supply it when
adding the first controller or pool. An older installation that already
has a controller or pool and no block can keep the block absent on
updates. It continues without OpenTelemetry. When recreating it, add the
block explicitly.

ARC exposes metrics in Prometheus format at `/metrics` on port 8080. The
OpenTelemetry Collector's Prometheus receiver scrapes the controller and
listeners, then the Collector maps the metrics and exports them over OTLP.
Neither a Prometheus server nor the OpenTelemetry Operator is required.

## Controller namespace

With collection enabled, the installation infers the controller namespace
from the components in `spec.components[]`.

| Component | Field on the component |
| --- | --- |
| `ARCController` | `namespace` |
| `ARCRunnerPool` | `spec.controllerServiceAccount.namespace` |
| `ARCRunnerScaleSet` | `spec.values.controllerServiceAccount.namespace` |

The values must agree with one another and any explicit
`opentelemetry.controllerNamespace`. Use the same controller namespace for
all enabled integrations. For `Managed`, declare the inferred namespace in
`spec.namespaces`. Use namespace mode `Existing` for a shared namespace.

The installation enables metrics on managed controllers and labels managed
controller and listener pods with `arc.trogonstack.github.io/installation`.
For a shared controller, its owner must enable both metrics endpoints and
label the controller pod with the installation name to collect controller
metrics. A standalone `ARCRunnerPool` can set `spec.monitoring.installation`
to label its listener.

## Managed Collector

The [managed example](../../packages/arc-installation/examples/managed-telemetry.yaml.tmpl)
pairs a controller and restricted pool with a dedicated Collector.
To send metrics to a gateway without changing its scrape configuration,
set `endpoint` under `ARCInstallation.spec.opentelemetry`. You can also
set `mode: Managed` explicitly.

```yaml
opentelemetry:
  endpoint: collector.example.org:4317
```

The installation creates a single-replica Collector Contrib Deployment,
a ServiceAccount with token automount disabled, a ConfigMap and a headless
Service in the controller namespace. Reserve the name
`<installation>-arc-otel` for each of these resources. The image is pinned
by digest. The headless Service selects pods by the installation label.
Reserve that label for ARC targets in this namespace.

The Collector discovers targets through IPv4 DNS A records without
Kubernetes API access. It refreshes DNS and scrapes every 30 seconds.
Override `clusterDomain` for DNS suffixes other than `cluster.local`.
Use `Existing` with pod discovery on IPv6-only clusters.

The exporter uses OTLP gRPC over TLS. Supply `endpoint` as `host:port`
using a lowercase hostname that matches the server certificate. For a
private CA, set `caConfigMapRef.name` to a ConfigMap in the controller
namespace containing only the public CA bundle in `ca.crt`. The Collector
mounts it at `/etc/arc-ca/ca.crt`. Restart the Deployment after CA rotation.
For destinations requiring client authentication, keep credentials on
the gateway or configure the exporter in your existing Collector.

With [namespace isolation](arc-installation.md#network-access), the
installation permits DNS and scrape traffic. Allow export traffic separately.
For TCP 443, add the destination CIDRs to the controller namespace's
`network.httpsCidrs`. For an in-cluster gateway on port 4317, use
`spec.connections` if both namespaces opt into isolation, or supply your own
NetworkPolicies. Both built-in options grant access from all pods in the
namespace. For Collector-only egress, omit broad grants for the destination
and use a policy selecting `arc.trogonstack.github.io/collector: <installation>`.
Kubernetes combines all applicable grants. Check ingress at the gateway too.

Installation readiness includes the Collector rollout. A configuration
change replaces the single replica and can interrupt scraping briefly.
Check the destination separately to verify delivery.

## Existing Collector

Use this mode when your Collector will scrape ARC directly. The installation
leaves its workload, ServiceAccount, Service and configuration under their
existing owner. A shared controller namespace can stay outside
`spec.namespaces` if its owner handles network access. When the installation
manages neither scrape ingress nor scraper egress, this is enough under
`ARCInstallation.spec`.

```yaml
opentelemetry:
  mode: Existing
```

If the controller namespace has a `network` block or you specify
`manageAgentEgress`, supply both `agentNamespace` and `agentLabels` to
identify the scraper pods.

```yaml
opentelemetry:
  mode: Existing
  agentNamespace: telemetry
  agentLabels:
    app: collector
```

Legacy requests with both selectors and no `mode` still use `Existing`.
The installation permits scrape ingress in an isolated controller
namespace. Set `manageAgentEgress: true` only if the Collector pods already
have egress policies. Their first egress policy would isolate them from
other destinations.

Merge the [ARC pipeline](../../packages/arc-installation/examples/otel-collector.yaml.tmpl)
into Collector Contrib and grant its ServiceAccount read-only pod discovery
in the controller namespace. The example uses the `otlp_grpc` exporter.
If your Collector uses another exporter, point the metrics pipeline to it
and configure authentication there.
The example reads these environment variables.

| Variable | Value |
| --- | --- |
| `ARC_CONTROLLER_NAMESPACE` | Namespace containing the controller and listeners |
| `ARC_INSTALLATION` | The installation's `metadata.name` |
| `ARC_OTLP_ENDPOINT` | TLS-enabled OTLP gRPC destination in `host:port` form |

## Changing modes

[Generated permissions](../how-to/bootstrap.md#render-the-platform-inputs)
include the [additional Collector role](../../packages/arc-installation/setup/collector-rbac.yaml)
only for `Managed`. When installing RBAC manually, review that role before
enabling the mode. It grants Crossplane cluster-wide access to Deployments,
Services and ServiceAccounts. Keep those permissions until Crossplane
finishes removing the resources when you leave that mode.

Keep one scraper per target. Shard discovery if multiple existing replicas
scrape ARC. Before switching to `Managed`, disable the ARC scrape pipeline
on the existing Collector. Keep its OTLP receiver running if it serves as
the gateway. To switch back, apply `Existing`, wait for the managed
Deployment to disappear, then re-enable the external scrape pipeline.
Disabling OpenTelemetry also removes the managed Collector. Remove any
external ARC scrape configuration through its owner.

## Metric contract

The [OpenTelemetry CI/CD conventions](https://opentelemetry.io/docs/specs/semconv/cicd/cicd-metrics/#metric-cicdworkercount)
define `cicd.worker.count` as an UpDownCounter. OTLP carries it as a cumulative,
non-monotonic integer Sum with unit `{worker}` and required attribute
`cicd.worker.state`. The convention is a release candidate.

| ARC measurement | OTLP metric | State or unit |
| --- | --- | --- |
| `gha_idle_runners` | `cicd.worker.count` | `available` |
| `gha_busy_runners` | `cicd.worker.count` | `busy` |
| Registered and desired runners | `arc.runner.registered`, `arc.runner.desired` | `{worker}` |
| Maximum runners | `arc.runner.limit` | `{worker}` gauge |
| Assigned and running jobs | `arc.job.assigned`, `arc.job.running` | `{job}` |
| Started and completed jobs | `arc.job.starts`, `arc.job.completions` | `{job}` monotonic counters |
| Controller runner counts | `arc.controller.ephemeral_runner.pending`, `.running`, `.failed`, `.outdated` | `{worker}` |
| Running listeners | `arc.controller.listener.running` | `{listener}` |

Only idle and busy runners contribute to the standard worker count. ARC does
not report offline workers here. Registered runners overlap both states.
Jobs can represent individual tasks within one workflow run, so they stay in
the custom `arc.*` namespace. Worker attributes include `arc.installation.name`,
`arc.scale_set.name` and `k8s.namespace.name` when available. Review job-name
cardinality before enabling collection for workflows with dynamic job names.

## Datadog compatibility

The optional `spec.datadog` path uses native OpenMetrics Autodiscovery.
It projects the worker metric name and state tags as Datadog gauges.
The Agent attaches tags per check instance. Each listener uses one instance
for ARC metrics and one per worker state, with separate scrapes. Existing
`ARCRunnerScaleSet` listeners retain the `arc.runners.idle` and
`arc.runners.busy` aliases. The controller monitors retain their existing
queries. Avoid sending both the OTLP and native worker series to the same
destination. The [Prometheus Operator rules](arc-installation.md#prometheus-operator)
continue to use the original ARC metric names.

## Local verification

With Collector Contrib installed, set `OTELCOL` to its executable path and
run the [local tests](../how-to/deploy-with-crossplane.md#check-the-examples-locally).
The loopback tests check both modes against a synthetic scrape, including
OTLP data types, units and state attributes. Separately verify pod discovery,
network policy and backend ingestion on the target cluster.
