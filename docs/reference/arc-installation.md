# ARCInstallation

Use [ARCInstallation](../../packages/arc-installation/apis/definition.yaml) to manage several namespaces and components together on the cluster running Crossplane. The [complete example](../../packages/arc-installation/examples/installation.yaml.tmpl) uses a new ARC controller, one Docker pool, a registry mirror, a per-node builder and a cache server. It expects existing workers and an authorized cache bucket. It creates no AWS resources.

## Scope and ownership

This cluster-scoped API requires Crossplane 2.5 or later. Restrict it to platform administrators. The [aggregate ClusterRole](../../packages/arc-installation/setup/rbac.yaml) gives Crossplane cluster-wide permissions, including namespace deletion. Review and narrow it to the features in use. Each component also needs its own API and permissions. The [package metadata](../../packages/arc-installation/crossplane.yaml) installs only the composition functions.

| Field under `spec` | Effect |
| --- | --- |
| `namespaces[].mode: Existing` | Leave the namespace and its labels under their current owner. Create only the selected objects inside it. |
| `namespaces[].mode: Managed` | Create a dedicated namespace with `podSecurity` set to `restricted`, `baseline` or `privileged` for enforce, audit and warn. `podSecurityVersion` defaults to `latest`. |
| `namespaces[].createHelmProviderConfig` | Create an `in-cluster` Helm ProviderConfig using InjectedIdentity. Supply Helm RBAC separately. |
| `components[]` | Set `kind`, `namespace`, `name` and the child request's `spec`. Names must be unique within each namespace. Declare the namespace first. |
| `githubApp` | Create one ExternalSecret in a declared namespace. Use the same name in `github.secretRef.name` for a typed pool or `values.githubConfigSecret` for a legacy scale set. |
| `caBundle` | Read a public PEM bundle from the named ConfigMap and key on this cluster. Select recipients with `namespaces[].trustCA`. |
| `opentelemetry` | Prepare ARC for an [existing Collector](arc-telemetry.md) by default. Choose `Managed` to create one or `Disabled` to opt out. |
| `datadog` | Configure controller and listener metrics, optional network access and optional monitors. |

Use an unused name for each managed object. An existing namespace can contain independently managed resources. Leave out every component already reconciled elsewhere. Creating a request with the same name can take ownership or cause repeated conflicts. A managed namespace cannot be switched to existing or removed from the list.

**Deleting the installation can delete every managed namespace and all its contents.** Drain runners, remove dependent workloads and preserve data first. Removing a component also removes its managed resources, including service PVCs with the default Delete policy. Keep shared namespaces, AWS storage and cluster controllers on independent lifecycles.

For new pools, select [ARCRunnerPool](runner-pool.md) as the component kind.
Supply its typed spec without `monitoring`. The installation supplies listener
monitoring settings. Use a separate privileged namespace for trusted Docker.
The complete example uses the legacy scale set API for its shared host builder.

Use [pool defaults](../how-to/share-pool-settings.md) to share settings with
independently owned pools. The installation may own their provider and
optional worker capacity independently of any Helm release.

## Creation and readiness

The [Composition](../../packages/arc-installation/apis/composition.yaml) waits for managed namespaces to become Active. It then creates the selected policies, trust bundles, Helm configurations, ExternalSecret and monitors. It waits for the bootstrap objects, including ExternalSecret readiness, before creating the controller and services. Pools follow when those components report Ready. Monitors contribute to installation readiness independently. A dependency losing readiness leaves already-created children in place.

Use a privileged, dedicated namespace for Docker-in-Docker and host-mounted BuildKit. Limit access to trusted workflows. Listeners run in the controller namespace and have their own security settings.

## Controller pod profile

On an `ARCController` component, set `controllerPod.profile` to `restricted`
alongside the child `spec`. The [complete example](../../packages/arc-installation/examples/installation.yaml.tmpl)
uses the CA bundle distributed to the controller namespace. For an existing
ConfigMap in that namespace, use the following component fields.

```yaml
controllerPod:
  profile: restricted
  caConfigMapRef:
    name: public-roots
```

The profile runs the controller as a non-root user with the runtime's default
seccomp profile. It drops all capabilities, disables privilege escalation and
makes the root filesystem read-only. The composition rejects chart overrides
for `podSecurityContext` and `securityContext` when the profile is selected.

With `trustCA: true`, the profile mounts the distributed `ca-certificates`
ConfigMap and rejects a different reference. Otherwise, `caConfigMapRef`
selects a ConfigMap containing the complete bundle in `ca-certificates.crt`.
Omit the reference to use the image's trust store. When mounting a bundle,
the profile owns `env`, `volumes` and `volumeMounts` in `spec.values`.
Remove those overrides when enabling the mount.

Omit `controllerPod` to keep managing these settings through Helm values.
Standalone `ARCController` requests continue to use their chart values.

## Network access

Adding `network` selects **all pods in that namespace** for ingress and egress isolation. Verify CNI enforcement and existing additive policies before opting in. DNS goes to kube-dns in kube-system over TCP and UDP 53. Adapt the policy for clusters using a different DNS path.

- `publicEgress` defaults to no public access. `HTTPS` allows TCP 443 and `All` allows all ports to IPv4 destinations outside private, shared and link-local ranges.
- `httpsCidrs` adds TCP 443 exceptions. Replace the example addresses with the actual Kubernetes API service and endpoint CIDRs. Include any required private AWS endpoints.
- `eksPodIdentity` allows the EKS Pod Identity Agent on TCP 80 at 169.254.170.23.
- Each `connections[]` entry grants paired TCP egress and ingress from all pods in one declared namespace to selected pods in another. Both must opt into isolation. Use destination pod ports, including 3000 for the cache behind Service port 80. Verify translation behavior with your CNI.

## Credentials and CA bundles

Install External Secrets Operator with the `external-secrets.io/v1` API and authorize the named SecretStore or ClusterSecretStore. Point `githubApp.remoteKey` at a record with properties `github_app_id`, `github_app_installation_id` and `github_app_private_key`. For a store holding only a raw private key, supply the public numeric IDs as strings under `githubApp.identifiers.appId` and `githubApp.identifiers.installationId`. External Secrets renders the three fields in the target Secret. Keep private keys out of requests. Omit `githubApp` to reuse a Secret.

Provide a complete trust bundle, including required public roots, outside the distribution targets. Each recipient gets ConfigMap `ca-certificates` with key `ca-certificates.crt`. The installation sets `caConfigMapName` for selected build and cache services. Use the [controller pod profile](#controller-pod-profile) for the controller and configure listener trust separately. Job images and Docker daemons have their own trust stores. After CA rotation check the mounted file and restart workloads that cache roots.

## Metrics and alerts

### OpenTelemetry

Omit `spec.opentelemetry` to use the default `Existing` mode. The
installation enables ARC metrics and discovery labels. Configure the
[existing Collector](arc-telemetry.md#existing-collector) and its network
access separately. To opt out, set `opentelemetry: {mode: Disabled}`.

For a [dedicated Collector](arc-telemetry.md#managed-collector), supply
both `mode: Managed` and a TLS OTLP gRPC `endpoint` in `host:port` form.
Declare the controller namespace in `spec.namespaces` and grant the
additional [Collector role](../../packages/arc-installation/setup/collector-rbac.yaml).
Review [upgrade behavior](arc-telemetry.md#upgrading) before updating an
existing installation.

### Datadog

Use a Datadog Agent with OpenMetrics Autodiscovery. The installation enables port 8080 on managed ARC controllers, adds checks to manager and listener containers, and tags the checks with `arc_installation:<name>`. A reused controller must already expose metrics and supply its own matching check and tag.

Set `controllerNamespace`, `agentNamespace` and `agentLabels` to match the deployment. An isolated controller namespace gets a scrape ingress rule. Enable `manageAgentEgress` only if the agent pods already have appropriate egress policies. Adding their first egress policy isolates them from all other destinations.

Set `alertMessage` to create two DatadogMonitor resources for failed runners and missing listeners. This requires the Datadog Operator with monitor reconciliation enabled. The listener monitor also reports missing data after 15 minutes. Verify metric ingestion, tag scope and notification routing in Datadog. A monitor ID confirms provisioning only.

### Prometheus Operator

The optional `spec.prometheus` block creates a PodMonitor. Select a Prometheus instance that discovers PodMonitors and PrometheusRules in the controller namespace. For example, merge the following into the installation. Replace selectors with those of the actual scraper.

```yaml
spec:
  prometheus:
    controllerNamespace: arc-systems
    agentNamespace: monitoring
    agentLabels:
      app: prometheus
    labels:
      team: ci
    alerts: true
    pendingRunnerThreshold: 3
```

The installation labels managed controller and listener pods, enables metrics on managed controllers, and selects the installation's pods on port 8080. A shared controller must already expose listener metrics. Set `manageAgentEgress` only when the scraper has existing egress policies. When also using Datadog, set the same controller namespace for both.

With `alerts: true`, the PrometheusRule checks scrape availability, missing listener metrics for each named pool and, for a managed controller, failed runners and pending runners above the threshold. The pending threshold defaults to zero. A zero value for registered runners still counts as a present listener metric. Configure notification delivery in Alertmanager. Verify scrape targets and rule evaluation in Prometheus. Resource creation does not confirm delivery.

Datadog users can set `spec.datadog.pendingRunnerThreshold` alongside `alertMessage` to alert after ten minutes above that threshold.

## Component status and storage safeguards

`status.readyComponents` and `status.totalComponents` count the requested children. Inspect `status.components[]` for each kind, namespace, name, Ready and Synced state. A failed sync makes the child unready even if it still reports an earlier Ready condition. Installation readiness also depends on bootstrap resources. Check a real job to verify registration and access.

Use `mode: Existing` for namespaces containing a [retained or external claim](arc-services.md). A managed namespace would delete those claims on removal. Runner pods mounting a managed BuildKit socket need group 1000. Supply `template.spec.securityContext.supplementalGroups: [1000]` in the runner values. The installation rejects conflicting namespace security levels and unshared socket groups.

The components list must remain populated unless `allowEmptyComponents` is enabled explicitly for [maintenance](../how-to/bootstrap.md#upgrade-or-retire-a-pool).
