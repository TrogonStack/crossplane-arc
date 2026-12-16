"""Verify exact runner group access using synthetic GitHub API pages."""

import unittest
from unittest.mock import patch

import tools.check_runner_group as module

GROUPS = "orgs/example-org/actions/runner-groups"
REPOS = f"{GROUPS}/7/repositories"
WORKFLOW = "ci.yml@refs/heads/main"
PATH = f"example-org/build/.github/workflows/{WORKFLOW}"


class RunnerGroupTests(unittest.TestCase):
    def setUp(self):
        self.group = {
            "id": 7,
            "name": "trusted-builds",
            "default": False,
            "inherited": False,
            "visibility": "selected",
            "allows_public_repositories": False,
            "restricted_to_workflows": True,
            "selected_workflows": [PATH],
        }
        self.repo = {"id": 123, "full_name": "example-org/build", "private": True}
        self.pages = {
            GROUPS: [
                {"total_count": 2, "runner_groups": [{"id": 6, "name": "other"}]},
                {"total_count": 2, "runner_groups": [self.group]},
            ],
            REPOS: [{"total_count": 1, "repositories": [self.repo]}],
        }
        self.enterContext(
            patch.object(module, "api", side_effect=self.pages.__getitem__)
        )

    def verify(self, *workflows):
        return module.verify(
            "example-org/build", "trusted-builds", 123, list(workflows)
        )

    def test_exact_match_on_second_page(self):
        self.assertEqual(self.verify(WORKFLOW), 7)

    def test_multiple_workflows_may_be_returned_out_of_order(self):
        extra = "release.yaml@" + "a" * 40
        self.group["selected_workflows"] = [PATH.replace(WORKFLOW, extra), PATH]
        self.assertEqual(self.verify(WORKFLOW, extra), 7)

    def test_requires_distinct_files_with_explicit_refs(self):
        for inputs in ((), ("ci.yml",), ("ci.yml@main",), (WORKFLOW, WORKFLOW)):
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                self.verify(*inputs)

    def test_missing_duplicate_or_truncated_results(self):
        for endpoint, key, item in (
            (GROUPS, "runner_groups", self.group),
            (REPOS, "repositories", self.repo),
        ):
            for total, items in (
                (0, []),
                (2, [item, item]),
                (2, [item]),
                (True, [item]),
            ):
                page = {"total_count": total, key: items}
                with (
                    self.subTest(endpoint=endpoint, total=total, count=len(items)),
                    patch.dict(self.pages, {endpoint: [page]}),
                    self.assertRaises(ValueError),
                ):
                    self.verify(WORKFLOW)

    def test_rejects_repeated_page_even_if_the_group_name_matches_once(self):
        self.pages[GROUPS][0]["runner_groups"][0]["id"] = self.group["id"]
        with self.assertRaises(ValueError):
            self.verify(WORKFLOW)

    def test_rejects_broader_or_incomplete_policy(self):
        for obj, key, wrong in (
            (self.group, "id", True),
            (self.group, "default", True),
            (self.group, "inherited", True),
            (self.group, "visibility", "all"),
            (self.group, "allows_public_repositories", True),
            (self.group, "restricted_to_workflows", False),
            (self.group, "selected_workflows", [PATH, PATH]),
            (self.group, "selected_workflows", {PATH: True}),
            (self.repo, "private", False),
            (self.repo, "id", 456),
            (self.repo, "id", 123.0),
            (self.repo, "full_name", "example-org/other"),
        ):
            with self.subTest(field=key), patch.dict(obj):
                obj[key] = wrong
                with self.assertRaises(ValueError):
                    self.verify(WORKFLOW)
                del obj[key]
                with self.assertRaises(ValueError):
                    self.verify(WORKFLOW)

    def test_rejects_extra_repository_on_later_page(self):
        other = dict(self.repo, id=456, full_name="example-org/other")
        self.pages[REPOS] = [
            {"total_count": 2, "repositories": [repo]} for repo in (self.repo, other)
        ]
        with self.assertRaises(ValueError):
            self.verify(WORKFLOW)

    def test_workflow_paths_and_refs_must_match_exactly(self):
        extra = "other.yml@refs/heads/main"
        with self.assertRaises(ValueError):
            self.verify(WORKFLOW, extra)
        for paths in (
            [],
            [PATH.replace("main", "feature")],
            [PATH.replace("/build/", "/other/")],
            [PATH, PATH.replace(WORKFLOW, extra)],
        ):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.group["selected_workflows"] = paths
                self.verify(WORKFLOW)
