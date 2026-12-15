# Helm provider access for runner pools

An `ARCRunnerPool` composes a namespaced Helm `Release`. For an in-cluster
`ProviderConfig` with `InjectedIdentity`, the provider uses its own service
account to install the chart. The [namespace grant](../../packages/arc/setup/runner-pool-rbac.yaml.tmpl)
binds that account to a Role in the runner namespace. It assumes the namespace,
controller, ARC CRDs and GitHub credentials Secret already exist.

## Identity and scope

The [bootstrap renderer](../how-to/bootstrap.md) uses the template's rules for
the `access` phase. Review the output for the actual provider identity and
target namespace. The defaults select `provider-helm-arc` in `crossplane-system`.

```sh
python3 tools/bootstrap.py access packages/arc/examples/runner-pool.yaml.tmpl \
  --system-namespace crossplane-system --helm-account provider-helm-arc
```

Keep a single owner for these grants. For a standalone installation, use the
template directly with both metadata namespaces set to the runner namespace
and the subject set to the provider's service account. If the provider uses
another cluster or identity, grant access to that identity on the target.
The chart creates a separate RoleBinding for the ARC controller. The runner
service account receives neither grant.

## Why the provider needs each permission

| Resource | Reason |
| --- | --- |
| Secrets | Helm stores release history here. The chart's manager Role also grants Secret management to the controller. |
| ServiceAccounts, Roles and RoleBindings | Helm manages these chart objects and must hold the permissions it delegates. |
| Pods and pods/status | The controller's manager Role grants Pod creation, deletion and reads, including status reads. |
| AutoscalingRunnerSets | Helm creates, patches and removes the runner set. |

The [provider's wait strategy](https://github.com/crossplane-contrib/provider-helm/blob/v1.5.0/pkg/clients/helm/client.go#L239-L253)
requires list and watch on chart objects. Kubernetes checks the installer's
permissions when it [creates roles and bindings](https://kubernetes.io/docs/reference/access-authn-authz/rbac/#privilege-escalation-prevention-and-bootstrapping).
The template grants no `bind`, `escalate` or ConfigMap access. A legacy
`ARCRunnerScaleSet` using patches still needs its own grants.

## Trust boundary

Use a dedicated namespace for each trust level. The provider can read every
Secret and create Pods in each namespace covered by its bindings. Keep unrelated
credentials and privileged service accounts out of these namespaces. A shared
provider retains the union of its grants. Use separate provider identities when
the trust boundary requires it.

Restrict write access to runner pools, provider configurations, releases and
their parent resources to trusted platform operators. The pool selects a
controller account and references an existing GitHub Secret. Run workflows
without write access to those configuration resources. Keep the provider grants
in place until Helm has removed the chart and ARC has completed cleanup.
