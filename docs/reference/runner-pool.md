# Runner pool profiles

Use [ARCRunnerPool](../../packages/arc/apis/runner-pool/definition.yaml) for new pools.
The [composition](../../packages/arc/apis/runner-pool/composition.yaml) sends an
explicit pod template to the pinned ARC chart. Each pool owns a namespaced
Helm Release with the same name. No post-renderer or patch ConfigMap is involved.

| Setting | [Restricted](../../packages/arc/examples/runner-pool.yaml.tmpl) | [Trusted Docker](../../packages/arc/examples/runner-pool-docker.yaml.tmpl) |
| --- | --- | --- |
| `runner.profile` | `restricted` by default | Explicit `trusted-dind` |
| Job containers and Docker actions | Unavailable | Per-pod Docker daemon on Kubernetes 1.29+ |
| GitHub scope | Repository, or organization with a named group | Organization with a dedicated non-default group |
| Worker placement | Standard scheduling or dedicated | Dedicated label and matching taint required |
| Pod Security admission | Enforce `restricted` | Separate privileged namespace |
| Node setup | None | The [`arc-docker` runtime](#prepare-the-nodes), unless `docker.mode` is `privileged` |

## Required inputs

For shared settings, [reference an installation](../how-to/share-pool-settings.md).
For a standalone pool with explicit settings, use the fields below.

- Supply a namespaced `providerConfigRef.name` and the ARC controller's
  `controllerServiceAccount.name` and `.namespace`. Keep the controller outside
  the runner namespace. Review [provider permissions](runner-pool-rbac.md).
- Use a GitHub.com organization or repository HTTPS URL in `github.url`.
  Reference the existing GitHub App Secret in the runner namespace by
  `github.secretRef.name`. For organization pools set `github.runnerGroup`.
  Restrict the group to approved repositories and workflows in GitHub.
- Set `capacity.max` explicitly. `capacity.min` defaults to zero. Set both to
  zero to stop accepting new jobs while running jobs finish.
- Supply `runner.image` with a SHA-256 digest. The image must provide
  `/home/runner/run.sh`, writable runner directories and a non-root user.
  `runner.uid` defaults to 1001. Choose a UID matching the image.

The profile, provider, controller and GitHub references are immutable. Rotate
credentials in the referenced Secret. Use a new pool for a change in trust
or ownership. A digest identifies content. Approve its source before use.

## Isolation and resource limits

The runner has no automatically mounted Kubernetes token, privilege escalation,
Linux capabilities or host mounts. It runs with RuntimeDefault seccomp.
Bake tools into the image if a workflow previously relied on sudo. The
listener keeps its ARC service account for scaling and uses a read-only root
filesystem. The controller supplies its image. Pin that image when installing
or upgrading a [controller](../../packages/arc/examples/controller.yaml.tmpl).

Choose `runner.size` and `docker.size` independently. Both default to `small`.
Each entry gives CPU, memory and ephemeral storage per container.

| Size or container | Requests | Limits |
| --- | --- | --- |
| small | 500m, 1Gi, 1Gi | 2, 4Gi, 10Gi |
| medium | 1, 2Gi, 2Gi | 4, 8Gi, 20Gi |
| large | 2, 4Gi, 4Gi | 8, 16Gi, 40Gi |
| Docker initialization | 100m, 64Mi, 128Mi | 1, 512Mi, 1Gi |
| Listener | 50m, 64Mi, 32Mi | 1, 512Mi, 256Mi |

For custom budgets, replace `size` with `resources` on either container.
Supply both requests and limits for CPU, memory and ephemeral storage.
Each request must be at most its corresponding limit. Use positive integer
strings for CPU cores or append `m` for millicores. For memory and ephemeral
storage, use positive integers with `Ki`, `Mi`, `Gi` or `Ti` units.

This fragment uses a runner preset and a larger disk budget for Docker.

```yaml
runner:
  profile: trusted-dind
  size: medium
docker:
  resources:
    requests: {cpu: 1500m, memory: 4Gi, ephemeral-storage: 4Gi}
    limits: {cpu: "4", memory: 10Gi, ephemeral-storage: 60Gi}
```

Size the node for both containers. Their requests and limits apply
independently, so the CPU limits in this example add up to eight cores.

Set `scheduling.dedicated.key` and `.value` to select a worker label and
tolerate its matching `NoSchedule` taint. Provision and verify the taint,
worker isolation, namespace quotas and network policies separately.
Restrict writes to platform operators. The API cannot verify the GitHub
group policy, node isolation or image contents.

## Ephemeral tool storage

Set `spec.runner.toolStorage: ephemeral` to move tool data off the runner
container's writable layer. Both profiles support this setting on standalone
pools and pools that reference an installation. Omit it to keep the image's
defaults.

Only the runner mounts the disk-backed `emptyDir` at `/home/runner/arc-tools`.
It stays separate from the workspace shared with Docker. The runner receives
these fixed paths.

| Variable | Directory |
| --- | --- |
| `XDG_CACHE_HOME` | `/home/runner/arc-tools/cache` |
| `XDG_DATA_HOME` | `/home/runner/arc-tools/share` |
| `CARGO_HOME` | `/home/runner/arc-tools/cargo` |
| `RUSTUP_HOME` | `/home/runner/arc-tools/rustup` |

The volume starts empty and disappears with the pod. Its `sizeLimit` matches
the runner's `ephemeral-storage` limit. It adds no disk reservation. Budget
for tool data, work files, logs and writable layers together. Node disk
pressure can cause eviction before the volume reaches its limit.

Tools must honor these variables. Images with preinstalled toolchains or
configuration in the original home directories may need a setup step to
restore them. The pool leaves `PATH` unchanged. Use the resolved tool paths
in [cache steps](../how-to/runner-cache.md).

Keep child processes isolated by passing only the directory variables their
tools need. For example, if a child inherits `PATH` but drops `XDG_DATA_HOME`,
it may still run `node` while mise can no longer find the pinned installation.
Pass `XDG_DATA_HOME` to the child and run `mise which node` in both the runner
and the child. Verify that both paths point to the same binary.

## Karpenter capacity type

Set `spec.runner.karpenterCapacityType` to `spot`, `on-demand` or `reserved`
to require that capacity type for a pool. For example, use this fragment
for jobs that can tolerate Spot interruptions.

```yaml
spec:
  runner:
    karpenterCapacityType: spot
```

The runner pod selects `karpenter.sh/capacity-type` alongside any dedicated
worker label. Both standalone and installation-backed pools keep their
existing taints and tolerations. Listeners and controllers are unaffected.
Omit the field to let the NodePool choose among its allowed types.

The [capacity example](../../packages/eks-arc-capacity/examples/capacity.yaml.tmpl)
allows only `on-demand`. Check that a matching NodePool permits the requested
type. On AWS, `reserved` requires compatible capacity reservations or
Capacity Blocks. The selector makes no purchase. A pod stays pending if
matching capacity is unavailable. To allow fallback, omit the field and
configure the allowed types on the NodePool.

## Karpenter disruption

A job cannot resume on another node, so runner pods carry
`karpenter.sh/do-not-disrupt: "true"` by default. Karpenter then waits for the
job before it consolidates or replaces the node. The listener and controller
carry no annotation. The annotation cannot prevent Spot interruptions, node
expiration or forced termination.

An idle runner kept by `capacity.min` also holds its node. Set
`spec.runner.karpenterDoNotDisrupt: false` on a pool with idle runners when
lower node cost matters more than an occasional failed job.

## Docker and registry trust

The trusted profile requires a digest-pinned `docker.image` compatible with
the Docker daemon entrypoint. The runner controls the daemon through the
pod-local Unix socket, so every job on this pool has the daemon's power.
[`docker.mode`](#docker-mode) sets how much of that power reaches the node.
Never route untrusted pull requests here. Use a job-local BuildKit builder
through Docker. Neither profile mounts a shared host builder socket.

The `trusted-dind` runner and Docker daemon mount the same disk-backed
`emptyDir` at `/home/runner/_work`. Docker resolves bind sources in the
daemon's filesystem. For steps running directly on the runner, create
temporary bind sources under that shared path, for example with
`mktemp -d "$RUNNER_TEMP/build.XXXXXX"` when `RUNNER_TEMP` is inside it.
The runner's `/tmp` and optional tool storage are private to the runner.

The trusted runner receives its CPU limit in cores as `RUNNER_JOB_CPUS`.
Whole-core limits use the Kubernetes Downward API. For limits expressed in
millicores, the composition converts `1500m` to `"1.500"` to avoid rounding up.
A compatible runner image can use this value as the default for Docker
`--cpus`. Docker itself ignores the variable.

Container limits cover the declared processes. Verify how the node runtime
accounts for nested containers before relying on those limits for builds.
Where a runtime requires dynamic cgroup placement, supply an approved daemon
image that handles it in its entrypoint. The API accepts no command or flag
overrides.

Without a mirror, Docker pulls directly. A pool with an `installationRef` that
omits `docker.mirror` uses the mirror in `poolDefaults`, if there is one. The
pool can replace that mirror but cannot turn it off.

The mirror uses HTTPS by default. Omit the port for the scheme's standard port
and the CA reference for a publicly trusted certificate. For a private CA, mount
only the public `ca.crt` key from a ConfigMap in the runner namespace. The
example assumes an existing TLS endpoint.

```yaml
mirror:
  host: mirror.example.org
  port: 5443
  caConfigMapRef:
    name: mirror-ca
```

Set `scheme: HTTP` for a Service in the same cluster, such as
[ARCRegistryMirror](arc-services.md#arcregistrymirror-and-arcactionscache).
Its host must be `<service>.<namespace>.svc`, with or without
`.cluster.local`. Image layers then cross the pod network without TLS. Docker
verifies the digest of each layer, but a tag has no digest to check, so
restrict who can answer on that Service. Use HTTPS for any other host.

```yaml
mirror:
  scheme: HTTP
  host: registry-mirror.registry-mirror.svc
  port: 5000
```

Docker pulls from Docker Hub when the mirror does not answer. A job then
passes without the mirror, so check the mirror's logs for its requests.

For a custom listener trust store, `listener.caConfigMapRef.name` selects a
ConfigMap with a complete public CA bundle in `ca-certificates.crt` in the
listener namespace. Do not put keys or credentials in either ConfigMap.

`scheduling.dedicated` places runner pods only. A listener starts on any node
without a taint. In a cluster where every node has one, name the taint that
the listener accepts, or it stays `Pending` and the pool takes no job.

```yaml
listener:
  tolerations:
    - key: CriticalAddonsOnly
      operator: Exists
```

## Docker mode

By default, a Docker pool has no privileges on the node. The whole pod runs in a
Linux user namespace, so root in the pod, in the Docker daemon and in every
container of the job is an ordinary user on the node. Jobs keep
`docker run --privileged`, Buildx, service containers and memory limits.

Set `docker.mode: privileged` only for nodes that you cannot
[prepare](#prepare-the-nodes).

| A job tries to | `unprivileged` (default) | `privileged` |
| --- | --- | --- |
| Read the node's disk through a device | Blocked | Allowed |
| Change a kernel setting of the node | Blocked | Allowed |
| Read the node's kernel log | Blocked | Allowed |

**The default is still not a boundary for untrusted code.** Jobs share the
node's kernel, so a kernel flaw can still give a job the node. The dedicated
runner group and workers stay required.

This is not Docker's own rootless mode. The daemon still runs as root inside the
pod, so it needs no extra network or storage driver.

### Prepare the nodes

The nodes need Kubernetes 1.33 or later, containerd 2.1 or later and Linux 6.3
or later. Docker must also create cgroups for its containers, which containerd
refuses by default. Add a runtime that allows it, instead of changing the
default for every pod on the node.

```toml
[plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.arc-docker]
runtime_type = "io.containerd.runc.v2"
cgroup_writable = true

[plugins.'io.containerd.cri.v1.runtime'.containerd.runtimes.arc-docker.options]
SystemdCgroup = true
```

If the node's own `runc` runtime sets `base_runtime_spec`, copy that line too. On
Amazon Linux 2023 for EKS it is
`base_runtime_spec = "/etc/containerd/base-runtime-spec.json"`, and the text goes
in `spec.containerd.config` of the `NodeConfig` in the node's user data.

Then create the RuntimeClass. The pool always uses the name `arc-docker`.

```yaml
apiVersion: node.k8s.io/v1
kind: RuntimeClass
metadata:
  name: arc-docker
handler: arc-docker
```

Without the RuntimeClass, the cluster rejects the runner pods. On a node without
the runtime, a pod stays in `ContainerCreating` and its events name the missing
runtime.

### Upgrade an existing pool

A pool from an older release is privileged and has no `docker.mode`. It keeps
running as it is, but it reports `Synced=False` and takes no other change until
you choose a mode.

1. Set `docker.mode: privileged` on each pool, together with the upgrade.
1. Prepare the nodes and create the RuntimeClass.
1. Set one pool to `unprivileged` and run its real jobs. Then move the others and
   remove the field.

### What `unprivileged` changes in the pod

- No container of the pod is privileged. The daemon container gets all
  capabilities, which count only inside the pod, and its own cgroup tree. The
  containers of a job then count toward the daemon's resource limits.
- The daemon starts through `dockerd-entrypoint.sh` from the image. A custom
  image's own entrypoint does not run.
- `docker run --privileged`, and so a Buildx `docker-container` builder, needs an
  image with [one more file](#privileged-containers-in-a-job).
- The Kubernetes namespace still needs the `privileged` Pod Security level.

### Privileged containers in a job

Docker gives `docker run --privileged` a writable `/sys`. The kernel refuses that
in an unprivileged pod and allows a read-only one, so a job on the stock `docker`
image fails with `error mounting "sysfs"`. Put this script in the pool's Docker
image as `/usr/local/sbin/runc`, which comes before the image's own `runc`:

```sh
#!/bin/sh
for arg; do
  if [ "$previous" = --bundle ]; then
    sed -i 's#"type":"sysfs","source":"sysfs","options":\[#&"ro",#' "$arg/config.json"
  fi
  previous=$arg
done
exec /usr/local/bin/runc "$@"
```

Jobs that never start a privileged container need no change to the image. Jobs
that write to `/sys` need `docker.mode: privileged`.

## Integration and compatibility

Under `ARCInstallation`, use `kind: ARCRunnerPool` with the same component
spec. The installation manages listener monitoring. A standalone pool can
supply `monitoring.installation` for the listener label. Add
`monitoring.datadog: true` to generate the native OpenMetrics check.
Omit `listenerAnnotations` when using automatic discovery. Enable listener metrics
on the controller when scraping. By default, the installation labels
listeners for discovery by an [existing Collector](arc-telemetry.md#existing-collector).
Set `opentelemetry: {mode: Disabled}` to opt out of OpenTelemetry.
Reserve `monitoring.listenerAnnotations` for the
installation's generated discovery check. Limit writes to trusted operators
because the monitoring agent interprets that check.

Existing `ARCRunnerScaleSet` requests keep their chart values and patches.
The typed API omits raw Helm values, arbitrary sidecars, host paths and
post-render patches. Use strict field validation to catch unsupported fields
before Kubernetes can prune them. See the [migration guide](../how-to/migrate-arc.md).
