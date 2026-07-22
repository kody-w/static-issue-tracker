from __future__ import annotations

import copy
import importlib.util
import json
import re
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load_module("static_build", ROOT / "build.py")
writer = load_module("write_bridge", ROOT / "scripts" / "process_write_issue.py")


class BuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = build.load_source()
        cls.outputs = build.build_outputs(cls.source)
        cls.search = json.loads(cls.outputs["rest/api/2/search.json"])
        cls.projects = json.loads(cls.outputs["rest/api/2/project.json"])
        cls.namespace = uuid.UUID(cls.source["namespace"])

    def test_two_builds_are_byte_identical(self) -> None:
        again = build.build_outputs(build.load_source())
        self.assertEqual(self.outputs, again)
        for path, payload in self.outputs.items():
            self.assertTrue(payload.endswith(b"\n"), path)

    def test_check_matches_every_committed_output(self) -> None:
        result = subprocess.run(
            [sys.executable, "build.py", "--check"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            f"verified {len(self.outputs)} deterministic generated files",
            result.stdout,
        )

    def test_counts_derive_from_source(self) -> None:
        total = len(self.source["issues"])
        self.assertEqual(self.search["total"], total)
        self.assertEqual(len(self.search["issues"]), total)
        self.assertEqual(len(self.projects), len(self.source["projects"]))
        per_project_totals = 0
        for project_idx, project in enumerate(self.projects):
            subset = json.loads(
                self.outputs[f"rest/api/2/search/{project['key']}.json"]
            )
            expected = sum(
                1 for row in self.source["issues"] if row[0] == project_idx
            )
            self.assertEqual(subset["total"], expected)
            self.assertEqual(len(subset["issues"]), expected)
            self.assertEqual(project["issueCount"], expected)
            per_project_totals += subset["total"]
            for issue in subset["issues"]:
                self.assertTrue(issue["key"].startswith(project["key"] + "-"))
        self.assertEqual(per_project_totals, total)
        issue_files = [
            path for path in self.outputs if path.startswith("rest/api/2/issue/")
        ]
        self.assertEqual(len(issue_files), total)

    def test_every_id_rederives_via_uuid5(self) -> None:
        seen: set[str] = set()
        for issue in self.search["issues"]:
            expected = str(
                uuid.uuid5(self.namespace, f"static-issue-tracker/issues/{issue['key']}")
            )
            self.assertEqual(issue["id"], expected)
            self.assertNotIn(issue["id"], seen)
            seen.add(issue["id"])
        for project in self.projects:
            expected = str(
                uuid.uuid5(
                    self.namespace, f"static-issue-tracker/projects/{project['key']}"
                )
            )
            self.assertEqual(project["id"], expected)

    def test_all_outputs_parse(self) -> None:
        for path, payload in self.outputs.items():
            if path.endswith(".json"):
                json.loads(payload)
        self.assertIn("index.html", self.outputs)
        page = self.outputs["index.html"].decode("utf-8")
        self.assertIn("rest/api/2/search.json", page)
        self.assertIn("not affiliated with", page.lower())

    def test_cross_references_resolve(self) -> None:
        users = {row[0] for row in self.source["users"]}
        project_keys = {project["key"] for project in self.projects}
        key_re = re.compile(r"^[A-Z]{2,5}-\d+$")
        ts_re = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}\+0000$")
        for issue in self.search["issues"]:
            fields = issue["fields"]
            self.assertRegex(issue["key"], key_re)
            self.assertIn(fields["assignee"]["displayName"], users)
            self.assertIn(fields["reporter"]["displayName"], users)
            self.assertIn(fields["project"]["key"], project_keys)
            self.assertIn(fields["status"]["name"], build.STATUSES)
            self.assertIn(fields["priority"]["name"], build.PRIORITIES)
            self.assertIn(fields["issuetype"]["name"], build.ISSUE_TYPES)
            self.assertRegex(fields["created"], ts_re)
            self.assertRegex(fields["updated"], ts_re)
            self.assertLess(fields["created"], fields["updated"])
            self.assertIsInstance(fields["labels"], list)
            per_issue = json.loads(
                self.outputs[f"rest/api/2/issue/{issue['key']}.json"]
            )
            self.assertEqual(per_issue, issue)
        for project in self.projects:
            self.assertIn(project["lead"]["displayName"], users)

    def test_shared_world_cross_system_anchors_present(self) -> None:
        blob = json.dumps(self.search)
        for anchor in ("CAS-260134", "CAS-260128", "INC0010001", "INC0010027"):
            self.assertIn(anchor, blob)
        statuses = {
            issue["fields"]["status"]["name"] for issue in self.search["issues"]
        }
        self.assertEqual(statuses, set(build.STATUSES))

    def test_synthetic_boundaries(self) -> None:
        blob = self.outputs["rest/api/2/search.json"].decode("utf-8")
        self.assertNotIn("@gmail", blob)
        self.assertNotIn(".com", blob)


class WriteBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = copy.deepcopy(build.load_source())

    def test_create_issue_appends_and_builds(self) -> None:
        receipt = writer.create_issue(
            self.source,
            {
                "project": "ENG",
                "summary": "Export job stalls on very large workspaces",
                "issuetype": "Bug",
                "priority": "High",
                "assignee": "Casey Rivera",
                "labels": ["export"],
            },
        )
        ordinal = sum(1 for row in self.source["issues"] if row[0] == 0) - 1
        expected_key = f"ENG-{self.source['projects'][0][4] + ordinal}"
        self.assertEqual(receipt["key"], expected_key)
        self.assertEqual(receipt["status"], "To Do")
        outputs = build.build_outputs(self.source)
        search = json.loads(outputs["rest/api/2/search.json"])
        self.assertEqual(search["total"], len(self.source["issues"]))
        self.assertIn(f"rest/api/2/issue/{expected_key}.json", outputs)

    def test_transition_changes_status(self) -> None:
        receipt = writer.transition_issue(
            self.source, {"key": "ENG-101", "status": "In Review"}
        )
        self.assertEqual(receipt["from"], "In Progress")
        self.assertEqual(receipt["to"], "In Review")
        outputs = build.build_outputs(self.source)
        record = json.loads(outputs["rest/api/2/issue/ENG-101.json"])
        self.assertEqual(record["fields"]["status"]["name"], "In Review")

    def test_rejections(self) -> None:
        with self.assertRaises(writer.WriteError):
            writer.create_issue(self.source, {"project": "NOPE", "summary": "Valid summary"})
        with self.assertRaises(writer.WriteError):
            writer.create_issue(
                self.source,
                {
                    "project": "ENG",
                    "summary": "License renewal flow cannot generate a quote before expiration",
                },
            )
        with self.assertRaises(writer.WriteError):
            writer.transition_issue(self.source, {"key": "ENG-999", "status": "Done"})
        with self.assertRaises(writer.WriteError):
            writer.transition_issue(self.source, {"key": "ENG-101", "status": "Sideways"})
        with self.assertRaises(writer.WriteError):
            writer.process({"operation": "delete", "entity": "issue", "record": {}})

    def test_command_extraction_requires_schema(self) -> None:
        with self.assertRaises(writer.WriteError):
            writer.extract_command("no fence here")
        command = writer.extract_command(
            '```json\n{"schema": "issue-write/1.0", "operation": "create"}\n```'
        )
        self.assertEqual(command["operation"], "create")


if __name__ == "__main__":
    unittest.main()
