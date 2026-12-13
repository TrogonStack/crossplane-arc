# Install ARC with Helm

The controller and runner scale set use upstream ARC 0.15.1 charts pinned by OCI digest.

The example uses Linux runners and privileged Docker-in-Docker. Use it with a trusted repository on nodes that allow the privileged runner pod. [ARC installation prerequisites](https://docs.github.com/en/actions/tutorials/use-actions-runner-controller/get-started#prerequisites)

Install a GitHub App on the organization or account that owns the target repository and grant it access to that repository. Use your secret manager to deliver an `arc-github-app` Secret to the runner namespace with the keys `github_app_id`, `github_app_installation_id`, and `github_app_private_key`. [GitHub App authentication](https://docs.github.com/en/actions/how-tos/manage-runners/use-actions-runner-controller/authenticate-to-the-api#authenticating-arc-with-a-github-app)

The [runner values](../../arc/values.yaml) configure Docker-in-Docker, zero idle runners, and up to two concurrent jobs. [Scale-set configuration](https://docs.github.com/en/actions/how-tos/manage-runners/use-actions-runner-controller/deploy-runner-scale-sets)

From the repository root, install the controller if you need one. To reuse a compatible controller, verify that it watches the runner namespace and use its Deployment’s namespace and service account when you install the scale set.

```sh
helm install arc \
  oci://ghcr.io/actions/actions-runner-controller-charts/gha-runner-scale-set-controller@sha256:c2497a6dedaaa723322abfe9ea2f5a81b9b8fbb90b38e45d7835b6c7629a3aae \
  --namespace arc-system --create-namespace --wait
```

Create the runner namespace if needed. Then have your secret manager deliver `arc-github-app` there and check that it exists before installing the scale set.

```sh
kubectl create namespace arc-runners
kubectl --namespace arc-runners get secret arc-github-app
```

Replace the example repository URL before installing the scale set. If you reuse a controller, set the `controllerServiceAccount` flags to match its namespace and service account name.

```sh
helm install arc-docker \
  oci://ghcr.io/actions/actions-runner-controller-charts/gha-runner-scale-set@sha256:2ae7e43db61047aa3c4182e73c8f58ace35e796fa07d41b64fb3c39e81e1f365 \
  --namespace arc-runners \
  --values arc/values.yaml \
  --set-string githubConfigUrl=https://github.com/example-org/example-repo \
  --set-string runnerScaleSetName=arc-docker \
  --set-string controllerServiceAccount.namespace=arc-system \
  --set-string controllerServiceAccount.name=arc-gha-rs-controller
```

## Verify Docker on a runner

Copy the [smoke workflow](../../tests/smoke/arc-docker.yml) into `.github/workflows/` of the target repository and dispatch it from the Actions tab. If you changed `runnerScaleSetName`, enter that name when dispatching. A passing workflow confirms that GitHub delivered the job and that its ARC runner built and ran a container.
