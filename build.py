#!/usr/bin/env python3
"""Build deterministic static Jira-style REST fixtures using only Python stdlib.

Reads data/source.json (the compact authored truth) and expands it into
full JSON fixtures under site/rest/api/2/ plus a generated site/index.html.
Every identifier is UUIDv5 over a fixed namespace, every date derives from
the fixed epoch by index offsets - no wall clock, no randomness - so two
builds of the same source are byte-identical.

Usage:
  python3 build.py           # write site/
  python3 build.py --check   # rebuild in memory and fail on any byte diff
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
SOURCE_PATH = ROOT / "data" / "source.json"
SITE = ROOT / "site"

REPO_SLUG = "static-issue-tracker"
TENANT_NAME = "Aster Lane Office Systems"
BASE_URL = "https://issues.asterlane.example"
ISSUE_TYPES = ("Bug", "Task", "Story")
PRIORITIES = ("Highest", "High", "Medium", "Low")
STATUSES = ("To Do", "In Progress", "In Review", "Done")
PROJECT_KEY_RE = re.compile(r"^[A-Z]{2,5}$")
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")
UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")


class BuildError(ValueError):
    """Raised when the authored source violates the fixture contract."""


def canonical_json(value: Any) -> bytes:
    return (
        json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
        )
        + "\n"
    ).encode("utf-8")


def load_source() -> dict[str, Any]:
    with SOURCE_PATH.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_epoch(value: str) -> datetime:
    if not isinstance(value, str) or not UTC_RE.fullmatch(value):
        raise BuildError(f"epoch must be canonical UTC with milliseconds: {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def jira_ts(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000+0000")


def record_id(namespace: uuid.UUID, entity: str, logical_key: str) -> str:
    return str(uuid.uuid5(namespace, f"{REPO_SLUG}/{entity}/{logical_key}"))


def require_string(value: Any, path: str, *, maximum: int = 500) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise BuildError(f"{path} must be a non-empty trimmed string")
    if len(value) > maximum:
        raise BuildError(f"{path} is longer than {maximum} characters")
    return value


def require_index(value: Any, path: str, size: int) -> int:
    if type(value) is not int or not 0 <= value < size:
        raise BuildError(f"{path} must be an integer index from 0 through {size - 1}")
    return value


def validate_source(source: dict[str, Any]) -> None:
    if not isinstance(source, dict) or set(source) != {
        "epoch",
        "namespace",
        "tenant",
        "users",
        "projects",
        "issues",
    }:
        raise BuildError("source fields do not match the source contract")
    parse_epoch(source["epoch"])
    namespace = require_string(source["namespace"], "source.namespace", maximum=36)
    try:
        parsed = uuid.UUID(namespace)
    except (ValueError, AttributeError) as error:
        raise BuildError("namespace must be a UUID") from error
    if str(parsed) != namespace:
        raise BuildError("namespace must be a canonical lowercase UUID")
    tenant = source["tenant"]
    if not isinstance(tenant, dict) or set(tenant) != {"name", "baseUrl"}:
        raise BuildError("source.tenant fields do not match the source contract")
    if tenant["name"] != TENANT_NAME:
        raise BuildError("tenant name does not match the public fixture contract")
    if tenant["baseUrl"] != BASE_URL:
        raise BuildError("tenant baseUrl does not match the public fixture contract")
    users = source["users"]
    if not isinstance(users, list) or len(users) != 10:
        raise BuildError("source must define exactly 10 users")
    seen_users: set[str] = set()
    for index, row in enumerate(users):
        if not isinstance(row, list) or len(row) != 2:
            raise BuildError(f"user source row {index} is malformed")
        name = require_string(row[0], f"source.users[{index}][0]", maximum=80)
        require_string(row[1], f"source.users[{index}][1]", maximum=80)
        if not re.fullmatch(r"[^\s]+ [^\s]+", name):
            raise BuildError(f"source.users[{index}][0] must contain exactly two tokens")
        if name in seen_users:
            raise BuildError(f"duplicate user name: {name}")
        seen_users.add(name)
    projects = source["projects"]
    if not isinstance(projects, list) or len(projects) != 2:
        raise BuildError("source must define exactly 2 projects")
    seen_keys: set[str] = set()
    seen_bases: set[int] = set()
    for index, row in enumerate(projects):
        if not isinstance(row, list) or len(row) != 5:
            raise BuildError(f"project source row {index} is malformed")
        key, name, description, lead, base = row
        require_string(key, f"source.projects[{index}][0]", maximum=5)
        if not PROJECT_KEY_RE.fullmatch(key):
            raise BuildError(f"project key must be 2-5 uppercase letters: {key!r}")
        require_string(name, f"source.projects[{index}][1]", maximum=80)
        require_string(description, f"source.projects[{index}][2]", maximum=300)
        require_index(lead, f"source.projects[{index}][3]", len(users))
        if type(base) is not int or not 100 <= base <= 9000:
            raise BuildError(f"project number base is invalid at row {index}")
        if key in seen_keys or base in seen_bases:
            raise BuildError(f"duplicate project key or number base: {key}")
        seen_keys.add(key)
        seen_bases.add(base)
    issues = source["issues"]
    if not isinstance(issues, list) or not issues:
        raise BuildError("source must define at least one issue")
    seen_summaries: set[tuple[int, str]] = set()
    for index, row in enumerate(issues):
        if not isinstance(row, list) or len(row) != 9:
            raise BuildError(f"issue source row {index} is malformed")
        project, summary, description, type_idx, priority, status, assignee, reporter, labels = row
        require_index(project, f"source.issues[{index}][0]", len(projects))
        summary_text = require_string(summary, f"source.issues[{index}][1]", maximum=140)
        require_string(description, f"source.issues[{index}][2]", maximum=500)
        require_index(type_idx, f"source.issues[{index}][3]", len(ISSUE_TYPES))
        require_index(priority, f"source.issues[{index}][4]", len(PRIORITIES))
        require_index(status, f"source.issues[{index}][5]", len(STATUSES))
        require_index(assignee, f"source.issues[{index}][6]", len(users))
        require_index(reporter, f"source.issues[{index}][7]", len(users))
        if not isinstance(labels, list) or len(labels) > 5:
            raise BuildError(f"issue labels must be a list of at most 5 at row {index}")
        for label_index, label in enumerate(labels):
            if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
                raise BuildError(
                    f"source.issues[{index}][8][{label_index}] must match {LABEL_RE.pattern}"
                )
        if len(set(labels)) != len(labels):
            raise BuildError(f"issue labels must be unique at row {index}")
        dedupe = (project, summary_text.casefold())
        if dedupe in seen_summaries:
            raise BuildError(f"duplicate issue summary in project at row {index}")
        seen_summaries.add(dedupe)


def build_issues(source: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    namespace = uuid.UUID(source["namespace"])
    epoch = parse_epoch(source["epoch"])
    users = source["users"]
    per_project_ordinal = [0 for _ in source["projects"]]
    issues: list[dict[str, Any]] = []
    for index, row in enumerate(source["issues"]):
        project_idx, summary, description, type_idx, priority, status, assignee, reporter, labels = row
        project_key, _, _, _, base = source["projects"][project_idx]
        number = base + per_project_ordinal[project_idx]
        per_project_ordinal[project_idx] += 1
        key = f"{project_key}-{number}"
        created = epoch - timedelta(days=76 - 2 * index, hours=(index * 3) % 11, minutes=(index * 7) % 53)
        updated = created + timedelta(days=1 + 3 * status, hours=index % 5)
        issues.append(
            {
                "id": record_id(namespace, "issues", key),
                "key": key,
                "self": f"{BASE_URL}/rest/api/2/issue/{key}",
                "fields": {
                    "summary": summary,
                    "description": description,
                    "status": {"name": STATUSES[status]},
                    "priority": {"name": PRIORITIES[priority]},
                    "issuetype": {"name": ISSUE_TYPES[type_idx]},
                    "assignee": {"displayName": users[assignee][0]},
                    "reporter": {"displayName": users[reporter][0]},
                    "project": {"key": project_key},
                    "created": jira_ts(created),
                    "updated": jira_ts(updated),
                    "labels": list(labels),
                },
            }
        )
    issues.sort(key=lambda item: item["key"])
    projects: list[dict[str, Any]] = []
    for project_idx, (key, name, description, lead, _base) in enumerate(source["projects"]):
        count = sum(1 for row in source["issues"] if row[0] == project_idx)
        projects.append(
            {
                "id": record_id(namespace, "projects", key),
                "key": key,
                "self": f"{BASE_URL}/rest/api/2/project/{key}",
                "name": name,
                "description": description,
                "lead": {"displayName": users[lead][0]},
                "projectTypeKey": "software",
                "issueCount": count,
            }
        )
    return issues, projects


def build_index_html(issues: list[dict[str, Any]], projects: list[dict[str, Any]]) -> str:
    project_rows = "\n".join(
        (
            "        <tr>"
            f"<td><a href=\"rest/api/2/search/{p['key']}.json\">rest/api/2/search/{p['key']}.json</a></td>"
            f"<td>{html.escape(p['name'])}</td><td>{p['issueCount']} issues</td></tr>"
        )
        for p in projects
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Static Issue Tracker</title>
<style>
  body {{ margin: 0; background: #0f1117; color: #d6dae3; font: 16px/1.6 -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
  main {{ max-width: 860px; margin: 0 auto; padding: 48px 24px 64px; }}
  h1 {{ font-size: 1.7rem; margin: 0 0 4px; color: #f2f4f8; }}
  h2 {{ font-size: 1.15rem; margin: 40px 0 12px; color: #e6e9ef; }}
  .sub {{ color: #8b93a3; margin: 0 0 24px; }}
  a {{ color: #7aa7ff; text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.95rem; }}
  td, th {{ border-bottom: 1px solid #232838; padding: 8px 10px; text-align: left; vertical-align: top; }}
  th {{ color: #9aa3b5; font-weight: 600; }}
  code, pre {{ font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }}
  pre {{ background: #161a24; border: 1px solid #232838; border-radius: 8px; padding: 14px 16px; overflow-x: auto; font-size: 0.85rem; line-height: 1.5; }}
  .note {{ background: #161a24; border: 1px solid #232838; border-left: 3px solid #7aa7ff; border-radius: 6px; padding: 12px 16px; font-size: 0.9rem; color: #aab2c2; }}
  footer {{ margin-top: 48px; color: #6b7385; font-size: 0.85rem; }}
</style>
</head>
<body>
<main>
  <h1>Static Issue Tracker</h1>
  <p class="sub">Deterministic Jira-style REST fixtures for the fictional {html.escape(TENANT_NAME)} tenant, served as plain JSON from GitHub Pages.</p>
  <p class="note">Independently authored simulator serving Jira-style REST shapes. Not affiliated with, endorsed by, or claiming parity with Atlassian. All content is synthetic: domains use .example and every person is fictional.</p>

  <h2>Collections</h2>
  <table>
    <tr><th>Path</th><th>What it is</th><th>Count</th></tr>
    <tr><td><a href="rest/api/2/search.json">rest/api/2/search.json</a></td><td>Every issue across all projects</td><td>{len(issues)} issues</td></tr>
    <tr><td><a href="rest/api/2/project.json">rest/api/2/project.json</a></td><td>Project index</td><td>{len(projects)} projects</td></tr>
{project_rows}
    <tr><td><code>rest/api/2/issue/&lt;KEY&gt;.json</code></td><td>One file per issue, e.g. <a href="rest/api/2/issue/{issues[0]['key']}.json">{issues[0]['key']}.json</a></td><td>{len(issues)} files</td></tr>
  </table>

  <h2>Read it</h2>
  <pre>const response = await fetch("rest/api/2/search.json");
const data = await response.json();
console.log(data.total, data.issues[0].key, data.issues[0].fields.summary);</pre>

  <h2>Write to it</h2>
  <p>Open a GitHub issue titled <code>[ISSUE] ...</code> carrying a fenced <code>json</code> command with schema <code>issue-write/1.0</code> (create an issue, or transition a status). CI validates, rebuilds, tests, commits, and redeploys - the write becomes globally readable JSON in about a minute. See <a href="https://github.com/kody-w/static-issue-tracker/blob/main/API.md">API.md</a>.</p>

  <footer>
    <a href="https://github.com/kody-w/static-issue-tracker">GitHub repository</a> ·
    <a href="https://kody-w.github.io/RAR/">RAR agent store</a> ·
    Part of the Aster Lane synthetic world shared with <a href="https://kody-w.github.io/static-dynamics-365/">static-dynamics-365</a> and <a href="https://kody-w.github.io/static-itsm/">static-itsm</a>.
  </footer>
</main>
</body>
</html>
"""


def build_outputs(source: dict[str, Any]) -> dict[str, bytes]:
    validate_source(source)
    issues, projects = build_issues(source)
    outputs: dict[str, bytes] = {
        "rest/api/2/search.json": canonical_json({"total": len(issues), "issues": issues}),
        "rest/api/2/project.json": canonical_json(projects),
        "index.html": build_index_html(issues, projects).encode("utf-8"),
    }
    for project in projects:
        subset = [item for item in issues if item["fields"]["project"]["key"] == project["key"]]
        outputs[f"rest/api/2/search/{project['key']}.json"] = canonical_json(
            {"total": len(subset), "issues": subset}
        )
    for issue in issues:
        outputs[f"rest/api/2/issue/{issue['key']}.json"] = canonical_json(issue)
    return outputs


def existing_site_files() -> set[str]:
    if not SITE.exists():
        return set()
    return {
        str(path.relative_to(SITE))
        for path in SITE.rglob("*")
        if path.is_file()
    }


def write_outputs(outputs: dict[str, bytes]) -> None:
    for stale in existing_site_files() - set(outputs):
        (SITE / stale).unlink()
    for relative, payload in sorted(outputs.items()):
        target = SITE / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def check_outputs(outputs: dict[str, bytes]) -> None:
    problems: list[str] = []
    committed = existing_site_files()
    for stale in sorted(committed - set(outputs)):
        problems.append(f"unexpected file in site/: {stale}")
    for relative, payload in sorted(outputs.items()):
        target = SITE / relative
        if not target.exists():
            problems.append(f"missing generated file: {relative}")
        elif target.read_bytes() != payload:
            problems.append(f"stale generated file: {relative}")
    if problems:
        raise BuildError("; ".join(problems))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="verify committed outputs match")
    args = parser.parse_args()
    try:
        outputs = build_outputs(load_source())
        if args.check:
            check_outputs(outputs)
            print(f"verified {len(outputs)} deterministic generated files")
        else:
            write_outputs(outputs)
            print(f"wrote {len(outputs)} deterministic generated files")
    except BuildError as error:
        print(f"build error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
