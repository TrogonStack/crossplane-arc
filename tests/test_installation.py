"""Check phased bootstrap, component reuse and opt-in integrations."""

import json
import ssl
import unittest

import yaml
from render import PACKAGES, render_request
from test_compositions import chart_objects
from test_docker_karpenter import post_render

PACKAGE = PACKAGES / "arc-installation"


def example():
    return yaml.safe_load((PACKAGE / "examples/installation.yaml.tmpl").read_text())


def ready(resources):
    for resource in resources:
        resource["status"] = {"conditions": [{"type": "Ready", "status": "True"}]}
        if resource["kind"] == "DatadogMonitor":
            resource["status"]["id"] = 1
        if resource["kind"] == "Namespace":
            resource["status"]["phase"] = "Active"
    return resources


class InstallationTests(unittest.TestCase):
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
        self.assertEqual(pool["spec"], runner["spec"])
        self.assertEqual(pool["metadata"]["namespace"], runner["namespace"])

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
        ca = ssl.create_default_context().get_ca_certs(binary_form=True)[0]
        bundle = ssl.DER_cert_to_PEM_cert(ca)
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
        self.assertIn(
            "arc_installation:ci", checks["openmetrics"]["instances"][0]["tags"]
        )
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
