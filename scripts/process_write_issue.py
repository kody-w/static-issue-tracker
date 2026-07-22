#!/usr/bin/env python3
"""Write API bridge - GitHub Issues in, deterministic issue tracker out.

The read API is static JSON on GitHub Pages. Writes arrive as GitHub
Issues carrying a fenced ```json command in the SAME field shapes the
read API serves. This processor validates the command and mutates
``data/source.json`` (the authored truth). The workflow then reruns
``build.py`` (deterministic expansion), runs the test suite, commits,
and dispatches the Pages deploy - so a write becomes globally readable
in about a minute. Near-real-time CRUD with no server.

Command shapes (issue body, inside a ```json fence):

    {
      "schema": "issue-write/1.0",
      "operation": "create",
      "entity": "issue",
      "record": {
        "project": "ENG",
        "summary": "Export job stalls on very large workspaces",
        "description": "Optional, up to 500 chars.",
        "issuetype": "Bug",              // Bug | Task | Story
        "priority": "High",              // Highest | High | Medium | Low
        "assignee": "Casey Rivera",      // an Aster Lane identity
        "labels": ["export"]
      }
    }

    {
      "schema": "issue-write/1.0",
      "operation": "transition",
      "entity": "issue",
      "record": {"key": "ENG-103", "status": "In Review"}
    }

Simulator policy (v1): create issue, transition issue status. Everything
else is rejected with a clear error. Issue keys are positional per
project (base + ordinal), so created issues always take the next number.

Usage:
  python3 scripts/process_write_issue.py --event-path "$GITHUB_EVENT_PATH"
  python3 scripts/process_write_issue.py --test '{"schema": ...}'
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_PATH = ROOT / "data" / "source.json"

WRITE_SCHEMA = "issue-write/1.0"
TITLE_PREFIX = "[ISSUE]"
ISSUE_TYPES = ("Bug", "Task", "Story")
PRIORITIES = ("Highest", "High", "Medium", "Low")
STATUSES = ("To Do", "In Progress", "In Review", "Done")
SUMMARY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .,:;'&()\-]{1,139}$")
LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,39}$")


class WriteError(ValueError):
    pass


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def extract_command(body: str) -> dict:
    match = re.search(r"```json\s*\n(.*?)```", body or "", re.DOTALL)
    if not match:
        raise WriteError("No ```json fenced command found in the issue body")
    try:
        command = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise WriteError(f"Command is not valid JSON: {exc}") from exc
    if not isinstance(command, dict) or command.get("schema") != WRITE_SCHEMA:
        raise WriteError(f"Command schema must be '{WRITE_SCHEMA}'")
    return command


def choice(value, label: str, options: tuple[str, ...], default: str) -> int:
    text = value if value is not None else default
    if not isinstance(text, str) or text not in options:
        raise WriteError(f"{label} must be one of: {', '.join(options)}")
    return options.index(text)


def project_index(source: dict, key) -> int:
    for index, row in enumerate(source["projects"]):
        if isinstance(key, str) and row[0] == key.strip().upper():
            return index
    keys = ", ".join(row[0] for row in source["projects"])
    raise WriteError(f"Unknown project {key!r}. Projects: {keys}")


def user_index(source: dict, name, label: str, default: int) -> int:
    if name is None:
        return default
    if isinstance(name, str):
        for index, row in enumerate(source["users"]):
            if row[0].casefold() == name.strip().casefold():
                return index
    names = ", ".join(row[0] for row in source["users"])
    raise WriteError(f"{label} must be one of the tenant identities: {names}")


def issue_key(source: dict, project_idx: int, ordinal: int) -> str:
    row = source["projects"][project_idx]
    return f"{row[0]}-{row[4] + ordinal}"


def create_issue(source: dict, record: dict) -> dict:
    project_idx = project_index(source, record.get("project"))
    summary = record.get("summary")
    if not isinstance(summary, str) or not SUMMARY_RE.match(summary.strip()):
        raise WriteError(
            "summary must be 2-140 chars of letters, digits, spaces, or . , : ; ' & ( ) -"
        )
    summary = summary.strip()
    if any(
        row[0] == project_idx and row[1].casefold() == summary.casefold()
        for row in source["issues"]
    ):
        raise WriteError(f"An issue with that summary already exists in {source['projects'][project_idx][0]}")
    description = record.get("description", "Created through the Issues-as-API write bridge.")
    if not isinstance(description, str) or not description.strip() or len(description) > 500:
        raise WriteError("description must be a non-empty string of at most 500 characters")
    type_idx = choice(record.get("issuetype"), "issuetype", ISSUE_TYPES, "Task")
    priority_idx = choice(record.get("priority"), "priority", PRIORITIES, "Medium")
    assignee_idx = user_index(source, record.get("assignee"), "assignee", 0)
    labels = record.get("labels", [])
    if not isinstance(labels, list) or len(labels) > 5:
        raise WriteError("labels must be a list of at most 5 slugs")
    for label in labels:
        if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
            raise WriteError(f"label {label!r} must match {LABEL_RE.pattern}")
    if len(set(labels)) != len(labels):
        raise WriteError("labels must be unique")
    ordinal = sum(1 for row in source["issues"] if row[0] == project_idx)
    source["issues"].append(
        [
            project_idx,
            summary,
            description.strip(),
            type_idx,
            priority_idx,
            0,
            assignee_idx,
            assignee_idx,
            labels,
        ]
    )
    key = issue_key(source, project_idx, ordinal)
    return {
        "entity": "issue",
        "operation": "create",
        "key": key,
        "id": record_guid(source, key),
        "summary": summary,
        "status": STATUSES[0],
        "assignee": source["users"][assignee_idx][0],
    }


def locate_issue(source: dict, key) -> int:
    match = re.fullmatch(r"([A-Z]{2,5})-(\d{1,6})", str(key or "").strip().upper())
    if not match:
        raise WriteError("transition addresses issues by key (e.g. ENG-103)")
    project_idx = project_index(source, match.group(1))
    ordinal = int(match.group(2)) - source["projects"][project_idx][4]
    seen = 0
    for index, row in enumerate(source["issues"]):
        if row[0] == project_idx:
            if seen == ordinal:
                return index
            seen += 1
    raise WriteError(f"No issue with key {match.group(0)}")


def transition_issue(source: dict, record: dict) -> dict:
    index = locate_issue(source, record.get("key"))
    status_idx = choice(record.get("status"), "status", STATUSES, None)
    row = source["issues"][index]
    previous = STATUSES[row[5]]
    if row[5] == status_idx:
        raise WriteError(f"Issue is already in status '{previous}'")
    row[5] = status_idx
    key = str(record["key"]).strip().upper()
    return {
        "entity": "issue",
        "operation": "transition",
        "key": key,
        "summary": row[1],
        "from": previous,
        "to": STATUSES[status_idx],
    }


def record_guid(source: dict, key: str) -> str:
    namespace = uuid.UUID(source["namespace"])
    return str(uuid.uuid5(namespace, f"static-issue-tracker/issues/{key}"))


HANDLERS = {
    ("create", "issue"): create_issue,
    ("transition", "issue"): transition_issue,
}


def process(command: dict) -> dict:
    operation = command.get("operation")
    entity = command.get("entity")
    record = command.get("record")
    if not isinstance(record, dict):
        raise WriteError("'record' must be an object")
    handler = HANDLERS.get((operation, entity))
    if handler is None:
        supported = ", ".join(f"{op} {ent}" for op, ent in sorted(HANDLERS))
        raise WriteError(
            f"Unsupported operation '{operation} {entity}'. Supported: {supported}"
        )
    source = load_json(SOURCE_PATH)
    receipt = handler(source, record)
    save_json(SOURCE_PATH, source)
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if "/" in repository:
        owner, name = repository.split("/", 1)
        receipt["read_url"] = (
            f"https://{owner}.github.io/{name}/rest/api/2/issue/{receipt['key']}.json"
        )
    else:
        receipt["read_url"] = f"rest/api/2/issue/{receipt['key']}.json"
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--event-path")
    parser.add_argument("--test")
    args = parser.parse_args()

    try:
        if args.test:
            command = json.loads(args.test)
        else:
            event = load_json(Path(args.event_path or os.environ["GITHUB_EVENT_PATH"]))
            issue = event.get("issue", {})
            title = issue.get("title", "")
            if not title.startswith(TITLE_PREFIX):
                print(json.dumps({"skipped": f"title lacks {TITLE_PREFIX} prefix"}))
                return 0
            command = extract_command(issue.get("body", ""))
        receipt = process(command)
    except (WriteError, KeyError, json.JSONDecodeError) as exc:
        error = {"ok": False, "error": str(exc)}
        print(json.dumps(error, indent=2))
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            with open(output, "a", encoding="utf-8") as fh:
                fh.write("ok=false\n")
                fh.write(f"receipt={json.dumps(error)}\n")
        return 1

    receipt["ok"] = True
    print(json.dumps(receipt, indent=2))
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write("ok=true\n")
            fh.write(f"receipt={json.dumps(receipt)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
