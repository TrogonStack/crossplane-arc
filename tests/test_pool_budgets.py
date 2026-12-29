"""Validate resource budgets through the pool schema and pinned ARC chart."""

import unittest

from test_compositions import chart_objects
from test_runner_pool import compose, example
from test_runner_pool_schema import validate


def budget():
    return {
        "requests": {"cpu": "1500m", "memory": "2048Mi", "ephemeral-storage": "4Gi"},
        "limits": {"cpu": "4", "memory": "2Gi", "ephemeral-storage": "60Gi"},
    }


class PoolBudgetTests(unittest.TestCase):
    def test_custom_budgets_reach_distinct_containers(self):
        request = example(docker=True)
        spec = request["spec"]
        del spec["runner"]["size"]
        spec["runner"]["resources"] = budget()
        spec["docker"]["resources"] = budget()
        spec["docker"]["resources"]["limits"]["cpu"] = "8"
        spec["docker"]["resources"]["limits"]["memory"] = "10Gi"
        result = validate(request)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        objects = {obj["kind"]: obj for obj in chart_objects(compose(request))}
        pod = objects["AutoscalingRunnerSet"]["spec"]["template"]["spec"]
        (runner,) = pod["containers"]
        _, init, daemon = pod["initContainers"]
        self.assertEqual(runner["resources"], spec["runner"]["resources"])
        self.assertEqual(daemon["resources"], spec["docker"]["resources"])
        self.assertEqual(init["resources"]["limits"]["memory"], "512Mi")

        (cpu,) = [e for e in runner["env"] if e["name"] == "RUNNER_JOB_CPUS"]
        self.assertEqual(
            cpu["valueFrom"]["resourceFieldRef"],
            {"containerName": "runner", "resource": "limits.cpu", "divisor": "1"},
        )
        for other in (init, daemon):
            self.assertNotIn(
                "RUNNER_JOB_CPUS", {e["name"] for e in other.get("env", [])}
            )

    def test_millicores_are_not_rounded_up_to_whole_job_cpus(self):
        for limit, cores in (("250m", "0.250"), ("1501m", "1.501")):
            with self.subTest(limit=limit):
                request = example(docker=True)
                runner = request["spec"]["runner"]
                del runner["size"]
                runner["resources"] = budget()
                runner["resources"]["requests"]["cpu"] = "200m"
                runner["resources"]["limits"]["cpu"] = limit
                objects = {obj["kind"]: obj for obj in chart_objects(compose(request))}
                pod = objects["AutoscalingRunnerSet"]["spec"]["template"]["spec"]
                (container,) = pod["containers"]
                (cpu,) = [e for e in container["env"] if e["name"] == "RUNNER_JOB_CPUS"]
                self.assertEqual(cpu, {"name": "RUNNER_JOB_CPUS", "value": cores})

    def test_presets_and_explicit_resources_can_coexist_across_containers(self):
        request = example(docker=True)
        request["spec"]["docker"]["resources"] = budget()
        values = compose(request)["spec"]["forProvider"]["values"]
        pod = values["template"]["spec"]
        self.assertEqual(pod["containers"][0]["resources"]["limits"]["memory"], "8Gi")
        self.assertEqual(pod["initContainers"][-1]["resources"], budget())

    def test_invalid_budgets(self):
        for container in ("runner", "docker"):
            for field, value in [
                ("cpu", "4001m"),
                ("cpu", "0"),
                ("cpu", "1Gi"),
                ("memory", "2049Mi"),
                ("memory", "-1Mi"),
                ("ephemeral-storage", "61Gi"),
                ("ephemeral-storage", "100m"),
                ("ephemeral-storage", None),
                ("unsupported", "1"),
                ("size", "medium"),
            ]:
                with self.subTest(container=container, field=field, value=value):
                    request = example(docker=container == "docker")
                    target = request["spec"][container]
                    target["resources"] = budget()
                    requests = target["resources"]["requests"]
                    if field == "size":
                        target["size"] = value
                    elif value is None:
                        del requests[field]
                    else:
                        requests[field] = value
                    result = validate(request)
                    self.assertNotEqual(result.returncode, 0, result.stdout)
                    self.assertIn("1 failure cases", result.stdout)
