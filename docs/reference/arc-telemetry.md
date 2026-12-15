# ARC metrics and OpenTelemetry

Monitoring is opt-in. ARC exposes Prometheus metrics. The
[Collector configuration](../../packages/arc-installation/examples/otel-collector.yaml.tmpl)
converts them to OTLP. Use this path when you need OpenTelemetry instrument
semantics, including when sending OTLP to Datadog.

## Installation and discovery

For a managed installation, configure the existing Collector's namespace and
pod labels. For example, add this block under `ARCInstallation.spec`:

```yaml
opentelemetry:
  controllerNamespace: arc-systems
  agentNamespace: telemetry
  agentLabels:
    app: collector
```

The installation configures managed controllers to expose metrics on port
8080, labels controller and listener pods, and permits scrape traffic in
isolated controller namespaces. Set `manageAgentEgress: true` only when
the Collector already has an egress policy. Reused controllers must enable
the metrics endpoint themselves. A standalone `ARCRunnerPool` can set
`spec.monitoring.installation` to label the listener.

The installation does not install a Collector. Merge the example into one
Collector Contrib deployment. Give its service account read-only pod
discovery in the controller namespace. Set `ARC_CONTROLLER_NAMESPACE` to that
namespace, `ARC_INSTALLATION` to the installation name and `ARC_OTLP_ENDPOINT`
to a TLS-enabled OTLP gRPC destination in `host:port` form. Supply authentication
through the deployment's existing exporter configuration. Use a single scraper
per target or shard discovery across replicas.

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
The loopback test checks the exported OTLP data types, units and state
attributes against a synthetic scrape. Separately verify pod discovery,
network policy and backend ingestion on the target cluster.
