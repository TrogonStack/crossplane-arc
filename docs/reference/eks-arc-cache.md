# EKS Actions cache storage

[`EKSARCActionsCache`](../../packages/eks-arc-cache/apis/definition.yaml) provisions storage and an IAM role for a [self-hosted Actions cache](../../packages/arc-services/examples/actions-cache.yaml.tmpl). The cache server stores archives under `gh-actions-cache/` in S3. Its database volume belongs to the cache server deployment.

## Ownership

Use the [example](../../packages/eks-arc-cache/examples/cache.yaml.tmpl) for a **new** bucket and role in one commercial AWS account and region. Supply unused names. Crossplane can reconcile an existing resource with a matching external name. To reuse externally owned storage and IAM, configure the server with its existing bucket and identity and omit this resource.

| Input | Meaning |
| --- | --- |
| `metadata.namespace` | Namespace of the cache server on the target EKS cluster. |
| `spec.providerConfigRef` | Namespaced AWS `ProviderConfig` or `ClusterProviderConfig` authorized to manage this storage and IAM. |
| `spec.region`, `spec.bucket` | Match the server's region and dedicated bucket. Choose a globally unique bucket name without dots. |
| `spec.clusterName` | EKS cluster whose pods can assume the role. |
| `spec.serviceAccountName` | Dedicated service account used by the cache server. |
| `spec.roleName` | Unique IAM role name for that server. |
| `spec.managePodIdentity` | Defaults to `false`. Set to `true` only when Crossplane should own a new EKS Pod Identity association. |

The inputs identify storage and its trusted workload. They are immutable. Keep the [EKS Pod Identity Agent](https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html) running on cache nodes and session tags enabled on the association.

## Installation

Build from the repository root with `crossplane xpkg build --package-root packages/eks-arc-cache --ignore 'render/*.yaml' --package-file eks-arc-cache.xpkg`. Install the Configuration using the [package guide](../how-to/deploy-with-crossplane.md#install-the-selected-apis). The [package metadata](../../packages/eks-arc-cache/crossplane.yaml) pins the AWS S3, KMS, IAM and EKS providers and the Go templating function.

Restrict creation of these requests and selection of provider credentials to trusted operators. The provider needs access to create and configure the dedicated bucket, KMS key, role and inline policy. Managed associations additionally require EKS Pod Identity association permissions and `iam:PassRole` for the cache role.

The [Composition](../../packages/eks-arc-cache/apis/composition.yaml) exposes `status.keyArn` and `status.roleArn`. It waits for the S3 protections and IAM role before granting cache access. With external association ownership, bind `status.roleArn` to the specified cluster, namespace and service account through the infrastructure owner. In this mode `Ready` covers storage and role access only. Start the server after its association is active and verify a cache save and restore from separate jobs.

## Data lifecycle

The bucket uses owner-enforced ownership, public access blocking, HTTPS and a rotating KMS key with S3 Bucket Keys. The role grants access to the cache prefix and limits KMS operations to S3 for this bucket. Incomplete multipart uploads expire after one day. The server decides when completed entries expire so its database stays in sync with storage.

Deletion removes the IAM grant, role and any Crossplane-managed association. Remove externally owned associations before deleting the role. The bucket, its configuration and the encryption key are retained through management policies. Keep Crossplane management policies enabled. Record the bucket and key ARN before removing the request. Retire storage separately after confirming the archives are disposable.
