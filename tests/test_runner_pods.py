"""Verify offline runner evidence with synthetic watch reports."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

from tools.check_runner_pods import verify

TOOLS = Path(__file__).resolve().parents[1] / "tools"
STOP = {"reason": "Completed", "exitCode": 0, "signal": None, "finishedAt": None}


def status(name="runner", **changes):
    return {
        "name": name,
        "restartCount": 0,
        "terminated": STOP,
        "lastTerminated": None,
        **changes,
    }


def report(**changes):
    return {
        "namespace": "ci",
        "pool": "build",
        "pod": "job-a",
        "uid": "pod-a",
        "event": "MODIFIED",
        "phase": "Succeeded",
        "reason": None,
        "resources": {"runner": {}},
        "containers": [status()],
        "initContainers": [],
        **changes,
    }


def lines(*reports):
    return [json.dumps(row).encode() + b"\n" for row in reports]


def check(data, *args):
    return subprocess.run(
        [sys.executable, TOOLS / "check_runner_pods.py", *args],
        input=data,
        capture_output=True,
        check=False,
    )


class RunnerPodTests(unittest.TestCase):
    def test_watch_output_and_exact_names(self):
        def event(name, phase):
            pod = {
                "kind": "Pod",
                "metadata": {
                    "name": name,
                    "uid": "uid-" + name,
                    "namespace": "ci",
                    "labels": {"actions.github.com/scale-set-name": "build"},
                },
                "spec": {"containers": [{"name": "runner"}]},
                "status": {"phase": phase},
            }
            if phase == "Succeeded":
                pod["status"]["containerStatuses"] = [
                    {"name": "runner", "restartCount": 0, "state": {"terminated": STOP}}
                ]
            return {"type": "MODIFIED", "object": pod}

        capture = subprocess.run(
            ["jq", "-c", "-f", TOOLS / "runner-status.jq"],
            input=b"".join(
                lines(
                    event("job-a", "Pending"),
                    event("job-a-extra", "Failed"),
                    event("job-b", "Succeeded"),
                    event("job-a", "Succeeded"),
                    event("job-a", "Succeeded"),
                )
            ),
            capture_output=True,
            check=True,
        )
        result = check(
            capture.stdout,
            "--namespace",
            "ci",
            "--pool",
            "build",
            "--runner",
            "job-a",
            "--runner",
            "job-b",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"2 distinct", result.stdout)

    def test_clean_init_and_sidecar(self):
        resources = {"runner": {}, "init-dind-externals": {}, "dind": {}}
        init = [status("init-dind-externals"), status("dind")]
        done = report(resources=resources, initContainers=init)
        stopping = report(
            resources=resources,
            phase="Running",
            initContainers=[init[0], status("dind", terminated=None)],
        )
        verify(lines(stopping, done), "ci", "build", {"job-a"})
        for incomplete in (
            dict(stopping, phase="Succeeded"),
            dict(done, initContainers=init[:1]),
            report(),
        ):
            with self.subTest(incomplete=incomplete), self.assertRaises(ValueError):
                verify(lines(stopping, incomplete), "ci", "build", {"job-a"})

    def test_missing_or_conflicting_evidence(self):
        for events in (
            (),
            (report(pod="job-a-extra"),),
            (report(phase="Running"),),
            (report(), report(uid="replacement")),
            (report(), report(namespace="elsewhere")),
            (report(), report(pool="elsewhere")),
            (report(), report(phase="Running")),
            (report(phase="Failed"), report()),
            (report(), report(reason="Evicted")),
            (report(event="DELETED", phase="Pending"), report()),
            (report(phase="Running"), report(containers=[status(terminated=None)])),
        ):
            with self.subTest(events=events), self.assertRaises(ValueError):
                verify(lines(*events), "ci", "build", {"job-a"})
        for events in ((report(),), (report(), report(pod="job-b"))):
            with self.subTest(events=events), self.assertRaises(ValueError):
                verify(lines(*events), "ci", "build", {"job-a", "job-b"})

    def test_every_container_in_every_event(self):
        for name in ("runner", "dind", "init-dind-externals"):
            for change in (
                {"restartCount": 1},
                {"restartCount": False},
                {"restartCount": 0.0},
                {"lastTerminated": STOP},
                {"lastTerminated": dict(STOP, reason="OOMKilled")},
                {"terminated": dict(STOP, reason="OOMKilled")},
                {"terminated": dict(STOP, reason=None)},
                {"terminated": dict(STOP, exitCode=1)},
                {"terminated": dict(STOP, exitCode=False)},
                {"terminated": dict(STOP, signal=9)},
            ):
                bad = status(name, **change)
                group = "containers" if name == "runner" else "initContainers"
                init = [] if name == "runner" else [status(name)]
                resources = {"runner": {}, name: {}}
                row = report(phase="Running", resources=resources, **{group: [bad]})
                done = report(resources=resources, initContainers=init)
                with (
                    self.subTest(name=name, change=change),
                    self.assertRaises(ValueError),
                ):
                    verify(lines(row, done), "ci", "build", {"job-a"})

    def test_malformed_or_ambiguous_reports(self):
        for change in (
            {"uid": ""},
            {"uid": None},
            {"uid": " uid "},
            {"event": "ERROR"},
            {"phase": "Unknown"},
            {"containers": []},
            {"containers": [status(), status()]},
            {"initContainers": [status()]},
            {"initContainers": {}},
            {"resources": {"runner": {}, "dind": {}}},
            {"resources": None},
            {"containers": [status(terminated=None)]},
            {"containers": [status(terminated=dict(STOP, signal=False))]},
        ):
            with (
                self.subTest(change=change),
                self.assertRaises((TypeError, ValueError)),
            ):
                verify(lines(report(**change)), "ci", "build", {"job-a"})

    def test_missing_evidence_fields(self):
        for location in ("pod", "container", "termination"):
            row = report(containers=[status(terminated=STOP.copy())])
            container = row["containers"][0]
            fields = {
                "pod": row,
                "container": container,
                "termination": container["terminated"],
            }
            for key in list(fields[location]):
                if key == "finishedAt":
                    continue
                with (
                    self.subTest(location=location, key=key),
                    self.assertRaises(KeyError),
                ):
                    value = fields[location].pop(key)
                    verify(lines(row), "ci", "build", {"job-a"})
                fields[location][key] = value

    def test_cli_fails_without_echoing_input_or_arguments(self):
        args = ["--namespace", "ci", "--pool", "build", "--runner", "job-a"]
        good = lines(report())[0]
        for tail in (
            b"omit-me",
            b'{"omit-me": true}',
            b'{"pod":"job-a","pod":"omit-me"}',
            b'{"pod":"omit-me","other":NaN}',
            b"\xffomit-me",
            *lines(report(containers=[{"name": "runner", "other": "omit-me"}])),
        ):
            with self.subTest(tail=tail):
                result = check(good + tail, *args)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, b"")
                self.assertNotIn(b"omit-me", result.stderr)
                self.assertNotIn(b"Traceback", result.stderr)
        for extra in (["--runner", "job-a"], ["--omit-me"], ["--pool", "omit-me"]):
            result = check(good, *args, *extra)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"omit-me", result.stderr)
