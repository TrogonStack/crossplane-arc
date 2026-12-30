"""Exercise the publishing command against disposable loopback registries."""

import gzip
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import yaml
from render import PACKAGES

from tools import check_install, release
from tools.release import exists, local_registry, validate, verify_public

ROOT = PACKAGES.parent
PREFIX = "trogonstack/crossplane/crossplane-arc"
BUNDLE = "crossplane-arc"
CHILDREN = ("arc", "arc-installation", "arc-services")
NAMES = (*CHILDREN, BUNDLE)
EXAMPLE = PACKAGES / "crossplane-arc/examples/configuration.yaml.tmpl"
VERSION = yaml.safe_load(EXAMPLE.read_text())["metadata"]["labels"][
    "app.kubernetes.io/version"
]
TAG = f"{BUNDLE}@v{VERSION}"
INVALID_TAGS = (
    "latest",
    f"v{VERSION}",
    f"arc@v{VERSION}",
    f"{BUNDLE}@{VERSION}",
    f"{BUNDLE}@v1.0",
    f"{BUNDLE}@v01.0.0",
    f"{TAG}-rc.1",
    f"{TAG}+build",
)
REVISION = "1a" * 20


def crane(*args):
    return subprocess.check_output(["crane", *args], text=True).strip()


def ref(registry, name):
    return f"{registry}/{PREFIX}/{name}:{VERSION}"


def digests(registry):
    return {name: crane("digest", ref(registry, name)) for name in NAMES}


def publish(registry, archive, tag=TAG, *, publish_upbound=False):
    return subprocess.run(
        [
            sys.executable,
            "tools/release.py",
            "--archive",
            archive,
            "--registry",
            registry,
            "--tag",
            tag,
            "--revision",
            REVISION,
            *(["--publish-upbound"] if publish_upbound else []),
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=120,
    )


@unittest.skipUnless(shutil.which("crane"), "Install crane for the release tests")
class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.registry = cls.enterClassContext(local_registry())
        directory = cls.enterClassContext(tempfile.TemporaryDirectory())
        cls.archive = Path(directory) / "packages.zip"
        result = publish(cls.registry, cls.archive, publish_upbound=True)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.expected = digests(cls.registry)

    def test_resolve_requires_a_stable_release_on_main(self):
        repo = Path(self.enterContext(tempfile.TemporaryDirectory()))
        gh = repo / "gh"
        gh.write_text(
            "#!/bin/sh\n"
            '[ "$*" = "api repos/example/repo/releases/tags/$RELEASE_TAG" ] || exit 1\n'
            'echo "$RESPONSE"\n'
        )
        gh.chmod(0o700)

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

        git("init", "-q")
        git("fetch", "-q", "--no-tags", "--depth=2", ROOT, "HEAD")
        revision = git("rev-parse", "FETCH_HEAD^")
        git("update-ref", "refs/remotes/origin/main", revision)
        for tag in (TAG, *INVALID_TAGS):
            git("tag", tag, revision)
        unmerged = f"{BUNDLE}@v999.0.0"
        git("tag", unmerged, "FETCH_HEAD")
        output = repo / "output"

        def resolve(ok, tag=TAG, event="push", sha=revision, **flags):
            metadata = {"tag_name": tag, "draft": False, "prerelease": False, **flags}
            output.write_text("")
            result = subprocess.run(
                [ROOT / ".config/mise/tasks/github/workflows/publish/resolve"],
                cwd=repo,
                env={
                    "PATH": f"{repo}{os.pathsep}{os.environ['PATH']}",
                    "GITHUB_REPOSITORY": "example/repo",
                    "GITHUB_EVENT_NAME": event,
                    "RELEASE_SHA": sha,
                    "GITHUB_OUTPUT": str(output),
                    "RELEASE_TAG": tag,
                    "RESPONSE": json.dumps(metadata),
                },
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode == 0, ok, result.stderr)
            self.assertEqual(output.read_text(), f"revision={revision}\n" if ok else "")

        resolve(True)
        resolve(True, event="workflow_dispatch", sha="")
        resolve(True, event="workflow_dispatch")
        resolve(False, event="workflow_dispatch", sha=REVISION)
        resolve(False, sha="")
        resolve(False, tag=unmerged, event="workflow_dispatch")
        resolve(False, sha=REVISION)
        resolve(False, tag_name=unmerged)
        resolve(False, draft=True)
        resolve(False, prerelease=True)
        for invalid in INVALID_TAGS:
            with self.subTest(tag=invalid):
                resolve(False, tag=invalid)

    def test_release_archive_pins_the_installation(self):
        with ZipFile(self.archive) as archive:
            self.assertCountEqual(
                archive.namelist(),
                [
                    "release.json",
                    "configuration.yaml",
                    "upgrade.yaml",
                    *(f"{name}.xpkg" for name in NAMES),
                ],
            )
            manifest = json.loads(archive.read("release.json"))
            install = yaml.safe_load(archive.read("configuration.yaml"))
        targets, _ = check_install.inventory_targets(manifest)
        self.assertIn(install["spec"]["package"], targets)
        self.assertEqual(len(targets), 8)
        self.assertEqual(manifest["version"], VERSION)
        self.assertEqual(manifest["revision"], REVISION)
        self.assertEqual(manifest["digests"], self.expected)
        self.assertEqual(install["kind"], "Configuration")
        self.assertEqual(
            install["metadata"]["labels"]["app.kubernetes.io/version"], VERSION
        )
        self.assertEqual(
            install["spec"]["package"],
            f"ghcr.io/{PREFIX}/{BUNDLE}@{self.expected[BUNDLE]}",
        )

    def test_upgrade_reuses_the_resolver_objects_and_matches_the_bundle(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with ZipFile(self.archive) as archive:
            inventory = archive.extract("release.json", directory)
            archived = archive.read("upgrade.yaml").decode()
            install = yaml.safe_load(archive.read("configuration.yaml"))
        output = subprocess.check_output(
            [sys.executable, "tools/render_upgrade.py", inventory], cwd=ROOT, text=True
        )
        self.assertEqual(output, archived)
        configs = list(yaml.safe_load_all(output))
        self.assertEqual(configs[-1], install)
        self.assertEqual(len(configs), len(NAMES))
        manifest = json.loads(Path(inventory).read_text())
        targets, _ = check_install.inventory_targets(manifest)
        for config, name in zip(configs, NAMES, strict=True):
            ref = f"ghcr.io/{PREFIX}/{name}@{self.expected[name]}"
            self.assertEqual(config["spec"], {"package": ref})
            self.assertEqual(config["apiVersion"], "pkg.crossplane.io/v1")
            self.assertEqual((config["kind"], config["metadata"]["name"]), targets[ref])
            self.assertEqual(
                config["metadata"]["labels"], install["metadata"]["labels"]
            )
        self.assertEqual(len(check_install.check(configs, manifest)), len(configs))

    def test_github_release_archive_precedes_writes_and_replaces_build_on_retry(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "packages.zip"
        events = []
        uploaded = None
        real_run = release.run

        def invoke(*args):
            nonlocal uploaded
            if args[0] == "git":
                return REVISION
            if args[:2] == ("gh", "api"):
                self.assertEqual(
                    args[2], f"repos/{release.REPOSITORY}/releases/tags/{TAG}"
                )
                assets = []
                if uploaded:
                    assets.append(
                        {
                            "name": path.name,
                            "state": "uploaded",
                            "digest": "sha256:" + hashlib.sha256(uploaded).hexdigest(),
                        }
                    )
                return json.dumps(
                    {
                        "tag_name": TAG,
                        "draft": False,
                        "prerelease": False,
                        "assets": assets,
                    }
                )
            if args[:3] == ("gh", "release", "upload"):
                self.assertEqual(args[3], TAG)
                events.append("upload")
                uploaded = path.read_bytes()
                return ""
            if args[:3] == ("gh", "release", "download"):
                self.assertEqual(args[3], TAG)
                events.append("download")
                path.write_bytes(uploaded)
                return ""
            if args[:2] == ("crane", "copy"):
                events.append(args[-1])
                return ""
            if args[:3] == ("crossplane", "xpkg", "build"):
                self.assertIsNone(uploaded)
            self.assertNotIn("ghcr.io/", str(args))
            self.assertNotIn("xpkg.upbound.io/", str(args))
            return real_run(*args)

        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(release, "run", side_effect=invoke))
        self.enterContext(patch.object(release, "remote_digest", return_value=None))
        verified = self.enterContext(patch.object(release, "verify_public"))
        primary = [f"ghcr.io/{PREFIX}/{name}:{VERSION}" for name in NAMES]
        mirror = [f"xpkg.upbound.io/trogonstack/{name}:{VERSION}" for name in NAMES]
        count = len(NAMES)
        with patch.object(
            release, "exists", side_effect=[False] * count + [False, True] * count
        ):
            release.publish("ghcr.io", TAG, REVISION, path)
        self.assertEqual(events, ["upload", *primary])
        self.assertEqual([call.args[0] for call in verified.call_args_list], primary)

        verified.reset_mock()
        events.clear()
        path.unlink()
        with patch.object(
            release,
            "exists",
            side_effect=[True] * count
            + [False] * count
            + [True] * (2 * count)
            + [False, True] * count,
        ):
            release.publish("ghcr.io", TAG, REVISION, path, publish_upbound=True)
        self.assertEqual(events, ["download", *mirror])
        self.assertEqual(
            [call.args[0] for call in verified.call_args_list], primary + mirror
        )

    def test_published_configurations(self):
        self.assertCountEqual(
            crane("catalog", self.registry).splitlines(),
            [
                f"{prefix}/{name}"
                for prefix in (PREFIX, "trogonstack")
                for name in NAMES
            ],
        )
        for name in NAMES:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                source = ref(self.registry, name)
                mirror = f"{self.registry}/trogonstack/{name}:{VERSION}"
                self.assertEqual(crane("digest", mirror), self.expected[name])
                annotations = json.loads(crane("manifest", source))["annotations"]
                self.assertEqual(
                    annotations["org.opencontainers.image.source"],
                    "https://github.com/TrogonStack/crossplane-arc",
                )
                self.assertEqual(
                    annotations["org.opencontainers.image.revision"], REVISION
                )
                self.assertEqual(
                    annotations["org.opencontainers.image.version"], VERSION
                )
                out = Path(directory) / "package.gz"
                subprocess.run(
                    ["crossplane", "xpkg", "extract", source, "-o", out], check=True
                )
                with gzip.open(out) as stream:
                    metadata = next(yaml.safe_load_all(stream))
                self.assertEqual(metadata["kind"], "Configuration")
                self.assertEqual(metadata["metadata"]["name"], name)
                deps = metadata["spec"]["dependsOn"]
                if name == BUNDLE:
                    self.assertCountEqual(
                        [(dep["package"], dep["version"]) for dep in deps],
                        [
                            (f"ghcr.io/{PREFIX}/{child}", self.expected[child])
                            for child in CHILDREN
                        ],
                    )
                else:
                    self.assertTrue(deps)
                    for dep in deps:
                        self.assertRegex(dep["version"], r"^sha256:[0-9a-f]{64}$")

    def test_retry_repairs_partial_release_and_preserves_all_digests(self):
        registry = self.enterContext(local_registry())
        crane("copy", ref(self.registry, "arc"), ref(registry, "arc"))
        original = self.archive.read_bytes()
        directory = self.enterContext(tempfile.TemporaryDirectory())
        guard = Path(directory) / "crossplane"
        guard.write_text(
            "#!/bin/sh\n"
            'if [ "$1 $2" = "xpkg build" ]; then exit 1; fi\n'
            f'exec {shlex.quote(shutil.which("crossplane"))} "$@"\n'
        )
        guard.chmod(0o700)
        self.enterContext(
            patch.dict(os.environ, PATH=f"{directory}{os.pathsep}{os.environ['PATH']}")
        )
        for attempt in ("partial", "complete"):
            with self.subTest(attempt=attempt):
                result = publish(registry, self.archive)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(digests(registry), self.expected)
                self.assertEqual(self.archive.read_bytes(), original)

    def test_private_ghcr_blocks_upbound_until_retry(self):
        registry = self.enterContext(local_registry())
        with (
            patch.object(release, "verify_public", side_effect=RuntimeError("private")),
            self.assertRaisesRegex(RuntimeError, "private"),
        ):
            release.publish(registry, TAG, REVISION, self.archive, publish_upbound=True)
        self.assertCountEqual(
            crane("catalog", registry).splitlines(),
            [f"{PREFIX}/{name}" for name in NAMES],
        )
        result = publish(registry, self.archive, publish_upbound=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, digest in self.expected.items():
            self.assertEqual(
                crane("digest", f"{registry}/trogonstack/{name}:{VERSION}"), digest
            )

    def test_anonymous_pull_rejects_a_different_manifest(self):
        with self.assertRaisesRegex(ValueError, "Unexpected public digest"):
            verify_public(ref(self.registry, BUNDLE), self.expected["arc"])

    def test_modified_archive_is_rejected_before_publication(self):
        registry = self.enterContext(local_registry())
        directory = self.enterContext(tempfile.TemporaryDirectory())
        modified = Path(directory) / "packages.zip"
        with ZipFile(self.archive) as source, ZipFile(modified, "w") as target:
            for entry in source.namelist():
                original = "arc.xpkg" if entry == "arc-services.xpkg" else entry
                target.writestr(entry, source.read(original))
        result = publish(registry, modified)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(crane("catalog", registry), "")

    def test_retry_checks_upgrade_pins_and_accepts_older_archives(self):
        registry = self.enterContext(local_registry())
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        legacy = directory / "legacy.zip"
        corrupt = directory / "corrupt.zip"
        with (
            ZipFile(self.archive) as source,
            ZipFile(legacy, "w") as old,
            ZipFile(corrupt, "w") as modified,
        ):
            for entry in source.namelist():
                if entry == "upgrade.yaml":
                    modified.writestr(entry, source.read("configuration.yaml"))
                else:
                    old.writestr(entry, source.read(entry))
                    modified.writestr(entry, source.read(entry))
        result = publish(registry, corrupt)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Saved release differs", result.stderr)
        self.assertEqual(crane("catalog", registry), "")
        result = publish(registry, legacy)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(digests(registry), self.expected)

    def test_conflict_on_last_package_blocks_every_write(self):
        registry = self.enterContext(local_registry())
        target = f"{registry}/trogonstack/{BUNDLE}:{VERSION}"
        crane("copy", ref(self.registry, "arc"), target)
        result = publish(registry, self.archive, publish_upbound=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(f"Refusing to overwrite existing tag {target}", result.stderr)
        self.assertEqual(crane("catalog", registry), f"trogonstack/{BUNDLE}")
        self.assertEqual(crane("digest", target), self.expected["arc"])

    def test_version_mismatch_leaves_registry_empty(self):
        registry = self.enterContext(local_registry())
        result = publish(registry, self.archive, f"{BUNDLE}@v999.0.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Release tag must match", result.stderr)
        self.assertEqual(crane("catalog", registry), "")


class RegistryReleaseTests(unittest.TestCase):
    def test_reject_invalid_or_ambiguous_upgrade_inputs(self):
        pins = {name: f"sha256:{i:064x}" for i, name in enumerate(NAMES)}
        valid = {"version": VERSION, "revision": REVISION, "digests": pins}
        for bad in [
            {"version": "latest"},
            {"revision": "short"},
            {"digests": None},
            {"digests": {k: v for k, v in pins.items() if k != "arc"}},
            {"digests": dict(pins, extra="sha256:" + "e" * 64)},
            {"digests": dict(pins, arc="sha256:bad")},
            {"digests": dict(pins, arc=pins[BUNDLE])},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release.render_upgrade(valid | bad)
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "release.json"
        path.write_text('{"version": "old", ' + json.dumps(valid)[1:])
        result = subprocess.run(
            [sys.executable, "tools/render_upgrade.py", path],
            check=False,
            cwd=ROOT,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("Duplicate key", result.stderr)

    def test_release_please_matches_the_bundle_and_installation(self):
        github = ROOT / ".github"
        config = json.loads((github / "release-please-config.json").read_text())
        manifest = json.loads((github / "release-please-manifest.json").read_text())
        self.assertEqual(list(config["packages"]), ["."])
        package = config["packages"]["."]
        version = manifest["."]
        if version == "0.0.0":
            version = package["initial-version"]
        self.assertTrue(config["include-component-in-tag"])
        self.assertTrue(config["include-v-in-tag"])
        tag = package["component"] + config["tag-separator"] + "v" + version
        self.assertEqual(validate(tag, REVISION, "ghcr.io"), VERSION)
        self.assertIn(EXAMPLE.relative_to(ROOT).as_posix(), package["extra-files"])
        self.assertIn(f'"{VERSION}" # x-release-please-version', EXAMPLE.read_text())

    def test_workflow_runs_executable_mise_tasks(self):
        jobs = [
            job
            for name in ("publish", "verify")
            for job in yaml.safe_load(
                (ROOT / f".github/workflows/{name}.yaml").read_text()
            )["jobs"].values()
        ]
        for job in jobs:
            installed = False
            for step in job["steps"]:
                if step.get("uses", "").startswith("jdx/mise-action@"):
                    installed = True
                if "run" in step:
                    self.assertTrue(installed, step["run"])
                    self.assertRegex(
                        step["run"],
                        r"^mise run github:workflows:(publish:[a-z-]+|verify)\Z",
                    )
                    name = step["run"].removeprefix("mise run ").replace(":", "/")
                    task = ROOT / ".config/mise/tasks" / name
                    self.assertTrue(task.is_file() and os.access(task, os.X_OK), task)

    def test_upbound_login_is_only_in_the_reusable_publish_job(self):
        workflows = ROOT / ".github/workflows"
        release_jobs = yaml.safe_load((workflows / "release-please.yml").read_text())[
            "jobs"
        ]
        call = release_jobs["publish"]
        self.assertEqual(
            call["with"]["publish_upbound"],
            "${{ github.event_name == 'workflow_dispatch' && inputs.tag != '' && inputs.publish_upbound }}",
        )
        self.assertEqual(call["uses"], "./.github/workflows/publish.yaml")
        workflow = yaml.load(
            (workflows / "publish.yaml").read_text(), Loader=yaml.BaseLoader
        )
        self.assertEqual(set(workflow["on"]), {"workflow_call"})
        expected = {
            "UPBOUND_PROJECT_ID",
            "UPBOUND_WORKLOAD_IDENTITY_PROVIDER",
            "UPBOUND_ROBOT_ACCESS_ID_SECRET",
            "UPBOUND_ROBOT_TOKEN_SECRET",
        }
        self.assertEqual(set(call["secrets"]), expected)
        self.assertEqual(set(workflow["on"]["workflow_call"]["secrets"]), expected)
        self.assertEqual(
            workflow["on"]["workflow_call"]["inputs"]["publish_upbound"]["default"],
            "false",
        )
        self.assertNotIn("UPBOUND_", str(workflow["jobs"]["resolve"]))
        job = workflow["jobs"]["publish"]
        self.assertEqual(job["permissions"]["id-token"], "write")
        upbound_steps = [
            step
            for step in job["steps"]
            if "google-github-actions/" in step.get("uses", "")
            or step.get("with", {}).get("registry") == "xpkg.upbound.io"
        ]
        self.assertEqual(len(upbound_steps), 3)
        for step in upbound_steps:
            self.assertEqual(step["if"], "inputs.publish_upbound")
        self.assertEqual(
            [
                step["with"]["registry"]
                for step in job["steps"]
                if step.get("uses", "").startswith("docker/login-action@")
            ],
            ["ghcr.io", "xpkg.upbound.io"],
        )

    def test_a_pull_request_can_only_read(self):
        text = (ROOT / ".github/workflows/verify.yaml").read_text()
        workflow = yaml.load(text, Loader=yaml.BaseLoader)
        self.assertEqual(set(workflow["on"]), {"pull_request"})
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(set(workflow["jobs"]), {"verify"})
        self.assertNotIn("permissions", workflow["jobs"]["verify"])
        self.assertNotIn("secrets.", text)

    def test_only_stable_tags_and_known_destinations(self):
        self.assertEqual(validate(TAG, REVISION, "ghcr.io"), VERSION)
        for invalid in INVALID_TAGS:
            with (
                self.subTest(tag=invalid),
                self.assertRaisesRegex(ValueError, "stable"),
            ):
                validate(invalid, REVISION, "ghcr.io")
        with self.assertRaisesRegex(ValueError, "loopback"):
            validate(TAG, REVISION, "registry.example.org")

    @patch("tools.release.subprocess.run")
    def test_public_pull_uses_no_publisher_credentials(self, command):
        command.side_effect = subprocess.CalledProcessError(1, ["crane"])
        with self.assertRaisesRegex(RuntimeError, "Anonymous pull failed"):
            verify_public("ghcr.io/example/arc:1.0.0", "sha256:" + "1" * 64)
        env = command.call_args.kwargs["env"]
        self.assertEqual(set(env), {"PATH", "HOME", "DOCKER_CONFIG"})
        self.assertEqual(env["DOCKER_CONFIG"], env["HOME"])

    @patch("tools.release.subprocess.run")
    def test_permission_and_transport_errors_are_not_missing_tags(self, command):
        for message in ("DENIED: access denied (HTTP 403)", "connection timed out"):
            command.return_value = subprocess.CompletedProcess([], 1, "", message)
            with self.assertRaises(RuntimeError):
                exists("example", "digest")
