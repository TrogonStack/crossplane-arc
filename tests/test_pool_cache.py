"""Verify the optional runner cache contract without pushing cache layers."""

import json
import os
import subprocess
import unittest

from test_compositions import chart_objects
from test_runner_pool import ARC, compose, example
from test_runner_pool_schema import validate

ACTIONS = {"resultsUrl": "https://cache.example.org:8443/results/"}
BUILDKIT = {"repositoryPrefix": "registry.example.org:5443/project/build-cache"}


def runner_env(pod):
    return {item["name"]: item.get("value") for item in pod["containers"][0]["env"]}


class PoolCacheTests(unittest.TestCase):
    def test_restricted_pool_only_gains_the_actions_endpoint(self):
        request = example()
        expected = compose(request)
        (runner,) = expected["spec"]["forProvider"]["values"]["template"]["spec"][
            "containers"
        ]
        self.assertNotIn("env", runner)
        runner["env"] = [
            {"name": "CUSTOM_ACTIONS_RESULTS_URL", "value": ACTIONS["resultsUrl"]}
        ]
        request["spec"]["cache"] = {"actions": ACTIONS}
        result = validate(request)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Compare the entire release, so the pod gains no mount or privilege.
        self.assertEqual(compose(request), expected)

    def test_opt_in_only_on_the_runner(self):
        request = example(docker=True)
        request["spec"]["cache"] = {"buildkit": BUILDKIT, "actions": ACTIONS}
        result = validate(request)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        chart = {obj["kind"]: obj for obj in chart_objects(compose(request))}
        scale_set = chart["AutoscalingRunnerSet"]["spec"]
        pod = scale_set["template"]["spec"]
        env = runner_env(pod)
        self.assertEqual(env["CUSTOM_ACTIONS_RESULTS_URL"], ACTIONS["resultsUrl"])
        self.assertEqual(
            env["ARC_BUILDKIT_CACHE_REPOSITORY"],
            BUILDKIT["repositoryPrefix"] + "/arc-trusted/ci-docker",
        )
        for other in [pod["initContainers"], scale_set["listenerTemplate"]]:
            self.assertNotIn("CUSTOM_ACTIONS_RESULTS_URL", json.dumps(other))
            self.assertNotIn("ARC_BUILDKIT_CACHE_REPOSITORY", json.dumps(other))
        for volume in pod["volumes"]:
            self.assertNotIn("hostPath", volume)
            self.assertNotIn("persistentVolumeClaim", volume)

    def test_cache_settings_are_independent_and_scoped(self):
        request = example(docker=True)
        request["metadata"].update(namespace="other", name="second")
        for cache in [{}, {"actions": ACTIONS}, {"buildkit": BUILDKIT}]:
            with self.subTest(cache=cache):
                if cache:
                    request["spec"]["cache"] = cache
                values = compose(request)["spec"]["forProvider"]["values"]
                env = runner_env(values["template"]["spec"])
                self.assertEqual(
                    "CUSTOM_ACTIONS_RESULTS_URL" in env, "actions" in cache
                )
                self.assertEqual(
                    "ARC_BUILDKIT_CACHE_REPOSITORY" in env, "buildkit" in cache
                )
                if "buildkit" in cache:
                    self.assertEqual(
                        env["ARC_BUILDKIT_CACHE_REPOSITORY"],
                        BUILDKIT["repositoryPrefix"] + "/other/second",
                    )

    def test_http_is_only_for_a_service_in_the_cluster(self):
        for url, accepted in [
            ("http://actions-cache.actions-cache.svc/", True),
            ("http://actions-cache.actions-cache.svc:80/", True),
            ("http://actions-cache.actions-cache.svc.cluster.local/", True),
            ("http://cache.example.org/", False),
            ("http://actions-cache.svc/", False),
            ("http://actions-cache.actions-cache.svc.example.org/", False),
            ("http://actions-cache.actions-cache.svc.cluster.local.example.org/", False),
            ("http://actions-cache.actions-cache.svc@example.org/", False),
            ("http://actions-cache.actions-cache/", False),
        ]:
            with self.subTest(url=url):
                request = example(docker=True)
                request["spec"]["cache"] = {"actions": {"resultsUrl": url}}
                result = validate(request)
                self.assertEqual(
                    result.returncode == 0, accepted, result.stdout + result.stderr
                )
                if accepted:
                    values = compose(request)["spec"]["forProvider"]["values"]
                    env = runner_env(values["template"]["spec"])
                    self.assertEqual(env["CUSTOM_ACTIONS_RESULTS_URL"], url)

    def test_invalid_cache_settings(self):
        for trusted, cache in [
            (False, {"buildkit": BUILDKIT}),
            (False, {"actions": ACTIONS, "buildkit": BUILDKIT}),
            (True, {}),
            (True, {"buildkit": {}}),
            (True, {"actions": {"resultsUrl": "http://cache.example.org/"}}),
            (True, {"actions": {"resultsUrl": "https://cache.example.org/path"}}),
            (True, {"actions": {"resultsUrl": "https://cache.example.org:70000/"}}),
            (True, {"actions": {"resultsUrl": "https://cache.example.org/?q=1"}}),
            (True, {"buildkit": {"repositoryPrefix": "registry.example.org/cache:v1"}}),
            (
                True,
                {"buildkit": {"repositoryPrefix": "registry.example.org/cache,x=y"}},
            ),
            (True, {"buildkit": {"repositoryPrefix": "registry.example.org/../other"}}),
            (
                True,
                {"buildkit": {"repositoryPrefix": "registry.example.org/" + "x" * 145}},
            ),
        ]:
            with self.subTest(trusted=trusted, cache=cache):
                request = example(docker=trusted)
                request["spec"]["cache"] = cache
                result = validate(request)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("1 failure cases", result.stdout)

    def test_bake_cache_import_and_export(self):
        command = [
            "docker",
            "buildx",
            "bake",
            "--print",
            "-f",
            ARC.parents[1] / "tools/runner-cache.hcl",
        ]
        repo = BUILDKIT["repositoryPrefix"] + "/arc-trusted/ci-docker"
        env = dict(
            os.environ,
            ARC_BUILDKIT_CACHE_REPOSITORY=repo,
            GITHUB_REPOSITORY_ID="12345",
            ARC_CACHE_SCOPE="api-arm64",
        )
        target = json.loads(subprocess.check_output(command, env=env))["target"][
            "default"
        ]
        cache = {"type": "registry", "ref": repo + ":12345-api-arm64"}
        self.assertEqual(target["cache-from"], [cache])
        self.assertEqual(target["cache-to"], [dict(cache, mode="max")])
        for key, value in [
            ("ARC_BUILDKIT_CACHE_REPOSITORY", ""),
            ("ARC_BUILDKIT_CACHE_REPOSITORY", repo + ",type=local"),
            ("GITHUB_REPOSITORY_ID", ""),
            ("ARC_CACHE_SCOPE", "api,invalid"),
        ]:
            result = subprocess.run(
                command, check=False, env={**env, key: value}, capture_output=True
            )
            self.assertNotEqual(result.returncode, 0)
