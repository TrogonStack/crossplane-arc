"""Exercise ARC's Prometheus-to-OTLP mapping with a local Collector."""

import json
import os
import subprocess
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import yaml
from render import render_request
from test_installation import PACKAGE
from test_managed_otel import CONFIG, one

GAUGES = {
    "gha_busy_runners": 2,
    "gha_idle_runners": 3,
    "gha_registered_runners": 5,
    "gha_desired_runners": 6,
    "gha_max_runners": 8,
    "gha_assigned_jobs": 4,
    "gha_running_jobs": 2,
    "gha_controller_pending_ephemeral_runners": 2,
    "gha_controller_running_ephemeral_runners": 3,
    "gha_controller_failed_ephemeral_runners": 1,
    "gha_controller_outdated_ephemeral_runners": 0,
    "gha_controller_running_listeners": 1,
    "unrelated": 42,
}

POOL_NAME = {"arc.scale_set.name": "linux"}


def attributes(point):
    return {a["key"]: a["value"]["stringValue"] for a in point["attributes"]}


class MetricsHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.scrapes += 1
        labels = '{name="linux",namespace="ci-runners"}'
        metrics = "".join(
            f"# TYPE {name} gauge\n{name}{labels} {value}\n"
            for name, value in GAUGES.items()
        )
        # ARC puts the job name on job metrics, but not the pool name.
        for name in ("gha_started_jobs_total", "gha_completed_jobs_total"):
            metrics += (
                f"# TYPE {name} counter\n"
                f'{name}{{job_name="test"}} {self.server.scrapes}\n'
            )
        startup = "gha_job_startup_duration_seconds"
        metrics += f"# TYPE {startup} histogram\n"
        for job, count, total in (("lint", 3, 60), ("test", 4, 70)):
            metrics += (
                f'{startup}_bucket{{job_name="{job}",le="30"}} {count}\n'
                f'{startup}_bucket{{job_name="{job}",le="+Inf"}} {count}\n'
                f'{startup}_sum{{job_name="{job}"}} {total}\n'
                f'{startup}_count{{job_name="{job}"}} {count}\n'
            )
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.end_headers()
        self.wfile.write(metrics.encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        for resource in payload["resourceMetrics"]:
            keys = {a["key"] for a in resource["resource"].get("attributes", [])}
            assert "arc.scale_set.name" not in keys
            for scope in resource["scopeMetrics"]:
                self.server.metrics.extend(scope["metrics"])
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")


def collect(server, directory, config):
    address = f"127.0.0.1:{server.server_port}"
    prometheus = config["receivers"]["prometheus/arc"]["config"]
    (scrape,) = prometheus["scrape_configs"]
    fixture = {"targets": [address]}
    if "dns_sd_configs" in scrape:
        del scrape["dns_sd_configs"]
        del config["extensions"], config["service"]["extensions"]
    else:
        del scrape["kubernetes_sd_configs"], scrape["relabel_configs"]
        fixture["labels"] = {"arc_installation": "ci"}
    scrape.update(
        scrape_interval="250ms",
        scrape_timeout="200ms",
        static_configs=[fixture],
    )
    config["exporters"] = {
        "otlp_http": {
            "endpoint": f"http://{address}",
            "encoding": "json",
            "compression": "none",
        }
    }
    config["service"]["pipelines"]["metrics/arc"]["exporters"] = ["otlp_http"]
    config["service"]["telemetry"] = {"metrics": {"level": "none"}}
    path = directory / "collector.yaml"
    path.write_text(yaml.safe_dump(config))
    server.timeout = 0.2
    server.metrics = []
    server.scrapes = 0
    with (
        tempfile.TemporaryFile() as logs,
        subprocess.Popen(
            [os.environ["OTELCOL"], "--config", path],
            stdout=logs,
            stderr=subprocess.STDOUT,
        ) as collector,
    ):
        try:
            deadline = time.monotonic() + 15
            while collector.poll() is None and time.monotonic() < deadline:
                server.handle_request()
                if any(m["name"] == "arc.job.starts" for m in server.metrics):
                    return server.metrics
        finally:
            collector.terminate()
        logs.seek(0)
        raise AssertionError(
            f"No job starts exported. Collector log: {logs.read().decode()}"
        )


@unittest.skipUnless(
    os.getenv("OTELCOL"), "Set OTELCOL to the otelcol-contrib executable"
)
class CollectorTests(unittest.TestCase):
    def test_existing_collector(self):
        self.assert_metrics(yaml.safe_load(CONFIG.read_text()))

    def test_managed_collector(self):
        source = PACKAGE / "examples/managed-telemetry.yaml.tmpl"
        _, resources = render_request(PACKAGE, yaml.safe_load(source.read_text()))
        config = one(resources, "ConfigMap")["data"]["collector.yaml"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "collector.yaml"
            path.write_text(config)
            subprocess.run(
                [os.environ["OTELCOL"], "validate", "--config", path], check=True
            )
        self.assert_metrics(yaml.safe_load(config))

    def assert_metrics(self, config):
        with (
            HTTPServer(("127.0.0.1", 0), MetricsHandler) as server,
            tempfile.TemporaryDirectory() as folder,
        ):
            metrics = collect(server, Path(folder), config)
        workers = {}
        for metric in metrics:
            if metric["name"] != "cicd.worker.count":
                continue
            self.assertEqual(metric["unit"], "{worker}")
            total = metric["sum"]
            self.assertEqual(total["aggregationTemporality"], 2)
            self.assertFalse(total.get("isMonotonic", False))
            for point in total["dataPoints"]:
                attrs = attributes(point)
                self.assertEqual(attrs["arc.scale_set.name"], "linux")
                self.assertEqual(attrs["k8s.namespace.name"], "ci-runners")
                self.assertEqual(attrs["arc.installation.name"], "ci")
                workers[attrs["cicd.worker.state"]] = int(point["asInt"])
        self.assertEqual(workers, {"available": 3, "busy": 2})
        by_name = {metric["name"]: metric for metric in metrics}
        self.assertIn("gauge", by_name["arc.runner.limit"])
        self.assertEqual(by_name["arc.runner.limit"]["unit"], "{worker}")
        counts = {
            "arc.runner.registered": "{worker}",
            "arc.runner.desired": "{worker}",
            "arc.job.assigned": "{job}",
            "arc.job.running": "{job}",
            "arc.controller.ephemeral_runner.pending": "{worker}",
            "arc.controller.ephemeral_runner.running": "{worker}",
            "arc.controller.ephemeral_runner.failed": "{worker}",
            "arc.controller.ephemeral_runner.outdated": "{worker}",
            "arc.controller.listener.running": "{listener}",
        }
        counters = ("arc.job.starts", "arc.job.completions")
        startup = by_name["arc.job.startup.duration"]
        self.assertEqual(startup["unit"], "s")
        # One series per pool, whatever the number of job names.
        (point,) = startup["histogram"]["dataPoints"]
        self.assertEqual((int(point["count"]), point["sum"]), (7, 130))
        self.assertEqual(
            attributes(point), {"arc.installation.name": "ci", **POOL_NAME}
        )
        self.assertEqual(
            set(by_name),
            {
                "cicd.worker.count",
                "arc.runner.limit",
                startup["name"],
                *counts,
                *counters,
            },
        )
        for name, unit in counts.items():
            self.assertEqual(by_name[name]["unit"], unit)
            self.assertFalse(by_name[name]["sum"].get("isMonotonic", False))
        for name in counters:
            self.assertEqual(by_name[name]["unit"], "{job}")
            self.assertTrue(by_name[name]["sum"]["isMonotonic"])
            (point,) = by_name[name]["sum"]["dataPoints"]
            self.assertEqual(
                attributes(point),
                {"arc.installation.name": "ci", "arc.job.name": "test", **POOL_NAME},
            )
