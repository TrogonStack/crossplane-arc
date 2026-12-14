# Karpenter infrastructure on EKS

[`EKSKarpenterInfrastructure`](../../packages/eks-karpenter-infrastructure/apis/definition.yaml) is a namespaced `arc.trogonstack.github.io/v1alpha1` request for the AWS resources used by one Karpenter installation. It operates independently of the [controller Helm release](docker-and-karpenter.md#karpenter-controller-on-eks) and [worker capacity](configurations.md#eks-worker-capacity). Omit the request when the platform already supplies every AWS dependency.

The [managed example](../../packages/eks-karpenter-infrastructure/examples/infrastructure.yaml.tmpl) matches the [controller example](../../packages/eks-karpenter/examples/controller.yaml.tmpl) and [worker example](../../packages/eks-arc-capacity/examples/capacity.yaml.tmpl). Replace the example account ID, cluster, region, AWS provider and role and queue names before use.

## Placement and scope

The [package](../../packages/eks-karpenter-infrastructure/crossplane.yaml) requires Crossplane v2, the Go templating function and AWS IAM, EKS, SQS and CloudWatch Events providers. See [installing selected APIs](../how-to/deploy-with-crossplane.md#install-the-selected-apis). An AWS management cluster can host this request. The Helm controller and worker requests run on the target cluster.

| Field under `spec` | Meaning |
| --- | --- |
| `providerConfigRef` | AWS `ProviderConfig` in the request namespace or a `ClusterProviderConfig`. Supply both `kind` and `name`. Its credentials select the AWS account. |
| `accountId` | Twelve-digit string used in ARNs and policies. Must match the provider account. |
| `region`, `clusterName` | Target EKS cluster in the commercial AWS partition. |
| `controller.mode`, `node.mode` | `Managed` creates and owns the corresponding dedicated role and permissions. `Existing` leaves the role and its policies to the current owner. |
| `controller.roleName`, `node.roleName` | Distinct IAM role names in the account, both at path `/`. The worker role must match the EC2NodeClass. |
| `controller.namespace`, `controller.serviceAccountName` | Target controller namespace and dedicated service account used for Pod Identity trust. |
| `controller.managePodIdentity` | `true` creates an EKS association with session tags enabled. `false` leaves the binding to the platform. |
| `node.manageAccessEntry` | `true` creates an EKS `EC2_LINUX` access entry. `false` leaves worker authorization to the platform. |
| `node.attachCniPolicy` | Optional for managed roles. Set to `true` for IPv4 VPC CNI permissions on the node role. Omit for a separately authorized CNI. |
| `interruptions.mode` | `Managed` owns the queue, queue policy and event routing. `Existing` uses a queue with externally managed routing. `Disabled` omits queue resources and SQS permissions. |
| `interruptions.queueName` | Standard queue in the same account and region. Required for `Managed` and `Existing`, forbidden for `Disabled`. Match the chart's `settings.interruptionQueue` or omit that setting when disabled. |

Each role and binding has its own ownership choice. For example, this fragment uses an existing worker role, creates the EKS access entry and uses an externally managed queue.

```yaml
node:
  mode: Existing
  roleName: shared-worker
  manageAccessEntry: true
interruptions:
  mode: Existing
  queueName: platform-karpenter
```

## AWS permissions and dependencies

Restrict these requests and access to AWS provider credentials to platform administrators. For managed resources the provider must be authorized to maintain the selected roles and grants, EKS bindings, queue, rule and target resources, including permission to pass the applicable roles to EKS. Use unused names. A managed resource with an existing AWS identifier can affect resources under another owner's control.

The [Composition](../../packages/eks-karpenter-infrastructure/apis/composition.yaml) scopes the controller's Pod Identity trust to the specified cluster, namespace and service account. Its inline policies follow the [Karpenter 1.14.1 controller permissions](https://github.com/aws/karpenter-provider-aws/blob/v1.14.1/website/content/en/preview/getting-started/getting-started-with-karpenter/cloudformation.yaml) for commercial AWS. The controller can pass only the specified node role to EC2. Reused roles require equivalent access from the existing owner.

Managed nodes use the EKS worker and ECR pull-only policies. Supply the [EKS Pod Identity Agent](https://docs.aws.amazon.com/eks/latest/userguide/pod-identities.html) on controller nodes and grant the CNI its own permissions when using the default node settings. Managed access entries require EKS API authentication mode `API` or `API_AND_CONFIG_MAP`. Spot capacity also requires the account's [EC2 Spot service-linked role](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/service-linked-roles-spot-instance-requests.html). Karpenter needs IAM API connectivity for automatic instance profiles. Use an existing instance profile on isolated networks without IAM access.

Managed interruption handling routes AWS Health, Spot interruption, rebalance, instance state changes and capacity reservation interruption events from the regional default EventBridge bus. Queue policy grants delivery to the generated rules and denies insecure transport. SQS uses managed encryption and retains messages for 300 seconds. Dedicate a queue to each controller.

## Readiness and removal

`status.controllerRoleArn`, `status.nodeRoleArn` and `status.interruptionQueue` report the requested identities. Wait for `Ready=True` before installing the controller. Readiness covers only managed resources. Verify controller credentials, a real worker launch and event delivery separately.

Inputs are immutable to prevent a change of ownership from removing a dependency. Drain dependent jobs and remove node pools and their remaining instances before retiring the controller. Remove any external bindings to managed roles before deleting the infrastructure request. Deletion retires the selected managed AWS resources, including any managed queue and its pending events. Independently owned resources stay with their original owners.
