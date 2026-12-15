"""Render the public examples locally with Crossplane, Docker, Helm and PyYAML."""

import subprocess
import sys
import unittest

import yaml
from render import PACKAGES, render_request


def render(package, example, api=""):
    root = PACKAGES / package
    request = yaml.safe_load((root / "examples" / f"{example}.yaml.tmpl").read_text())
    _, resources = render_request(root, request, api)
    return request, resources


def chart_objects(release):
    params = release["spec"]["forProvider"]
    chart = params["chart"]
    result = subprocess.run(
        [
            "helm",
            "template",
            release["metadata"]["annotations"]["crossplane.io/external-name"],
            f"{chart['repository']}/{chart['name']}@{chart['digest']}",
            "--namespace",
            params["namespace"],
            "--include-crds",
            "--values",
            "-",
        ],
        input=yaml.safe_dump(params["values"]),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    )
    return [obj for obj in yaml.safe_load_all(result.stdout) if obj]


def upgraded_crds(component):
    result = subprocess.check_output(
        [sys.executable, PACKAGES.parent / "tools/render_crds.py", component], text=True
    )
    return list(yaml.safe_load_all(result))


class CompositionTests(unittest.TestCase):
    def test_arc_package_has_no_cloud_dependencies(self):
        package = yaml.safe_load((PACKAGES / "arc/crossplane.yaml").read_text())
        self.assertCountEqual(
            [dep["package"] for dep in package["spec"]["dependsOn"]],
            [
                "xpkg.crossplane.io/crossplane-contrib/provider-helm",
                "xpkg.crossplane.io/crossplane-contrib/function-go-templating",
                "xpkg.crossplane.io/crossplane-contrib/function-patch-and-transform",
            ],
        )

    def arc_release(self, name):
        request, resources = render("arc", name, name)
        self.assertEqual([r["kind"] for r in resources], ["Release"])
        release = resources[0]
        self.assertEqual(release["apiVersion"], "helm.m.crossplane.io/v1beta1")
        params = release["spec"]["forProvider"]
        self.assertEqual(params["namespace"], request["metadata"]["namespace"])
        self.assertEqual(release["metadata"]["namespace"], params["namespace"])
        self.assertEqual(
            release["metadata"]["annotations"]["crossplane.io/external-name"],
            request["metadata"]["name"],
        )
        self.assertEqual(params["values"], request["spec"]["values"])
        self.assertEqual(
            release["spec"]["providerConfigRef"],
            {"kind": "ProviderConfig", **request["spec"]["providerConfigRef"]},
        )
        self.assertTrue(params["skipCreateNamespace"])
        self.assertEqual(release["spec"]["rollbackLimit"], 3)
        self.assertEqual(params["waitTimeout"], "5m")
        self.assertEqual(params["maxHistory"], 20)
        return release

    def test_helm_recovery_overrides_and_separate_crd_owner(self):
        for package, example, api in [
            ("arc", "controller", "controller"),
            ("arc", "runner-scale-set", "runner-scale-set"),
            ("eks-karpenter", "controller", ""),
        ]:
            with self.subTest(package=package, api=api):
                root = PACKAGES / package
                request = yaml.safe_load(
                    (root / "examples" / f"{example}.yaml.tmpl").read_text()
                )
                if example == "controller":
                    request["spec"]["skipCRDs"] = True
                request["spec"]["helm"] = {
                    "rollbackLimit": 0,
                    "waitTimeout": "8m",
                    "maxHistory": 0,
                }
                _, resources = render_request(root, request, api)
                (release,) = resources
                self.assertEqual(release["spec"]["rollbackLimit"], 0)
                params = release["spec"]["forProvider"]
                self.assertTrue(params["wait"])
                self.assertTrue(params["skipCRDs"])
                self.assertEqual(params["waitTimeout"], "8m")
                self.assertEqual(params["maxHistory"], 0)
                self.assertEqual(params["values"], request["spec"]["values"])

    def test_runner_only_reuses_controller(self):
        release = self.arc_release("runner-scale-set")
        params = release["spec"]["forProvider"]
        self.assertTrue(params["skipCRDs"])
        resources = chart_objects(release)
        self.assertCountEqual(
            [obj["kind"] for obj in resources],
            ["ServiceAccount", "Role", "RoleBinding", "AutoscalingRunnerSet"],
        )
        by_kind = {obj["kind"]: obj for obj in resources}
        self.assertIn(
            {"kind": "ServiceAccount", **params["values"]["controllerServiceAccount"]},
            by_kind["RoleBinding"]["subjects"],
        )
        spec = by_kind["AutoscalingRunnerSet"]["spec"]
        for field in (
            "githubConfigSecret",
            "runnerScaleSetName",
            "minRunners",
            "maxRunners",
        ):
            self.assertEqual(spec[field], params["values"][field])

    def test_controller_serves_runner_example(self):
        release = self.arc_release("controller")
        params = release["spec"]["forProvider"]
        self.assertFalse(params["skipCRDs"])
        resources = chart_objects(release)
        self.assertEqual(
            upgraded_crds("arc"),
            [obj for obj in resources if obj["kind"] == "CustomResourceDefinition"],
        )
        runner = yaml.safe_load(
            (PACKAGES / "arc/examples/runner-scale-set.yaml.tmpl").read_text()
        )
        account = runner["spec"]["values"]["controllerServiceAccount"]
        deployment = next(obj for obj in resources if obj["kind"] == "Deployment")
        pod = deployment["spec"]["template"]["spec"]
        manager = pod["containers"][0]
        self.assertRegex(manager["image"], r"@sha256:[a-f0-9]{64}$")
        env = {e["name"]: e.get("value") for e in manager["env"]}
        self.assertEqual(env["CONTROLLER_MANAGER_CONTAINER_IMAGE"], manager["image"])
        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
        self.assertFalse(manager["securityContext"]["allowPrivilegeEscalation"])
        self.assertEqual(deployment["metadata"]["namespace"], account["namespace"])
        self.assertEqual(
            deployment["spec"]["template"]["spec"]["serviceAccountName"],
            account["name"],
        )
        self.assertIn(
            "autoscalingrunnersets.actions.github.com",
            [
                obj["metadata"]["name"]
                for obj in resources
                if obj["kind"] == "CustomResourceDefinition"
            ],
        )

    def test_optional_capacity_matches_runner_placement(self):
        request, resources = render("eks-arc-capacity", "capacity")
        self.assertCountEqual(
            [r["kind"] for r in resources], ["EC2NodeClass", "NodePool"]
        )
        by_kind = {obj["kind"]: obj for obj in resources}
        node_class = by_kind["EC2NodeClass"]
        self.assertEqual(node_class["spec"], request["spec"]["nodeClass"])
        pool = by_kind["NodePool"]["spec"]["template"]
        self.assertEqual(
            pool["spec"]["nodeClassRef"]["name"], node_class["metadata"]["name"]
        )
        runner = yaml.safe_load(
            (PACKAGES / "arc/examples/runner-scale-set.yaml.tmpl").read_text()
        )
        placement = runner["spec"]["values"]["template"]["spec"]
        self.assertEqual(pool["metadata"]["labels"], placement["nodeSelector"])
        for taint in pool["spec"]["taints"]:
            self.assertIn({"operator": "Equal", **taint}, placement["tolerations"])


if __name__ == "__main__":
    unittest.main()
