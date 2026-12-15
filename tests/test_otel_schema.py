"""Validate Collector mode boundaries against the installation XRD."""

import subprocess
import unittest

import yaml
from test_installation import PACKAGE, example
from test_managed_otel import (
    ENDPOINT_ONLY,
    EXISTING,
    LEGACY_EXISTING,
    MANAGED,
    installation,
)


class CollectorSchemaTests(unittest.TestCase):
    def validate(self, settings, valid, *, services_only=False):
        request = installation(settings)
        if services_only:
            request["spec"]["components"] = [example()["spec"]["components"][1]]
        self.validate_request(request, valid)

    def validate_request(self, request, valid):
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
            input=yaml.safe_dump(request),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode == 0, valid, result.stdout + result.stderr)
        if not valid:
            self.assertIn("1 failure cases", result.stdout)

    def test_installation_examples(self):
        for name in ("managed-telemetry", "installation", "shared-controller"):
            with self.subTest(example=name):
                source = PACKAGE / f"examples/{name}.yaml.tmpl"
                self.validate_request(yaml.safe_load(source.read_text()), True)

    def test_supported_modes(self):
        for settings in (
            {},
            {"mode": "Existing"},
            dict(ENDPOINT_ONLY, mode="Managed"),
            {"mode": "Disabled"},
            LEGACY_EXISTING,
            EXISTING,
            MANAGED,
            dict(MANAGED, clusterDomain="cluster.test", caConfigMapRef={"name": "ca"}),
        ):
            with self.subTest(settings=settings):
                self.validate(settings, True)

    def test_installations_need_no_scraper_settings(self):
        self.validate(None, True)
        self.validate(None, True, services_only=True)

    def test_settings_cannot_cross_ownership_boundaries(self):
        for settings in (
            ENDPOINT_ONLY,
            {"mode": "Managed", "controllerNamespace": "arc-systems"},
            {"mode": "Existing", "agentNamespace": "telemetry"},
            {"mode": "Existing", "manageAgentEgress": True},
            {"mode": "Disabled", "controllerNamespace": "arc-systems"},
            dict(ENDPOINT_ONLY, mode="Disabled"),
            dict(EXISTING, mode="Managed"),
            dict(ENDPOINT_ONLY, agentLabels={"app": "otel"}, agentNamespace="otel"),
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
