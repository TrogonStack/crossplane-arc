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
