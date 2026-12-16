"""Check a GitHub.com runner group dedicated to one private repository."""

import argparse
import json
import re
import subprocess


def api(endpoint):
    result = subprocess.run(
        ["gh", "api", "--hostname", "github.com", "--paginate", "--slurp", endpoint],
        capture_output=True,
        check=True,
    )
    return json.loads(result.stdout)


def inventory(endpoint, collection):
    pages = api(endpoint)
    items = [item for page in pages for item in page[collection]]
    ids = [item.get("id") for item in items]
    if any(type(i) is not int or i < 1 for i in ids) or len(set(ids)) != len(ids):
        raise ValueError(f"Invalid or repeated GitHub {collection} ID")
    if not pages or any(
        type(page.get("total_count")) is not int
        or page["total_count"] != len(items)
        or not isinstance(page[collection], list)
        for page in pages
    ):
        raise ValueError(f"Incomplete GitHub {collection} inventory")
    return items


def verify(repo, group, repo_id, workflows):
    if not re.fullmatch(r"[\w-]+/[\w.-]+", repo) or repo_id < 1:
        raise ValueError("Expected OWNER/REPO and a positive repository ID")
    if (
        not workflows
        or len(set(workflows)) != len(workflows)
        or not all(
            re.fullmatch(r"[^/@]+\.ya?ml@(?:refs/heads/\S+|[0-9a-f]{40})", w)
            for w in workflows
        )
    ):
        raise ValueError(
            "Specify distinct workflow files with branch refs or commit IDs"
        )

    endpoint = f"orgs/{repo.split('/')[0]}/actions/runner-groups"
    matches = [g for g in inventory(endpoint, "runner_groups") if g["name"] == group]
    if len(matches) != 1:
        raise ValueError("Expected exactly one matching runner group")
    policy = matches[0]
    group_id = policy["id"]
    if (
        policy.get("default") is not False
        or policy.get("inherited") is not False
        or policy.get("visibility") != "selected"
        or policy.get("allows_public_repositories") is not False
        or policy.get("restricted_to_workflows") is not True
    ):
        raise ValueError(
            "Expected a dedicated group restricted to selected private repositories and workflows"
        )
    expected = [f"{repo}/.github/workflows/{w}" for w in workflows]
    selected = policy.get("selected_workflows")
    if not isinstance(selected, list) or sorted(selected) != sorted(expected):
        raise ValueError("Selected workflows differ from the approved files or refs")

    repos = inventory(f"{endpoint}/{group_id}/repositories", "repositories")
    if (
        len(repos) != 1
        or repos[0].get("full_name") != repo
        or repos[0]["id"] != repo_id
        or repos[0].get("private") is not True
    ):
        raise ValueError("Expected only the approved private repository")
    return group_id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, metavar="OWNER/REPO")
    parser.add_argument("--repo-id", required=True, type=int)
    parser.add_argument("--group", required=True)
    parser.add_argument(
        "--workflow", required=True, action="append", metavar="FILE@REF"
    )
    args = parser.parse_args()
    try:
        group_id = verify(args.repo, args.group, args.repo_id, args.workflow)
    except (
        OSError,
        subprocess.CalledProcessError,
        json.JSONDecodeError,
        KeyError,
        TypeError,
        AttributeError,
    ):
        parser.exit(
            1, "Could not read the runner group policy. Check GitHub CLI access.\n"
        )
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(
        f"Verified runner group {group_id} against the approved repository and workflow policy."
    )


if __name__ == "__main__":
    main()
