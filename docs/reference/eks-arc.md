# EKSARCCluster reference

An `EKSARCCluster` creates a private Amazon EKS cluster through Crossplane v2. EKS grants cluster-wide administrator access to the supplied IAM principal through an access entry and the `AmazonEKSClusterAdminPolicy`. The cluster runs a fixed-size On-Demand node group on Amazon Linux 2023 x86-64 and installs the EKS Pod Identity Agent.

## AWS requirements

- Use an existing VPC with private subnets in at least two EKS-supported Availability Zones in the target region. Allow enough free IP addresses for the control plane interfaces, nodes, and pods. Enable VPC DNS resolution and hostnames.
- Give the nodes network access to the AWS APIs and registries they use. For an isolated VPC, configure the required private endpoints, including EKS Auth for Pod Identity, ECR API and registry, S3 for ECR image layers, and EC2 for the optimized AMI. Run `kubectl` and any deployment client from the VPC or a connected network that can resolve and reach the private Kubernetes endpoint on TCP 443. [AWS private cluster requirements](https://docs.aws.amazon.com/eks/latest/userguide/private-clusters.html) · [EKS cluster endpoint access](https://docs.aws.amazon.com/eks/latest/userguide/cluster-endpoint.html)
- Supply an EKS cluster role trusted by `eks.amazonaws.com` with `AmazonEKSClusterPolicy` or equivalent permissions. Supply a separate node role trusted by `ec2.amazonaws.com` with worker node, ECR pull, and `eks-auth:AssumeRoleForPodIdentity` permissions. Give the bootstrapped VPC CNI its required IAM permissions on the node role unless it already has a working dedicated IAM identity. [EKS cluster role](https://docs.aws.amazon.com/eks/latest/userguide/cluster-iam-role.html) · [EKS node role](https://docs.aws.amazon.com/eks/latest/userguide/create-node-role.html)
- Configure the AWS provider with credentials allowed to manage the cluster, managed node group, access entries, access policy associations, and add-on, including `iam:PassRole` for both supplied roles. Set `providerConfigRef` to a `ProviderConfig` in the composite's namespace or to a `ClusterProviderConfig`. Supply an IAM role or user ARN for the administrator. [EKS access entry considerations](https://docs.aws.amazon.com/eks/latest/userguide/creating-access-entries.html)

Allow outbound HTTPS to GitHub and the OCI registries that serve the runner images and charts.

## Fields

`EKSARCCluster` uses the namespaced API `arc.trogonstack.github.io/v1alpha1`. Fields in the table are relative to `spec`. The [XRD](../../packages/eks-arc/apis/definition.yaml) defines field validation and immutability.

| Field | Value |
| --- | --- |
| `providerConfigRef.kind` | `ProviderConfig` or `ClusterProviderConfig`. |
| `providerConfigRef.name` | AWS provider configuration name. |
| `region` | AWS region containing the private subnets. |
| `clusterName` | EKS cluster name in the AWS account and region. |
| `kubernetesVersion` | EKS Kubernetes minor version, such as `"1.35"`. |
| `privateSubnetIds` | At least two subnet IDs in the same VPC across supported Availability Zones. |
| `clusterRoleArn` | Existing EKS control plane IAM role ARN. |
| `systemNodeRoleArn` | Existing EC2 IAM role ARN for system nodes. |
| `adminPrincipalArn` | IAM role or user ARN with EKS cluster administrator access. |
| `systemNodes.count` | Fixed node count. Defaults to `2` and sets the minimum, desired, and maximum size together. |
| `systemNodes.instanceType` | EC2 instance type for the AL2023 x86-64 node group. Defaults to `t3.medium`. |

## Reconciliation

The EKS control plane becomes ready before Crossplane creates the access entry and node group. The access policy association follows the access entry, and the Pod Identity Agent follows the node group.

EKS Kubernetes upgrades advance one minor version at a time. The node group follows the observed control plane version in `status.controlPlaneVersion`.
