"""Validate Collector mode boundaries against the installation XRD."""

import subprocess
import unittest

import yaml
from test_installation import PACKAGE
from test_managed_otel import EXISTING, MANAGED, installation


class CollectorSchemaTests(unittest.TestCase):
    def validate(self, settings, valid):
        result = subprocess.run(
            [
                "crossplane",
                "resource",
                "validate",
                "--error-on-missing-schemas",
                PACKAGE / "apis/definition.yaml",
                "-",
            ],
            check=False,
            input=yaml.safe_dump(installation(settings)),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode == 0, valid, result.stdout + result.stderr)
        if not valid:
            self.assertIn("1 failure cases", result.stdout)

    def test_supported_modes(self):
        legacy = {k: v for k, v in EXISTING.items() if k != "mode"}
        for settings in (
            None,
            {"mode": "Disabled"},
            legacy,
            EXISTING,
            MANAGED,
            dict(MANAGED, clusterDomain="cluster.test", caConfigMapRef={"name": "ca"}),
        ):
            with self.subTest(settings=settings):
                self.validate(settings, True)

    def test_settings_cannot_cross_ownership_boundaries(self):
        for settings in (
            {},
            {"mode": "Managed", "controllerNamespace": "arc-systems"},
            {"mode": "Existing", "controllerNamespace": "arc-systems"},
            dict(EXISTING, mode="Disabled"),
            dict(EXISTING, agentLabels={}),
            dict(EXISTING, endpoint="gateway:4317"),
            dict(EXISTING, caConfigMapRef={"name": "ca"}),
            dict(MANAGED, agentLabels={"app": "otel"}),
            dict(MANAGED, manageAgentEgress=True),
            dict(MANAGED, caConfigMapRef={"name": "../ca"}),
            dict(MANAGED, clusterDomain="bad..name"),
            dict(MANAGED, endpoint="https://gateway:4317"),
            dict(MANAGED, endpoint="user@gateway:4317"),
            dict(MANAGED, endpoint="gateway:65536"),
            dict(MANAGED, endpoint="gateway:0"),
            dict(MANAGED, endpoint="gateway:4317/path"),
        ):
            with self.subTest(settings=settings):
                self.validate(settings, False)
