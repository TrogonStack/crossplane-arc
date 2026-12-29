# ARC metrics and OpenTelemetry

By default, `ARCInstallation` enables metrics on the controller it manages
and labels controller and listener pods for discovery by your existing
Collector. The installation creates no Collector, changes no external
configuration and grants no scrape access by default.

| Setting under `spec` | Who scrapes ARC? |
| --- | --- |
| Omit `opentelemetry`, use `opentelemetry: {}` or set `opentelemetry: {mode: Existing}` | [Your existing Collector](#existing-collector), once you configure it to scrape ARC |
| `opentelemetry: {mode: Managed, endpoint: "collector.example.org:4317"}` | A [dedicated Collector](#managed-collector) created by the installation |
| `opentelemetry: {mode: Disabled}` | The installation skips OpenTelemetry setup. Datadog and Prometheus Operator settings remain independent. |

ARC exposes metrics in Prometheus format at `/metrics` on port 8080. The
OpenTelemetry Collector's Prometheus receiver scrapes the controller and
listeners, then the Collector maps the metrics and exports them over OTLP.
Neither a Prometheus server nor the OpenTelemetry Operator is required.

## Controller namespace

By default, ARC targets can span multiple controller namespaces. Configure
your Collector to discover pods in each one and grant access there.

A managed Collector or installation-managed scrape policies require a
single controller namespace. The installation infers it from the components
in `spec.components[]`.

| Component | Field on the component |
| --- | --- |
| `ARCController` | `namespace` |
| `ARCRunnerPool` | `spec.controllerServiceAccount.namespace` |
| `ARCRunnerScaleSet` | `spec.values.controllerServiceAccount.namespace` |

When a single namespace is required, these values must agree. An explicit
`opentelemetry.controllerNamespace` must match all targets and any enabled
Datadog or Prometheus integration. For `Managed`, declare the inferred
namespace in `spec.namespaces`. Use namespace mode `Existing` for a shared
namespace.

The installation enables metrics on managed controllers and labels managed
controller and listener pods with `arc.trogonstack.github.io/installation`.
For a shared controller, its owner must enable both metrics endpoints and
label the controller pod with the installation name to collect controller
metrics. A standalone `ARCRunnerPool` can set `spec.monitoring.installation`
to label its listener.

A [pool referencing an installation](../how-to/share-pool-settings.md)
inherits its discovery label and optional Datadog check. A standalone pool
can generate the same listener check without embedding JSON.

```yaml
monitoring:
  installation: builds
  datadog: true
```

Confirm that the Agent can reach the listener and that the backend receives
`arc.runners.max` for the actual pool name. Check `cicd.worker.count` by
worker state for typed pools. Missing series do not prove zero activity.

## Existing Collector

Use the default when your infrastructure provides a Collector that can
scrape ARC. Its owner controls the workload, ServiceAccount, Service and
configuration. A shared controller namespace can stay outside
`spec.namespaces` if its owner handles network access.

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

### Scrape access

Check that the Collector can reach the controller and listeners on TCP
8080. The default leaves network policies unchanged, even in an isolated
namespace. If the controller namespace has a `network` block, supply
`agentNamespace` and `agentLabels` together to let the installation grant
scrape ingress to the selected pods.

```yaml
opentelemetry:
  mode: Existing
  agentNamespace: telemetry
  agentLabels:
    app: collector
```

To have the installation manage scraper egress too, set
`manageAgentEgress: true` alongside both selectors. Use this only if the
Collector pods already have egress policies. Their first egress policy
would isolate them from other destinations.

## Managed Collector

The [managed example](../../packages/arc-installation/examples/managed-telemetry.yaml.tmpl)
pairs a controller and restricted pool with a dedicated Collector.
Choose this mode if your gateway accepts OTLP but cannot scrape ARC.
Creating a Collector requires both `mode: Managed` and `endpoint` under
`ARCInstallation.spec.opentelemetry`. An endpoint alone is invalid.

```yaml
opentelemetry:
  mode: Managed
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

## Upgrading

Review older requests before upgrading the installation package.

- If you omitted `spec.opentelemetry`, reconciliation now enables metrics
  and discovery labels. Check which workloads can reach port 8080. To
  opt out, set `opentelemetry: {mode: Disabled}`.
- If you supplied only an OTLP endpoint, add `mode: Managed` alongside
  `endpoint` before upgrading to keep your dedicated Collector.
- Existing scraper selectors without an explicit mode continue to use
  `Existing`.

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
| Job startup time | `arc.job.startup.duration` | `s` histogram |
| Controller runner counts | `arc.controller.ephemeral_runner.pending`, `.running`, `.failed`, `.outdated` | `{worker}` |
| Running listeners | `arc.controller.listener.running` | `{listener}` |

Only idle and busy runners contribute to the standard worker count. ARC does
not report offline workers here. Registered runners overlap both states.
Jobs can represent individual tasks within one workflow run, so they stay in
the custom `arc.*` namespace. Worker attributes include `arc.installation.name`,
`arc.scale_set.name` and `k8s.namespace.name` when available. Review job-name
cardinality before enabling collection for workflows with dynamic job names.

## Job startup time

`gha_job_startup_duration_seconds` measures from the moment GitHub assigns a
job to the pool until a runner takes it. It covers starting a node, pulling
images and starting the pod.

**It leaves out the wait while a pool is full.** GitHub assigns a pool no more
jobs than `capacity.max`, and the clock starts at the assignment. For the same
reason, assigned minus running jobs stays at zero for jobs that wait behind a
full pool. To see that wait, compare running jobs with the runner limit. A pool
that stays at its limit needs a higher `capacity.max`. GitHub's own job times
are the only source for the full wait.

An `ARCRunnerPool` exports this histogram without job labels, with limits at
10, 30, 60, 120, 300, 600 and 1800 seconds. That is ten series per pool. ARC's
default is 48 series for every job name. An `ARCRunnerScaleSet` keeps ARC's
default unless its `listenerMetrics` value says otherwise.

ARC puts no pool name on any job metric. The Collector examples copy it from
the runner gauges in the same scrape. The Datadog check adds it as the `name`
tag.

## Runner version

GitHub refuses a runner whose version is too old. ARC then deletes that runner
and stops the pool's listener until the runner settings change. Do not alert on
`gha_controller_outdated_ephemeral_runners`. It returns to zero as soon as ARC
deletes the runner, while the pool stays stopped.

Alert on the missing listener instead.

- With Prometheus, [`ARCListenerMissing`](arc-installation.md#prometheus-operator)
  covers every pool under `components`.
- With Datadog, alert when `arc.runners.max` stops reporting for a pool's
  `name`. The installation's own listener monitor fires only when no listener
  runs at all.

## Datadog compatibility

The optional `spec.datadog` path uses native OpenMetrics Autodiscovery.
It projects the worker metric name and state tags as Datadog gauges.
The Agent attaches tags per check instance. Each listener uses one instance
for ARC metrics and one per worker state, with separate scrapes. An
`ARCRunnerPool` reports startup time as `arc.jobs.startup_duration.count`,
`.sum` and `.bucket`. Divide the sum by the count for the average. Filter
`.bucket` by its `upper_bound` tag for the share of jobs that started in time.
Existing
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
