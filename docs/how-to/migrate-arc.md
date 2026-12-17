# Move jobs from an existing ARC scale set

Keep the existing pool serving jobs while you register a canary with a
different name. An `ARCRunnerPool` owns the Helm release named by
`metadata.name`. Reusing a live name can give two reconcilers control of the
same release.

1. Choose a [profile](../reference/runner-pool.md). Check the installed controller version and the namespaces it watches. Reuse the controller only if its permissions and image match the new pool's requirements.
1. Inventory the existing patches and chart overrides. Move image pins, resource sizes, worker placement and TLS settings into typed fields. Replace shared host sockets with job-local builders. Keep any job that depends on unsupported settings on the original pool until it passes a canary.
1. If the canary will reuse a Helm `ProviderConfig` managed by the original pool's Flux `Kustomization`, [move it to a stable owner](#reuse-a-flux-managed-helm-providerconfig-optional).
1. [Register the new pool](deploy-with-crossplane.md#register-the-pool). Grant the provider access in its namespace. Leave the original grants in place.
1. Run a representative job against the canary label. Verify the runner has no Kubernetes token mount, can reach required endpoints and cannot reach unrelated private services. For trusted Docker, also check registry trust, nested container accounting and build cache isolation.
1. Change workflow routing in batches. To roll back, route jobs back to the original label and drain the canary by setting both capacity bounds to zero.
1. After the new pool is stable and the original has no queued or running jobs, retire the original through its owner. Wait for Helm cleanup before removing unused provider grants or patch ConfigMaps. Retain grants used by other releases.

Use `EKSARCCluster` to provision a new cluster. An infrastructure ownership transfer for an existing cluster starts with read-only discovery and a separate adoption plan. [Crossplane resource import](https://docs.crossplane.io/latest/guides/import-existing-resources/)

## Reuse a Flux-managed Helm ProviderConfig (optional)

Use this procedure only for a namespaced Helm `ProviderConfig` managed
directly by Flux. Leave Crossplane-created objects with their owning
composition. For [shared pool settings](share-pool-settings.md#prepare-the-installation),
omit `createHelmProviderConfig` and reference the existing name in
`spec.poolDefaults.providerConfigRef`.

1. Check `status.inventory` on the retiring `Kustomization` for the object.
   Record its live namespace, name and `metadata.uid`. Find every
   `helm.m.crossplane.io` `Release` in that namespace whose
   `spec.providerConfigRef` matches the kind and name. Trace each release
   to its owner, including consumers outside ARC.
1. In Git, add the annotation `kustomize.toolkit.fluxcd.io/prune: disabled`
   to the `ProviderConfig` in its original location. Wait for Flux to apply
   that revision and verify the annotation on the live object before moving it.
1. In a separate revision, move the annotated manifest unchanged to one
   dedicated `Kustomization` that outlives the pools. Have it depend on
   the units providing the namespace, Helm provider and access grants.
   In each consumer `Kustomization`, list the dedicated unit under
   `spec.dependsOn`. To avoid a cycle, keep prerequisites independent
   of consumers.
1. Before retiring the original pool, verify all affected `Kustomization`
   objects are Ready at the new revision. Confirm only the dedicated unit's
   inventory lists the object and its UID is unchanged. Verify ARC consumers
   are [Ready and Synced for their current generation](share-pool-settings.md#wait-for-reconciliation-with-flux-optional)
   and each Helm release is `deployed`.

Keep the provider and grants until the last consumer is gone and all
release finalizers have cleared. For cleanup through Flux, first verify
that the dedicated unit manages only the unused provider. In Git, enable
`spec.prune` on that unit and remove the prune annotation from the object.
Verify both changes live before removing the manifest in a later revision.
Keep the unit and its source path valid until Flux confirms removal.

## Capture runner terminations

For either `ARCRunnerScaleSet` or `ARCRunnerPool`, start this read-only watch
from the repository root before the job. Set `CONTEXT`, `NAMESPACE` and
`POOL` to the cluster context, runner namespace and scale set name.

```bash
set -o pipefail
report="$(mktemp)"
kubectl --context "${CONTEXT:?}" get pods -n "${NAMESPACE:?}" \
  -l "actions.github.com/scale-set-name=${POOL:?}" -w --output-watch-events -o json |
  jq --unbuffered -c -f tools/runner-status.jq | tee "${report:?}"
```

Stop the watch with Ctrl+C after the pods finish. The report omits messages,
logs and environment variables. Check the saved report offline with Python 3.
Pass each job's exact GitHub runner name as a separate `--runner`.

```bash
python3 tools/check_runner_pods.py --namespace "${NAMESPACE:?}" --pool "${POOL:?}" \
  --runner "${BUILD_RUNNER:?}" --runner "${RESTORE_RUNNER:?}" < "${report:?}"
```

Exit zero means each selected name matched one distinct pod UID in that
namespace and scale set. The pod must reach `Succeeded` and every reported
container must exit with `Completed` and code zero. The check rejects observed
restarts, failures and OOM kills, including in init containers and sidecars. It ignores
other runner names and cannot detect events missing from the capture.
Verify GitHub job success, cache identity and job side effects separately.
Remove the temporary report when you finish reviewing it.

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
