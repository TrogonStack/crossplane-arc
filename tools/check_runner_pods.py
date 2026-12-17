"""Check runner pod completions in JSON lines from tools/runner-status.jq."""

import argparse
import json
import re
import sys


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, "Specify a namespace, scale set and distinct runner names.\n")


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def reject_constant(value):
    raise ValueError


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]*", value
    ):
        raise ValueError
    return value


def zero(value):
    return type(value) is int and value == 0


def completed(report, expected):
    phase = report["phase"]
    if (
        report["event"] not in ("ADDED", "MODIFIED", "DELETED")
        or phase not in ("Pending", "Running", "Succeeded")
        or report["reason"] not in (None, "Completed")
        or (report["event"] == "DELETED" and phase != "Succeeded")
    ):
        raise ValueError

    seen = set()
    for group in ("containers", "initContainers"):
        if not isinstance(report[group], list):
            raise TypeError
        for status in report[group]:
            name = status["name"]
            if (
                name not in expected
                or name not in ("runner", "dind", "init-dind-externals")
                or name in seen
                or (name == "runner" and group != "containers")
                or not zero(status["restartCount"])
                or status["lastTerminated"] is not None
            ):
                raise ValueError
            seen.add(name)
            stop = status["terminated"]
            if stop is None:
                if phase == "Succeeded":
                    raise ValueError
                continue
            if (
                stop["reason"] != "Completed"
                or not zero(stop["exitCode"])
                or (stop["signal"] is not None and not zero(stop["signal"]))
            ):
                raise ValueError
    if phase == "Succeeded" and seen != expected:
        raise ValueError
    return phase == "Succeeded"


def verify(lines, namespace, pool, runners):
    identities = {}
    succeeded = set()
    for line in lines:
        report = json.loads(
            line.decode("utf-8"),
            object_pairs_hook=unique_fields,
            parse_constant=reject_constant,
        )
        name = identifier(report["pod"])
        if name not in runners:
            continue
        uid = identifier(report["uid"])
        resources = report["resources"]
        if not isinstance(resources, dict) or "runner" not in resources:
            raise ValueError
        expected = resources.keys()
        identity = (uid, expected)
        if (
            report["namespace"] != namespace
            or report["pool"] != pool
            or identities.setdefault(name, identity) != identity
        ):
            raise ValueError
        if completed(report, expected):
            succeeded.add(name)
        elif name in succeeded:
            raise ValueError

    uids = {uid for uid, _ in identities.values()}
    if succeeded != runners or len(uids) != len(runners):
        raise ValueError


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    for flag in ("--namespace", "--pool", "--runner"):
        parser.add_argument(flag, required=True, type=identifier, action="append")
    args = parser.parse_args()
    runners = set(args.runner)
    if (
        len(args.namespace) != 1
        or len(args.pool) != 1
        or len(runners) != len(args.runner)
    ):
        parser.error("Repeated selection")
    try:
        verify(sys.stdin.buffer, args.namespace[0], args.pool[0], runners)
    except (KeyError, TypeError, ValueError, RecursionError, OSError):
        parser.exit(1, "Runner pod evidence is invalid, conflicting or incomplete.\n")
    print(f"Verified successful completion on {len(runners)} distinct runner pod(s).")


if __name__ == "__main__":
    main()
