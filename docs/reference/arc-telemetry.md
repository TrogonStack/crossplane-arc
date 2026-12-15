# ARC metrics and OpenTelemetry

OpenTelemetry is off by default. Omit `spec.opentelemetry` from
`ARCInstallation` or set `opentelemetry: {mode: Disabled}` to create no
OpenTelemetry resources. Datadog and Prometheus Operator settings are
independent.

ARC exposes metrics in Prometheus format at `/metrics` on port 8080. The
OpenTelemetry Collector's Prometheus receiver scrapes the controller and
listeners, then the Collector maps the metrics and exports them over OTLP.
Neither a Prometheus server nor the OpenTelemetry Operator is required.

| Who scrapes ARC? | Mode | What to supply |
| --- | --- | --- |
| A dedicated Collector created by the installation | `Managed` | The OTLP endpoint of an existing gateway or backend |
| A Collector you already run | `Existing` | Its namespace and pod labels, plus a scrape pipeline in your Collector configuration |

Both modes require a `controllerNamespace` declared in `spec.namespaces`.
Use only the fields for the selected mode. With `Disabled`, remove all
other fields from `spec.opentelemetry`. Use the same controller namespace
for all enabled integrations.

The installation enables metrics on managed controllers and labels managed
controller and listener pods with `arc.trogonstack.github.io/installation`.
For a shared controller, its owner must enable both metrics endpoints and
label the controller pod with the installation name to collect controller
metrics. A standalone `ARCRunnerPool` can set `spec.monitoring.installation`
to label its listener.

## Managed Collector

Use this mode to send ARC metrics to an existing OTLP gateway without
changing the gateway's scrape configuration. Add the following under
`ARCInstallation.spec` and replace the endpoint with your destination.

```yaml
opentelemetry:
  mode: Managed
  controllerNamespace: arc-systems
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

Use this mode when your Collector will scrape ARC directly. Add the
following under `ARCInstallation.spec`, matching the Collector's pod labels.

```yaml
opentelemetry:
  mode: Existing
  controllerNamespace: arc-systems
  agentNamespace: telemetry
  agentLabels:
    app: collector
```

An existing block without `mode` keeps this behavior. The installation
leaves the Collector workload, ServiceAccount, Service and configuration
under their existing owner. It permits scrape ingress in an isolated
controller namespace. Set `manageAgentEgress: true` only if the Collector
pods already have egress policies. Their first egress policy would isolate
them from other destinations.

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
