"""Check ARC package ownership before installation or verify the installed bundle."""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

if __package__:
    from .bootstrap import PACKAGES, dependencies, documents
    from .release import BUNDLE, CHILDREN, package_metadata
    from .render_upgrade import unique_keys
else:
    from bootstrap import PACKAGES, dependencies, documents
    from release import BUNDLE, CHILDREN, package_metadata
    from render_upgrade import unique_keys


def require_ready(obj, *conditions):
    meta = obj["metadata"]
    label = f"{obj['kind']}/{meta['name']}"
    if meta.get("deletionTimestamp") or obj["spec"].get("skipDependencyResolution"):
        raise ValueError(f"{label} is deleting or skips dependency resolution")
    generation = meta.get("generation")
    if type(generation) is not int or generation < 1:
        raise ValueError(f"{label} needs a valid generation")
    for name in conditions:
        states = [
            c for c in obj.get("status", {}).get("conditions", []) if c["type"] == name
        ]
        if len(states) != 1 or states[0].get("status") != "True":
            raise ValueError(f"{label} needs {name}=True")
        observed = states[0].get("observedGeneration")
        if type(observed) is not int or observed != generation:
            raise ValueError(f"{label} needs {name} for generation {generation}")


def verify_revision(items, package, ref, entry, count):
    kind = package["kind"]
    meta = package["metadata"]
    name = meta["name"]
    status = package["status"]
    revision = status.get("currentRevision")
    if (
        not revision
        or status.get("currentIdentifier") != ref
        or entry["name"] != revision
    ):
        raise ValueError(f"{kind}/{name} does not point to the locked revision")
    source = ref.split("@")[0]
    active = []
    for obj in items:
        if obj["kind"] not in (
            "ConfigurationRevision",
            "FunctionRevision",
            "ProviderRevision",
        ):
            continue
        spec = obj["spec"]
        if spec.get("desiredState") != "Active":
            continue
        owners = obj["metadata"].get("ownerReferences", [])
        same_owner = any(o.get("uid") == meta["uid"] for o in owners)
        same_source = spec.get("image", "").startswith((source + "@", source + ":"))
        if same_owner or same_source or spec.get("image") == source:
            active.append(obj)
    if len(active) != 1:
        raise ValueError(f"{kind}/{name} needs one active revision")
    current = active[0]
    if (
        current["kind"] != kind + "Revision"
        or current["metadata"]["name"] != revision
        or current["spec"]["image"] != ref
        or current.get("apiVersion") != package["apiVersion"]
        or not any(
            o.get("controller") is True
            and o.get("uid") == meta["uid"]
            and o.get("name") == name
            and o.get("kind") == kind
            and o.get("apiVersion") == package["apiVersion"]
            for o in current["metadata"].get("ownerReferences", [])
        )
    ):
        raise ValueError(f"{kind}/{name} has a conflicting active revision")
    conditions = ["RevisionHealthy"]
    if kind != "Configuration":
        conditions.append("RuntimeHealthy")
    require_ready(current, *conditions)
    status = current["status"]
    if (
        status.get("foundDependencies", 0) != count
        or status.get("installedDependencies", 0) != count
        or status.get("invalidDependencies", 0) != 0
    ):
        raise ValueError(f"{kind}/{name} has unresolved dependencies")


def verify_lock(items, release, targets, installed):
    locks = [obj for obj in items if obj["kind"] == "Lock"]
    if (
        len(locks) != 1
        or locks[0].get("apiVersion") != "pkg.crossplane.io/v1beta1"
        or locks[0]["metadata"]["name"] != "lock"
        or locks[0]["metadata"].get("deletionTimestamp")
    ):
        raise ValueError("Expected the Crossplane package Lock named lock")
    for ref, (kind, _) in targets.items():
        source, digest = ref.split("@")
        package = installed.get(ref)
        if not package or package.get("apiVersion") != "pkg.crossplane.io/v1":
            raise ValueError(f"Missing {kind} for {source}")
        require_ready(package, "Installed", "Healthy")
        entries = [e for e in locks[0].get("packages", []) if e["source"] == source]
        if len(entries) != 1:
            raise ValueError(f"Expected one lock entry for {source}")
        entry = entries[0]
        if (
            entry.get("apiVersion") != package["apiVersion"]
            or entry.get("kind") != kind
            or entry.get("version") != digest
        ):
            raise ValueError(f"Lock identity or digest mismatch for {source}")
        image = source.rsplit("/", 1)[1]
        expected = []
        if kind == "Configuration":
            config = package_metadata(image, release["digests"])
            expected = [
                (d["apiVersion"], d["kind"], d["package"], d["version"])
                for d in config["spec"]["dependsOn"]
            ]
        actual = [
            (d.get("apiVersion"), d.get("kind"), d["package"], d["constraints"])
            for d in entry.get("dependencies", [])
        ]
        if Counter(actual) != Counter(expected):
            raise ValueError(f"Lock dependencies differ for {source}")
        # Only the bundle has transitive dependencies. Shared functions count once.
        count = len(targets) - 1 if image == BUNDLE else len(expected)
        verify_revision(items, package, ref, entry, count)


def inventory_targets(release):
    root = PACKAGES / "crossplane-arc"
    bundle = documents(root / "examples/configuration.yaml.tmpl")[0]
    digests = release["digests"]
    version = bundle["metadata"]["labels"]["app.kubernetes.io/version"]
    if (
        release["version"] != version
        or set(digests) != {BUNDLE, *CHILDREN}
        or len(set(digests.values())) != len(digests)
        or not all(
            re.fullmatch(r"sha256:[a-f0-9]{64}", value) for value in digests.values()
        )
    ):
        raise ValueError("Expected the digest inventory from the matching release")
    name = bundle["metadata"]["name"]
    ref = bundle["spec"]["package"].replace("sha256:<digest>", digests[name])
    targets = {ref: ("Configuration", name)}
    definitions = []
    owners = {}
    for child in documents(root / "crossplane.yaml.tmpl")[0]["spec"]["dependsOn"]:
        source = child["package"]
        ref = source + "@" + digests[source.rsplit("/", 1)[1]]
        targets[ref] = ("Configuration", source.split("/", 1)[1].replace("/", "-"))
        for path in (PACKAGES / source.split("/")[-1] / "apis").rglob(
            "definition.yaml"
        ):
            definitions.append(path)
            for file in (path, path.with_name("composition.yaml")):
                obj = documents(file)[0]
                owners[obj["kind"], obj["metadata"]["name"]] = ref
    for obj in dependencies(definitions, "", []):
        if obj["kind"] in ("Function", "Provider"):
            targets[obj["spec"]["package"]] = (obj["kind"], obj["metadata"]["name"])
    return targets, owners


def check(items, release, *, verify_installed=False):
    targets, owners = inventory_targets(release)
    installed = {}
    problems = []
    for obj in items:
        kind, name = obj["kind"], obj["metadata"]["name"]
        if kind not in ("Configuration", "Provider", "Function"):
            continue
        ref = obj["spec"].get("package", "")
        path, _, image = ref.partition("@")[0].rpartition("/")
        source = image.partition(":")[0]
        for expected, (target_kind, target_name) in targets.items():
            repo = expected.partition("@")[0]
            if ref != expected:
                same_repo = f"{path}/{source}" == repo
                possible_mirror = source == repo.split("/")[-1]
                if (
                    (kind, name) == (target_kind, target_name)
                    or same_repo
                    or possible_mirror
                ):
                    problems.append(
                        f"{kind}/{name} needs review before installing {expected}"
                    )
                continue
            if kind == "Configuration" and obj["spec"].get("skipDependencyResolution"):
                problems.append(
                    f"Configuration/{name} has dependency resolution disabled"
                )
            if ref in installed or kind != target_kind:
                problems.append(f"Conflicting package objects for {expected}")
            if (
                kind == "Function" or target_name == "crossplane-arc"
            ) and name != target_name:
                problems.append(
                    f"{kind}/{name} already exists, expected name {target_name}"
                )
            installed[ref] = obj
    for obj in items:
        meta = obj["metadata"]
        key = obj["kind"], meta["name"]
        if key not in owners:
            continue
        uid = installed.get(owners[key], {}).get("metadata", {}).get("uid")
        if not uid or not any(
            owner["kind"] == "Configuration" and owner["uid"] == uid
            for owner in meta.get("ownerReferences", [])
        ):
            problems.append(
                f"{key[0]}/{key[1]} has a different owner or was applied directly"
            )
    if problems:
        raise ValueError("\n".join(problems))
    if verify_installed:
        verify_lock(items, release, targets, installed)
    verb = "Verified" if verify_installed else "Reuse"
    return [
        f"{verb} {ref} as {obj['metadata']['name']}" for ref, obj in installed.items()
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release", required=True, type=Path, help="Extracted release.json"
    )
    parser.add_argument(
        "--verify-installed",
        action="store_true",
        help="Require healthy active revisions and the exact package lock",
    )
    args = parser.parse_args()
    try:
        release = json.loads(args.release.read_text(), object_pairs_hook=unique_keys)
        inventory = json.load(sys.stdin)
        if inventory.get("kind") != "List" or not isinstance(
            inventory.get("items"), list
        ):
            raise ValueError("Expected a kubectl get -o json List")
        for line in check(
            inventory["items"], release, verify_installed=args.verify_installed
        ):
            print(line)
        if args.verify_installed:
            print("ARC package revisions and dependencies match the release.")
        else:
            print("No ARC package ownership conflicts detected in this inventory.")
    except (OSError, KeyError, ValueError, AttributeError, TypeError) as error:
        sys.exit(str(error))
