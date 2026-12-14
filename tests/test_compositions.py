"""Render the public examples locally with Crossplane, Docker, Helm and PyYAML."""

import subprocess
import unittest
from pathlib import Path

import yaml

PACKAGES = Path(__file__).resolve().parents[1] / "packages"


def render(package, example, api=""):
    root = PACKAGES / package
    schemas = root / "apis" / api
    request = root / "examples" / f"{example}.yaml.tmpl"
    result = subprocess.check_output(
        [
            "crossplane",
            "composition",
            "render",
            request,
            schemas / "composition.yaml",
            root / "render/functions.yaml",
            "--xrd",
            schemas / "definition.yaml",
            "--crossplane-version",
            "v2.5.0",
        ],
        text=True,
    )
    _, *resources = yaml.safe_load_all(result)
    return yaml.safe_load(request.read_text()), resources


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


class CompositionTests(unittest.TestCase):
    def test_arc_package_has_only_helm_and_transform_dependencies(self):
        package = yaml.safe_load((PACKAGES / "arc/crossplane.yaml").read_text())
        self.assertCountEqual(
            [dep["package"] for dep in package["spec"]["dependsOn"]],
            [
                "xpkg.crossplane.io/crossplane-contrib/provider-helm",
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
        return release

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
        runner = yaml.safe_load(
            (PACKAGES / "arc/examples/runner-scale-set.yaml.tmpl").read_text()
        )
        account = runner["spec"]["values"]["controllerServiceAccount"]
        deployment = next(obj for obj in resources if obj["kind"] == "Deployment")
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
