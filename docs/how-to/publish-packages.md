# Publish ARC packages to GHCR and Upbound

The [publishing workflow](../../.github/workflows/publish.yaml) distributes the portable ARC Configurations from a stable GitHub release. It follows the [OCI artifact paths and tags decision](https://github.com/straw-hat-team/adr/blob/main/src/adrs/6497710059/README.md). Each release uses the same four artifacts in both registries. The bundle pins its children to GHCR by digest, including when installed from Upbound.

## Prepare publishing access

Before merging the [Release Please workflow](../../.github/workflows/release-please.yml), confirm that the TrogonStack Releaser GitHub App can access this repository and that the `release:pending`, `release:tagged` and `release:hold` labels exist.

The managed repository secrets `RELEASER_PROJECT_ID`, `RELEASER_WORKLOAD_IDENTITY_PROVIDER`, `RELEASER_PRIVATE_KEY_SECRET` and `RELEASER_APP_CLIENT_ID` identify the app and its Google Cloud resources. The private key stays in Secret Manager. Workload Identity Federation permits the release workflow on GitHub-hosted runners for pushes and manual runs on `main`. Coordinate any workflow rename, runner or branch change with the identity policy first.

Provision one public Upbound repository per package under `trogonstack`, enable Marketplace indexing and give the publishing team write access. The [publisher](../../.github/workflows/publish.yaml) uses a separate workload identity. Its four repository secrets identify the Google Cloud project, identity provider and existing publishing robot credentials in Secret Manager. Only the reusable publisher called by Release Please on `main` can use this identity.

Allow the repository to create GHCR packages and write to existing ones. Package visibility is independent of source repository visibility.

## Prepare a release

1. Merge changes into `main` with Conventional Commit titles such as `feat: add a runner option` or `fix: preserve runner labels`. When upgrading a provider or function, update its digest in every parent and the [runtime versions](../../packages/runtime-versions.yaml) together.
1. Review the release pull request opened by [Release Please](../../.github/release-please-config.json). All four packages share one version. The first release is `0.1.0`. Check the changelog and [manifest](../../.github/release-please-manifest.json) against the version label in the [installation template](../../packages/crossplane-arc/examples/configuration.yaml.tmpl). Keep its version marker and the digest placeholders intact.
1. Run `mise run github:workflows:publish:verify` locally or check the read-only **verify** job on the pull request. It tests the artifacts, retries and tag conflicts in disposable local registries.
1. Merge the release pull request when ready to publish. The Releaser app creates the Git tag and GitHub release, for example `crossplane-arc@v0.1.0`. Release Please passes the tag and commit to the package workflow. Drafts and prereleases do not publish packages.

If Releaser access was unavailable, restore it and run **Release Please** on `main` to resume.

## Make the first GHCR release public

GitHub creates container packages privately by default. The publisher writes all four GHCR packages and checks each with an anonymous pull. If a visibility check fails, it stops before copying any packages to Upbound.

1. Open each package under the organization’s **Packages** tab. In **Package settings**, [change its visibility](https://docs.github.com/en/packages/learn-github-packages/configuring-a-packages-access-control-and-visibility) to **Public**. GitHub makes this change permanent.
1. [Retry the same release](#recover-a-partial-release). Once all four GHCR pulls succeed, the publisher copies the artifacts to Upbound and verifies them anonymously.

## Verify the release

Check the workflow summary for matching digests at `ghcr.io/trogonstack/crossplane/crossplane-arc/<name>:<version>` and `xpkg.upbound.io/trogonstack/<name>:<version>`. Confirm the four listings on the Upbound Marketplace separately. Indexing may take longer than an anonymous registry pull.

- `arc` provides controller and runner pool APIs.
- `arc-installation` provides the installation API.
- `arc-services` provides builder, mirror and cache APIs.
- `crossplane-arc` pins the children by digest. Its release reference is `ghcr.io/trogonstack/crossplane/crossplane-arc/crossplane-arc:0.1.0` for Git tag `crossplane-arc@v0.1.0`.

Before writing to GHCR, the publisher saves the original packages, digest inventory and deployment manifest in the GitHub release asset `crossplane-arc-v0.1.0.zip` and verifies its checksum. It verifies each child in GHCR before publishing the bundle. [Install from the archived manifest](install-package.md) after verification.

## Recover a partial release

In GitHub Actions, select **Release Please**, choose **Run workflow** on `main` and enter the original published Git tag. The workflow downloads and checks the release archive, stages the original package files, verifies matching tags and copies missing packages. A conflicting tag or a missing archive for published packages requires investigation. Preserve the existing release and cut a new version for any content changes.
