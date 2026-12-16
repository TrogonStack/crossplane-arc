# Move jobs from an existing ARC scale set

Keep the existing pool serving jobs while you register a canary with a
different name. An `ARCRunnerPool` owns the Helm release named by
`metadata.name`. Reusing a live name can give two reconcilers control of the
same release.

1. Choose a [profile](../reference/runner-pool.md). Check the installed controller version and the namespaces it watches. Reuse the controller only if its permissions and image match the new pool's requirements.
1. Inventory the existing patches and chart overrides. Move image pins, resource sizes, worker placement and TLS settings into typed fields. Replace shared host sockets with job-local builders. Keep any job that depends on unsupported settings on the original pool until it passes a canary.
1. [Register the new pool](deploy-with-crossplane.md#register-the-pool). Grant the provider access in its namespace. Leave the original grants in place.
1. Run a representative job against the canary label. Verify the runner has no Kubernetes token mount, can reach required endpoints and cannot reach unrelated private services. For trusted Docker, also check registry trust, nested container accounting and build cache isolation.
1. Change workflow routing in batches. To roll back, route jobs back to the original label and drain the canary by setting both capacity bounds to zero.
1. After the new pool is stable and the original has no queued or running jobs, retire the original through its owner. Wait for Helm cleanup before removing unused provider grants or patch ConfigMaps. Retain grants used by other releases.

Use `EKSARCCluster` to provision a new cluster. An infrastructure ownership transfer for an existing cluster starts with read-only discovery and a separate adoption plan. [Crossplane resource import](https://docs.crossplane.io/latest/guides/import-existing-resources/)

## Capture runner terminations

For either `ARCRunnerScaleSet` or `ARCRunnerPool`, start this read-only watch
from the repository root before the job. Set `CONTEXT`, `NAMESPACE` and
`POOL` to the cluster context, runner namespace and scale set name.

```bash
set -o pipefail
kubectl --context "${CONTEXT:?}" get pods -n "${NAMESPACE:?}" \
  -l "actions.github.com/scale-set-name=${POOL:?}" -w --output-watch-events -o json |
  jq --unbuffered -c -f tools/runner-status.jq
```

Match the job's runner name to `pod`. Compare `uid` across attempts to
confirm that a cache restore ran on a different pod. Stop the watch with
Ctrl+C. The report omits messages, logs and environment variables.

- If `unschedulable` is true, check worker capacity, selectors and taints.
  The scheduler may still find a node on a later attempt.
- Compare `resources` with the expected requests and limits for each
  container. For [ephemeral tool storage](../reference/runner-pool.md#ephemeral-tool-storage),
  check `toolStorageLimit` against the runner's ephemeral storage limit.
  The report shows the limit only for a disk-backed `arc-tools` volume
  mounted read-write by the runner alone. These fields describe the
  admitted pod spec. Check actual usage separately.
- Inspect `terminated` and `lastTerminated` on the runner and Docker sidecar.
  A deleted pod with no termination status leaves the cause unknown.
