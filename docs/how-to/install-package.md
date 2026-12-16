# Install the Crossplane ARC package

Download the verified release archive, for example `crossplane-arc-v0.1.0.zip`, and verify its SHA-256 against the GitHub release asset digest. Extract `configuration.yaml` and `release.json` together. Use the archived Configuration once per Crossplane 2.5+ cluster, then submit an [ARCInstallation](../../packages/arc-installation/examples/shared-controller.yaml.tmpl) for each independently managed installation.

The [bundle template](../../packages/crossplane-arc/crossplane.yaml.tmpl) declares dependencies on `arc`, `arc-installation` and `arc-services`. Each child owns its [APIs](../reference/configurations.md). The [publisher](publish-packages.md) pins each child by its manifest digest. The archived Configuration references the bundle by digest and records the version in a label. Use the archived file for a new installation. Installing the bundle creates no runner pools, ARC controllers, caches or AWS resources.

## Check existing ownership

From the matching source revision, run this read-only check with Python 3.11+, PyYAML and access to the target cluster.

```sh
set -o pipefail
kubectl get configurations.pkg.crossplane.io,providers.pkg.crossplane.io,functions.pkg.crossplane.io,compositeresourcedefinitions.apiextensions.crossplane.io,compositions.apiextensions.crossplane.io -o json |
  python3 tools/check_install.py --release release.json
```

Review any conflicts before continuing. The check compares exact image references, expected object names and API owner references. An existing tag or a different source or digest needs review. A version label cannot satisfy a dependency constraint. Functions must have the names used by the Compositions. Keep a single source for each package. Use [ImageConfig](https://docs.crossplane.io/latest/packages/image-configs/) for registry rewrites. Check existing ImageConfigs for overlapping prefixes and confirm the actual runtime identities. The check cannot detect arbitrary renamed mirrors or verify live package health.

Keep [source bootstrap](bootstrap.md) deployments under their current owner until a deliberate migration. Deleting an XRD can remove its instances. Never sync the source `dependencies` or `apis` output alongside the bundle for the same objects.

## Prepare platform access

1. Public ARC packages require no registry credentials. The Upbound copy of the bundle also resolves its children from GHCR. If your organization uses a private mirror, adapt the [registry ImageConfig](../../packages/crossplane-arc/examples/private-registry.yaml.tmpl) to reference an existing registry pull Secret in the Crossplane namespace. Its prefix covers the bundle and all child images. A pull Secret on the root Configuration alone does not cover child lookups.
1. Prepare your [restricted pool](../../packages/arc/examples/runner-pool.yaml.tmpl), [shared-controller](../../packages/arc-installation/examples/shared-controller.yaml.tmpl) or [dedicated installation](../../packages/arc-installation/examples/installation.yaml.tmpl) request. For a shared controller, reference its existing service account and an existing GitHub Secret in the runner namespace. Choose an unused release and runner name.
1. If the Helm provider is already installed, reuse its service account. Skip `helm-runtime`. For a new provider, render and review the optional stable service account configuration before installing the bundle. Its ImageConfig applies to matching provider images across the cluster and takes precedence over a package runtime reference.

```sh
request=packages/arc/examples/runner-pool.yaml.tmpl
python3 tools/bootstrap.py helm-runtime "$request"
```

Use your edited request path. Sync the reviewed platform configuration first. Preserve any required scheduling rules, trust bundles and network access for providers and functions.

## Install and verify

Sync the archived `configuration.yaml` with native dependency resolution enabled.
Keep its name stable across repeated syncs. From the matching source revision,
check the installed packages against the verified `release.json` and the
[runtime inventory](../../packages/runtime-versions.yaml).

```sh
set -o pipefail
kubectl get configurations.pkg.crossplane.io,providers.pkg.crossplane.io,functions.pkg.crossplane.io,configurationrevisions.pkg.crossplane.io,providerrevisions.pkg.crossplane.io,functionrevisions.pkg.crossplane.io,locks.pkg.crossplane.io -o json |
  python3 tools/check_install.py --release release.json --verify-installed
```

Wait for the check to pass before changing pools. Each package must report
`Installed` and `Healthy`. Its current revision must be active, healthy, owned
by that package and pinned to the same digest as the lock. Each required
condition must report the current generation of its own package or revision.
The check also compares dependency constraints and counts. It ignores inactive revisions
and unrelated lock entries. If reconciliation is in progress, collect a fresh
inventory. If a mismatch persists, review the [upgrade pins](#upgrade-the-bundle-and-its-dependencies).

The check uses the original package sources. Verify registry rewrites separately.
Confirm that the ARC XRDs are established, then render the remaining permissions
and namespaced configuration. Pass all requests sharing a permission set together.
Replace the account with the actual Helm provider service account and set
`--system-namespace` if needed.

```sh
kubectl get compositeresourcedefinitions.apiextensions.crossplane.io
python3 tools/bootstrap.py permissions "$request"
python3 tools/bootstrap.py configs "$request"
python3 tools/bootstrap.py access "$request" --helm-account provider-helm-arc
```

Review and sync only the required grants and missing ProviderConfigs. The `permissions` phase renders Crossplane roles without redefining package-owned APIs. The `access` phase requires Helm and grants the provider access to chart resources. Follow the [namespace and CRD ordering instructions](bootstrap.md#sync-the-workloads) for new controllers or namespaces.

Check that the installed release serves the requested API. The 0.1.0 bundle predates `ARCRunnerPool`. Sync the edited request, check its status and listener, then [verify a job for the selected profile](deploy-with-crossplane.md#register-the-pool). For another runner pool, update the request and relevant grants. Leave the cluster-wide package in place.

## Upgrade the bundle and its dependencies

Crossplane can resolve missing packages without upgrading existing ones. For clusters
that track the bundle and its dependencies explicitly, use `upgrade.yaml` from the
verified release ZIP. It pins the child Configurations and the bundle to the digests
in `release.json`. It leaves the Helm provider and functions under their current owners.

For an older archive without `upgrade.yaml`, use the [offline renderer](../../tools/render_upgrade.py)
with the extracted inventory from the verified archive. This command needs Python
3.11+ and PyYAML. It does not contact the cluster or authenticate the input.

```sh
python3 tools/render_upgrade.py release.json > candidate.yaml
```

1. Compare each rendered name and package source with the installed Configurations and lock. The renderer uses the default resolver names and GHCR sources. Stop if an object has a different name, source or owner. Review any dependency constraints from other packages.
1. Replace the previous bundle and child pins together in their existing GitOps owner. Do not sync both `configuration.yaml` and `upgrade.yaml`. They declare the same bundle. Keep native dependency resolution enabled.
1. Verify the installed digests and health as for a new install before changing runner pools. A single GitOps change can still reconcile in stages. For rollback, review API compatibility before restoring the complete previous pin set.

## Test package creation locally

Run the same verification task as the pull request from the repository root with [mise](https://mise.jdx.dev/). The tests stage and extract the packages in a temporary loopback registry and check that retries reuse the archive without rebuilding. Publication tests use loopback registries. Pool tests use Docker and pull public function images and the digest-pinned ARC Helm chart. No cluster is required.

```sh
mise run github:workflows:publish:verify
```
