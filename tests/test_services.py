"""Exercise the service API examples with Crossplane, Docker and PyYAML."""

import json
import subprocess
import tomllib
import unittest

import yaml
from render import PACKAGES, render_request

PACKAGE = PACKAGES / "arc-services"


def example(name):
    return yaml.safe_load((PACKAGE / "examples" / f"{name}.yaml.tmpl").read_text())


def render(name, request):
    _, resources = render_request(PACKAGE, request, name)
    return {obj["kind"]: obj for obj in resources}


class ServiceTests(unittest.TestCase):
    def test_builder_uses_node_storage_and_mirror(self):
        request = example("buildkit")
        resources = render("buildkit", request)
        self.assertCountEqual(resources, ["DaemonSet", "ConfigMap"])
        pod = resources["DaemonSet"]["spec"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"]["workload"], request["spec"]["workload"])
        volumes = {v["name"]: v for v in pod["volumes"]}
        root = request["spec"]["hostPath"]
        self.assertEqual(volumes["state"]["hostPath"]["path"], root + "/state")
        self.assertEqual(volumes["socket"]["hostPath"]["path"], root + "/run")
        daemon = pod["containers"][0]
        self.assertIn("--group=0", daemon["args"])
        self.assertEqual(daemon["securityContext"]["runAsGroup"], 1000)
        self.assertIn("1000:1000", pod["initContainers"][0]["command"])
        installation = yaml.safe_load(
            (PACKAGES / "arc-installation/examples/installation.yaml.tmpl").read_text()
        )
        pool = next(
            c
            for c in installation["spec"]["components"]
            if c["kind"] == "ARCRunnerScaleSet"
        )
        runner = pool["spec"]["values"]["template"]["spec"]
        self.assertIn(
            daemon["securityContext"]["runAsGroup"],
            runner["securityContext"]["supplementalGroups"],
        )
        config = resources["ConfigMap"]
        self.assertEqual(
            volumes["config"]["configMap"]["name"], config["metadata"]["name"]
        )
        registry = tomllib.loads(config["data"]["buildkitd.toml"])["registry"]
        mirror = request["spec"]["registryMirror"]
        self.assertEqual(registry["docker.io"]["mirrors"], [mirror])
        self.assertTrue(registry[mirror]["http"])

    def test_storage_ownership_validation(self):
        for name in ["actions-cache", "registry-mirror"]:
            with self.subTest(name=name):
                documents = []
                for storage in [
                    {"size": "1Gi", "retentionPolicy": "Retain"},
                    {"size": "1Gi", "retentionPolicy": "Delete"},
                    {"existingClaim": "saved"},
                    {},
                    {"existingClaim": "saved", "size": "5Gi"},
                    {"existingClaim": "saved", "retentionPolicy": "Delete"},
                    {"existingClaim": "saved", "storageClassName": "new"},
                ]:
                    req = example(name)
                    req["spec"]["storage"] = storage
                    documents.append(req)
                result = subprocess.run(
                    [
                        "crossplane",
                        "resource",
                        "validate",
                        "--crossplane-image",
                        "xpkg.crossplane.io/crossplane/crossplane:v2.5.0",
                        "--error-on-missing-schemas",
                        "--output=json",
                        PACKAGE / "apis" / name / "definition.yaml",
                        "-",
                    ],
                    check=False,
                    input=yaml.safe_dump_all(documents),
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(result.returncode, 0)
                # The first run on a machine prints a download line before the JSON.
                report = json.loads(result.stdout[result.stdout.index("{") :])
                self.assertEqual(report["summary"]["missingSchemas"], 0)
                self.assertEqual(report["summary"]["valid"], 3)
                self.assertEqual(report["summary"]["invalid"], 4)
                for item in report["resources"]:
                    supplied = item.get("errors", [])
                    for error in supplied:
                        self.assertEqual(error["type"], "cel")
                        self.assertEqual(error["field"], "spec.storage")

    def test_existing_claim_stays_outside_crossplane(self):
        for name in ["registry-mirror", "actions-cache"]:
            with self.subTest(name=name):
                request = example(name)
                request["spec"]["storage"] = {"existingClaim": "shared-claim"}
                resources = render(name, request)
                self.assertNotIn("PersistentVolumeClaim", resources)
                self.assertNotIn("StatefulSet", resources)
                deployment = resources["Deployment"]["spec"]
                self.assertEqual(deployment["strategy"]["type"], "Recreate")
                volumes = deployment["template"]["spec"]["volumes"]
                data = next(v for v in volumes if v["name"] == "data")
                self.assertEqual(
                    data["persistentVolumeClaim"]["claimName"], "shared-claim"
                )

    def test_retained_claim_belongs_to_the_stateful_workload(self):
        for name, port, target in [
            ("registry-mirror", 5000, 5000),
            ("actions-cache", 80, 3000),
        ]:
            with self.subTest(name=name):
                request = example(name)
                storage = request["spec"]["storage"]
                storage.update(
                    retentionPolicy="Retain", storageClassName="example-block"
                )
                xr, resources = render_request(PACKAGE, request, name)
                self.assertFalse(
                    any(
                        r["kind"] in ("PersistentVolumeClaim", "Deployment")
                        for r in resources
                    )
                )
                server = next(r for r in resources if r["kind"] == "StatefulSet")
                spec = server["spec"]
                self.assertEqual(
                    spec["persistentVolumeClaimRetentionPolicy"],
                    {"whenDeleted": "Retain", "whenScaled": "Retain"},
                )
                (claim,) = spec["volumeClaimTemplates"]
                self.assertEqual(claim["metadata"]["name"], "data")
                self.assertEqual(
                    claim["spec"]["storageClassName"], storage["storageClassName"]
                )
                self.assertEqual(
                    claim["spec"]["resources"]["requests"]["storage"], storage["size"]
                )
                pod = spec["template"]["spec"]
                self.assertNotIn("data", [v["name"] for v in pod.get("volumes", [])])
                self.assertIn(
                    "data", [v["name"] for v in pod["containers"][0]["volumeMounts"]]
                )
                services = {
                    r["metadata"]["name"]: r["spec"]
                    for r in resources
                    if r["kind"] == "Service"
                }
                self.assertEqual(services[name]["ports"][0]["port"], port)
                self.assertEqual(services[name]["ports"][0]["targetPort"], "http")
                headless = services[spec["serviceName"]]
                self.assertEqual(headless["clusterIP"], "None")
                self.assertEqual(headless["ports"][0]["port"], target)
                self.assertEqual(headless["selector"], services[name]["selector"])
                self.assertEqual(headless["selector"], spec["selector"]["matchLabels"])
                self.assertFalse(self.is_ready(xr))
                server["metadata"]["generation"] = 2
                server["status"] = {
                    "observedGeneration": 2,
                    "updatedReplicas": 1,
                    "availableReplicas": 1,
                }
                ready, _ = render_request(PACKAGE, request, name, observed=resources)
                self.assertTrue(self.is_ready(ready))
                server["status"]["observedGeneration"] = 1
                stale, _ = render_request(PACKAGE, request, name, observed=resources)
                self.assertFalse(self.is_ready(stale))

    @staticmethod
    def is_ready(xr):
        return (
            next(
                condition["status"]
                for condition in xr["status"]["conditions"]
                if condition["type"] == "Ready"
            )
            == "True"
        )

    def test_direct_downloads_are_opt_in(self):
        def server(request):
            deployment = render("actions-cache", request)["Deployment"]
            return deployment["spec"]["template"]["spec"]["containers"][0]

        request = example("actions-cache")
        expected = server(request)
        env = {e["name"]: e["value"] for e in expected["env"]}
        self.assertEqual(env["ENABLE_DIRECT_DOWNLOADS"], "false")
        self.assertNotIn("EAGER_MERGE", env)
        request["spec"]["directDownloads"] = False
        self.assertEqual(server(request), expected)
        request["spec"]["directDownloads"] = True
        changed = server(request)
        env = {e["name"]: e["value"] for e in changed.pop("env")}
        self.assertEqual(env["ENABLE_DIRECT_DOWNLOADS"], "true")
        self.assertEqual(env["EAGER_MERGE"], "true")
        del expected["env"]
        self.assertEqual(changed, expected)

    def test_storage_and_service_wiring(self):
        for name in ["registry-mirror", "actions-cache"]:
            with self.subTest(name=name):
                request = example(name)
                spec = request["spec"]
                spec["caConfigMapName"] = "example-roots"
                spec["storage"]["storageClassName"] = "example-block"
                spec["port"] = 8181
                resources = render(name, request)
                for resource in resources.values():
                    self.assertEqual(
                        resource["metadata"]["namespace"],
                        request["metadata"]["namespace"],
                    )
                template = resources["Deployment"]["spec"]["template"]
                pod = template["spec"]
                container = pod["containers"][0]
                service = resources["Service"]["spec"]
                self.assertEqual(service["selector"], template["metadata"]["labels"])
                self.assertEqual(service["ports"][0]["port"], spec["port"])
                self.assertEqual(
                    service["ports"][0]["targetPort"], container["ports"][0]["name"]
                )
                volumes = {v["name"]: v for v in pod["volumes"]}
                claim = resources["PersistentVolumeClaim"]
                self.assertEqual(
                    volumes["data"]["persistentVolumeClaim"]["claimName"],
                    claim["metadata"]["name"],
                )
                self.assertEqual(
                    claim["spec"]["storageClassName"],
                    spec["storage"]["storageClassName"],
                )
                self.assertEqual(
                    claim["spec"]["resources"]["requests"]["storage"],
                    spec["storage"]["size"],
                )
                self.assertEqual(
                    volumes["ca"]["configMap"]["name"], spec["caConfigMapName"]
                )
                self.assertTrue(container["securityContext"]["readOnlyRootFilesystem"])
                env = {e["name"]: e["value"] for e in container["env"]}
                if name == "registry-mirror":
                    self.assertEqual(
                        env["REGISTRY_PROXY_REMOTEURL"], "https://registry-1.docker.io"
                    )
                    self.assertEqual(env["REGISTRY_LOG_LEVEL"], "info")
                    self.assertEqual(env["REGISTRY_HTTP_DEBUG_ADDR"], "")
                else:
                    self.assertEqual(
                        pod["serviceAccountName"],
                        resources["ServiceAccount"]["metadata"]["name"],
                    )
                    self.assertEqual(env["STORAGE_S3_BUCKET"], spec["bucket"])
                    self.assertEqual(env["AWS_REGION"], spec["region"])
                    self.assertEqual(
                        env["API_BASE_URL"],
                        "http://actions-cache.actions-cache.svc:8181",
                    )


if __name__ == "__main__":
    unittest.main()
