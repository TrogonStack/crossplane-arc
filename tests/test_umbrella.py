"""Inspect the OCI artifacts that Crossplane resolves from one Configuration."""

import gzip
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from render import PACKAGES

from tools.release import package_metadata

CHILDREN = {
    "arc": ["ARCController", "ARCRunnerScaleSet", "ARCRunnerPool"],
    "arc-installation": ["ARCInstallation"],
    "arc-services": ["ARCBuildKit", "ARCRegistryMirror", "ARCActionsCache"],
}


def extract(name):
    with tempfile.TemporaryDirectory() as folder:
        archive = Path(folder) / f"{name}.xpkg"
        output = archive.with_suffix(".gz")
        subprocess.run(
            [
                "crossplane",
                "xpkg",
                "build",
                "--package-root",
                PACKAGES / name,
                "--ignore",
                "render/*.yaml,setup/*.yaml",
                "--package-file",
                archive,
            ],
            check=True,
        )
        subprocess.run(
            ["crossplane", "xpkg", "extract", "--from-xpkg", archive, "-o", output],
            check=True,
        )
        with gzip.open(output) as stream:
            return [doc for doc in yaml.safe_load_all(stream) if doc]


class UmbrellaTests(unittest.TestCase):
    def test_umbrella_only_depends_on_portable_configurations(self):
        example = PACKAGES / "crossplane-arc/examples/configuration.yaml.tmpl"
        install = yaml.safe_load(example.read_text())
        prefix = "ghcr.io/trogonstack/crossplane/crossplane-arc/"
        version = install["metadata"]["labels"]["app.kubernetes.io/version"]
        self.assertEqual(
            install["spec"]["package"], prefix + "crossplane-arc@sha256:<digest>"
        )
        private = yaml.safe_load(
            example.with_name("private-registry.yaml.tmpl").read_text()
        )
        self.assertEqual(private["kind"], "ImageConfig")
        self.assertEqual(
            private["spec"]["matchImages"], [{"type": "Prefix", "prefix": prefix}]
        )
        self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertFalse(install["spec"].get("skipDependencyResolution"))
        pins = {name: "sha256:" + str(i) * 64 for i, name in enumerate(CHILDREN)}
        umbrella = package_metadata("crossplane-arc", pins)
        self.assertEqual(umbrella["kind"], "Configuration")
        self.assertCountEqual(
            umbrella["spec"]["dependsOn"],
            [
                {
                    "apiVersion": "pkg.crossplane.io/v1",
                    "kind": "Configuration",
                    "package": prefix + child,
                    "version": pins[child],
                }
                for child in CHILDREN
            ],
        )

    def test_one_owner_per_api_and_one_pin_per_runtime(self):
        objects = set()
        pins = {}
        functions = set()
        for child, kinds in CHILDREN.items():
            metadata, *resources = extract(child)
            self.assertEqual(metadata["kind"], "Configuration")
            self.assertEqual(metadata["metadata"]["name"], child)
            deps = metadata["spec"]["dependsOn"]
            self.assertEqual(len(deps), len({dep["package"] for dep in deps}))
            for dep in deps:
                self.assertEqual(dep["apiVersion"], "pkg.crossplane.io/v1")
                self.assertRegex(dep["version"], r"^sha256:[a-f0-9]{64}$")
                self.assertEqual(pins.setdefault(dep["package"], dep), dep)
            definitions, compositions = [], []
            for obj in resources:
                key = (obj["kind"], obj["metadata"]["name"])
                self.assertNotIn(key, objects)
                objects.add(key)
                spec = obj["spec"]
                if obj["kind"] == "CompositeResourceDefinition":
                    definitions.append(spec["names"]["kind"])
                else:
                    self.assertEqual(obj["kind"], "Composition")
                    compositions.append(spec["compositeTypeRef"]["kind"])
                    functions.update(s["functionRef"]["name"] for s in spec["pipeline"])
            self.assertCountEqual(definitions, kinds)
            self.assertCountEqual(compositions, kinds)
        prefix = "xpkg.crossplane.io/crossplane-contrib/"
        expected = {prefix + "provider-helm": "Provider"}
        for name in functions:
            self.assertTrue(name.startswith("crossplane-contrib-function-"))
            expected[prefix + name.removeprefix("crossplane-contrib-")] = "Function"
        self.assertEqual({k: v["kind"] for k, v in pins.items()}, expected)
