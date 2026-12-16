"""Exercise the runner watch filter with synthetic kubectl events."""

import json
import subprocess
import unittest
from pathlib import Path

FILTER = Path(__file__).resolve().parents[1] / "tools/runner-status.jq"


def watch(*events):
    return subprocess.run(
        ["jq", "--unbuffered", "-c", "-f", FILTER],
        check=False,
        input="\n".join(map(json.dumps, events)),
        capture_output=True,
        text=True,
    )


class RunnerStatusTests(unittest.TestCase):
    def observe(self, spec, *conditions):
        pod = {
            "kind": "Pod",
            "metadata": {"uid": "worker-a", "labels": {"other": "omit-me"}},
            "spec": spec,
            "status": {"conditions": conditions},
        }
        result = watch({"type": "ADDED", "object": pod})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("omit-me", result.stdout + result.stderr)
        return json.loads(result.stdout)

    def test_capacity_before_container_status_exists(self):
        limits = {"cpu": "4", "memory": "10Gi", "ephemeral-storage": "40Gi"}
        requests = {"cpu": "500m", "memory": "2Gi"}
        runner = {"limits": {**limits, "example.org/other": "1"}}
        spec = {
            "containers": [
                {"name": "runner", "resources": runner},
                {"name": "omit-me", "resources": {"limits": limits}},
            ],
            "initContainers": [
                {"name": "init-dind-externals"},
                {"name": "dind", "resources": {"requests": requests}},
            ],
        }
        report = self.observe(spec)
        self.assertEqual(report["uid"], "worker-a")
        self.assertEqual(
            report["resources"],
            {
                "runner": {"requests": {}, "limits": limits},
                "dind": {"requests": requests, "limits": {}},
                "init-dind-externals": {"requests": {}, "limits": {}},
            },
        )

    def test_only_failed_scheduling_marks_a_pod_unschedulable(self):
        failed = {
            "type": "PodScheduled",
            "status": "False",
            "reason": "Unschedulable",
            "message": "omit-me",
        }
        self.assertTrue(self.observe({}, {"type": "Ready"}, failed)["unschedulable"])
        self.assertFalse(self.observe({})["unschedulable"])
        for change in ({"type": "Ready"}, {"status": "True"}, {"reason": "omit-me"}):
            with self.subTest(change=change):
                self.assertFalse(
                    self.observe({}, {**failed, **change})["unschedulable"]
                )

    def test_only_runner_disk_mount_reports_tool_storage(self):
        mount = {"name": "arc-tools", "mountPath": "/home/runner/arc-tools"}
        volume = {"name": "arc-tools", "emptyDir": {"sizeLimit": "40Gi"}}
        runner = {"name": "runner", "volumeMounts": [mount]}
        spec = {"containers": [runner], "volumes": [{"name": "omit-me"}, volume]}
        self.assertEqual(self.observe(spec)["toolStorageLimit"], "40Gi")
        tmpfs = {"medium": "Memory", "sizeLimit": "1Gi"}
        wrong_path = dict(mount, mountPath="/other")
        wrong_name = dict(mount, name="omit-me")
        shared = {"name": "omit-me", "volumeMounts": [wrong_path]}
        for change in (
            {"volumes": []},
            {"volumes": [dict(volume, emptyDir={})]},
            {"volumes": [dict(volume, emptyDir=tmpfs)]},
            {"volumes": [dict(volume, name="omit-me")]},
            {"containers": [dict(runner, name="dind")]},
            {"containers": [dict(runner, volumeMounts=[wrong_path])]},
            {"containers": [dict(runner, volumeMounts=[wrong_name])]},
            {"containers": [dict(runner, volumeMounts=[dict(mount, readOnly=True)])]},
            {"containers": [runner, shared]},
            {"initContainers": [shared]},
            {"ephemeralContainers": [shared]},
        ):
            with self.subTest(change=change):
                self.assertIsNone(self.observe({**spec, **change})["toolStorageLimit"])

    def test_runner_and_sidecar_terminations(self):
        pod = {
            "kind": "Pod",
            "metadata": {
                "name": "build-worker",
                "namespace": "ci",
                "labels": {"actions.github.com/scale-set-name": "build"},
                "annotations": {"note": "omit-me"},
            },
            "spec": {"nodeName": "worker", "containers": [{"env": ["omit-me"]}]},
        }
        stopped = {"reason": "OOMKilled", "exitCode": 137, "message": "omit-me"}
        status = {
            "phase": "Failed",
            "reason": "Evicted",
            "message": "omit-me",
            "containerStatuses": [{"name": "runner", "state": {"terminated": stopped}}],
            "initContainerStatuses": [
                {
                    "name": "dind",
                    "restartCount": 1,
                    "lastState": {"terminated": stopped},
                    "state": {"terminated": {"reason": "omit-me", "exitCode": 1}},
                }
            ],
        }
        result = watch(
            {"type": "ADDED", "object": pod},
            {"type": "BOOKMARK", "object": {"metadata": {"name": "omit-me"}}},
            {"type": "MODIFIED", "object": {**pod, "status": {"reason": "omit-me"}}},
            {"type": "DELETED", "object": {**pod, "status": status}},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("omit-me", result.stdout + result.stderr)
        added, modified, deleted = map(json.loads, result.stdout.splitlines())
        self.assertEqual(added["containers"], [])
        self.assertIsNone(modified["reason"])
        self.assertEqual(deleted["event"], "DELETED")
        self.assertEqual(deleted["pool"], "build")
        self.assertEqual(deleted["pod"], "build-worker")
        self.assertEqual(deleted["node"], "worker")
        self.assertEqual(deleted["reason"], "Evicted")
        (runner,) = deleted["containers"]
        (daemon,) = deleted["initContainers"]
        self.assertEqual(runner["terminated"]["reason"], "OOMKilled")
        self.assertEqual(runner["terminated"]["exitCode"], 137)
        self.assertEqual(daemon["restartCount"], 1)
        self.assertIsNone(daemon["terminated"]["reason"])
        self.assertEqual(daemon["lastTerminated"], runner["terminated"])

    def test_watch_error_stops_without_echoing_payload(self):
        result = watch({"type": "ERROR", "object": {"message": "omit-me"}})
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertEqual(result.stderr, "Pod watch failed\n")
