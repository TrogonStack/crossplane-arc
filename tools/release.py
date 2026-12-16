"""Stage the portable ARC Configurations and publish the verified bundle last."""

import argparse
import gzip
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
import zipfile
from contextlib import contextmanager
from pathlib import Path

import yaml

PACKAGES = Path(__file__).resolve().parents[1] / "packages"
REPOSITORY = "TrogonStack/crossplane-arc"
PREFIX = "trogonstack/crossplane/crossplane-arc"
BUNDLE = "crossplane-arc"
ROOT = PACKAGES / BUNDLE
CHILDREN = ("arc", "arc-installation", "arc-services")
VERSION = r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}"


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def validate(tag, revision, registry):
    match = re.fullmatch(rf"{re.escape(BUNDLE)}@v({VERSION})", tag)
    if not match or not re.fullmatch("[a-f0-9]{40}", revision):
        raise ValueError(
            f"Expected a stable {BUNDLE}@vMAJOR.MINOR.PATCH tag and full commit SHA"
        )
    version = match.group(1)
    if registry != "ghcr.io" and not re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", registry):
        raise ValueError("Only GHCR and loopback registries are supported")
    config = yaml.safe_load((ROOT / "examples/configuration.yaml.tmpl").read_text())
    bundle = yaml.safe_load((ROOT / "crossplane.yaml.tmpl").read_text())
    if (
        config["metadata"]["labels"]["app.kubernetes.io/version"] != version
        or config["spec"]["package"] != f"ghcr.io/{PREFIX}/{BUNDLE}@sha256:<digest>"
    ):
        raise ValueError("Release tag must match the bundle installation example")
    expected = [
        {
            "apiVersion": "pkg.crossplane.io/v1",
            "kind": "Configuration",
            "package": f"ghcr.io/{PREFIX}/{name}",
            "version": "sha256:<digest>",
        }
        for name in CHILDREN
    ]
    if sorted(bundle["spec"]["dependsOn"], key=lambda d: d["package"]) != expected:
        raise ValueError("Bundle dependencies must match the release destinations")
    return version


@contextmanager
def local_registry():
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            ["crane", "registry", "serve", "--address", "127.0.0.1:0"],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    break
                match = re.search(
                    rb"serving on port (\d+)\n", os.pread(log.fileno(), 1024, 0)
                )
                if match:
                    yield "127.0.0.1:" + match[1].decode()
                    return
                time.sleep(0.05)
            raise RuntimeError("Local staging registry failed to start")
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)


def package_metadata(name, digests):
    if name == BUNDLE:
        meta = yaml.safe_load((ROOT / "crossplane.yaml.tmpl").read_text())
        for dep in meta["spec"]["dependsOn"]:
            dep["version"] = digests[dep["package"].rsplit("/", 1)[1]]
    else:
        meta = yaml.safe_load((PACKAGES / name / "crossplane.yaml").read_text())
    if meta["metadata"]["name"] != name or meta["kind"] != "Configuration":
        raise ValueError(f"Unexpected package identity for {name}")
    for dep in meta["spec"]["dependsOn"]:
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", dep["version"]):
            raise ValueError(f"Unpinned dependency in {name}")
    return meta


def stage(directory, registry, version, revision, saved):
    digests = {}
    for name in (*CHILDREN, BUNDLE):
        metadata = package_metadata(name, digests)
        artifact = directory / f"{name}.xpkg"
        if saved:
            artifact.write_bytes(saved.read(artifact.name))
        else:
            source = PACKAGES / name
            if name == BUNDLE:
                source = directory / name
                source.mkdir()
                (source / "crossplane.yaml").write_text(yaml.safe_dump(metadata))
            run(
                "crossplane",
                "xpkg",
                "build",
                "--package-root",
                source,
                "--ignore",
                "render/*.yaml,setup/*.yaml",
                "--package-file",
                artifact,
            )
        extracted = artifact.with_suffix(".gz")
        run("crossplane", "xpkg", "extract", "--from-xpkg", artifact, "-o", extracted)
        with gzip.open(extracted) as stream:
            if next(yaml.safe_load_all(stream)) != metadata:
                raise ValueError(f"Unexpected metadata in {artifact.name}")
        reference = f"{registry}/{PREFIX}/{name}:{version}"
        run(
            "crossplane",
            "xpkg",
            "push",
            "-f",
            artifact,
            "--oci-annotation",
            f"org.opencontainers.image.source=https://github.com/{REPOSITORY}",
            "--oci-annotation",
            f"org.opencontainers.image.revision={revision}",
            "--oci-annotation",
            f"org.opencontainers.image.version={version}",
            reference,
        )
        digests[name] = run("crane", "digest", reference)
    return digests


def render_upgrade(manifest):
    """Pin the existing dependency objects and bundle in one GitOps update."""
    if (
        not isinstance(manifest, dict)
        or set(manifest) != {"version", "revision", "digests"}
        or not isinstance(manifest["version"], str)
        or not re.fullmatch(VERSION, manifest["version"])
        or len(manifest["version"]) > 63
        or not isinstance(manifest["revision"], str)
        or not re.fullmatch("[a-f0-9]{40}", manifest["revision"])
    ):
        raise ValueError("Expected a stable release inventory and full commit SHA")
    digests = manifest["digests"]
    names = (*CHILDREN, BUNDLE)
    if (
        not isinstance(digests, dict)
        or set(digests) != set(names)
        or not all(
            isinstance(pin, str) and re.fullmatch(r"sha256:[a-f0-9]{64}", pin)
            for pin in digests.values()
        )
        or len(set(digests.values())) != len(names)
    ):
        raise ValueError("Expected a distinct SHA-256 digest per ARC Configuration")
    configs = []
    for name in names:
        source = f"{PREFIX}/{name}"
        # Crossplane derives each dependency name from its repository path.
        obj = BUNDLE if name == BUNDLE else source.replace("/", "-")
        configs.append(
            {
                "apiVersion": "pkg.crossplane.io/v1",
                "kind": "Configuration",
                "metadata": {
                    "name": obj,
                    "labels": {"app.kubernetes.io/version": manifest["version"]},
                },
                "spec": {"package": f"ghcr.io/{source}@{digests[name]}"},
            }
        )
    return yaml.safe_dump_all(configs, sort_keys=False)


def prepare(directory, staging, version, revision, archive):
    if archive.exists():
        with zipfile.ZipFile(archive) as saved:
            digests = stage(directory, staging, version, revision, saved)
    else:
        digests = stage(directory, staging, version, revision, None)
    manifest = {"version": version, "revision": revision, "digests": digests}
    upgrade = render_upgrade(manifest)
    install = (
        (ROOT / "examples/configuration.yaml.tmpl")
        .read_text()
        .replace("sha256:<digest>", digests[BUNDLE])
    )
    if archive.exists():
        with zipfile.ZipFile(archive) as saved:
            if (
                json.loads(saved.read("release.json")) != manifest
                or saved.read("configuration.yaml").decode() != install
                or (
                    "upgrade.yaml" in saved.namelist()
                    and saved.read("upgrade.yaml").decode() != upgrade
                )
            ):
                raise ValueError(
                    "Saved release differs from the staged packages or commit"
                )
    else:
        with zipfile.ZipFile(archive, "x") as output:
            for name in digests:
                output.write(directory / f"{name}.xpkg", f"{name}.xpkg")
            output.writestr("release.json", json.dumps(manifest, indent=2))
            output.writestr("configuration.yaml", install)
            output.writestr("upgrade.yaml", upgrade)
    return digests


def asset_digest(tag, filename):
    release = json.loads(run("gh", "api", f"repos/{REPOSITORY}/releases/tags/{tag}"))
    if release["draft"] or release["prerelease"] or release["tag_name"] != tag:
        raise ValueError("Expected a published stable GitHub release")
    for asset in release["assets"]:
        if asset["name"] == filename:
            if asset["state"] != "uploaded" or not asset.get("digest"):
                raise ValueError("Incomplete release archive")
            return asset["digest"]
    return None


def verify_archive(path, digest):
    if "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Release archive checksum mismatch")


def verify_public(reference, expected):
    """Fetch the tag and its layers without either registry login."""
    with tempfile.TemporaryDirectory() as directory:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": directory,
            "DOCKER_CONFIG": directory,
        }
        layout = Path(directory) / "image"
        try:
            subprocess.run(
                ["crane", "pull", "--format=oci", reference, layout],
                check=True,
                env=env,
                capture_output=True,
            )
        except subprocess.CalledProcessError as error:
            hint = (
                " Check all four GHCR packages are public, then retry this release."
                if reference.startswith("ghcr.io/")
                else " Check repository visibility and retry this release."
            )
            raise RuntimeError(
                f"Anonymous pull failed for {reference}.{hint}"
            ) from error
        manifests = json.loads((layout / "index.json").read_text())["manifests"]
        if [item["digest"] for item in manifests] != [expected]:
            raise ValueError(f"Unexpected public digest for {reference}")


def remote_digest(reference):
    result = subprocess.run(
        ["crane", "digest", reference], check=False, text=True, capture_output=True
    )
    if result.returncode:
        if re.search(r"\b(MANIFEST_UNKNOWN|NAME_UNKNOWN)\b", result.stderr):
            return None
        raise RuntimeError(f"Cannot inspect {reference}")
    return result.stdout.strip()


def exists(reference, expected):
    actual = remote_digest(reference)
    if actual is None:
        return False
    if actual != expected:
        raise ValueError(f"Refusing to overwrite existing tag {reference}")
    return True


def publish(registry, tag, revision, archive, *, publish_upbound=False):
    version = validate(tag, revision, registry)
    production = registry == "ghcr.io"
    prefixes = [f"{registry}/{PREFIX}"]
    if publish_upbound:
        upbound = "xpkg.upbound.io" if production else registry
        prefixes.append(f"{upbound}/trogonstack")
    destinations = [
        {name: f"{prefix}/{name}:{version}" for name in (*CHILDREN, BUNDLE)}
        for prefix in prefixes
    ]
    if production:
        if run("git", "rev-parse", "HEAD") != revision or archive.exists():
            raise ValueError(
                "Expected the exact release checkout and an unused archive path"
            )
        digest = asset_digest(tag, archive.name)
        if digest:
            run(
                "gh",
                "release",
                "download",
                tag,
                "--repo",
                REPOSITORY,
                "--pattern",
                archive.name,
                "--output",
                archive,
            )
            verify_archive(archive, digest)
        elif any(
            remote_digest(target)
            for targets in destinations
            for target in targets.values()
        ):
            raise ValueError(
                "Published tags exist without their original release archive"
            )
    with local_registry() as staging, tempfile.TemporaryDirectory() as directory:
        reuse = archive.exists()
        staged = prepare(Path(directory), staging, version, revision, archive)
        # A conflicting tag in either registry must stop all writes.
        for targets in destinations:
            for name, target in targets.items():
                exists(target, staged[name])
        if production and not reuse:
            run("gh", "release", "upload", tag, archive, "--repo", REPOSITORY)
            verify_archive(archive, asset_digest(tag, archive.name))
        for targets in destinations:
            for name, target in targets.items():
                digest = staged[name]
                if not exists(target, digest):
                    run("crane", "copy", f"{staging}/{PREFIX}/{name}@{digest}", target)
                if not exists(target, digest):
                    raise RuntimeError(f"Missing package after publication: {target}")
            # Create all GHCR packages before asking for the one-time visibility change.
            for name, target in targets.items():
                verify_public(target, staged[name])
                print(f"{target} publicly verified at {staged[name]}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--publish-upbound", action="store_true")
    args = parser.parse_args()
    try:
        publish(
            args.registry,
            args.tag,
            args.revision,
            args.archive,
            publish_upbound=args.publish_upbound,
        )
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
