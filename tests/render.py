"""Run the local Crossplane render engine with optional observed and required objects."""

import subprocess
import tempfile
from pathlib import Path

import yaml

PACKAGES = Path(__file__).resolve().parents[1] / "packages"


def render_request(package, request, api="", *, observed=(), required=()):
    schemas = package / "apis" / api
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        source = root / "request.yaml"
        source.write_text(yaml.safe_dump(request))
        command = [
            "crossplane",
            "composition",
            "render",
            source,
            schemas / "composition.yaml",
            package / "render/functions.yaml",
            "--xrd",
            schemas / "definition.yaml",
            "--crossplane-version",
            "v2.5.0",
            "--timeout",
            "3m",
            "--include-full-xr",
        ]
        for flag, documents in [("observed", observed), ("required", required)]:
            if documents:
                path = root / f"{flag}.yaml"
                path.write_text(yaml.safe_dump_all(documents))
                command.extend([f"--{flag}-resources", path])
        try:
            output = subprocess.check_output(command, text=True, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as error:
            error.add_note(error.stderr)
            raise
    composite, *resources = yaml.safe_load_all(output)
    return composite, resources
