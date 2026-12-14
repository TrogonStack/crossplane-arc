"""Exercise optional Docker and Karpenter settings through their pinned charts."""

import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from test_compositions import chart_objects, render, upgraded_crds


def post_render(objects, config_map):
    config = yaml.safe_load(config_map["data"]["patch.yaml"])
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "chart.yaml").write_text(yaml.safe_dump_all(objects))
        config["resources"] = ["chart.yaml"]
        (root / "kustomization.yaml").write_text(yaml.safe_dump(config))
        output = subprocess.check_output(["kustomize", "build", root], text=True)
    return {obj["kind"]: obj for obj in yaml.safe_load_all(output)}


class DockerKarpenterTests(unittest.TestCase):
    def test_docker_overrides_apply_to_the_chart_sidecar(self):
        request, resources = render("arc", "runner-docker", "runner-scale-set")
        self.assertCountEqual(
            [obj["kind"] for obj in resources], ["ConfigMap", "Release"]
        )
        objects = {obj["kind"]: obj for obj in resources}
        config = objects["ConfigMap"]
        release = objects["Release"]
        settings = release["spec"]["forProvider"]
        self.assertEqual(config["metadata"]["namespace"], settings["namespace"])
        self.assertEqual(
            settings["patchesFrom"],
            [
                {
                    "configMapKeyRef": {
                        "name": config["metadata"]["name"],
                        "key": "patch.yaml",
                    }
                }
            ],
        )
        chart = chart_objects(release)
        patched = post_render(chart, config)["AutoscalingRunnerSet"]
        spec = patched["spec"]["template"]["spec"]
        daemon = next(item for item in spec["initContainers"] if item["name"] == "dind")
        overrides = request["spec"]["docker"]
        for field in ["image", "command", "resources"]:
            self.assertEqual(daemon[field], overrides[field])
        self.assertEqual(daemon["args"][0], "dockerd")
        self.assertIn("--host=unix:///var/run/docker.sock", daemon["args"])
        self.assertEqual(daemon["args"][-len(overrides["args"]) :], overrides["args"])

    def test_karpenter_controller_bootstraps_capacity_crds(self):
        request, resources = render("eks-karpenter", "controller")
        (release,) = resources
        self.assertEqual(release["kind"], "Release")
        settings = release["spec"]["forProvider"]
        self.assertEqual(release["spec"]["rollbackLimit"], 3)
        self.assertEqual(settings["waitTimeout"], "5m")
        self.assertEqual(settings["maxHistory"], 20)
        self.assertFalse(settings["skipCRDs"])
        self.assertTrue(settings["skipCreateNamespace"])
        self.assertEqual(settings["namespace"], request["metadata"]["namespace"])
        self.assertEqual(settings["values"], request["spec"]["values"])
        objects = chart_objects(release)
        self.assertEqual(
            upgraded_crds("karpenter"),
            [obj for obj in objects if obj["kind"] == "CustomResourceDefinition"],
        )
        crds = {
            obj["metadata"]["name"]
            for obj in objects
            if obj["kind"] == "CustomResourceDefinition"
        }
        self.assertTrue(
            {
                "nodepools.karpenter.sh",
                "ec2nodeclasses.karpenter.k8s.aws",
                "nodeclaims.karpenter.sh",
            }
            <= crds
        )
        deployment = next(obj for obj in objects if obj["kind"] == "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        self.assertEqual(
            pod["serviceAccountName"], settings["values"]["serviceAccount"]["name"]
        )
        queue = next(
            e for e in pod["containers"][0]["env"] if e["name"] == "INTERRUPTION_QUEUE"
        )
        self.assertEqual(
            queue["value"], settings["values"]["settings"]["interruptionQueue"]
        )
        cluster = next(
            e for e in pod["containers"][0]["env"] if e["name"] == "CLUSTER_NAME"
        )
        self.assertEqual(
            cluster["value"], settings["values"]["settings"]["clusterName"]
        )


if __name__ == "__main__":
    unittest.main()
