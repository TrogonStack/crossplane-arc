"""Check the provider's namespace grant against the rendered runner chart."""

import unittest
from itertools import product

import yaml
from render import PACKAGES
from test_compositions import chart_objects, render

RBAC = "rbac.authorization.k8s.io"
CHART_RESOURCES = {
    "Role": (RBAC, "roles"),
    "RoleBinding": (RBAC, "rolebindings"),
    "ServiceAccount": ("", "serviceaccounts"),
    "AutoscalingRunnerSet": ("actions.github.com", "autoscalingrunnersets"),
}


def grants(rules):
    return {
        grant
        for rule in rules
        for grant in product(rule["apiGroups"], rule["resources"], rule["verbs"])
    }


class RunnerPoolAccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = PACKAGES / "arc/setup/runner-pool-rbac.yaml.tmpl"
        cls.role, cls.binding = yaml.safe_load_all(path.read_text())

    def test_only_the_provider_receives_the_namespaced_role(self):
        self.assertEqual(self.role["kind"], "Role")
        self.assertEqual(self.binding["kind"], "RoleBinding")
        self.assertEqual(self.role["metadata"]["namespace"], "arc-runners")
        self.assertEqual(self.binding["metadata"], self.role["metadata"])
        self.assertEqual(
            self.binding["roleRef"],
            {"apiGroup": RBAC, "kind": "Role", "name": self.role["metadata"]["name"]},
        )
        self.assertEqual(
            self.binding["subjects"],
            [
                {
                    "kind": "ServiceAccount",
                    "name": "provider-helm-arc",
                    "namespace": "crossplane-system",
                }
            ],
        )

    def test_grants_match_helm_and_every_rendered_manager_rule(self):
        for example in ("runner-pool", "runner-pool-docker"):
            with self.subTest(example=example):
                request, (release,) = render("arc", example, "runner-pool")
                self.assertEqual(release["apiVersion"], "helm.m.crossplane.io/v1beta1")
                params = release["spec"]["forProvider"]
                self.assertEqual(params["namespace"], request["metadata"]["namespace"])
                self.assertTrue(params["wait"])
                self.assertNotIn("patchesFrom", params)
                objects = chart_objects(release)
                self.assertCountEqual(
                    [o["kind"] for o in objects], list(CHART_RESOURCES)
                )

                # Helm stores release revisions in Secrets and watches chart resources.
                needed = {
                    ("", "secrets", verb)
                    for verb in ("create", "delete", "get", "list", "update")
                }
                for obj in objects:
                    self.assertEqual(obj["metadata"]["namespace"], params["namespace"])
                    group, resource = CHART_RESOURCES[obj["kind"]]
                    self.assertEqual(obj["apiVersion"].rpartition("/")[0], group)
                    for verb in ("create", "delete", "get", "list", "patch", "watch"):
                        needed.add((group, resource, verb))
                    if obj["kind"] == "Role":
                        needed.update(grants(obj["rules"]))
                    elif obj["kind"] == "RoleBinding":
                        controller = request["spec"]["controllerServiceAccount"]
                        self.assertEqual(
                            obj["subjects"], [{"kind": "ServiceAccount", **controller}]
                        )
                    elif obj["kind"] == "AutoscalingRunnerSet":
                        github = request["spec"]["github"]
                        self.assertEqual(
                            obj["spec"].get("runnerGroup"), github.get("runnerGroup")
                        )
                        self.assertEqual(
                            obj["spec"]["githubConfigSecret"],
                            github["secretRef"]["name"],
                        )

                for rule in self.role["rules"]:
                    self.assertEqual(set(rule), {"apiGroups", "resources", "verbs"})
                self.assertEqual(grants(self.role["rules"]), needed)
