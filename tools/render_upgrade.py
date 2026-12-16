"""Render the complete ARC Configuration set from a verified release.json."""

import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .release import render_upgrade
else:
    from release import render_upgrade


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate key in release inventory")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    args = parser.parse_args()
    try:
        manifest = json.loads(args.release.read_text(), object_pairs_hook=unique_keys)
        sys.stdout.write(render_upgrade(manifest))
    except (OSError, ValueError) as error:
        parser.error(str(error))
