# Share settings between runner pools

Use an [ARCInstallation](../../packages/arc-installation/examples/pool-defaults.yaml.tmpl)
to own the shared settings in a runner namespace. Each [referencing pool](../../packages/arc/examples/runner-pool-reference.yaml.tmpl)
owns its Helm release. This works with an existing cluster and controller.
An installation can also manage the controller through its normal components.

## Prepare the installation

1. [Install the bundle](install-package.md) and confirm both installed XRDs
   serve the new fields. Wait for the compositions to update before creating
   references. Restrict write access to platform operators.
1. Copy the installation example. Set the runner namespace, controller
   ServiceAccount, GitHub URL, Secret name and approved image digests.
   Keep the GitHub App Secret in the runner namespace. Restrict organization
   groups to approved repositories and workflows on GitHub. For a group
   dedicated to one private repository, [verify its policy](#verify-a-dedicated-runner-group)
   before registration.
1. Choose one trust boundary per installation. For restricted execution use
   a restricted namespace and omit the Docker image. The Docker example needs
   a privileged namespace, dedicated group, worker label, matching
   NoSchedule taint and [prepared nodes](../reference/runner-pool.md#prepare-the-nodes).
   Verify the workers before routing jobs.
1. When reusing a ProviderConfig, omit `createHelmProviderConfig` and name
   the existing object in `poolDefaults.providerConfigRef`. To create one,
   use the example's `in-cluster` setting in an unused namespace or one where
   that name is free. Keep [Helm access](../reference/runner-pool-rbac.md)
   under a stable platform owner. A pool cannot take over a provider from an
   older release.
1. Sync the installation. Before creating a pool's first Helm release,
   Crossplane must report both `Ready=True` and `Synced=True` with
   `observedGeneration` equal to the installation's `metadata.generation`.
   You can still drain an existing pool while its installation reconciles.
   The installation can have an empty component list when it provides pool defaults.
   Keep independently reconciled pools outside `components`.

## Verify a dedicated runner group

Use the GitHub CLI with read access to the organization's runner groups.
From the repository root, supply the approved group name, repository name
and numeric ID, and every allowed workflow. This example verifies that
only `ci.yml` on the main branch of one private repository has access.

```sh
python3 tools/check_runner_group.py --group trusted-builds \
  --repo example-org/build --repo-id 123 --workflow ci.yml@refs/heads/main
```

Repeat `--workflow` for additional files or refs. Use a file under
`.github/workflows/` with a full branch ref or a commit SHA. The check reads
GitHub.com at invocation time and requires an exact match. It rejects
default and inherited groups, public repository access and incomplete
results. Resolve any mismatch in the group policy before registering the
pool. Check runner placement separately after registration.

## Register a pool

Choose a fresh name. For a trusted Docker pool, explicitly select the profile
and repeat the installation's approved group.

```yaml
apiVersion: arc.trogonstack.github.io/v1alpha1
kind: ARCRunnerPool
metadata:
  name: linux-builds
  namespace: arc-trusted
spec:
  installationRef:
    name: builds
  github:
    runnerGroup: trusted-builds
  capacity:
    max: 2
  runner:
    profile: trusted-dind
    size: medium
```

Use `runner: {profile: restricted}` and omit `github` for a restricted
pool. A reference inherits the provider, controller, GitHub registration,
listener settings and monitoring. It cannot override these or inject other
images. It also inherits the dedicated workers, the [Actions cache](runner-cache.md)
and, for trusted Docker, the `mirror` and the BuildKit cache. A pool can
[replace these](#change-a-shared-setting-on-one-pool). Each pool can further narrow placement
to one [Karpenter capacity type](../reference/runner-pool.md#karpenter-capacity-type)
that the workers support. Select independent [runner and Docker budgets](../reference/runner-pool.md#isolation-and-resource-limits)
on each pool.

## Change a shared setting on one pool

A change to `poolDefaults` reaches every pool that references the
installation. To try a new value first, set it on one pool.

```yaml
spec:
  scheduling:
    dedicated: {key: workload, value: canary}
  cache:
    actions:
      resultsUrl: http://actions-cache.actions-cache.svc/
  docker:
    mirror:
      scheme: HTTP
      host: registry-mirror.registry-mirror.svc
      port: 5000
```

| Pool field | Effect |
| --- | --- |
| `docker.mirror` | Replaces the whole shared mirror, including its port and CA |
| `cache.actions`, `cache.buildkit` | Each replaces its shared entry. The other stays shared |
| `scheduling` | Replaces the shared workers and the workers in the pool's binding |

Run a representative job on that pool. For `cache` and `docker.mirror`, then
move the value to `poolDefaults` and remove it from the pool. A pool cannot turn
a shared setting off.

`scheduling` stays on the pool. `poolDefaults.scheduling` is immutable, and an
existing release cannot move to other workers, so set the field when you create
the pool and keep it there. To change the workers for every pool, create a new
installation and replacement pools that reference it. An installation with
`poolDefaults.karpenter` rejects pools with their own `scheduling`.

## Wait for reconciliation with Flux (optional)

Merge these fields into the Flux `Kustomization` that applies the installation
and pool. Keep `wait` false or omit it. With `wait: true`, Flux ignores
`healthChecks` and checks every resource it applies.

```yaml
spec:
  wait: false
  healthChecks:
    - apiVersion: arc.trogonstack.github.io/v1alpha1
      kind: ARCInstallation
      name: builds
    - apiVersion: arc.trogonstack.github.io/v1alpha1
      kind: ARCRunnerPool
      name: linux-builds
      namespace: arc-trusted
  healthCheckExprs:
    - apiVersion: arc.trogonstack.github.io/v1alpha1
      kind: ARCInstallation
      current: &arcCurrent >-
        has(metadata.generation) && has(status.conditions) &&
        ['Ready', 'Synced'].all(t, status.conditions.exists(c,
          has(c.type) && c.type == t &&
          has(c.status) && c.status == 'True' &&
          has(c.observedGeneration) && c.observedGeneration == metadata.generation))
    - apiVersion: arc.trogonstack.github.io/v1alpha1
      kind: ARCRunnerPool
      current: *arcCurrent
```

Flux waits up to the Kustomization timeout for both resources to report
`Ready=True` and `Synced=True` for their current generations. On first
creation, Flux can report a CEL evaluation error until Crossplane writes
`status`. If it persists, check that Crossplane is reconciling the resource.

Changing shared settings alone leaves the pool's generation unchanged.
Verify the new settings in the pool's Helm release, then
[run a representative job](migrate-arc.md)
to confirm runner placement and execution.

## Give a pool its own GitHub group

For pools in the same trust boundary, you can restrict different workflows
in GitHub while sharing credentials, workers and images. Create the group
and configure its repository and workflow access in GitHub first. Add this
entry under the installation's `spec.poolDefaults` before creating the pool.

```yaml
runnerGroupBindings:
  - name: linux-tests
    runnerGroup: trusted-tests
```

Use the exact pool `metadata.name`. Set `spec.github.runnerGroup` to
`trusted-tests` on the new trusted Docker pool. Restricted pools can omit
the group and inherit it. Unlisted pools still use `github.runnerGroup`
from the installation. Bindings require an organization URL and support up
to 64 distinct pool names.

A binding cannot move an existing release to another group. To change
groups, create a new pool, move the workflows, then drain and retire the
old pool before removing its binding. Use separate installations and
namespaces for different trust boundaries.

## Give a pool its own workers

A pool that needs a different machine size can run on its own dedicated
workers while sharing the installation's credentials, images and namespace.
Create the workers first: label them and taint them `NoSchedule` with the
same key and value. Then add `scheduling` to the pool's binding.

```yaml
runnerGroupBindings:
  - name: linux-large
    runnerGroup: trusted-large
    scheduling:
      dedicated:
        key: workload
        value: large-ci
```

The pool selects workers with that label and tolerates their taint instead
of using `poolDefaults.scheduling`. Pools without a binding, or with a
binding that omits `scheduling`, stay on the installation's workers. An
installation with `poolDefaults.karpenter` only provisions the default
workers, so it rejects bindings with their own `scheduling`. Create the
extra workers yourself in that case, or use a separate installation.

A binding cannot move an existing release to other workers. To change
workers, create a new pool, move the workflows, then drain and retire the
old pool.

## Roll out image updates

Add a named entry to `poolDefaults.imageProfiles` with a digest-pinned
`runner` and, for Docker, a digest-pinned `docker`. Set the canary's
`runner.imageProfile` to that name. Keep the old profile until all
consumers have moved. Once verified, change `defaultImageProfile` for
pools without an explicit selection. Roll back by selecting the previous
name. Pool reconciliation reads the installation again on its next pass.

## Choose worker ownership

Omit `poolDefaults.karpenter` to keep existing workers. The installation
creates no cloud resources by default. To opt in on EKS, first install
Karpenter and the separate [EKSARCCapacity API and permissions](deploy-with-crossplane.md#add-dedicated-eks-workers-when-needed).
Grant the [installation capacity role](../../packages/arc-installation/setup/capacity-rbac.yaml)
only for this option. The bootstrap tool selects these APIs and grants when
given an installation with managed capacity.

Set `poolDefaults.scheduling.dedicated.key` to `workload`. Under
`poolDefaults.karpenter` set `mode: Managed` and supply the `nodeClass`
and `nodePool` fields from the [capacity example](../../packages/eks-arc-capacity/examples/capacity.yaml.tmpl).
Use your actual selectors, identity and fleet limits. The installation
creates an EKSARCCapacity named `<installation>-workers` with the dedicated
value as its workload label and taint. Reserve that name for all three
resources, including the NodePool and EC2NodeClass. The pool's `capacity.max`
limits runners independently of Karpenter limits and cloud quotas.

## Verify and retire safely

1. Check the listener, the actual worker placement and a representative job
   using the [migration guide](migrate-arc.md). Verify metrics at the backend.
   An installation discovery label alone does not configure a scraper.
1. Drain a pool by setting both capacity bounds to zero. Keep the
   installation, provider, grants and workers available through Helm cleanup.
   The installation does not track external pools in its component status.
1. Retire all consumers before removing the installation. Deleting it can
   remove managed namespaces, providers and worker capacity. A pool refuses
   to bind its existing release to a replacement installation with the same
   name. Use a new pool to change its installation or trust profile.
