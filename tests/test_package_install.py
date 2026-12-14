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
        cls.release = {
            "version": bootstrap.documents(
                bootstrap.PACKAGES / "crossplane-arc/examples/configuration.yaml.tmpl"
            )[0]["metadata"]["labels"]["app.kubernetes.io/version"],
            "digests": {
                name: "sha256:" + str(i) * 64
                for i, name in enumerate(
                    ("arc", "arc-installation", "arc-services", "crossplane-arc")
                )
            },
        }
        cls.targets, cls.owners = check_install.inventory_targets(cls.release)
        cls.helm = next(ref for ref in cls.targets if "/provider-helm@" in ref)

    def preflight(self, items):
        return check_install.check(items, self.release)

    def test_clean_cluster_and_repeat_install(self):
        self.assertEqual(self.preflight([]), [])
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
        self.assertEqual(len(self.preflight(installed)), 8)

    def test_cannot_reinstall_an_older_bundle_or_skip_resolution(self):
        bundle = next(ref for ref in self.targets if "/crossplane-arc@" in ref)
        disabled = package("Configuration", "crossplane-arc", bundle)
        disabled["spec"]["skipDependencyResolution"] = True
        with self.assertRaisesRegex(ValueError, "disabled"):
            self.preflight([disabled])
        older = package("Configuration", "other", bundle.partition("@")[0] + ":v0.0.1")
        with self.assertRaisesRegex(ValueError, "needs review"):
            self.preflight([older])
        other = package(
            "Configuration", "other", "registry.example.org/unrelated/bundle:v1"
        )
        self.assertEqual(self.preflight([other]), [])

    def test_reuse_existing_provider_but_reject_conflicts(self):
        existing = package("Provider", "platform-helm", self.helm)
        self.assertIn("platform-helm", self.preflight([existing])[0])
        function = next(ref for ref in self.targets if "/function-" in ref)
        for items in [
            [existing, package("Provider", "another", self.helm)],
            [package("Provider", "other", self.helm.partition("@")[0] + ":v0.1.0")],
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
                    next(ref for ref in self.targets if "/crossplane-arc@" in ref),
                )
            ],
        ]:
            with self.subTest(items=items), self.assertRaises(ValueError):
                self.preflight(items)

    def test_directly_applied_or_foreign_apis_need_review(self):
        for (kind, name), ref in self.owners.items():
            obj = {"kind": kind, "metadata": {"name": name}}
            with self.assertRaises(ValueError):
                self.preflight([obj])
            obj["metadata"]["ownerReferences"] = [
                {"kind": "Configuration", "uid": "other"}
            ]
            with self.assertRaises(ValueError):
                self.preflight([obj, package("Configuration", "existing", ref)])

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
            image["spec"]["matchImages"], [{"prefix": self.helm.partition("@")[0]}]
        )
