"""Exercise the installation, independently reconciled pool and chart together."""

import json
import subprocess

import yaml
from render import PACKAGES, render_request
from test_compositions import chart_objects
from test_installation import PACKAGE, InstallationSchemaTestCase
from test_pool_cache import ACTIONS, BUILDKIT, runner_env
from test_runner_pool import ARC, compose, example
from test_runner_pool_schema import validate

from tools import bootstrap


def read(file):
    return yaml.safe_load((PACKAGES / file).read_text())


def platform():
    obj = read("arc-installation/examples/pool-defaults.yaml.tmpl")
    obj["metadata"]["uid"] = "original"
    obj["metadata"]["generation"] = 8
    obj["status"] = {
        "conditions": [
            {"type": t, "status": "True", "observedGeneration": 8}
            for t in ["Ready", "Synced"]
        ]
    }
    return obj


def pool():
    return read("arc/examples/runner-pool-reference.yaml.tmpl")


def resolve(request, installation, observed=()):
    _, (release,) = render_request(
        ARC, request, "runner-pool", required=[installation], observed=observed
    )
    return release


class PoolDefaultsTests(InstallationSchemaTestCase):
    def test_inherited_release_and_chart(self):
        parent, request = platform(), pool()
        spec = parent["spec"]
        spec["namespaces"].append({"name": "arc-systems", "mode": "Existing"})
        spec["datadog"] = {
            "controllerNamespace": "arc-systems",
            "agentNamespace": "monitoring",
            "agentLabels": {"app": "agent"},
        }
        defaults = spec["poolDefaults"]
        defaults.update(
            cache={"actions": ACTIONS, "buildkit": BUILDKIT},
            mirror={"host": "mirror.example.org", "caConfigMapRef": {"name": "ca"}},
            listener={
                "caConfigMapRef": {"name": "listener-bundle"},
                "tolerations": [{"key": "CriticalAddonsOnly", "operator": "Exists"}],
            },
        )
        self.assertEqual(validate(request).returncode, 0)
        _, resources = render_request(PACKAGE, parent)
        self.assertEqual([o["kind"] for o in resources], ["ProviderConfig"])
        release = resolve(request, parent)
        self.assertEqual(release["spec"]["providerConfigRef"]["name"], "in-cluster")
        self.assertEqual(
            release["metadata"]["annotations"][
                "arc.trogonstack.github.io/installation-uid"
            ],
            "original",
        )
        objects = {obj["kind"]: obj for obj in chart_objects(release)}
        scale = objects["AutoscalingRunnerSet"]["spec"]
        self.assertEqual(scale["runnerGroup"], "trusted-builds")
        self.assertEqual(scale["runnerScaleSetName"], "linux-builds")
        self.assertEqual(scale["githubConfigSecret"], "arc-github-app")
        self.assertEqual(scale["maxRunners"], 2)
        pod = scale["template"]["spec"]
        self.assertEqual(pod["nodeSelector"], {"workload": "trusted-ci"})
        self.assertEqual(
            pod["containers"][0]["image"], defaults["imageProfiles"][0]["runner"]
        )
        self.assertEqual(
            runner_env(pod)["CUSTOM_ACTIONS_RESULTS_URL"], ACTIONS["resultsUrl"]
        )
        (cpu,) = [
            e for e in pod["containers"][0]["env"] if e["name"] == "RUNNER_JOB_CPUS"
        ]
        self.assertEqual(
            cpu["valueFrom"]["resourceFieldRef"],
            {"containerName": "runner", "resource": "limits.cpu", "divisor": "1"},
        )
        daemon = pod["initContainers"][-1]
        self.assertIn("--registry-mirror=https://mirror.example.org", daemon["args"])
        self.assertEqual(daemon["image"], defaults["imageProfiles"][0]["docker"])
        listener = scale["listenerTemplate"]
        self.assertEqual(
            listener["spec"]["volumes"][0]["configMap"]["name"], "listener-bundle"
        )
        self.assertEqual(
            listener["spec"]["tolerations"], defaults["listener"]["tolerations"]
        )
        self.assertEqual(
            listener["metadata"]["labels"]["arc.trogonstack.github.io/installation"],
            "builds",
        )
        annotations = listener["metadata"]["annotations"]
        check = json.loads(annotations["ad.datadoghq.com/listener.checks"])
        main, *workers = check["openmetrics"]["instances"]
        self.assertIn({"gha_max_runners": "runners.max"}, main["metrics"])
        self.assertIn(
            {"gha_job_startup_duration_seconds": "jobs.startup_duration"},
            main["metrics"],
        )
        self.assertIn("name:linux-builds", main["tags"])
        self.assertEqual(
            {w["tags"][-1] for w in workers},
            {"cicd.worker.state:busy", "cicd.worker.state:available"},
        )
        standalone = example()
        standalone["metadata"]["name"] = "linux-builds"
        standalone["spec"]["monitoring"] = {"installation": "builds", "datadog": True}
        settings = compose(standalone)["spec"]["forProvider"]["values"]
        self.assertEqual(
            settings["listenerTemplate"]["metadata"]["annotations"], annotations
        )

    def test_group_binding_applies_only_to_the_named_pool(self):
        parent, request = platform(), pool()
        defaults = parent["spec"]["poolDefaults"]
        defaults["runnerGroupBindings"] = [
            {"name": "linux-tests", "runnerGroup": "trusted-tests"},
            {"name": "linux-other", "runnerGroup": "other"},
        ]
        release = resolve(request, parent)
        values = release["spec"]["forProvider"]["values"]
        self.assertEqual(values["runnerGroup"], "trusted-builds")
        request["spec"]["github"]["runnerGroup"] = "trusted-tests"
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent)
        self.assertIn("must match the installation", ctx.exception.stderr)
        request["metadata"]["name"] = "linux-tests"
        bound = resolve(request, parent)
        objects = {obj["kind"]: obj for obj in chart_objects(bound)}
        scale = objects["AutoscalingRunnerSet"]["spec"]
        self.assertEqual(scale["runnerGroup"], "trusted-tests")
        self.assertEqual(scale["githubConfigSecret"], values["githubConfigSecret"])
        for group in ("trusted-builds", "other", None):
            request["spec"]["github"] = {"runnerGroup": group} if group else {}
            with (
                self.subTest(group=group),
                self.assertRaises(subprocess.CalledProcessError) as ctx,
            ):
                resolve(request, parent)
            self.assertIn("must match the installation", ctx.exception.stderr)
        defaults["runnerGroupBindings"].append(
            {"name": "linux-tests", "runnerGroup": "trusted-builds"}
        )
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent)
        self.assertIn("Duplicate pool group binding", ctx.exception.stderr)

    def test_inherited_group_cannot_change_for_an_existing_release(self):
        parent, request = platform(), pool()
        request["spec"]["runner"] = {"profile": "restricted"}
        del request["spec"]["github"]
        defaults = parent["spec"]["poolDefaults"]
        original = resolve(request, parent)
        defaults["runnerGroupBindings"] = [
            {"name": "linux-builds", "runnerGroup": "trusted-tests"}
        ]
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent, [original])
        self.assertIn("separate pool", ctx.exception.stderr)
        bound = resolve(request, parent)
        self.assertEqual(
            bound["spec"]["forProvider"]["values"]["runnerGroup"], "trusted-tests"
        )
        resolve(request, parent, [bound])
        del defaults["runnerGroupBindings"]
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent, [bound])
        self.assertIn("separate pool", ctx.exception.stderr)

    def test_worker_binding_applies_only_to_the_named_pool(self):
        def placement(release):
            pod = release["spec"]["forProvider"]["values"]["template"]["spec"]
            return pod["nodeSelector"], pod["tolerations"]

        parent, request = platform(), pool()
        defaults = parent["spec"]["poolDefaults"]
        defaults["runnerGroupBindings"] = [
            {
                "name": "linux-tests",
                "runnerGroup": "trusted-tests",
                "scheduling": {"dedicated": {"key": "workload", "value": "tests"}},
            }
        ]
        selector, tolerations = placement(resolve(request, parent))
        self.assertEqual(selector, {"workload": "trusted-ci"})
        self.assertEqual(tolerations[0]["value"], "trusted-ci")
        request["metadata"]["name"] = "linux-tests"
        request["spec"]["github"]["runnerGroup"] = "trusted-tests"
        bound = resolve(request, parent)
        selector, tolerations = placement(bound)
        self.assertEqual(selector, {"workload": "tests"})
        self.assertEqual(
            tolerations,
            [
                {
                    "key": "workload",
                    "operator": "Equal",
                    "value": "tests",
                    "effect": "NoSchedule",
                }
            ],
        )
        objects = {obj["kind"]: obj for obj in chart_objects(bound)}
        self.assertEqual(
            objects["AutoscalingRunnerSet"]["spec"]["runnerGroup"], "trusted-tests"
        )

    def test_bound_workers_cannot_change_for_an_existing_release(self):
        parent, request = platform(), pool()
        defaults = parent["spec"]["poolDefaults"]
        original = resolve(request, parent)
        binding = {
            "name": "linux-builds",
            "runnerGroup": "trusted-builds",
            "scheduling": {"dedicated": {"key": "workload", "value": "builds"}},
        }
        defaults["runnerGroupBindings"] = [binding]
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent, [original])
        self.assertIn("dedicated workers", ctx.exception.stderr)
        bound = resolve(request, parent)
        resolve(request, parent, [bound])
        del binding["scheduling"]
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent, [bound])
        self.assertIn("dedicated workers", ctx.exception.stderr)
        resolve(request, parent, [original])

    def test_restricted_pool_never_inherits_docker(self):
        parent, request = platform(), pool()
        defaults = parent["spec"]["poolDefaults"]
        defaults["cache"] = {"actions": ACTIONS, "buildkit": BUILDKIT}
        image = "registry.example.org/runner@sha256:" + "b" * 64
        defaults["imageProfiles"].append({"name": "linux-v2", "runner": image})
        request["spec"]["runner"] = {"imageProfile": "linux-v2"}
        del request["spec"]["github"]
        self.assertEqual(validate(request).returncode, 0)
        values = resolve(request, parent)["spec"]["forProvider"]["values"]
        pod = values["template"]["spec"]
        self.assertEqual(pod["containers"][0]["image"], image)
        self.assertNotIn("initContainers", pod)
        self.assertEqual(
            runner_env(pod), {"CUSTOM_ACTIONS_RESULTS_URL": ACTIONS["resultsUrl"]}
        )
        self.assertNotIn("annotations", values["listenerTemplate"]["metadata"])
        parent["spec"]["opentelemetry"] = {"mode": "Disabled"}
        values = resolve(request, parent)["spec"]["forProvider"]["values"]
        self.assertNotIn("metadata", values["listenerTemplate"])

    def test_capacity_type_only_constrains_the_runner(self):
        def render(request):
            result = validate(request)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            if "installationRef" in request["spec"]:
                release = resolve(request, platform())
            else:
                release = compose(request)
            objects = {obj["kind"]: obj for obj in chart_objects(release)}
            return objects["AutoscalingRunnerSet"]["spec"]

        docker = example(docker=True)
        docker["spec"]["scheduling"]["dedicated"]["key"] = "builders"
        for request, capacity in (
            (example(), "spot"),
            (docker, "on-demand"),
            (pool(), "reserved"),
        ):
            with self.subTest(capacity=capacity):
                expected = render(request)
                pod = expected["template"]["spec"]
                key = "karpenter.sh/capacity-type"
                self.assertNotIn(key, json.dumps(expected))
                pod.setdefault("nodeSelector", {})[key] = capacity
                request["spec"]["runner"]["karpenterCapacityType"] = capacity
                self.assertEqual(render(request), expected)

    def test_karpenter_protection_is_on_by_default_and_runner_only(self):
        key = "karpenter.sh/do-not-disrupt"
        for source in (example, pool):
            for enabled in (True, False, None):
                request = source()
                with self.subTest(pool=request["metadata"]["name"], enabled=enabled):
                    if enabled is not None:
                        request["spec"]["runner"]["karpenterDoNotDisrupt"] = enabled
                    result = validate(request)
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )
                    if "installationRef" in request["spec"]:
                        release = resolve(request, platform())
                    else:
                        release = compose(request)
                    objects = {obj["kind"]: obj for obj in chart_objects(release)}
                    template = objects["AutoscalingRunnerSet"]["spec"]["template"]
                    if enabled is not False:
                        annotations = template["metadata"]["annotations"]
                        self.assertEqual(annotations.pop(key), "true")
                    self.assertNotIn(key, json.dumps(objects))

    def test_ephemeral_tool_storage_only_changes_the_runner(self):
        def render(request):
            result = validate(request)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            if "installationRef" in request["spec"]:
                release = resolve(request, platform())
            else:
                release = compose(request)
            objects = {obj["kind"]: obj for obj in chart_objects(release)}
            return objects["AutoscalingRunnerSet"]["spec"]

        root = "/home/runner/arc-tools"
        paths = {
            "XDG_CACHE_HOME": f"{root}/cache",
            "XDG_DATA_HOME": f"{root}/share",
            "CARGO_HOME": f"{root}/cargo",
            "RUSTUP_HOME": f"{root}/rustup",
        }
        for referenced in (False, True):
            for docker in (False, True):
                with self.subTest(referenced=referenced, docker=docker):
                    request = pool() if referenced else example(docker)
                    spec = request["spec"]
                    if referenced and not docker:
                        spec["runner"] = {"profile": "restricted"}
                        del spec["github"]
                    expected = render(request)
                    for key in ("arc-tools", *paths):
                        self.assertNotIn(key, json.dumps(expected))

                    pod = expected["template"]["spec"]
                    (runner,) = pod["containers"]
                    if docker:
                        *_, daemon = pod["initContainers"]
                        self.assertEqual(daemon["name"], "dind")
                        work = {"name": "work", "mountPath": "/home/runner/_work"}
                        self.assertIn({"name": "work", "emptyDir": {}}, pod["volumes"])
                        self.assertIn(work, runner["volumeMounts"])
                        self.assertIn(work, daemon["volumeMounts"])
                    else:
                        self.assertFalse(pod.get("initContainers"))
                        self.assertFalse(runner.get("volumeMounts"))

                    limit = runner["resources"]["limits"]["ephemeral-storage"]
                    pod.setdefault("volumes", []).append(
                        {"name": "arc-tools", "emptyDir": {"sizeLimit": limit}}
                    )
                    runner.setdefault("volumeMounts", []).append(
                        {"name": "arc-tools", "mountPath": root}
                    )
                    runner.setdefault("env", []).extend(
                        {"name": key, "value": path} for key, path in paths.items()
                    )
                    spec["runner"]["toolStorage"] = "ephemeral"
                    # Compare the entire scale set, including the listener and Docker.
                    self.assertEqual(render(request), expected)

    def test_reference_failures(self):
        for case, message in [
            ("missing", "is missing"),
            ("namespace", "this namespace"),
            ("group", "runner group"),
            ("unknown", "Unknown runner image"),
            ("restricted", "does not permit Docker"),
            ("pending", "Ready and Synced"),
        ]:
            parent, request = platform(), pool()
            defaults = parent["spec"]["poolDefaults"]
            if case == "missing":
                parent["metadata"]["name"] = "other"
            if case == "namespace":
                request["metadata"]["namespace"] = "other"
            if case == "group":
                request["spec"]["github"]["runnerGroup"] = "other"
            if case == "unknown":
                request["spec"]["runner"]["imageProfile"] = "unknown"
            if case == "restricted":
                del defaults["imageProfiles"][0]["docker"]
            if case == "pending":
                del parent["status"]
            with (
                self.subTest(case=case),
                self.assertRaises(subprocess.CalledProcessError) as ctx,
            ):
                resolve(request, parent)
            self.assertIn(message, ctx.exception.stderr)

    def test_first_release_requires_current_installation_conditions(self):
        for name, observed in (("Ready", 7), ("Synced", 7), ("Ready", None)):
            with self.subTest(condition=name, observed_generation=observed):
                parent = platform()
                conditions = parent["status"]["conditions"]
                condition = next(c for c in conditions if c["type"] == name)
                if observed is None:
                    del condition["observedGeneration"]
                else:
                    condition["observedGeneration"] = observed
                with self.assertRaises(subprocess.CalledProcessError) as ctx:
                    resolve(pool(), parent)
                self.assertIn("Ready and Synced", ctx.exception.stderr)

    def test_replacement_is_rejected_and_degraded_installation_allows_drain(self):
        parent, request = platform(), pool()
        release = resolve(request, parent)
        del parent["status"]
        request["spec"]["capacity"]["max"] = 0
        drained = resolve(request, parent, [release])
        self.assertEqual(drained["spec"]["forProvider"]["values"]["maxRunners"], 0)
        parent["metadata"]["uid"] = "replacement"
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent, [release])
        self.assertIn("removed or replaced", ctx.exception.stderr)

    def test_pool_cannot_replace_installation_settings(self):
        explicit = example(True)["spec"]
        for field in (
            "providerConfigRef",
            "controllerServiceAccount",
            "github",
            "runner",
            "docker",
        ):
            request = pool()
            request["spec"][field] = explicit[field]
            self.assertNotEqual(validate(request).returncode, 0, field)

    def test_pool_settings_replace_the_shared_ones(self):
        def settings(request):
            result = validate(request)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            values = resolve(request, parent)["spec"]["forProvider"]["values"]
            pod = values["template"]["spec"]
            daemon = pod["initContainers"][-1]
            env = runner_env(pod)
            return {
                "mirror": [a for a in daemon["args"] if "mirror" in a],
                "ca": [v["name"] for v in pod["volumes"] if "configMap" in v],
                "actions": env["CUSTOM_ACTIONS_RESULTS_URL"],
                "buildkit": env["ARC_BUILDKIT_CACHE_REPOSITORY"],
                "workers": (pod["nodeSelector"], pod["tolerations"][0]["value"]),
            }

        parent = platform()
        parent["spec"]["poolDefaults"].update(
            cache={"actions": ACTIONS, "buildkit": BUILDKIT},
            mirror={
                "host": "mirror.example.org",
                "port": 5443,
                "caConfigMapRef": {"name": "ca"},
            },
        )
        shared = settings(pool())
        host = "registry-mirror.registry-mirror.svc"
        service = "http://actions-cache.actions-cache.svc/"
        canary = {"dedicated": {"key": "workload", "value": "canary"}}
        for change, expected in (
            # The shared port and CA belong to the shared mirror.
            (
                {"docker": {"mirror": {"host": host, "scheme": "HTTP"}}},
                {"mirror": [f"--registry-mirror=http://{host}"], "ca": []},
            ),
            # One cache can change while the other stays shared.
            (
                {"cache": {"actions": {"resultsUrl": service}}},
                {"actions": service},
            ),
            (
                {"scheduling": canary},
                {"workers": ({"workload": "canary"}, "canary")},
            ),
        ):
            with self.subTest(change=change):
                request = pool()
                request["spec"].update(change)
                self.assertEqual(settings(request), {**shared, **expected})
        self.assertEqual(settings(pool()), shared)

    def test_pool_workers_win_over_a_binding_and_stay_fixed(self):
        parent, request = platform(), pool()
        defaults = parent["spec"]["poolDefaults"]
        defaults["runnerGroupBindings"] = [
            {
                "name": "linux-builds",
                "runnerGroup": "trusted-builds",
                "scheduling": {"dedicated": {"key": "workload", "value": "bound"}},
            }
        ]
        bound = resolve(request, parent)
        request["spec"]["scheduling"] = {
            "dedicated": {"key": "workload", "value": "canary"}
        }
        own = resolve(request, parent)
        pod = own["spec"]["forProvider"]["values"]["template"]["spec"]
        self.assertEqual(pod["nodeSelector"], {"workload": "canary"})
        resolve(request, parent, [own])
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent, [bound])
        self.assertIn("dedicated workers", ctx.exception.stderr)
        del defaults["runnerGroupBindings"]
        defaults["karpenter"] = {"mode": "Managed"}
        with self.assertRaises(subprocess.CalledProcessError) as ctx:
            resolve(request, parent)
        self.assertIn("does not manage Karpenter", ctx.exception.stderr)

    def test_capacity_and_provider_ownership(self):
        parent, request = platform(), pool()
        request["spec"]["runner"]["karpenterCapacityType"] = "on-demand"
        requests = [parent, request]
        definitions, releases = bootstrap.selected(requests)
        self.assertEqual(list(bootstrap.configs(requests, releases)), [])
        self.assertNotIn(
            "eksarccapacities", str(list(bootstrap.permissions(definitions, requests)))
        )
        capacity = read("eks-arc-capacity/examples/capacity.yaml.tmpl")["spec"]
        capacity.pop("workload")
        parent["spec"]["poolDefaults"]["karpenter"] = dict(mode="Managed", **capacity)
        definitions, releases = bootstrap.selected(requests)
        self.assertIn(
            "eksarccapacities", str(list(bootstrap.permissions(definitions, requests)))
        )
        _, resources = render_request(PACKAGE, parent)
        by_kind = {o["kind"]: o for o in resources}
        workers = by_kind["EKSARCCapacity"]
        self.assertEqual(workers["metadata"]["name"], "builds-workers")
        self.assertEqual(workers["spec"], dict(workload="trusted-ci", **capacity))
        _, generated = render_request(PACKAGES / "eks-arc-capacity", workers)
        node_pool = next(o for o in generated if o["kind"] == "NodePool")
        self.assertEqual(
            node_pool["spec"]["template"]["metadata"]["labels"]["workload"],
            "trusted-ci",
        )
        self.assertEqual(node_pool["spec"]["limits"], capacity["nodePool"]["limits"])

    def test_installation_rules_escape_reserved_namespace_field(self):
        # Instance validation skips the API server's CRD admission cost check.
        version = read("arc-installation/apis/definition.yaml")["spec"]["versions"][0]
        spec = version["schema"]["openAPIV3Schema"]["properties"]["spec"]
        for schema in (spec, spec["properties"]["poolDefaults"]):
            for validation in schema["x-kubernetes-validations"]:
                self.assertNotRegex(validation["rule"], r"\.namespace\b")

    def test_group_binding_schema(self):
        parent = read("arc-installation/examples/pool-defaults.yaml.tmpl")
        defaults = parent["spec"]["poolDefaults"]
        for name, group, valid in (
            ("linux-tests", "trusted-tests", True),
            ("null", "trusted-tests", False),
            ("a" * 46, "trusted-tests", False),
            ("linux-tests", "Default", False),
            ("linux-tests", "*", False),
        ):
            with self.subTest(name=name, group=group):
                defaults["runnerGroupBindings"] = [{"name": name, "runnerGroup": group}]
                self.validate_request(parent, valid)
        for scheduling, valid in (
            ({"dedicated": {"key": "workload", "value": "tests"}}, True),
            ({"dedicated": {"key": "Workload", "value": "tests"}}, False),
            ({"dedicated": {"key": "workload"}}, False),
            ({}, False),
        ):
            with self.subTest(scheduling=scheduling):
                defaults["runnerGroupBindings"] = [
                    {
                        "name": "linux-tests",
                        "runnerGroup": "trusted-tests",
                        "scheduling": scheduling,
                    }
                ]
                self.validate_request(parent, valid)
        capacity = read("eks-arc-capacity/examples/capacity.yaml.tmpl")["spec"]
        capacity.pop("workload")
        defaults["karpenter"] = dict(mode="Managed", **capacity)
        self.validate_request(parent, False)
        del defaults["runnerGroupBindings"][0]["scheduling"]
        self.validate_request(parent, True)
        del defaults["karpenter"]
        defaults["github"]["url"] += "/repo"
        del defaults["github"]["runnerGroup"]
        del defaults["imageProfiles"][0]["docker"]
        defaults["runnerGroupBindings"] = [
            {"name": "linux-tests", "runnerGroup": "trusted-tests"}
        ]
        self.validate_request(parent, False)
        del defaults["runnerGroupBindings"]
        self.validate_request(parent, True)

    def test_installation_schema(self):
        for case in (
            "valid",
            "namespace",
            "provider",
            "image",
            "selector",
            "profile",
            "capacity",
            "cache",
        ):
            parent = platform()
            del parent["status"]
            del parent["metadata"]["uid"]
            defaults = parent["spec"]["poolDefaults"]
            if case == "namespace":
                defaults["namespace"] = "other"
            if case == "provider":
                defaults["providerConfigRef"]["name"] = "other"
            if case == "image":
                defaults["imageProfiles"][0]["runner"] = "example/runner:latest"
            if case == "selector":
                del defaults["scheduling"]
            if case == "profile":
                defaults["defaultImageProfile"] = "undefined"
            if case == "capacity":
                defaults["karpenter"] = {"mode": "Managed"}
            if case == "cache":
                defaults["cache"] = {
                    "actions": {"resultsUrl": "http://cache.example.org/"}
                }
            with self.subTest(case=case):
                self.validate_request(parent, case == "valid")

    def test_shared_contracts_match_standalone_fields(self):
        def properties(path):
            version = read(path)["spec"]["versions"][0]
            return version["schema"]["openAPIV3Schema"]["properties"]["spec"][
                "properties"
            ]

        shared = properties("arc-installation/apis/definition.yaml")["poolDefaults"][
            "properties"
        ]
        standalone = properties("arc/apis/runner-pool/definition.yaml")
        for key in (
            "cache",
            "listener",
            "providerConfigRef",
            "controllerServiceAccount",
            "scheduling",
        ):
            self.assertEqual(shared[key], standalone[key])
        self.assertEqual(
            shared["github"]["properties"], standalone["github"]["properties"]
        )
        self.assertEqual(shared["mirror"], standalone["docker"]["properties"]["mirror"])
        images = shared["imageProfiles"]["items"]["properties"]
        for key in ("runner", "docker"):
            self.assertEqual(images[key], standalone[key]["properties"]["image"])
