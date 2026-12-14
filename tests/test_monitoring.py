"""Reconcile monitoring and storage boundaries without a live cluster."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from render import render_request
from test_installation import PACKAGE, example, ready


def monitored():
    x = example()
    s = x["spec"]
    del s["githubApp"], s["caBundle"]
    for ns in s["namespaces"]:
        ns.pop("trustCA")
        ns.pop("podSecurity")
        ns["mode"] = "Existing"
    s["datadog"]["pendingRunnerThreshold"] = 2
    s["prometheus"] = {
        "controllerNamespace": "arc-systems",
        "agentNamespace": "monitoring",
        "agentLabels": {"app": "prometheus"},
        "labels": {"team": "ci"},
        "alerts": True,
        "pendingRunnerThreshold": 3,
    }
    return x


class MonitoringTests(unittest.TestCase):
    def test_alerts_and_status(self):
        x = monitored()
        composite, items = render_request(PACKAGE, x)
        self.assertEqual(composite["status"]["readyComponents"], 0)
        self.assertEqual(composite["status"]["totalComponents"], 5)
        monitors = [r for r in items if r["kind"] == "DatadogMonitor"]
        self.assertTrue(
            any(
                "pending" in r["spec"]["query"] and "> 2" in r["spec"]["query"]
                for r in monitors
            )
        )
        monitor = next(r for r in items if r["kind"] == "PodMonitor")
        self.assertEqual(monitor["metadata"]["labels"]["team"], "ci")
        rules = next(r for r in items if r["kind"] == "PrometheusRule")["spec"][
            "groups"
        ][0]["rules"]
        self.assertTrue(
            any(r["alert"] == "ARCPendingRunners" and "> 3" in r["expr"] for r in rules)
        )
        self.assertTrue(
            any(
                r["alert"] == "ARCListenerMissing" and 'name="arc-docker"' in r["expr"]
                for r in rules
            )
        )
        self.assertTrue(
            any(r["metadata"]["name"] == "ci-prometheus-scrape" for r in items)
        )
        _, items = render_request(PACKAGE, x, observed=ready(items))
        _, items = render_request(PACKAGE, x, observed=ready(items))
        pool = next(r for r in items if r["kind"] == "ARCRunnerScaleSet")
        controller = next(r for r in items if r["kind"] == "ARCController")
        self.assertEqual(
            controller["spec"]["values"]["podLabels"],
            monitor["spec"]["selector"]["matchLabels"],
        )
        self.assertEqual(
            pool["spec"]["values"]["listenerTemplate"]["metadata"]["labels"],
            controller["spec"]["values"]["podLabels"],
        )
        ready(items)
        pool["status"]["conditions"].append({"type": "Synced", "status": "False"})
        composite, kept = render_request(PACKAGE, x, observed=items)
        self.assertEqual(composite["status"]["readyComponents"], 4)
        self.assertEqual(composite["status"]["components"][-1]["ready"], "False")
        self.assertIn("ARCRunnerScaleSet", [item["kind"] for item in kept])

    @unittest.skipUnless(
        os.getenv("PROMTOOL"), "Set PROMTOOL to the promtool executable"
    )
    def test_idle_and_degraded_alerts(self):
        _, items = render_request(PACKAGE, monitored())
        spec = next(r for r in items if r["kind"] == "PrometheusRule")["spec"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "alerts.yaml").write_text(yaml.safe_dump(spec))
            (root / "scenarios.yaml").write_bytes(
                Path(__file__).with_name("prometheus-rules.yaml").read_bytes()
            )
            subprocess.run(
                [os.environ["PROMTOOL"], "test", "rules", "scenarios.yaml"],
                cwd=root,
                check=True,
            )

    def test_maintenance_preserves_namespaces(self):
        x = example()
        x["spec"] = {
            "namespaces": [
                {"name": "runners", "mode": "Managed", "podSecurity": "privileged"}
            ],
            "components": [],
            "allowEmptyComponents": True,
        }
        _, items = render_request(PACKAGE, x)
        self.assertEqual([r["kind"] for r in items], ["Namespace"])

    def test_reject_unsafe_ownership_or_socket_settings(self):
        for case in ("socket", "retain", "existing"):
            with self.subTest(case=case):
                x = monitored()
                if case == "socket":
                    x["spec"]["components"][-1]["spec"]["values"]["template"][
                        "spec"
                    ].pop("securityContext")
                    expected = "supplementalGroups"
                else:
                    x["spec"]["namespaces"][-1].update(
                        mode="Managed", podSecurity="restricted"
                    )
                    x["spec"]["components"][1]["spec"]["storage"] = (
                        {"existingClaim": "shared"}
                        if case == "existing"
                        else {"size": "50Gi", "retentionPolicy": "Retain"}
                    )
                    expected = "Existing namespace"
                with self.assertRaises(subprocess.CalledProcessError) as failure:
                    render_request(PACKAGE, x)
                self.assertIn(expected, failure.exception.stderr)
