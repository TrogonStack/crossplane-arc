"""Render the controller CRDs from the same OCI digests used by Crossplane."""

import argparse
import re
import subprocess
import sys
from pathlib import Path

import yaml

PACKAGES = Path(__file__).resolve().parents[1] / "packages"
CONTROLLERS = {
    "arc": PACKAGES / "arc/apis/controller/composition.yaml",
    "karpenter": PACKAGES / "eks-karpenter/apis/composition.yaml",
}
EXPECTED = {
    "arc": {
        "autoscalinglisteners.actions.github.com",
        "autoscalingrunnersets.actions.github.com",
        "ephemeralrunners.actions.github.com",
        "ephemeralrunnersets.actions.github.com",
    },
    "karpenter": {
        "capacitybuffers.autoscaling.x-k8s.io",
        "ec2nodeclasses.karpenter.k8s.aws",
        "nodeclaims.karpenter.sh",
        "nodeoverlays.karpenter.sh",
        "nodepools.karpenter.sh",
    },
}


def chart_info(component):
    """Return the digest-qualified OCI reference for a controller."""
    composition = yaml.safe_load(CONTROLLERS[component].read_text())
    steps = composition["spec"]["pipeline"]
    step = next(s for s in steps if s["step"] == "render-controller")
    resource = next(r for r in step["input"]["resources"] if r["name"] == "controller")
    chart = resource["base"]["spec"]["forProvider"]["chart"]
    if not chart["repository"].startswith("oci://") or not re.fullmatch(
        r"sha256:[0-9a-f]{64}", chart["digest"]
    ):
        raise ValueError(f"{component} requires a digest-pinned OCI chart")
    return f"{chart['repository']}/{chart['name']}@{chart['digest']}"


def render_crds(component):
    """Fail before emitting anything if a chart changes its set of cluster APIs."""
    raw = subprocess.check_output(
        ["helm", "show", "crds", chart_info(component)], text=True
    )
    resources = [doc for doc in yaml.safe_load_all(raw) if doc is not None]
    expected = EXPECTED[component]
    seen = set()
    for doc in resources:
        if (
            doc["apiVersion"] != "apiextensions.k8s.io/v1"
            or doc["kind"] != "CustomResourceDefinition"
        ):
            raise ValueError(f"Unexpected resource in {component} CRDs")
        name = doc["metadata"]["name"]
        spec = doc["spec"]
        if (
            name in seen
            or name != f"{spec['names']['plural']}.{spec['group']}"
            or sum(v["storage"] for v in spec["versions"]) != 1
        ):
            raise ValueError(f"Invalid or duplicate CRD {name}")
        seen.add(name)
    if seen != expected:
        raise ValueError(
            f"Review changes to the {component} CRDs: {sorted(seen ^ expected)}"
        )
    return resources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("component", choices=CONTROLLERS)
    args = parser.parse_args()
    yaml.safe_dump_all(
        render_crds(args.component), sys.stdout, sort_keys=False, explicit_start=True
    )


if __name__ == "__main__":
    main()
