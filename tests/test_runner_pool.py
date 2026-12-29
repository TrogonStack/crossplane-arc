"""Render the secure pool API through both Crossplane and the upstream chart."""

import json
import subprocess
import unittest

import yaml
from render import PACKAGES, render_request
from test_compositions import chart_objects

from tools import bootstrap

ARC = PACKAGES / "arc"


def example(docker=False):
    name = "runner-pool-docker" if docker else "runner-pool"
    return yaml.safe_load((ARC / "examples" / f"{name}.yaml.tmpl").read_text())


def compose(request):
    _, (release,) = render_request(ARC, request, "runner-pool")
    return release


class RunnerPoolTests(unittest.TestCase):
    def assert_limits(self, container):
        for bound in ("requests", "limits"):
            self.assertEqual(
                set(container["resources"][bound]),
                {"cpu", "memory", "ephemeral-storage"},
            )

    def assert_hardened(self, container):
        self.assert_limits(container)
        ctx = container["securityContext"]
        self.assertFalse(ctx.get("privileged", False))
        self.assertFalse(ctx["allowPrivilegeEscalation"])
        self.assertEqual(ctx["capabilities"], {"drop": ["ALL"]})

    def pod(self, request):
        release = compose(request)
        spec = release["spec"]
        self.assertEqual(
            spec["providerConfigRef"], {"kind": "ProviderConfig", "name": "in-cluster"}
        )
        params = spec["forProvider"]
        self.assertTrue(params["skipCreateNamespace"] and params["skipCRDs"])
        self.assertNotIn("patchesFrom", params)
        self.assertNotIn("containerMode", params["values"])
        self.assertEqual(
            bootstrap.chart_ref(bootstrap.POOL),
            "{repository}/{name}@{digest}".format(**params["chart"]),
        )
        chart = {obj["kind"]: obj for obj in chart_objects(release)}
        scale_set = chart["AutoscalingRunnerSet"]["spec"]
        self.assertEqual(scale_set["runnerScaleSetName"], request["metadata"]["name"])
        self.assertEqual(
            scale_set["minRunners"], request["spec"]["capacity"].get("min", 0)
        )
        self.assertEqual(scale_set["maxRunners"], request["spec"]["capacity"]["max"])
        listener = scale_set["listenerTemplate"]["spec"]
        self.assertTrue(listener["securityContext"]["runAsNonRoot"])
        self.assertEqual(
            listener["securityContext"]["seccompProfile"]["type"], "RuntimeDefault"
        )
        self.assert_hardened(listener["containers"][0])
        if "listener" in request["spec"]:
            self.assertEqual(listener["volumes"][0]["configMap"]["name"], "public-ca")
            self.assertTrue(listener["containers"][0]["volumeMounts"][0]["readOnly"])
        else:
            self.assertNotIn("volumes", listener)
        self.assertTrue(
            listener["containers"][0]["securityContext"]["readOnlyRootFilesystem"]
        )
        pod = scale_set["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertFalse(pod["enableServiceLinks"])
        self.assertEqual(
            pod["serviceAccountName"], chart["ServiceAccount"]["metadata"]["name"]
        )
        self.assertEqual(
            pod["securityContext"]["seccompProfile"]["type"], "RuntimeDefault"
        )
        self.assertFalse(any("hostPath" in v for v in pod.get("volumes", [])))
        (runner,) = pod["containers"]
        self.assert_hardened(runner)
        self.assertTrue(runner["securityContext"]["runAsNonRoot"])
        self.assertEqual(runner["image"], request["spec"]["runner"]["image"])
        return pod

    def test_restricted_by_default_and_can_drain(self):
        request = example()
        request["spec"]["capacity"]["max"] = 0
        pod = self.pod(request)
        self.assertFalse(pod.get("initContainers"))
        self.assertFalse(pod.get("volumes"))
        runner = pod["containers"][0]
        self.assertEqual(runner["securityContext"]["runAsUser"], 1001)
        self.assertNotIn("DOCKER_HOST", {e["name"] for e in runner.get("env", [])})
        self.assertEqual(runner["resources"]["limits"]["cpu"], "2")

    def test_startup_metric_stays_small(self):
        release = compose(example())
        (scale_set,) = [
            r["spec"]
            for r in chart_objects(release)
            if r["kind"] == "AutoscalingRunnerSet"
        ]
        metrics = scale_set["listenerMetrics"]
        startup = metrics["histograms"]["gha_job_startup_duration_seconds"]
        self.assertEqual(startup["labels"], [])
        self.assertLess(len(startup["buckets"]), 10)
        # The list replaces ARC's own, so every metric it exports must be here.
        self.assertEqual(
            {name for kind in metrics.values() for name in kind},
            {
                "gha_assigned_jobs",
                "gha_busy_runners",
                "gha_completed_jobs_total",
                "gha_desired_runners",
                "gha_idle_runners",
                "gha_job_execution_duration_seconds",
                "gha_job_startup_duration_seconds",
                "gha_max_runners",
                "gha_min_runners",
                "gha_registered_runners",
                "gha_running_jobs",
                "gha_started_jobs_total",
            },
        )
        for gauge in metrics["gauges"].values():
            self.assertIn("name", gauge["labels"])

    def test_listener_tolerations_leave_the_runner_pod_alone(self):
        def specs(request):
            objects = {obj["kind"]: obj for obj in chart_objects(compose(request))}
            scale = objects["AutoscalingRunnerSet"]["spec"]
            return scale["listenerTemplate"]["spec"], scale["template"]["spec"]

        request = example()
        plain, runner = specs(request)
        self.assertNotIn("tolerations", plain)
        tolerations = [
            {"key": "CriticalAddonsOnly", "operator": "Exists"},
            {"key": "team", "operator": "Equal", "value": "ci", "effect": "NoSchedule"},
        ]
        request["spec"]["listener"] = {"tolerations": tolerations}
        listener, unchanged = specs(request)
        self.assertEqual(listener.pop("tolerations"), tolerations)
        self.assertEqual(listener, plain)
        self.assertEqual(unchanged, runner)

    def test_trusted_docker_uses_only_pod_local_volumes_and_a_tls_mirror(self):
        request = example(docker=True)
        spec = request["spec"]
        spec["listener"] = {"caConfigMapRef": {"name": "public-ca"}}
        spec["runner"]["uid"] = 2000
        spec["docker"].update(
            size="large",
            mirror={
                "host": "mirror.example.org",
                "port": 5443,
                "caConfigMapRef": {"name": "mirror-ca"},
            },
        )
        pod = self.pod(request)
        self.assertEqual(pod["nodeSelector"], {"workload": "trusted-ci"})
        self.assertEqual(
            pod["tolerations"],
            [
                {
                    "key": "workload",
                    "operator": "Equal",
                    "value": "trusted-ci",
                    "effect": "NoSchedule",
                }
            ],
        )
        runner = pod["containers"][0]
        self.assertEqual(runner["securityContext"]["runAsUser"], 2000)
        self.assertEqual(pod["securityContext"]["fsGroup"], 2000)
        _, init, daemon = pod["initContainers"]
        self.assert_hardened(init)
        self.assertEqual(init["image"], runner["image"])
        self.assertEqual(init["securityContext"], runner["securityContext"])
        self.assert_limits(daemon)
        self.assertEqual(daemon["resources"]["limits"]["cpu"], "8")
        self.assertEqual(daemon["name"], "dind")
        self.assertEqual(daemon["image"], spec["docker"]["image"])
        self.assertEqual(daemon["restartPolicy"], "Always")
        self.assertEqual(daemon["startupProbe"]["exec"]["command"], ["docker", "info"])
        self.assertEqual(
            daemon["args"],
            [
                "dockerd",
                "--host=unix:///var/run/docker.sock",
                "--group=$(DOCKER_GROUP_GID)",
                "--registry-mirror=https://mirror.example.org:5443",
            ],
        )
        mounts = {m["name"]: m for m in daemon["volumeMounts"]}
        self.assertTrue(mounts["mirror-ca"]["readOnly"])
        self.assertEqual(
            mounts["mirror-ca"]["mountPath"],
            "/etc/docker/certs.d/mirror.example.org:5443",
        )
        self.assertEqual(
            {m["name"] for m in runner["volumeMounts"]}, {"work", "dind-sock"}
        )
        self.assertEqual(
            {v["name"] for v in pod["volumes"] if "emptyDir" in v},
            {"work", "dind-sock", "dind-externals"},
        )
        self.assertEqual(
            pod["volumes"][-1]["configMap"]["items"],
            [{"key": "ca.crt", "path": "ca.crt"}],
        )

    def test_unprivileged_docker_has_no_power_over_the_node(self):
        request = example(docker=True)
        pod = self.pod(request)
        request["spec"]["docker"]["mode"] = "unprivileged"
        self.assertEqual(self.pod(request), pod)
        request["spec"]["docker"]["mode"] = "privileged"
        shared = self.pod(request)
        self.assertNotIn("hostUsers", shared)
        self.assertNotIn("runtimeClassName", shared)
        self.assertTrue(shared["initContainers"][1]["securityContext"]["privileged"])
        self.assertNotIn("command", shared["initContainers"][1])
        self.assertFalse(pod["hostUsers"])
        self.assertEqual(pod["runtimeClassName"], "arc-docker")
        self.assertEqual(pod["containers"], shared["containers"])
        self.assertEqual(pod["volumes"], shared["volumes"])
        writable_sys, init, daemon = pod["initContainers"]
        self.assert_limits(writable_sys)
        self.assertTrue(writable_sys["securityContext"]["privileged"])
        self.assertNotIn("volumeMounts", writable_sys)
        self.assertEqual(init, shared["initContainers"][0])
        # A privileged daemon would see the node's cgroup tree and fail to start.
        self.assertFalse(daemon["securityContext"]["privileged"])
        self.assertEqual(daemon["securityContext"]["procMount"], "Unmasked")
        self.assertIn('exec dockerd-entrypoint.sh "$@"', daemon["command"][-2])
        for field in ("args", "env", "image", "resources", "volumeMounts"):
            self.assertEqual(daemon[field], shared["initContainers"][1][field])

    def test_an_older_privileged_pool_must_choose_its_mode(self):
        request = example(docker=True)

        def update(live):
            _, (release,) = render_request(ARC, request, "runner-pool", observed=[live])
            return release["spec"]["forProvider"]["values"]["template"]["spec"]

        request["spec"]["docker"]["mode"] = "privileged"
        privileged = compose(request)
        del request["spec"]["docker"]["mode"]
        unprivileged = compose(request)
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            update(privileged)
        self.assertIn("Set docker.mode", caught.exception.stderr)
        self.assertFalse(update(unprivileged)["hostUsers"])
        for mode in ("privileged", "unprivileged"):
            request["spec"]["docker"]["mode"] = mode
            self.assertEqual("hostUsers" in update(privileged), mode == "unprivileged")

    def test_bootstrap_uses_namespace_only_permissions(self):
        for request in (example(), example(docker=True)):
            source = [request]
            definitions, releases = bootstrap.selected(source)
            self.assertEqual(list(bootstrap.permissions(definitions, source)), [])
            ns = request["metadata"]["namespace"]
            (config,) = bootstrap.configs(source, releases)
            self.assertEqual(config["metadata"]["namespace"], ns)
            role, binding = bootstrap.access(releases, "control", "installer", "pool")
            self.assertEqual(role["kind"], "Role")
            self.assertEqual(role["metadata"]["namespace"], ns)
            self.assertNotIn("configmaps", json.dumps(role))
            self.assertEqual(
                binding["subjects"],
                [
                    {
                        "kind": "ServiceAccount",
                        "namespace": "control",
                        "name": "installer",
                    }
                ],
            )
