# Install the Crossplane ARC package

Use the [bundle Configuration](../../packages/crossplane-arc/examples/configuration.yaml.tmpl) once per Crossplane 2.5+ cluster. Then submit an [ARCInstallation](../../packages/arc-installation/examples/shared-controller.yaml.tmpl) for each independently managed installation. The example uses the proposed release tag `v0.1.0`. Confirm the images are available to your cluster before syncing.

The [bundle](../../packages/crossplane-arc/crossplane.yaml) declares dependencies on `arc`, `arc-installation` and `arc-services`. Each child owns its [APIs](../reference/configurations.md). Crossplane resolves their shared Helm provider and functions by package source and compatible version. Installing the bundle creates no runners, controllers, caches or AWS resources.

## Check existing ownership

From the matching source revision, run this read-only check with Python 3.11+, PyYAML and access to the target cluster.

```sh
set -o pipefail
kubectl get configurations.pkg.crossplane.io,providers.pkg.crossplane.io,functions.pkg.crossplane.io,compositeresourcedefinitions.apiextensions.crossplane.io,compositions.apiextensions.crossplane.io -o json |
  python3 tools/check_install.py
```

Review any conflicts before continuing. The check compares exact image references, expected object names and API owner references. A different version, digest or registry may be compatible but needs review. Functions must have the names used by the Compositions. Keep a single source for each package. Use [ImageConfig](https://docs.crossplane.io/latest/packages/image-configs/) for registry rewrites. Check existing ImageConfigs for overlapping prefixes and confirm the actual runtime identities. The check cannot detect arbitrary renamed mirrors or verify live package health.

Keep [source bootstrap](bootstrap.md) deployments under their current owner until a deliberate migration. Deleting an XRD can remove its instances. Never sync the source `dependencies` or `apis` output alongside the bundle for the same objects.

## Prepare platform access

1. For private images, adapt the [registry ImageConfig](../../packages/crossplane-arc/examples/private-registry.yaml.tmpl) to reference an existing registry pull Secret in the Crossplane namespace. Its prefix covers the bundle and all child images. A pull Secret on the root Configuration alone does not cover child lookups.
1. Prepare your [shared-controller](../../packages/arc-installation/examples/shared-controller.yaml.tmpl) or [dedicated installation](../../packages/arc-installation/examples/installation.yaml.tmpl) request. For a shared controller, reference its existing service account and an existing GitHub Secret in the runner namespace. Choose an unused release and runner name.
1. If the Helm provider is already installed, reuse its service account. Skip `helm-runtime`. For a new provider, render and review the optional stable service account configuration before installing the bundle. Its ImageConfig applies to matching provider images across the cluster and takes precedence over a package runtime reference.

```sh
request=packages/arc-installation/examples/shared-controller.yaml.tmpl
python3 tools/bootstrap.py helm-runtime "$request"
```

Use your edited request path. Sync the reviewed platform configuration first. Preserve any required scheduling rules, trust bundles and network access for providers and functions.

## Install and verify

1. Sync the [bundle Configuration](../../packages/crossplane-arc/examples/configuration.yaml.tmpl) with dependency resolution enabled. Keep its name stable across repeated syncs.
1. Check package readiness and confirm one active package per source. Wait for the ARC XRDs to become established. For upgrades, review child versions and existing constraints first. The package manager can require explicit dependency upgrades.
1. Render the remaining permissions and namespaced configuration. Pass all requests sharing a permission set together. Replace the account with the actual Helm provider service account and set `--system-namespace` if needed.

```sh
kubectl get configurations.pkg.crossplane.io,providers.pkg.crossplane.io,functions.pkg.crossplane.io
kubectl get compositeresourcedefinitions.apiextensions.crossplane.io
python3 tools/bootstrap.py permissions "$request"
python3 tools/bootstrap.py configs "$request"
python3 tools/bootstrap.py access "$request" --helm-account provider-helm-arc
```

Review and sync only the required grants and missing ProviderConfigs. The `permissions` phase renders Crossplane roles without redefining package-owned APIs. The `access` phase requires Helm and grants the provider access to chart resources. Follow the [namespace and CRD ordering instructions](bootstrap.md#sync-the-workloads) for new controllers or namespaces.

Sync the edited ARCInstallation. Check its component status, listener and [a real workflow job](install-arc.md#verify-docker-on-a-runner). For another runner pool, update the request and relevant grants. Leave the cluster-wide package in place.

## Build the release locally

Run from the repository root with the Crossplane CLI. This builds the artifacts locally and verifies the extracted contents.

```sh
mkdir -p dist
for package in arc arc-installation arc-services crossplane-arc
do
  crossplane xpkg build --package-root "packages/$package" \
    --ignore 'render/*.yaml,setup/*.yaml' --package-file "dist/$package.xpkg" || exit 1
done
python3 -B -m unittest discover -s tests -p 'test_umbrella.py'
```

For a release, publish the child artifacts first at the exact references in the bundle metadata, then publish `crossplane-arc.xpkg` at the bundle reference in the install example. Keep the release tags immutable. Local builds do not exercise registry authentication or live dependency resolution.
