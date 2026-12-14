"""Exercise the existing-cluster checks and package-only bootstrap phases."""

import unittest

from tools import bootstrap, check_install


def package(kind, name, ref):
    return {
        "kind": kind,
        "metadata": {"name": name, "uid": f"uid-{name}"},
        "spec": {"package": ref},
    }


class PackageInstallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.targets, cls.owners = check_install.inventory_targets()
        cls.helm = next(ref for ref in cls.targets if "/provider-helm:" in ref)

    def test_clean_cluster_and_repeat_install(self):
        self.assertEqual(check_install.check([]), [])
        installed = [
            package(kind, name, ref) for ref, (kind, name) in self.targets.items()
        ]
        for (kind, name), ref in self.owners.items():
            owner = self.targets[ref][1]
            installed.append(
                {
                    "kind": kind,
                    "metadata": {
                        "name": name,
                        "ownerReferences": [
                            {"kind": "Configuration", "uid": f"uid-{owner}"}
                        ],
                    },
                }
            )
        self.assertEqual(len(check_install.check(installed)), 8)

    def test_cannot_reinstall_an_older_bundle_or_skip_resolution(self):
        bundle = next(ref for ref in self.targets if "/bundle:" in ref)
        disabled = package("Configuration", "crossplane-arc", bundle)
        disabled["spec"]["skipDependencyResolution"] = True
        with self.assertRaisesRegex(ValueError, "disabled"):
            check_install.check([disabled])
        older = package("Configuration", "other", bundle.rsplit(":", 1)[0] + ":v0.0.1")
        with self.assertRaisesRegex(ValueError, "needs review"):
            check_install.check([older])
        other = package(
            "Configuration", "other", "registry.example.org/unrelated/bundle:v1"
        )
        self.assertEqual(check_install.check([other]), [])

    def test_reuse_existing_provider_but_reject_conflicts(self):
        existing = package("Provider", "platform-helm", self.helm)
        self.assertIn("platform-helm", check_install.check([existing])[0])
        function = next(ref for ref in self.targets if "/function-" in ref)
        for items in [
            [existing, package("Provider", "another", self.helm)],
            [package("Provider", "other", self.helm.split(":")[0] + ":v0.1.0")],
            [
                package(
                    "Provider",
                    "other",
                    self.helm.replace("xpkg.crossplane.io", "registry.example.org"),
                )
            ],
            [package("Provider", bootstrap.HELM, "registry.example.org/unrelated:v1")],
            [package("Function", "different-name", function)],
            [
                package(
                    "Configuration",
                    "another-name",
                    next(ref for ref in self.targets if "/bundle:" in ref),
                )
            ],
        ]:
            with self.subTest(items=items), self.assertRaises(ValueError):
                check_install.check(items)

    def test_directly_applied_or_foreign_apis_need_review(self):
        for (kind, name), ref in self.owners.items():
            obj = {"kind": kind, "metadata": {"name": name}}
            with self.assertRaises(ValueError):
                check_install.check([obj])
            obj["metadata"]["ownerReferences"] = [
                {"kind": "Configuration", "uid": "other"}
            ]
            with self.assertRaises(ValueError):
                check_install.check([obj, package("Configuration", "existing", ref)])

    def test_package_bootstrap_does_not_create_provider_functions_or_apis(self):
        requests = bootstrap.documents(
            bootstrap.PACKAGES / "arc-installation/examples/shared-controller.yaml.tmpl"
        )
        definitions, _ = bootstrap.selected(requests)
        (role,) = bootstrap.permissions(definitions, requests)
        self.assertEqual(role["kind"], "ClusterRole")
        self.assertEqual(role["rules"][0]["resources"], ["arcrunnerscalesets"])
        self.assertEqual(
            list(bootstrap.helm_runtime(definitions, "installer", [bootstrap.HELM])), []
        )
        runtime, image = bootstrap.helm_runtime(definitions, "installer")
        self.assertEqual(runtime["kind"], "DeploymentRuntimeConfig")
        self.assertEqual(
            runtime["spec"]["serviceAccountTemplate"]["metadata"]["name"], "installer"
        )
        self.assertEqual(image["kind"], "ImageConfig")
        self.assertEqual(
            image["spec"]["runtime"]["configRef"]["name"], runtime["metadata"]["name"]
        )
        self.assertEqual(
            image["spec"]["matchImages"], [{"prefix": self.helm.rsplit(":", 1)[0]}]
        )
