"""Exercise the XRD with Kubernetes schema and CEL validation."""

import subprocess
import unittest

import yaml
from test_runner_pool import ARC, compose, example


def validate(request):
    return subprocess.run(
        [
            "crossplane",
            "resource",
            "validate",
            "--error-on-missing-schemas",
            ARC / "apis/runner-pool/definition.yaml",
            "-",
        ],
        check=False,
        input=yaml.safe_dump(request),
        text=True,
        capture_output=True,
    )


class PoolSchemaTests(unittest.TestCase):
    def test_valid_inputs(self):
        restricted, trusted = example(), example(docker=True)
        org = example()
        org["spec"]["github"] = trusted["spec"]["github"]
        trusted["spec"]["docker"]["mirror"] = {
            "host": "mirror.example.org",
            "port": 5443,
            "caConfigMapRef": {"name": "mirror-ca"},
        }
        org["spec"]["listener"] = {
            "tolerations": [
                {"key": "CriticalAddonsOnly", "operator": "Exists"},
                {"key": "example.org/team", "value": "ci", "effect": "NoExecute"},
            ]
        }
        privileged = example(docker=True)
        privileged["spec"]["docker"]["mode"] = "privileged"
        for request in (restricted, trusted, privileged, org):
            result = validate(request)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_mirror_scheme(self):
        service = "registry-mirror.registry-mirror.svc"
        for mirror, expected in (
            ({"host": "mirror.example.org"}, "https://mirror.example.org"),
            (
                {"host": "mirror.example.org", "scheme": "HTTPS"},
                "https://mirror.example.org",
            ),
            (
                {"host": service, "port": 5000, "scheme": "HTTP"},
                f"http://{service}:5000",
            ),
            (
                {"host": f"{service}.cluster.local", "scheme": "HTTP"},
                f"http://{service}.cluster.local",
            ),
        ):
            with self.subTest(mirror=mirror):
                request = example(docker=True)
                request["spec"]["docker"]["mirror"] = mirror
                result = validate(request)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                values = compose(request)["spec"]["forProvider"]["values"]
                *_, daemon = values["template"]["spec"]["initContainers"]
                self.assertEqual(
                    [a for a in daemon["args"] if "registry" in a],
                    [f"--registry-mirror={expected}"],
                )

    def test_rejected_requests(self):
        cases = [
            (False, "runner.image", None),
            (False, "runner.image", "actions-runner:latest"),
            (False, "runner.uid", 0),
            (False, "runner.karpenterDoNotDisrupt", "false"),
            (False, "runner.karpenterCapacityType", "cheapest"),
            (False, "runner.karpenterCapacityType", ""),
            (True, "runner.karpenterCapacityType", ["spot", "on-demand"]),
            (False, "runner.toolStorage", "persistent"),
            (False, "listener", {}),
            (False, "listener", {"tolerations": []}),
            (False, "listener", {"tolerations": [{"operator": "Exists"}]}),
            (False, "listener", {"tolerations": [{"key": "team"}]}),
            (
                False,
                "listener",
                {"tolerations": [{"key": "team", "operator": "Exists", "value": "ci"}]},
            ),
            (
                False,
                "listener",
                {"tolerations": [{"key": "team", "value": "ci", "effect": "Never"}]},
            ),
            (True, "runner.toolStorage", {"mountPath": "/data"}),
            (True, "runner.env", [{"name": "CARGO_HOME", "value": "/data"}]),
            (False, "runner.annotations", {"example.org/arbitrary": "true"}),
            (False, "runner.profile", "unknown"),
            (False, "runner.size", "unlimited"),
            (False, "capacity.max", None),
            (False, "capacity.min", 3),
            (False, "providerConfigRef", None),
            (False, "controllerServiceAccount.name", "default"),
            (False, "github.secretRef", None),
            (False, "github.secretRef.name", "null"),
            (False, "github.url", "http://github.com/example-org/repo"),
            (False, "github.url", "https://github.com/example-org"),
            (False, "github.runnerGroup", "org-only"),
            (False, "docker", example(True)["spec"]["docker"]),
            (
                False,
                "monitoring",
                {
                    "installation": "ci",
                    "listenerAnnotations": {"example.org/unsupported": "true"},
                },
            ),
            (False, "values", {"template": {}}),
            (False, "patchesFrom", []),
            (False, "runner.serviceAccountName", "default"),
            (False, "runner.volumes", [{"hostPath": {"path": "/data"}}]),
            (True, "docker", None),
            (True, "docker.image", "docker:dind"),
            (True, "docker.args", ["--debug"]),
            (True, "docker.mode", "Unprivileged"),
            (True, "docker.mode", True),
            (False, "docker", {"mode": "unprivileged"}),
            (True, "docker.command", ["sh"]),
            (True, "docker.mirror", {"host": "http://mirror.example.org"}),
            (True, "docker.mirror", {"host": "mirror.example.org", "port": 65536}),
            (True, "docker.mirror", {"host": "mirror.example.org", "scheme": "HTTP"}),
            (True, "docker.mirror", {"host": "mirror.svc", "scheme": "HTTP"}),
            (True, "docker.mirror", {"host": "a.b.svc.example.org", "scheme": "HTTP"}),
            (
                True,
                "docker.mirror",
                {"host": "a.b.svc", "scheme": "HTTP", "caConfigMapRef": {"name": "ca"}},
            ),
            (True, "docker.mirror", {"host": "mirror.example.org", "scheme": "http"}),
            (True, "github.runnerGroup", None),
            (True, "github.runnerGroup", "Default"),
            (True, "github.runnerGroup", "NULL"),
            (True, "scheduling", None),
        ]
        for docker, field, value in cases:
            with self.subTest(docker=docker, field=field, value=value):
                request = example(docker)
                item = request["spec"]
                *parents, key = field.split(".")
                for parent in parents:
                    item = item[parent]
                if value is None:
                    del item[key]
                else:
                    item[key] = value
                result = validate(request)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("1 failure cases", result.stdout)
