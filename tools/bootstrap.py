"""Render one GitOps phase for the selected Crossplane ARC requests. Never applies resources."""

import argparse
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import yaml

if __package__:
    from .render_crds import PACKAGES, chart_info, render_crds
else:
    from render_crds import PACKAGES, chart_info, render_crds

RBAC = "rbac.authorization.k8s.io"
HELM = "crossplane-contrib-provider-helm"
CONTROLLERS = {"ARCController": "arc", "EKSKarpenterController": "karpenter"}
POOL = "ARCRunnerScaleSet"
TYPED_POOL = "ARCRunnerPool"
VERBS = ["get", "list", "watch", "create", "update", "patch", "delete"]
RESOURCES = {
    "Deployment": "deployments",
    "ServiceAccount": "serviceaccounts",
    "Service": "services",
    "ConfigMap": "configmaps",
    "PodDisruptionBudget": "poddisruptionbudgets",
    "Role": "roles",
    "RoleBinding": "rolebindings",
    "ClusterRole": "clusterroles",
    "ClusterRoleBinding": "clusterrolebindings",
    "AutoscalingRunnerSet": "autoscalingrunnersets",
}


class ManifestDumper(yaml.SafeDumper):
    """Keep embedded composition templates readable for review."""

    def ignore_aliases(self, data):
        return True


def _string(dumper, value):
    return dumper.represent_scalar(
        "tag:yaml.org,2002:str", value, style="|" if "\n" in value else None
    )


ManifestDumper.add_representer(str, _string)


def documents(path):
    return [doc for doc in yaml.safe_load_all(path.read_text()) if doc]


def selected(requests):
    """Discover definitions from source so new packages keep their own dependency pins."""
    catalog = {}
    for definition in sorted(PACKAGES.glob("*/apis/**/definition.yaml")):
        xrd = documents(definition)[0]
        catalog[xrd["spec"]["names"]["kind"]] = definition
    selected_apis = set()
    releases = {}
    for request in requests:
        if request["apiVersion"] != "arc.trogonstack.github.io/v1alpha1":
            raise ValueError("Expected an ARC v1alpha1 request")
        kind = request["kind"]
        items = [dict(request["metadata"], kind=kind, spec=request["spec"])]
        if kind == "ARCInstallation":
            items.extend(request["spec"]["components"])
            defaults = request["spec"].get("poolDefaults", {})
            if "karpenter" in defaults:
                selected_apis.add(catalog["EKSARCCapacity"])
            if defaults:
                selected_apis.add(catalog[TYPED_POOL])
        if kind == TYPED_POOL and "installationRef" in request["spec"]:
            selected_apis.add(catalog["ARCInstallation"])
        for item in items:
            kind = item["kind"]
            if kind not in catalog:
                raise ValueError(f"Unknown component {kind}")
            selected_apis.add(catalog[kind])
            if kind in CONTROLLERS or kind in (POOL, TYPED_POOL):
                key = (item["namespace"], item["name"])
                if key in releases:
                    raise ValueError(f"Duplicate release {key}")
                releases[key] = item
    return sorted(selected_apis), list(releases.values())


def packages(definitions):
    return sorted({PACKAGES / f.relative_to(PACKAGES).parts[0] for f in definitions})


def dependencies(definitions, account, reuse):
    versions = documents(PACKAGES / "runtime-versions.yaml")[0]
    pins = {}
    for package in packages(definitions):
        for dep in documents(package / "crossplane.yaml")[0]["spec"]["dependsOn"]:
            name = "-".join(dep["package"].split("/")[-2:])
            metadata = {"name": name}
            if dep["version"].startswith("sha256:"):
                ref = f"{dep['package']}@{dep['version']}"
                if ref not in versions:
                    raise ValueError(f"No runtime version recorded for {ref}")
                metadata["labels"] = {"app.kubernetes.io/version": versions[ref]}
            else:
                ref = f"{dep['package']}:{dep['version']}"
            if name in pins and pins[name]["spec"]["package"] != ref:
                raise ValueError(f"Incompatible dependency pins for {name}")
            pins[name] = {
                "apiVersion": dep["apiVersion"],
                "kind": dep["kind"],
                "metadata": metadata,
                "spec": {"package": ref},
            }
    if set(reuse) - pins.keys():
        raise ValueError("Only selected dependencies can be reused")
    if HELM in pins and HELM not in reuse:
        runtime = {
            "apiVersion": "pkg.crossplane.io/v1beta1",
            "kind": "DeploymentRuntimeConfig",
            "metadata": {"name": account},
            "spec": {
                "serviceAccountTemplate": {"metadata": {"name": account}},
                "deploymentTemplate": {
                    "spec": {
                        "selector": {},
                        "template": {
                            "spec": {"containers": [{"name": "package-runtime"}]}
                        },
                    }
                },
            },
        }
        yield runtime
        pins[HELM]["spec"]["runtimeConfigRef"] = {"name": account}
    for name, obj in pins.items():
        if name not in reuse:
            yield obj


def helm_runtime(definitions, account, reuse=()):
    """Configure a new Helm provider installed by package dependency resolution."""
    for obj in dependencies(definitions, account, reuse):
        if obj["kind"] == "DeploymentRuntimeConfig":
            yield obj
        elif obj["metadata"]["name"] == HELM:
            yield {
                "apiVersion": "pkg.crossplane.io/v1beta1",
                "kind": "ImageConfig",
                "metadata": {"name": account},
                "spec": {
                    "matchImages": [{"prefix": obj["spec"]["package"].split("@")[0]}],
                    "runtime": {"configRef": {"name": account}},
                },
            }


def requested_permissions(requests, definitions):
    """Limit the package role templates to operations required by this platform."""
    specs = [x["spec"] for x in requests if x["kind"] == "ARCInstallation"]
    children = [c for s in specs for c in s["components"]]
    namespaces = [ns for s in specs for ns in s["namespaces"]]
    pools = [r for r in requests + children if r["kind"] == POOL]
    kinds = {r["kind"] for r in requests + children}
    wanted = {"arc": set(), "arc-installation": set(), "arc-services": set()}
    if any("docker" in pool["spec"] for pool in pools):
        wanted["arc"].add("configmaps")

    parent = wanted["arc-installation"]
    for path in definitions:
        names = documents(path)[0]["spec"]["names"]
        if any(c["kind"] == names["kind"] for c in children):
            parent.add(names["plural"])
    for ns in namespaces:
        if ns["mode"] == "Managed":
            parent.add("namespaces")
        if ns.get("createHelmProviderConfig"):
            parent.add("providerconfigs")
        if "network" in ns:
            parent.add("networkpolicies")
    for spec in specs:
        if "karpenter" in spec.get("poolDefaults", {}):
            parent.add("eksarccapacities")
        telemetry = spec.get("opentelemetry", {})
        if telemetry.get("mode") == "Managed" and telemetry.get("endpoint"):
            parent.update(["deployments", "configmaps", "serviceaccounts", "services"])
        if "caBundle" in spec:
            parent.add("configmaps")
        if "githubApp" in spec:
            parent.add("externalsecrets")
        if spec.get("datadog", {}).get("alertMessage"):
            parent.add("datadogmonitors")
        if "prometheus" in spec:
            parent.add("podmonitors")
            if spec["prometheus"].get("alerts"):
                parent.add("prometheusrules")
        if any(
            spec.get(k, {}).get("manageAgentEgress")
            for k in ("datadog", "prometheus", "opentelemetry")
        ):
            parent.add("networkpolicies")

    services = wanted["arc-services"]
    if "ARCBuildKit" in kinds:
        services.update(["daemonsets", "configmaps"])
    if "ARCActionsCache" in kinds:
        services.add("serviceaccounts")
    for server in requests + children:
        if server["kind"] not in ("ARCActionsCache", "ARCRegistryMirror"):
            continue
        services.add("services")
        storage = server["spec"]["storage"]
        if storage.get("retentionPolicy") == "Retain":
            services.add("statefulsets")
        else:
            services.add("deployments")
            if "existingClaim" not in storage:
                services.add("persistentvolumeclaims")
    return wanted


def permissions(definitions, requests):
    wanted = requested_permissions(requests, definitions)
    for package in packages(definitions):
        role = package / "setup/rbac.yaml"
        if role.exists():
            for obj in documents(role):
                if package.name in wanted:
                    for rule in obj["rules"]:
                        rule["resources"] = [
                            r for r in rule["resources"] if r in wanted[package.name]
                        ]
                    obj["rules"] = [rule for rule in obj["rules"] if rule["resources"]]
                if obj["rules"]:
                    yield obj
        if package.name == "arc-installation":
            if "deployments" in wanted[package.name]:
                yield from documents(package / "setup/collector-rbac.yaml")
            if "eksarccapacities" in wanted[package.name]:
                yield from documents(package / "setup/capacity-rbac.yaml")


def apis(definitions, requests):
    yield from permissions(definitions, requests)
    for path in definitions:
        yield from documents(path)
    for path in definitions:
        yield from documents(path.with_name("composition.yaml"))


def configs(requests, releases):
    managed = {
        ns["name"]
        for request in requests
        if request["kind"] == "ARCInstallation"
        for ns in request["spec"]["namespaces"]
        if ns.get("createHelmProviderConfig")
    }
    targets = {
        release["namespace"]
        for release in releases
        if "installationRef" not in release["spec"]
        and release["spec"]["providerConfigRef"]["name"] == "in-cluster"
    }
    for namespace in sorted(targets - managed):
        yield {
            "apiVersion": "helm.m.crossplane.io/v1beta1",
            "kind": "ProviderConfig",
            "metadata": {"name": "in-cluster", "namespace": namespace},
            "spec": {"credentials": {"source": "InjectedIdentity"}},
        }


def controller_crds(releases):
    for kind, component in CONTROLLERS.items():
        if any(r["kind"] == kind and r["spec"].get("skipCRDs") for r in releases):
            yield from render_crds(component)


def chart_ref(kind):
    if kind in CONTROLLERS:
        return chart_info(CONTROLLERS[kind])
    source = (PACKAGES / "arc/apis/runner-scale-set/composition.yaml").read_text()
    match = re.search(
        r"repository: (oci://\S+)\s+name: (gha-runner-scale-set)\s+version: [^\n]+\s+digest: (sha256:[0-9a-f]{64})\s",
        source,
    )
    if not match:
        raise ValueError("Expected a digest-pinned runner chart")
    return "{}/{}@{}".format(*match.groups())


def chart_objects(release):
    values = release["spec"].get("values", {})
    if release["kind"] == POOL and not isinstance(
        values.get("githubConfigSecret"), str
    ):
        raise ValueError("Reference an existing GitHub App Secret by name")
    output = subprocess.check_output(
        [
            "helm",
            "template",
            release["name"],
            chart_ref(release["kind"]),
            "--namespace",
            release["namespace"],
            "--values",
            "-",
        ],
        input=yaml.safe_dump(values),
        text=True,
    )
    return [obj for obj in yaml.safe_load_all(output) if obj]


def rule(group, resource, verbs=VERBS):
    return {"apiGroups": [group], "resources": [resource], "verbs": list(verbs)}


def release_permissions(release):
    ns = release["namespace"]
    if release["kind"] == TYPED_POOL:
        role, _ = documents(PACKAGES / "arc/setup/runner-pool-rbac.yaml.tmpl")
        for grant in role["rules"]:
            yield ns, grant
        return
    yield ns, rule("", "secrets")
    spec = release["spec"]
    if release["kind"] in CONTROLLERS and not spec.get("skipCRDs"):
        yield (
            "",
            rule(
                "apiextensions.k8s.io",
                "customresourcedefinitions",
                ["get", "create", "list", "watch"],
            ),
        )
    patches = {p["configMapKeyRef"]["name"] for p in spec.get("patchesFrom", [])}
    if "docker" in spec:
        patches.add(release["name"] + "-docker")
    if patches:
        yield ns, dict(rule("", "configmaps", ["get"]), resourceNames=sorted(patches))
    for obj in chart_objects(release):
        kind = obj["kind"]
        if kind not in RESOURCES:
            raise ValueError(
                f"Review Helm permissions for unsupported chart object {kind}"
            )
        group = obj["apiVersion"].split("/")[0] if "/" in obj["apiVersion"] else ""
        scope = (
            "" if kind.startswith("Cluster") else obj["metadata"].get("namespace", ns)
        )
        yield scope, rule(group, RESOURCES[kind])
        if kind == "Deployment":
            for g, resource in [("", "pods"), ("apps", "replicasets")]:
                yield scope, rule(g, resource, ["get", "list", "watch"])
        if kind in ("Role", "ClusterRole"):
            # Kubernetes checks that the installer can grant each chart permission.
            for grant in obj["rules"]:
                if any(
                    "*" in grant.get(k, []) for k in ("apiGroups", "resources", "verbs")
                ):
                    raise ValueError("Review wildcard permissions before bootstrapping")
                yield scope, grant


def access(releases, namespace, account, owner):
    by_scope = defaultdict(list)
    for release in releases:
        for scope, grant in release_permissions(release):
            if grant not in by_scope[scope]:
                by_scope[scope].append(grant)
    for scope, rules in sorted(by_scope.items()):
        kind = "Role" if scope else "ClusterRole"
        meta = {"name": "arc-helm-" + owner}
        if scope:
            meta["namespace"] = scope
        yield {
            "apiVersion": RBAC + "/v1",
            "kind": kind,
            "metadata": meta,
            "rules": rules,
        }
        yield {
            "apiVersion": RBAC + "/v1",
            "kind": kind + "Binding",
            "metadata": meta,
            "roleRef": {"apiGroup": RBAC, "kind": kind, "name": meta["name"]},
            "subjects": [
                {"kind": "ServiceAccount", "name": account, "namespace": namespace}
            ],
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "phase",
        choices=[
            "dependencies",
            "apis",
            "permissions",
            "helm-runtime",
            "crds",
            "access",
            "configs",
        ],
    )
    parser.add_argument("request", nargs="+", type=Path)
    parser.add_argument("--system-namespace", default="crossplane-system")
    parser.add_argument("--helm-account", default="provider-helm-arc")
    parser.add_argument(
        "--reuse",
        action="append",
        default=[],
        help="Skip an existing dependency by package object name",
    )
    parser.add_argument("--owner", help="Stable, unique release permission set name")
    args = parser.parse_args()
    requests = [doc for path in args.request for doc in documents(path)]
    if not requests:
        parser.error("Supply at least one request")
    try:
        definitions, releases = selected(requests)
        if args.phase == "dependencies":
            output = dependencies(definitions, args.helm_account, args.reuse)
        elif args.phase == "apis":
            output = apis(definitions, requests)
        elif args.phase == "helm-runtime":
            output = helm_runtime(definitions, args.helm_account, args.reuse)
        elif args.phase == "permissions":
            output = permissions(definitions, requests)
        elif args.phase == "configs":
            output = configs(requests, releases)
        elif args.phase == "crds":
            output = controller_crds(releases)
        else:
            owner = args.owner or requests[0]["metadata"]["name"]
            if not re.fullmatch("[a-z0-9][a-z0-9.-]{0,238}", owner):
                raise ValueError("Choose a short DNS name for --owner")
            output = access(releases, args.system_namespace, args.helm_account, owner)
        objects = list(output)
    except (KeyError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    yaml.dump_all(
        objects, sys.stdout, Dumper=ManifestDumper, sort_keys=False, explicit_start=True
    )


if __name__ == "__main__":
    main()
