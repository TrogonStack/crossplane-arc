"""Check a kubectl JSON inventory for conflicts before installing the ARC bundle."""

import argparse
import json
import re
import sys
from pathlib import Path

if __package__:
    from .bootstrap import PACKAGES, dependencies, documents
else:
    from bootstrap import PACKAGES, dependencies, documents


def inventory_targets(release):
    root = PACKAGES / "crossplane-arc"
    bundle = documents(root / "examples/configuration.yaml.tmpl")[0]
    digests = release["digests"]
    version = bundle["metadata"]["labels"]["app.kubernetes.io/version"]
    if release["version"] != version or not all(
        re.fullmatch(r"sha256:[a-f0-9]{64}", value) for value in digests.values()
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


def check(items, release):
    targets, owners = inventory_targets(release)
    installed = {}
    problems = []
    for obj in items:
        kind, name = obj["kind"], obj["metadata"]["name"]
        if kind not in ("Configuration", "Provider", "Function"):
            continue
        ref = obj["spec"]["package"]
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
            installed[ref] = obj["metadata"]
    for obj in items:
        meta = obj["metadata"]
        key = obj["kind"], meta["name"]
        if key not in owners:
            continue
        uid = installed.get(owners[key], {}).get("uid")
        if not uid or not any(
            owner["kind"] == "Configuration" and owner["uid"] == uid
            for owner in meta.get("ownerReferences", [])
        ):
            problems.append(
                f"{key[0]}/{key[1]} has a different owner or was applied directly"
            )
    if problems:
        raise ValueError("\n".join(problems))
    return [f"Reuse {ref} as {meta['name']}" for ref, meta in installed.items()]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--release", required=True, type=Path, help="Extracted release.json"
    )
    args = parser.parse_args()
    try:
        release = json.loads(args.release.read_text())
        inventory = json.load(sys.stdin)
        if inventory.get("kind") != "List" or not isinstance(
            inventory.get("items"), list
        ):
            raise ValueError("Expected a kubectl get -o json List")
        for line in check(inventory["items"], release):
            print(line)
        print("No ARC package ownership conflicts detected in this inventory.")
    except (OSError, KeyError, ValueError) as error:
        sys.exit(str(error))
