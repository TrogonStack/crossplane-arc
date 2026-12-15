# Crossplane ARC

**Crossplane ARC runs self-hosted GitHub Actions runners on Kubernetes.**

**Add a runner pool to an existing cluster.** Bring your own Actions Runner Controller (ARC) or install one through Crossplane.

For new pools, start with the [restricted runner profile](docs/reference/runner-pool.md). Trusted Docker builds require a separate opt-in.

**Choose where jobs run.** Reuse your workers, configure dedicated Karpenter capacity on Amazon EKS, or provision a private EKS cluster.

**Platform teams can share one controller across independently managed runner pools.**

[Documentation](docs/README.md) · [Deploy with Crossplane](docs/how-to/deploy-with-crossplane.md) · [Install with Helm](docs/how-to/install-arc.md)
