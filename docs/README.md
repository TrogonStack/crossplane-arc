# Crossplane ARC documentation

## How-to guides

- [Install the Crossplane ARC package](how-to/install-package.md)
- [Publish ARC packages to GHCR and Upbound](how-to/publish-packages.md)
- [Bootstrap ARC from source on an existing cluster](how-to/bootstrap.md)
- [Deploy runner pools with Crossplane](how-to/deploy-with-crossplane.md)
- [Share settings between runner pools](how-to/share-pool-settings.md)
- [Reuse caches between trusted Docker jobs](how-to/runner-cache.md)
- [Install ARC with Helm and verify a runner](how-to/install-arc.md)
- [Move jobs from an existing ARC scale set](how-to/migrate-arc.md)
- [Build and render the EKS Configuration](how-to/build-and-render-eks-arc.md)

## Reference

- [Runner profiles, isolation, capacity and registry trust](reference/runner-pool.md)
- [Helm provider permissions for runner pools](reference/runner-pool-rbac.md)
- [Crossplane packages, resource ownership and placement](reference/configurations.md)
- [ARC metrics and OpenTelemetry](reference/arc-telemetry.md)
- [ARCInstallation, namespace ownership, secrets, networking and monitoring](reference/arc-installation.md)
- [Per-node BuildKit, Docker Hub mirror and Actions cache](reference/arc-services.md)
- [Actions cache S3 storage, KMS encryption and EKS Pod Identity](reference/eks-arc-cache.md)
- [AWS identities and interruption handling for Karpenter](reference/eks-karpenter-infrastructure.md)
- [Docker daemon settings and Karpenter installation](reference/docker-and-karpenter.md)
- [EKSARCCluster fields and AWS requirements](reference/eks-arc.md)
