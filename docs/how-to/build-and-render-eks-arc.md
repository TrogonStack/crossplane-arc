# Build and render the EKS Configuration

See the [EKSARCCluster reference](../reference/eks-arc.md) for AWS requirements and resource fields.

## Build the package

From the repository root, use the Crossplane CLI to build the [EKS Configuration package](../../packages/eks-arc/README.md) as a local OCI artifact.

```sh
artifact_dir="$(mktemp -d)"
crossplane xpkg build \
  --package-root packages/eks-arc \
  --ignore 'render/*.yaml' \
  --package-file "$artifact_dir/eks-arc.xpkg"
```

## Render locally

Use `envsubst` and a local Docker engine to render the [cluster template](../../packages/eks-arc/examples/cluster.yaml.tmpl) with synthetic values.

```sh
render_dir="$(mktemp -d)"
AWS_ACCOUNT_ID="$(printf '%012d' 0)" \
PRIVATE_SUBNET_A="$(printf 'subnet-%017x' 0)" \
PRIVATE_SUBNET_B="$(printf 'subnet-%017x' 1)" \
  envsubst < packages/eks-arc/examples/cluster.yaml.tmpl > "$render_dir/cluster.yaml"

crossplane composition render \
  "$render_dir/cluster.yaml" \
  packages/eks-arc/apis/composition.yaml \
  packages/eks-arc/render/functions.yaml \
  --xrd packages/eks-arc/apis/definition.yaml \
  --crossplane-version v2.3.0 \
  --include-full-xr
```
