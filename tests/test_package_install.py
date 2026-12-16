"""Exercise the existing-cluster checks and package-only bootstrap phases."""

import unittest
from copy import deepcopy
from unittest.mock import patch

from tools import bootstrap, check_install, release


def healthy(condition, generation):
    return {"type": condition, "status": "True", "observedGeneration": generation}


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

    def installed_inventory(self):
        api = "pkg.crossplane.io/v1"
        counts = {
            "crossplane-arc": 7,
            "arc": 3,
            "arc-installation": 2,
            "arc-services": 1,
        }
        lock = {
            "apiVersion": "pkg.crossplane.io/v1beta1",
            "kind": "Lock",
            "metadata": {"name": "lock"},
            "packages": [],
        }
        items = {"lock": lock}
        for ref, (kind, name) in self.targets.items():
            source, digest = ref.split("@")
            image = source.rsplit("/", 1)[1]
            if kind == "Provider":
                name = "platform-helm"
            revision = f"{name}-current"
            obj = package(kind, name, ref)
            obj["apiVersion"] = api
            obj["metadata"]["generation"] = 2
            obj["status"] = {
                "currentRevision": revision,
                "currentIdentifier": ref,
                "conditions": [
                    healthy("Installed", 2),
                    healthy("Healthy", 2),
                ],
            }
            items[image] = obj
            status = {"conditions": [healthy("RevisionHealthy", 3)]}
            edges = []
            if kind == "Configuration":
                status.update(
                    foundDependencies=counts[image], installedDependencies=counts[image]
                )
                metadata = release.package_metadata(image, self.release["digests"])
                edges = metadata["spec"]["dependsOn"]
                for edge in edges:
                    edge["constraints"] = edge.pop("version")
            else:
                status["conditions"].append(healthy("RuntimeHealthy", 3))
            owner = {
                "apiVersion": api,
                "kind": kind,
                "controller": True,
                "name": name,
                "uid": obj["metadata"]["uid"],
            }
            items[image + "-revision"] = {
                "apiVersion": api,
                "kind": kind + "Revision",
                "metadata": {
                    "name": revision,
                    "generation": 3,
                    "ownerReferences": [owner],
                },
                "spec": {"image": ref, "desiredState": "Active"},
                "status": status,
            }
            lock["packages"].append(
                {
                    "apiVersion": api,
                    "kind": kind,
                    "name": revision,
                    "source": source,
                    "version": digest,
                    "dependencies": edges,
                }
            )
        lock["packages"].append(
            {
                "apiVersion": api,
                "kind": "Provider",
                "name": "unrelated-revision",
                "source": "registry.example.org/platform/unrelated",
                "version": "v1.0.0",
                "dependencies": [],
            }
        )
        return items

    def verify_installed(self, inventory):
        return check_install.check(
            list(inventory.values()), self.release, verify_installed=True
        )

    def test_installed_graph_reuses_helm_and_ignores_inactive_revisions(self):
        items = self.installed_inventory()
        old = deepcopy(items["provider-helm-revision"])
        old["metadata"]["name"] = "platform-helm-old"
        old["spec"].update(
            desiredState="Inactive", image="registry.example.org/old/helm:v1"
        )
        old.pop("status")
        items["previous"] = old
        self.assertEqual(len(self.verify_installed(items)), 8)

    def assert_invalid_changes(self, items, *cases):
        for case, target, changes in cases:
            with (
                self.subTest(case=case),
                patch.dict(target, changes),
                self.assertRaises(ValueError),
            ):
                self.verify_installed(items)

    def test_installed_graph_requires_all_objects(self):
        items = self.installed_inventory()
        for missing in ("lock", "arc", "arc-revision"):
            with self.subTest(missing=missing), self.assertRaises(ValueError):
                self.verify_installed(
                    {k: obj for k, obj in items.items() if k != missing}
                )

    def test_installed_graph_requires_one_current_lock(self):
        items = self.installed_inventory()
        lock = items["lock"]
        entries = lock["packages"]
        arc = next(entry for entry in entries if entry["source"].endswith("/arc"))
        edges = arc["dependencies"]
        digest = "sha256:" + "f" * 64
        self.assert_invalid_changes(
            items,
            ("duplicate lock", items, {"other": deepcopy(lock)}),
            ("wrong name", lock["metadata"], {"name": "stale"}),
            ("wrong API", lock, {"apiVersion": "pkg.crossplane.io/v1"}),
            ("deleting lock", lock["metadata"], {"deletionTimestamp": "pending"}),
            ("missing entry", lock, {"packages": [e for e in entries if e != arc]}),
            ("duplicate entry", lock, {"packages": entries + [arc]}),
            ("stale revision", arc, {"name": "arc-old"}),
            ("digest", arc, {"version": digest}),
            ("missing edge", arc, {"dependencies": edges[:-1]}),
            ("duplicate edge", arc, {"dependencies": edges + [edges[0]]}),
            ("wrong constraint", edges[0], {"constraints": digest}),
            ("wrong dependency", edges[0], {"package": "registry.example.org/other"}),
        )

    def test_installed_status_and_dependency_counts_must_match(self):
        items = self.installed_inventory()
        package = items["arc"]
        revision = items["crossplane-arc-revision"]
        self.assert_invalid_changes(
            items,
            ("stale revision", package["status"], {"currentRevision": "stale"}),
            ("wrong identifier", package["status"], {"currentIdentifier": self.helm}),
            ("disabled resolver", package["spec"], {"skipDependencyResolution": True}),
            ("disabled revision", revision["spec"], {"skipDependencyResolution": True}),
            ("deleting package", package["metadata"], {"deletionTimestamp": "pending"}),
            ("direct count only", revision["status"], {"foundDependencies": 3}),
            ("partly installed", revision["status"], {"installedDependencies": 6}),
            ("invalid dependency", revision["status"], {"invalidDependencies": 1}),
        )

    def test_installed_packages_and_runtimes_must_be_healthy(self):
        items = self.installed_inventory()
        for name, condition in (
            ("arc", "Installed"),
            ("arc-installation", "Healthy"),
            ("arc-services-revision", "RevisionHealthy"),
            ("provider-helm-revision", "RuntimeHealthy"),
            ("function-go-templating-revision", "RuntimeHealthy"),
        ):
            status = items[name]["status"]
            conditions = status["conditions"]
            state = next(c for c in conditions if c["type"] == condition)
            others = [c for c in conditions if c is not state]
            generation = items[name]["metadata"]["generation"]
            with self.subTest(name=name, condition=condition):
                self.assert_invalid_changes(
                    items,
                    ("missing", status, {"conditions": others}),
                    ("false", state, {"status": "False"}),
                    ("stale", state, {"observedGeneration": generation - 1}),
                    ("future", state, {"observedGeneration": generation + 1}),
                    ("noninteger", state, {"observedGeneration": float(generation)}),
                )
                with patch.dict(state), self.assertRaises(ValueError):
                    del state["observedGeneration"]
                    self.verify_installed(items)

    def test_generations_must_be_positive_integers_even_when_conditions_match(self):
        for name in ("arc", "provider-helm-revision"):
            for generation in (None, 0, -1, True, 1.5, "1"):
                items = self.installed_inventory()
                obj = items[name]
                if generation is None:
                    del obj["metadata"]["generation"]
                else:
                    obj["metadata"]["generation"] = generation
                for state in obj["status"]["conditions"]:
                    state["observedGeneration"] = generation
                with (
                    self.subTest(name=name, generation=generation),
                    self.assertRaises(ValueError),
                ):
                    self.verify_installed(items)

    def test_installed_packages_need_one_owned_active_revision(self):
        items = self.installed_inventory()
        revision = items["arc-revision"]
        meta = revision["metadata"]
        owner = meta["ownerReferences"][0]
        another = deepcopy(revision)
        another["metadata"]["name"] = "another-active"
        old_api = {"apiVersion": "pkg.crossplane.io/v1beta1"}
        self.assert_invalid_changes(
            items,
            ("wrong package API", items["arc"], old_api),
            ("wrong revision API", revision, old_api),
            ("orphan", meta, {"ownerReferences": []}),
            ("stale owner", owner, {"uid": "previous-owner"}),
            ("non-controller", owner, {"controller": False}),
            ("wrong image", revision["spec"], {"image": self.helm}),
            ("inactive", revision["spec"], {"desiredState": "Inactive"}),
            ("deleting revision", meta, {"deletionTimestamp": "pending"}),
            ("another active", items, {"another": another}),
        )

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
