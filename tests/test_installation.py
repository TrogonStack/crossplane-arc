"""Check phased bootstrap, component reuse and opt-in integrations."""

import json
import os
import subprocess
import unittest

import yaml
from render import PACKAGES, render_request
from test_compositions import chart_objects
from test_docker_karpenter import post_render

PACKAGE = PACKAGES / "arc-installation"


def example():
    return yaml.safe_load((PACKAGE / "examples/installation.yaml.tmpl").read_text())


def public_ca_pem():
    """Create a test CA without relying on the host trust store or keeping the key."""
    return subprocess.check_output(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-keyout",
            os.devnull,
            "-subj",
            "/CN=Test CA",
            "-days",
            "1",
            "-addext",
            "basicConstraints=critical,CA:TRUE",
        ],
        text=True,
        stderr=subprocess.DEVNULL,
    )


def ready(resources):
    for resource in resources:
        resource["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
        if resource["kind"] == "DatadogMonitor":
            resource["status"]["id"] = 1
        if resource["kind"] == "Namespace":
            resource["status"]["phase"] = "Active"
    return resources


def runner_pool_installation(name="runner-pool"):
    source = PACKAGES / "arc/examples" / f"{name}.yaml.tmpl"
    pool = yaml.safe_load(source.read_text())
    component = {"kind": pool["kind"], **pool["metadata"], "spec": pool["spec"]}
    request = example()
    request["spec"] = {
        "namespaces": [{"name": component["namespace"], "mode": "Existing"}],
        "components": [component],
    }
    return request


class InstallationSchemaTestCase(unittest.TestCase):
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


class InstallationTests(unittest.TestCase):
    def assert_worker_checks(self, checks, *, legacy=False):
        custom, *workers = checks["openmetrics"]["instances"]
        self.assertEqual(custom["namespace"], "arc")
        self.assertIn("arc_installation:ci", custom["tags"])
        startup = {"gha_job_startup_duration_seconds": "jobs.startup_duration"}
        if legacy:
            self.assertNotIn(startup, custom["metrics"])
        else:
            self.assertIn(startup, custom["metrics"])
            self.assertTrue(any(t.startswith("name:") for t in custom["tags"]))
        states = {}
        for instance in workers:
            self.assertEqual(instance["namespace"], "cicd")
            self.assertEqual(
                instance["openmetrics_endpoint"], "http://%%host%%:8080/metrics"
            )
            (mapping,) = instance["metrics"]
            ((source, metric),) = mapping.items()
            self.assertEqual(metric, "worker.count")
            (state,) = set(instance["tags"]) - {"arc_installation:ci"}
            states[source] = state
        self.assertEqual(
            states,
            {
                "gha_idle_runners": "cicd.worker.state:available",
                "gha_busy_runners": "cicd.worker.state:busy",
            },
        )
        aliases = {k: v for m in custom["metrics"] for k, v in m.items() if k in states}
        self.assertEqual(
            aliases,
            {"gha_busy_runners": "runners.busy", "gha_idle_runners": "runners.idle"}
            if legacy
            else {},
        )

    def test_collector_only_needs_labels_and_scrape_access(self):
        request = runner_pool_installation()
        spec = request["spec"]
        spec["namespaces"].append(
            {
                "name": "arc-systems",
                "mode": "Existing",
                "network": {"publicEgress": "None"},
            }
        )
        spec["opentelemetry"] = {
            "controllerNamespace": "arc-systems",
            "agentNamespace": "telemetry",
            "agentLabels": {"app": "collector"},
            "manageAgentEgress": True,
        }
        _, initial = render_request(PACKAGE, request)
        rules = {
            r["metadata"]["name"]: r for r in initial if r["kind"] == "NetworkPolicy"
        }
        self.assertIn("ci-opentelemetry-scrape", rules)
        self.assertEqual(
            rules["ci-opentelemetry-scraper-egress"]["metadata"]["namespace"],
            "telemetry",
        )
        _, items = render_request(PACKAGE, request, observed=ready(initial))
        self.assertFalse(
            any(r["kind"] in ("PodMonitor", "DatadogMonitor") for r in items)
        )
        child = next(r for r in items if r["kind"] == "ARCRunnerPool")
        self.assertEqual(child["spec"]["monitoring"], {"installation": "ci"})
        _, (release,) = render_request(PACKAGES / "arc", child, "runner-pool")
        self.assertEqual(
            release["spec"]["forProvider"]["values"]["listenerTemplate"]["metadata"],
            {"labels": {"arc.trogonstack.github.io/installation": "ci"}},
        )

    def test_runner_pool_waits_for_controller_and_inherits_monitoring(self):
        request = runner_pool_installation()
        spec = request["spec"]
        spec["namespaces"].append({"name": "arc-systems", "mode": "Existing"})
        spec["namespaces"][0]["createHelmProviderConfig"] = True
        spec["components"].append(example()["spec"]["components"][0])
        spec["datadog"] = example()["spec"]["datadog"]
        spec["prometheus"] = {
            "controllerNamespace": "arc-systems",
            "agentNamespace": "monitoring",
            "agentLabels": {"app": "prometheus"},
            "alerts": True,
        }
        _, initial = render_request(PACKAGE, request)
        self.assertFalse(any(obj["kind"].startswith("ARC") for obj in initial))
        provider = next(r for r in initial if r["kind"] == "ProviderConfig")
        rules = next(r for r in initial if r["kind"] == "PrometheusRule")
        component = spec["components"][0]
        self.assertTrue(
            any(
                rule["alert"] == "ARCListenerMissing"
                and f'name="{component["name"]}"' in rule["expr"]
                for rule in rules["spec"]["groups"][0]["rules"]
            )
        )
        _, services = render_request(PACKAGE, request, observed=ready(initial))
        self.assertIn("ARCController", [r["kind"] for r in services])
        self.assertNotIn("ARCRunnerPool", [r["kind"] for r in services])
        _, pools = render_request(PACKAGE, request, observed=ready(services))
        pool = next(r for r in pools if r["kind"] == "ARCRunnerPool")
        self.assertEqual(
            pool["metadata"]["namespace"], provider["metadata"]["namespace"]
        )
        self.assertEqual(
            pool["spec"]["providerConfigRef"]["name"], provider["metadata"]["name"]
        )
        monitoring = pool["spec"]["monitoring"]
        self.assertEqual(monitoring["installation"], "ci")
        self.assertEqual(pool["spec"], dict(component["spec"], monitoring=monitoring))
        _, (release,) = render_request(PACKAGES / "arc", pool, "runner-pool")
        chart = chart_objects(release)
        scale_set = next(r for r in chart if r["kind"] == "AutoscalingRunnerSet")
        metadata = scale_set["spec"]["listenerTemplate"]["metadata"]
        monitor = next(r for r in initial if r["kind"] == "PodMonitor")
        self.assertEqual(
            metadata["labels"]["arc.trogonstack.github.io/installation"],
            monitor["spec"]["selector"]["matchLabels"][
                "arc.trogonstack.github.io/installation"
            ],
        )
        checks = json.loads(metadata["annotations"]["ad.datadoghq.com/listener.checks"])
        self.assert_worker_checks(checks)

        ready(pools)
        pool["status"]["conditions"].append({"type": "Synced", "status": "False"})
        degraded, kept = render_request(PACKAGE, request, observed=pools)
        self.assertEqual(degraded["status"]["readyComponents"], 1)
        self.assertIn("ARCRunnerPool", [r["kind"] for r in kept])

    def test_runner_pool_rejects_unmanaged_overrides(self):
        for override, message in [
            ({"values": {}}, "values"),
            ({"patchesFrom": []}, "patchesFrom"),
            ({"monitoring": {"installation": "other"}}, "monitoring"),
            ({"docker": {"args": ["--debug"]}}, "Docker arguments"),
        ]:
            with self.subTest(override=override):
                request = runner_pool_installation()
                request["spec"]["components"][0]["spec"].update(override)
                with self.assertRaises(subprocess.CalledProcessError) as failure:
                    render_request(PACKAGE, request)
                self.assertIn(message, failure.exception.stderr)

    def test_trusted_runner_pool_requires_privileged_managed_namespace(self):
        request = runner_pool_installation("runner-pool-docker")
        namespace = request["spec"]["namespaces"][0]
        namespace.update(mode="Managed", podSecurity="restricted")
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            render_request(PACKAGE, request)
        self.assertIn("privileged namespace", failure.exception.stderr)
        namespace["podSecurity"] = "privileged"
        _, namespaces = render_request(PACKAGE, request)
        self.assertEqual([r["kind"] for r in namespaces], ["Namespace"])
        _, items = render_request(PACKAGE, request, observed=ready(namespaces))
        pool = next(r for r in items if r["kind"] == "ARCRunnerPool")
        self.assertEqual(
            pool["spec"],
            dict(
                request["spec"]["components"][0]["spec"],
                monitoring={"installation": "ci"},
            ),
        )

    def test_existing_cluster_only_gets_the_requested_pool(self):
        request = example()
        runner = next(
            c for c in request["spec"]["components"] if c["kind"] == "ARCRunnerScaleSet"
        )
        request["spec"] = {
            "namespaces": [{"name": runner["namespace"], "mode": "Existing"}],
            "components": [runner],
        }
        _, resources = render_request(PACKAGE, request)
        (pool,) = resources
        self.assertEqual(pool["kind"], "ARCRunnerScaleSet")
        metadata = pool["spec"]["values"]["listenerTemplate"].pop("metadata")
        self.assertEqual(
            metadata, {"labels": {"arc.trogonstack.github.io/installation": "ci"}}
        )
        self.assertEqual(pool["spec"], runner["spec"])
        self.assertEqual(pool["metadata"]["namespace"], runner["namespace"])

    def test_default_discovery_does_not_require_a_single_controller_namespace(self):
        request = runner_pool_installation()
        pool = request["spec"]["components"][0]
        pool["spec"]["controllerServiceAccount"]["namespace"] = "shared-systems"
        request["spec"]["namespaces"].append(
            {"name": "arc-systems", "mode": "Existing"}
        )
        request["spec"]["components"].append(example()["spec"]["components"][0])
        _, initial = render_request(PACKAGE, request)
        _, resources = render_request(PACKAGE, request, observed=ready(initial))
        children = {item["kind"]: item["spec"] for item in resources}
        self.assertCountEqual(children, ["ARCController", "ARCRunnerPool"])
        self.assertEqual(
            children["ARCController"]["values"]["podLabels"],
            {"arc.trogonstack.github.io/installation": "ci"},
        )
        self.assertEqual(
            children["ARCRunnerPool"]["monitoring"], {"installation": "ci"}
        )

    def test_github_app_with_a_separate_private_key_record(self):
        request = example()
        spec = request["spec"]
        spec["namespaces"] = [{"mode": "Existing", "name": "arc-runners"}]
        spec["components"] = [spec["components"][-1]]
        for option in ("connections", "datadog", "caBundle"):
            del spec[option]
        app = spec["githubApp"]
        app["identifiers"] = {"appId": "123", "installationId": "456"}
        _, resources = render_request(PACKAGE, request)
        (secret,) = resources
        self.assertEqual(secret["kind"], "ExternalSecret")
        self.assertEqual(
            secret["spec"]["data"],
            [{"secretKey": "privateKey", "remoteRef": {"key": app["remoteKey"]}}],
        )
        self.assertEqual(
            secret["spec"]["target"]["template"]["data"],
            {
                "github_app_id": "123",
                "github_app_installation_id": "456",
                "github_app_private_key": "{{ .privateKey }}",
            },
        )

    def test_installation_orders_dependencies_and_preserves_overrides(self):
        request = example()
        spec = request["spec"]
        spec["datadog"]["manageAgentEgress"] = True
        bundle = public_ca_pem()
        source = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "public-roots", "namespace": "platform-trust"},
            "data": {"ca-certificates.crt": bundle},
        }

        def reconcile(observed):
            return render_request(
                PACKAGE, request, observed=observed, required=[source]
            )

        _, namespaces = reconcile([])
        self.assertEqual({r["kind"] for r in namespaces}, {"Namespace"})
        admission = {
            r["metadata"]["name"]: r["metadata"]["labels"][
                "pod-security.kubernetes.io/enforce"
            ]
            for r in namespaces
        }
        self.assertEqual(admission["arc-runners"], "privileged")
        self.assertEqual(admission["arc-systems"], "restricted")

        _, bootstrap = reconcile(ready(namespaces))
        self.assertFalse(any(obj["kind"].startswith("ARC") for obj in bootstrap))
        roots = {
            r["metadata"]["namespace"]: r["data"]["ca-certificates.crt"]
            for r in bootstrap
            if r["kind"] == "ConfigMap"
        }
        self.assertEqual(roots, {ns: bundle for ns in admission})
        policies = {
            r["metadata"]["name"]: r for r in bootstrap if r["kind"] == "NetworkPolicy"
        }
        self.assertEqual(
            policies["ci-scraper-egress"]["metadata"]["namespace"], "datadog"
        )
        for role, port in [("cache", 3000), ("mirror", 5000)]:
            for direction, rule in [("out", "egress"), ("in", "ingress")]:
                policy = policies[f"ci-{direction}-{role}"]
                self.assertEqual(policy["spec"][rule][0]["ports"][0]["port"], port)
        secret = next(r for r in bootstrap if r["kind"] == "ExternalSecret")
        keys = {
            ref["secretKey"]: ref["remoteRef"]["property"]
            for ref in secret["spec"]["data"]
        }
        self.assertEqual(
            set(keys),
            {"github_app_id", "github_app_installation_id", "github_app_private_key"},
        )
        self.assertEqual(set(keys), set(keys.values()))
        monitors = [r for r in bootstrap if r["kind"] == "DatadogMonitor"]
        self.assertEqual(len(monitors), 2)
        self.assertTrue(
            all("arc_installation:ci" in r["spec"]["query"] for r in monitors)
        )

        _, services = reconcile(ready(bootstrap))
        components = {
            r["kind"]: r["spec"] for r in services if r["kind"].startswith("ARC")
        }
        self.assertCountEqual(
            components,
            ["ARCBuildKit", "ARCController", "ARCActionsCache", "ARCRegistryMirror"],
        )
        self.assertEqual(
            components["ARCBuildKit"]["caConfigMapName"], "ca-certificates"
        )
        controller = components["ARCController"]["values"]
        self.assertEqual(controller["metrics"]["controllerManagerAddr"], ":8080")
        self.assertIn("ad.datadoghq.com/manager.checks", controller["podAnnotations"])

        _, all_resources = reconcile(ready(services))
        runner = next(r for r in all_resources if r["kind"] == "ARCRunnerScaleSet")
        values = runner["spec"]["values"]
        self.assertEqual(values["githubConfigSecret"], secret["metadata"]["name"])
        listener = values["listenerTemplate"]
        self.assertTrue(listener["spec"]["securityContext"]["runAsNonRoot"])
        checks = json.loads(
            listener["metadata"]["annotations"]["ad.datadoghq.com/listener.checks"]
        )
        self.assert_worker_checks(checks, legacy=True)
        self.assertEqual(
            values["template"]["spec"]["volumes"][0]["hostPath"]["path"],
            components["ARCBuildKit"]["hostPath"] + "/run",
        )

        healthy, _ = reconcile(ready(all_resources))
        self.assertTrue(
            any(
                c["type"] == "Ready" and c["status"] == "True"
                for c in healthy["status"]["conditions"]
            )
        )
        self.check_helm_releases(all_resources)

        next(r for r in all_resources if r["kind"] == "ExternalSecret")["status"][
            "conditions"
        ][0]["status"] = "False"
        degraded, kept = reconcile(all_resources)
        self.assertIn("ARCRunnerScaleSet", [r["kind"] for r in kept])
        self.assertTrue(
            any(
                c["type"] == "Ready" and c["status"] == "False"
                for c in degraded["status"]["conditions"]
            )
        )

    def check_helm_releases(self, resources):
        def release_objects(kind, api):
            child = next(r for r in resources if r["kind"] == kind)
            _, objects = render_request(PACKAGES / "arc", child, api)
            return {obj["kind"]: obj for obj in objects}

        controller = release_objects("ARCController", "controller")
        chart = chart_objects(controller["Release"])
        deployment = next(obj for obj in chart if obj["kind"] == "Deployment")
        pod = deployment["spec"]["template"]
        annotations = pod["metadata"]["annotations"]
        self.assertIn("ad.datadoghq.com/manager.checks", annotations)
        self.assertIn("--metrics-addr=:8080", pod["spec"]["containers"][0]["args"])
        self.assertTrue(pod["spec"]["securityContext"]["runAsNonRoot"])

        pool = release_objects("ARCRunnerScaleSet", "runner-scale-set")
        chart = post_render(chart_objects(pool["Release"]), pool["ConfigMap"])
        spec = chart["AutoscalingRunnerSet"]["spec"]
        annotations = spec["listenerTemplate"]["metadata"]["annotations"]
        self.assertIn("ad.datadoghq.com/listener.checks", annotations)
        template = spec["template"]["spec"]
        runner = next(c for c in template["containers"] if c["name"] == "runner")
        env = {v["name"]: v.get("value") for v in runner["env"]}
        self.assertEqual(env["BUILDKIT_HOST"], "unix:///mnt/buildkit/buildkitd.sock")
        self.assertEqual(
            env["CUSTOM_ACTIONS_RESULTS_URL"],
            "http://actions-cache.actions-cache.svc:80/",
        )
        daemon = next(c for c in template["initContainers"] if c["name"] == "dind")
        self.assertIn(
            "--registry-mirror=http://registry-mirror.registry-mirror.svc:5000",
            daemon["args"],
        )


if __name__ == "__main__":
    unittest.main()
