# Crossplane ARC

**Crossplane ARC is a deployment kit for self-hosted GitHub Actions runners on Kubernetes.**

**Install Actions Runner Controller (ARC) with Helm on an existing cluster.** The `eks-arc` Crossplane Configuration can provision a private EKS cluster for new runner pools.

**Roll out new runner pools in stages.** Test a canary pool alongside an existing scale set, then move jobs by updating `runs-on` in your workflows.

**It’s for platform teams that manage their own CI infrastructure.**

[Documentation](docs/README.md) · [Install ARC](docs/how-to/install-arc.md)
