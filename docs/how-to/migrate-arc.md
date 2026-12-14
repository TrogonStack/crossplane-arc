# Move jobs from an existing ARC scale set

Register a canary scale set alongside your current one with [ARCRunnerScaleSet](deploy-with-crossplane.md#register-the-pool) or [Helm](install-arc.md). Both scale sets can share the existing cluster, controller, and worker capacity.

1. Check that the installed controller is compatible with the scale-set chart and watches the canary namespace. Set `controllerServiceAccount` to match that controller.
1. Choose a separate namespace such as `arc-canary` and a Helm release name and `runnerScaleSetName` such as `arc-migration-canary`. Set `githubConfigUrl`, the runner group if needed, and the node selector and tolerations for your trusted CI workers. Create the namespace and wait for your secret manager to deliver the GitHub App Secret, then install the canary scale set.
1. Dispatch the [Docker smoke workflow](../../tests/smoke/arc-docker.yml) with the canary name. Run a representative build or integration job there before changing workflow routing.
1. Move workflow `runs-on` labels to the new name in batches. For rollback, route new jobs to the original label. Once the new pool is stable and the original pool has drained its queued and running jobs, retire the original scale set.

Use `EKSARCCluster` to provision a new cluster. An infrastructure ownership transfer for an existing cluster starts with read-only discovery and a separate adoption plan. [Crossplane resource import](https://docs.crossplane.io/latest/guides/import-existing-resources/)
