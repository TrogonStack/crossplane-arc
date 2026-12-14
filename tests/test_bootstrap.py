"""Validate a complete bootstrap and the smaller, shared-controller path."""

import unittest

from test_installation import example

from tools import bootstrap as b


class BootstrapTests(unittest.TestCase):
    def test_portable_runtimes_have_shared_digest_pins_and_version_labels(self):
        versions = b.documents(b.PACKAGES / "runtime-versions.yaml")[0]
        definitions = b.PACKAGES.glob("*/apis/**/definition.yaml")
        packages = list(b.dependencies(definitions, "installer", []))
        found = {}
        for package in packages:
            if package["kind"] == "DeploymentRuntimeConfig":
                continue
            ref = package["spec"]["package"]
            if "/provider-aws-" in ref:
                self.assertRegex(ref, r":v\d+\.\d+\.\d+$")
                continue
            self.assertRegex(ref, r"@sha256:[a-f0-9]{64}$")
            version = package["metadata"]["labels"]["app.kubernetes.io/version"]
            self.assertRegex(version, r"^\d+\.\d+\.\d+$")
            found[ref] = version
        self.assertEqual(found, versions)
        self.assertEqual(len(found), 4)

    def test_shared_controller_keeps_helm_access_namespaced(self):
        x = example()
        pool = x["spec"]["components"][-1]
        x["spec"] = {
            "namespaces": [{"name": pool["namespace"], "mode": "Existing"}],
            "components": [pool],
        }
        defs, releases = b.selected([x])
        roles = list(b.access(releases, "system", "installer", "test"))
        self.assertEqual([r["kind"] for r in roles], ["Role", "RoleBinding"])
        self.assertEqual(
            roles[1]["subjects"],
            [{"kind": "ServiceAccount", "namespace": "system", "name": "installer"}],
        )
        self.assertEqual(roles[0]["metadata"]["namespace"], pool["namespace"])
        rules = roles[0]["rules"]
        self.assertTrue(
            any(r.get("resourceNames") == [pool["name"] + "-docker"] for r in rules)
        )
        self.assertEqual(list(b.controller_crds(releases)), [])
        self.assertEqual(len(list(b.configs([x], releases))), 1)
        grants = {
            name
            for doc in b.apis(defs, [x])
            for grant in doc.get("rules", [])
            for name in grant["resources"]
        }
        self.assertEqual(grants, {"arcrunnerscalesets", "configmaps"})
        api = list(b.apis(defs, [x]))
        self.assertEqual(
            {
                o["spec"]["names"]["kind"]
                for o in api
                if o["kind"] == "CompositeResourceDefinition"
            },
            {"ARCInstallation", "ARCRunnerScaleSet"},
        )
        self.assertFalse(
            any(
                "namespaces" in rule["resources"]
                for r in api
                for rule in r.get("rules", [])
            )
        )
        objs = list(b.dependencies(defs, "installer", [b.HELM]))
        self.assertTrue(all(o["kind"] == "Function" for o in objs))
        with self.assertRaises(ValueError):
            b.selected([x, x])

    def test_full_install_and_aws_optional_resources(self):
        x = example()
        requests = [x]
        for package, name in [
            ("eks-karpenter", "controller"),
            ("eks-arc-capacity", "capacity"),
            ("eks-karpenter-infrastructure", "infrastructure"),
            ("eks-arc-cache", "cache"),
        ]:
            requests.extend(
                b.documents(b.PACKAGES / package / "examples" / f"{name}.yaml.tmpl")
            )
        definitions, releases = b.selected(requests)
        objs = list(b.dependencies(definitions, "installer", []))
        names = [r["metadata"]["name"] for r in objs]
        self.assertEqual(len(names), len(set(names)))
        self.assertIn("crossplane-contrib-function-sequencer", names)
        self.assertIn("crossplane-contrib-provider-aws-iam", names)
        self.assertIn("crossplane-contrib-provider-aws-sqs", names)
        self.assertEqual(
            next(o for o in objs if o["kind"] == "DeploymentRuntimeConfig")["spec"][
                "serviceAccountTemplate"
            ]["metadata"]["name"],
            "installer",
        )
        apis = list(b.apis(definitions, requests))
        self.assertEqual(
            {
                r["spec"]["compositeTypeRef"]["kind"]
                for r in apis
                if r["kind"] == "Composition"
            },
            {
                r["spec"]["names"]["kind"]
                for r in apis
                if r["kind"] == "CompositeResourceDefinition"
            },
        )
        self.assertEqual(
            [o["metadata"]["namespace"] for o in b.configs(requests, releases)],
            ["karpenter"],
        )
        roles = list(b.access(releases, "platform", "installer", "ci"))
        by_ns = {
            r["metadata"].get("namespace"): r["rules"]
            for r in roles
            if r["kind"].endswith("Role")
        }
        self.assertEqual(
            set(by_ns), {None, "arc-runners", "arc-systems", "karpenter", "kube-system"}
        )
        self.assertTrue(
            any("customresourcedefinitions" in r["resources"] for r in by_ns[None])
        )
        self.assertTrue(any("nodeclaims" in r["resources"] for r in by_ns[None]))
        self.assertFalse(any("secrets" in r["resources"] for r in by_ns[None]))
        self.assertTrue(
            any("kube-dns" in r.get("resourceNames", []) for r in by_ns["kube-system"])
        )
        self.assertFalse(
            any("*" in r["verbs"] for rules in by_ns.values() for r in rules)
        )
        for release in releases:
            if release["kind"] in b.CONTROLLERS:
                release["spec"]["skipCRDs"] = True
        crds = list(b.controller_crds(releases))
        self.assertEqual(
            {d["spec"]["group"] for d in crds},
            {
                "actions.github.com",
                "karpenter.sh",
                "karpenter.k8s.aws",
                "autoscaling.x-k8s.io",
            },
        )

    def test_standalone_cloud_free_canary(self):
        x = b.documents(
            b.PACKAGES / "arc-installation/examples/shared-controller.yaml.tmpl"
        )[0]
        definitions, releases = b.selected([x])
        self.assertEqual([r["kind"] for r in releases], ["ARCRunnerScaleSet"])
        self.assertFalse(
            any(
                "aws" in pkg["metadata"]["name"]
                for pkg in b.dependencies(definitions, "installer", [])
            )
        )
        self.assertEqual(list(b.controller_crds(releases)), [])
        self.assertEqual(len(list(b.configs([x], releases))), 1)
        grants = {
            name
            for doc in b.apis(definitions, [x])
            for grant in doc.get("rules", [])
            for name in grant["resources"]
        }
        self.assertEqual(grants, {"arcrunnerscalesets"})
