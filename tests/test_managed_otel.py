"""Check Collector ownership, discovery and readiness in ARCInstallation."""

import subprocess
import unittest

import yaml
from render import render_request
from test_installation import PACKAGE, example, ready, runner_pool_installation

from tools import bootstrap

CONFIG = PACKAGE / "examples/otel-collector.yaml.tmpl"
CONTROLLER = "arc-systems"
INSTALLATION = {"arc.trogonstack.github.io/installation": "ci"}
EXISTING = {
    "mode": "Existing",
    "controllerNamespace": CONTROLLER,
    "agentNamespace": "telemetry",
    "agentLabels": {"app": "collector"},
}
ENDPOINT_ONLY = {"endpoint": "collector.example.org:4317"}
MANAGED_INFERRED = dict(ENDPOINT_ONLY, mode="Managed")
MANAGED = dict(MANAGED_INFERRED, controllerNamespace=CONTROLLER)
LEGACY_EXISTING = {k: v for k, v in EXISTING.items() if k != "mode"}


def installation(otel=None, *, isolated=False):
    request = runner_pool_installation()
    spec = request["spec"]
    ns = {"name": CONTROLLER, "mode": "Existing"}
    if isolated:
        ns["network"] = {"publicEgress": "None"}
    spec["namespaces"].append(ns)
    spec["components"].append(example()["spec"]["components"][0])
    if otel is None:
        spec.pop("opentelemetry", None)
    else:
        spec["opentelemetry"] = otel
    return request


def one(objects, kind):
    (resource,) = [obj for obj in objects if obj["kind"] == kind]
    return resource


def scrape(receiver):
    (config,) = receiver["receivers"]["prometheus/arc"]["config"]["scrape_configs"]
    return config


class InstallationTelemetryTests(unittest.TestCase):
    def test_disabled_preserves_component_specs(self):
        request = installation({"mode": "Disabled"})
        controller = one(request["spec"]["components"], "ARCController")
        del controller["controllerPod"]
        controller["spec"]["values"]["securityContext"] = {"runAsUser": 1001}
        _, initial = render_request(PACKAGE, request)
        _, resources = render_request(PACKAGE, request, observed=ready(initial))
        self.assertCountEqual(
            [r["kind"] for r in resources], ["ARCController", "ARCRunnerPool"]
        )
        for component in request["spec"]["components"]:
            self.assertEqual(
                one(resources, component["kind"])["spec"], component["spec"]
            )

    def test_default_enables_discovery_without_a_scraper_or_network_grants(self):
        for settings in (None, {}, {"mode": "Existing"}, LEGACY_EXISTING):
            with self.subTest(settings=settings):
                request = installation(settings)
                _, initial = render_request(PACKAGE, request)
                _, resources = render_request(PACKAGE, request, observed=ready(initial))
                self.assertCountEqual(
                    [r["kind"] for r in resources], ["ARCController", "ARCRunnerPool"]
                )
                controller = one(resources, "ARCController")["spec"]["values"]
                self.assertEqual(controller["podLabels"], INSTALLATION)
                self.assertEqual(
                    controller["metrics"]["controllerManagerAddr"], ":8080"
                )
                self.assertEqual(controller["metrics"]["listenerAddr"], ":8080")
                self.assertEqual(controller["metrics"]["listenerEndpoint"], "/metrics")
                self.assertEqual(
                    one(resources, "ARCRunnerPool")["spec"]["monitoring"],
                    {"installation": "ci"},
                )

    def test_default_keeps_controller_namespace_isolated(self):
        request = installation(isolated=True)
        _, initial = render_request(PACKAGE, request)
        (isolation,) = initial
        self.assertEqual(isolation["kind"], "NetworkPolicy")
        self.assertEqual(isolation["metadata"]["name"], "ci-isolation")
        self.assertEqual(isolation["spec"]["ingress"], [])
        _, components = render_request(PACKAGE, request, observed=ready(initial))
        controller = one(components, "ARCController")["spec"]["values"]
        self.assertEqual(controller["podLabels"], INSTALLATION)
        self.assertEqual(one(components, "NetworkPolicy")["spec"], isolation["spec"])

    def test_endpoint_alone_cannot_provision_a_collector(self):
        with self.assertRaises(subprocess.CalledProcessError) as error:
            render_request(PACKAGE, installation(ENDPOINT_ONLY))
        self.assertRegex(error.exception.stderr, "(?i)managed|endpoint")

    def test_managed_infers_controller_namespace_from_each_component(self):
        typed, controller = installation()["spec"]["components"]
        legacy = one(example()["spec"]["components"], "ARCRunnerScaleSet")
        namespace = "shared-controllers"
        controller["namespace"] = namespace
        typed["spec"]["controllerServiceAccount"]["namespace"] = namespace
        legacy["spec"]["values"]["controllerServiceAccount"]["namespace"] = namespace
        for component in (controller, typed, legacy):
            kind = component["kind"]
            with self.subTest(kind=kind):
                request = installation(MANAGED_INFERRED)
                request["spec"]["namespaces"][-1]["name"] = namespace
                request["spec"]["components"] = [component]
                _, resources = render_request(PACKAGE, request)
                for resource in (
                    "Deployment",
                    "ConfigMap",
                    "ServiceAccount",
                    "Service",
                ):
                    self.assertEqual(
                        one(resources, resource)["metadata"]["namespace"], namespace
                    )
                config = yaml.safe_load(
                    one(resources, "ConfigMap")["data"]["collector.yaml"]
                )
                (dns,) = scrape(config)["dns_sd_configs"]
                self.assertEqual(
                    dns["names"], [f"ci-arc-otel.{namespace}.svc.cluster.local."]
                )
                child = one(resources, kind)["spec"]
                if kind == "ARCController":
                    self.assertEqual(child["values"]["podLabels"], INSTALLATION)
                elif kind == "ARCRunnerPool":
                    self.assertEqual(child["monitoring"], {"installation": "ci"})
                else:
                    listener = child["values"]["listenerTemplate"]
                    self.assertEqual(listener["metadata"]["labels"], INSTALLATION)

    def test_managed_requires_one_declared_controller_namespace(self):
        undeclared = installation(MANAGED_INFERRED)
        undeclared["spec"]["components"].pop()
        undeclared["spec"]["namespaces"].pop()
        conflict = installation(MANAGED_INFERRED)
        pool = conflict["spec"]["components"][0]
        pool["spec"]["controllerServiceAccount"]["namespace"] = pool["namespace"]
        override = installation(dict(MANAGED, controllerNamespace=pool["namespace"]))
        for name, request in (
            ("undeclared", undeclared),
            ("conflict", conflict),
            ("override", override),
        ):
            with self.subTest(case=name):
                with self.assertRaises(subprocess.CalledProcessError) as error:
                    render_request(PACKAGE, request)
                self.assertRegex(error.exception.stderr, "(?i)namespace")

    def test_existing_collector_can_scrape_an_undeclared_shared_controller(self):
        request = installation({"mode": "Existing"})
        request["spec"]["components"].pop()
        request["spec"]["namespaces"].pop()
        _, (pool,) = render_request(PACKAGE, request)
        self.assertEqual(pool["kind"], "ARCRunnerPool")
        self.assertEqual(pool["spec"]["monitoring"], {"installation": "ci"})

    def test_existing_collector_requires_selectors_for_managed_egress(self):
        request = installation({"mode": "Existing", "manageAgentEgress": True})
        with self.assertRaises(subprocess.CalledProcessError) as error:
            render_request(PACKAGE, request)
        self.assertRegex(error.exception.stderr, "(?i)agentNamespace|agentLabels")

    def test_existing_collector_stays_independent(self):
        request = installation(EXISTING, isolated=True)
        _, initial = render_request(PACKAGE, request)
        _, components = render_request(PACKAGE, request, observed=ready(initial))
        _, resources = render_request(PACKAGE, request, observed=ready(components))
        self.assertCountEqual(
            [r["kind"] for r in resources if r["kind"] != "NetworkPolicy"],
            ["ARCController", "ARCRunnerPool"],
        )
        self.assertTrue(
            all(r["metadata"]["namespace"] != "telemetry" for r in resources)
        )
        policy = next(
            r for r in resources if r["metadata"]["name"] == "ci-opentelemetry-scrape"
        )
        (source,) = policy["spec"]["ingress"][0]["from"]
        self.assertEqual(source["podSelector"]["matchLabels"], EXISTING["agentLabels"])
        self.assertEqual(
            source["namespaceSelector"]["matchLabels"],
            {"kubernetes.io/metadata.name": "telemetry"},
        )
        self.assertEqual(
            one(resources, "ARCController")["spec"]["values"]["podLabels"], INSTALLATION
        )
        self.assertEqual(
            one(resources, "ARCRunnerPool")["spec"]["monitoring"],
            {"installation": "ci"},
        )

    def test_bootstrap_grants_only_what_the_selected_mode_requires(self):
        baseline = {"arcrunnerpools", "arccontrollers"}
        extra = {"deployments", "services", "serviceaccounts", "configmaps"}
        for settings, expected in [
            (None, baseline),
            ({}, baseline),
            ({"mode": "Disabled"}, baseline),
            ({"mode": "Existing"}, baseline),
            (LEGACY_EXISTING, baseline),
            (EXISTING, baseline),
            (dict(EXISTING, manageAgentEgress=True), baseline | {"networkpolicies"}),
            (ENDPOINT_ONLY, baseline),
            (MANAGED_INFERRED, baseline | extra),
            (MANAGED, baseline | extra),
        ]:
            with self.subTest(settings=settings):
                requests = [installation(settings)]
                definitions, _ = bootstrap.selected(requests)
                rules = [
                    rule
                    for role in bootstrap.permissions(definitions, requests)
                    for rule in role["rules"]
                ]
                self.assertEqual(
                    {r for rule in rules for r in rule["resources"]}, expected
                )
                self.assertFalse(any("*" in rule["verbs"] for rule in rules))

    def test_managed_collector_is_tokenless_and_scoped_to_arc_targets(self):
        request = installation(MANAGED_INFERRED)
        _, initial = render_request(PACKAGE, request)
        _, resources = render_request(PACKAGE, request, observed=ready(initial))
        owned = ["ServiceAccount", "Deployment", "Service", "ConfigMap"]
        self.assertCountEqual(
            [r["kind"] for r in resources], [*owned, "ARCController", "ARCRunnerPool"]
        )
        for kind in owned:
            metadata = one(resources, kind)["metadata"]
            self.assertEqual(metadata["name"], "ci-arc-otel")
            self.assertEqual(metadata["namespace"], CONTROLLER)
        self.assertFalse(
            one(resources, "ServiceAccount")["automountServiceAccountToken"]
        )
        deployment = one(resources, "Deployment")["spec"]
        self.assertEqual(deployment["replicas"], 1)
        self.assertEqual(deployment["strategy"]["type"], "Recreate")
        pod = deployment["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "ci-arc-otel")
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertEqual(
            pod["securityContext"]["seccompProfile"]["type"], "RuntimeDefault"
        )
        (container,) = pod["containers"]
        self.assertRegex(
            container["image"], r"otel.*contrib:0\.165\.0@sha256:[a-f0-9]{64}$"
        )
        security = container["securityContext"]
        self.assertTrue(security["readOnlyRootFilesystem"])
        self.assertFalse(security["allowPrivilegeEscalation"])
        self.assertEqual(security["capabilities"]["drop"], ["ALL"])
        for key in ("requests", "limits"):
            self.assertTrue({"cpu", "memory"} <= container["resources"][key].keys())

        service = one(resources, "Service")["spec"]
        self.assertEqual(service["clusterIP"], "None")
        self.assertEqual(service["selector"], INSTALLATION)
        self.assertEqual(service["ports"][0]["port"], 8080)
        self.assertFalse(
            service["selector"].items()
            <= deployment["template"]["metadata"]["labels"].items()
        )
        controller = one(resources, "ARCController")["spec"]["values"]
        self.assertEqual(controller["podLabels"], service["selector"])
        self.assertEqual(controller["metrics"]["listenerAddr"], ":8080")
        self.assertEqual(controller["metrics"]["controllerManagerAddr"], ":8080")
        pool = one(resources, "ARCRunnerPool")
        _, (release,) = render_request(PACKAGE.parent / "arc", pool, "runner-pool")
        listener = release["spec"]["forProvider"]["values"]["listenerTemplate"]
        self.assertEqual(listener["metadata"], {"labels": service["selector"]})

        config = yaml.safe_load(one(resources, "ConfigMap")["data"]["collector.yaml"])
        reference = yaml.safe_load(CONFIG.read_text())
        target = scrape(config)
        self.assertNotIn("kubernetes_sd_configs", target)
        (dns,) = target["dns_sd_configs"]
        self.assertEqual(dns["names"], ["ci-arc-otel.arc-systems.svc.cluster.local."])
        self.assertEqual(dns["type"], "A")
        self.assertEqual(dns["port"], 8080)
        self.assertEqual(
            target["metric_relabel_configs"],
            scrape(reference)["metric_relabel_configs"],
        )
        for name, processor in reference["processors"].items():
            self.assertEqual(config["processors"][name], processor)
        pipeline = config["service"]["pipelines"]["metrics/arc"]
        self.assertEqual(pipeline["receivers"], ["prometheus/arc"])
        self.assertEqual(
            pipeline["processors"], ["memory_limiter", "filter/arc", "transform/arc"]
        )
        self.assertEqual(pipeline["exporters"], ["otlp_grpc/arc"])
        exporter = config["exporters"]["otlp_grpc/arc"]
        self.assertEqual(exporter["endpoint"], MANAGED_INFERRED["endpoint"])
        self.assertFalse(exporter.get("tls", {}).get("insecure"))
        self.assertFalse(exporter.get("tls", {}).get("insecure_skip_verify"))

    def test_managed_collector_uses_cluster_dns_private_ca_and_scoped_policies(self):
        settings = dict(
            MANAGED,
            clusterDomain="k8s.example.org",
            caConfigMapRef={"name": "gateway-ca"},
        )
        request = installation(settings, isolated=True)
        _, initial = render_request(PACKAGE, request)
        _, resources = render_request(PACKAGE, request, observed=ready(initial))
        config = yaml.safe_load(one(resources, "ConfigMap")["data"]["collector.yaml"])
        (dns,) = scrape(config)["dns_sd_configs"]
        self.assertEqual(dns["names"], ["ci-arc-otel.arc-systems.svc.k8s.example.org."])
        template = one(resources, "Deployment")["spec"]["template"]
        pod = template["spec"]
        ca = next(v for v in pod["volumes"] if v["configMap"]["name"] == "gateway-ca")
        mount = next(
            m for m in pod["containers"][0]["volumeMounts"] if m["name"] == ca["name"]
        )
        self.assertTrue(mount["readOnly"])
        self.assertEqual(
            config["exporters"]["otlp_grpc/arc"]["tls"]["ca_file"],
            mount["mountPath"] + "/ca.crt",
        )

        policies = {
            p["metadata"]["name"]: p["spec"]
            for p in resources
            if p["kind"] == "NetworkPolicy"
        }
        target = {"matchLabels": INSTALLATION}
        agent = {"matchLabels": {"arc.trogonstack.github.io/collector": "ci"}}
        self.assertTrue(
            agent["matchLabels"].items() <= template["metadata"]["labels"].items()
        )
        ingress = policies["ci-opentelemetry-scrape"]
        egress = policies["ci-opentelemetry-scraper-egress"]
        self.assertEqual(ingress["podSelector"], target)
        self.assertEqual(egress["podSelector"], agent)
        (incoming,) = ingress["ingress"]
        (outgoing,) = egress["egress"]
        for rule, key, selector in [
            (incoming, "from", agent),
            (outgoing, "to", target),
        ]:
            self.assertEqual(rule["ports"], [{"protocol": "TCP", "port": 8080}])
            (peer,) = rule[key]
            self.assertEqual(peer["podSelector"], selector)
            self.assertEqual(
                peer["namespaceSelector"]["matchLabels"],
                {"kubernetes.io/metadata.name": CONTROLLER},
            )

    def test_rollout_gates_installation_readiness_but_allows_runners(self):
        settings = dict(MANAGED, caConfigMapRef={"name": "gateway-ca"})
        request = installation(settings)
        _, initial = render_request(PACKAGE, request)
        _, observed = render_request(PACKAGE, request, observed=ready(initial))
        self.assertIn("ARCRunnerPool", [r["kind"] for r in observed])
        ready(observed)
        deployment = one(observed, "Deployment")
        deployment["metadata"]["generation"] = 2
        healthy = {
            "observedGeneration": 2,
            "updatedReplicas": 1,
            "availableReplicas": 1,
        }

        def assert_ready(desired, expected):
            result, kept = render_request(PACKAGE, desired, observed=observed)
            self.assertIn("ARCRunnerPool", [r["kind"] for r in kept])
            condition = next(
                c for c in result["status"]["conditions"] if c["type"] == "Ready"
            )
            self.assertEqual(condition["status"], expected)

        for change in (
            {"observedGeneration": 1},
            {"updatedReplicas": 0},
            {"availableReplicas": 0},
            {},
        ):
            with self.subTest(change=change):
                deployment["status"] = healthy | change
                assert_ready(request, "False" if change else "True")

        deployment["status"] = healthy
        for change in (
            {"endpoint": "gateway.example.org:4317"},
            {"caConfigMapRef": {"name": "updated-ca"}},
        ):
            with self.subTest(change=change):
                assert_ready(installation(settings | change), "False")


if __name__ == "__main__":
    unittest.main()
