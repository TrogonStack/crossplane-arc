# Reuse caches between jobs

Every [pool](../reference/runner-pool.md) accepts the Actions cache. The
BuildKit cache requires a trusted Docker pool. These settings configure
clients only. Without them, a pool keeps the runner image's normal Actions
behavior and job-local Docker storage.

To share the settings, put the same `cache` block under
`ARCInstallation.spec.poolDefaults`. A pool with an `installationRef` that omits
`cache` then uses the shared block, and a restricted pool ignores its BuildKit
entry. To keep the normal behavior for such a pool, omit the block from
`poolDefaults` too.

```yaml
spec:
  cache:
    actions:
      resultsUrl: https://cache.example.org/
    buildkit:
      repositoryPrefix: registry.example.org/ci/build-cache
```

## Redirect Actions results

Choose an approved endpoint that can receive the job's results traffic. Use its
base URL with a trailing slash. An endpoint outside the cluster must use HTTPS,
and the runner image must trust its certificate. The runner image must honor
`CUSTOM_ACTIONS_RESULTS_URL`. Check the image's behavior
before enabling redirection. A stock runner can ignore this variable. A runner
that redirects all results traffic may also send artifacts to the endpoint.

[ARCActionsCache](../reference/arc-services.md#arcregistrymirror-and-arcactionscache)
serves HTTP inside the cluster. Use its Service name, such as
`http://actions-cache.actions-cache.svc:80/`. The job's results token then
crosses the pod network without TLS. Provide HTTPS in front of the service when
your cluster needs TLS between pods. Restrict network access to trusted clients
and verify authentication and isolation between repositories. Save a
unique key in one job and restore it in a fresh runner from the same repository.

## Keep BuildKit layers in a registry

1. Choose a private registry prefix per cluster and trust boundary. The pool
   sets `ARC_BUILDKIT_CACHE_REPOSITORY` to `<prefix>/<namespace>/<pool>`.
   For the [example pool](../../packages/arc/examples/runner-pool-docker.yaml.tmpl)
   this gives `registry.example.org/ci/build-cache/arc-trusted/ci-docker`.
1. Provision that repository if required. Restrict registry access to the
   pool's approved jobs and set retention. Cache tags separate builds within
   one trust boundary. Anyone with write access to the repository can replace
   any of its cache tags. Use separate pools and registry permissions for
   workloads that cannot trust each other's cache entries.
1. Authenticate in the job through your normal registry login. Keep credentials
   out of the pool manifest. Use a job-local builder with registry cache
   support, such as the Docker driver with the containerd image store.
1. Copy [runner-cache.hcl](../../tools/runner-cache.hcl) into the build
   repository under `tools/`. Run Buildx Bake from the directory containing
   the Dockerfile. Set `ARC_CACHE_SCOPE` to distinguish images or platforms
   built in the same repository.

```sh
export ARC_CACHE_SCOPE=app-amd64
docker buildx bake -f tools/runner-cache.hcl --print
docker buildx bake -f tools/runner-cache.hcl --set default.tags=app:test --load
```

Check that the import and export references match. The cache tag uses
`GITHUB_REPOSITORY_ID` and the scope, which defaults to `default`. The first
build can have a cache miss. Repeat it in a fresh job and confirm that BuildKit
imports the cache manifest and reports a cached build step. The builder and
Docker socket stay local to each pod.

The registry exporter uses `mode=max`, which includes intermediate layers.
Use BuildKit secret mounts for sensitive inputs and exclude private files from
the build context. Removing this configuration leaves the registry data under
its own retention policy.
