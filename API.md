# Static Issue Tracker - API

Base URL: `https://kody-w.github.io/static-issue-tracker/`

Independently authored simulator serving Jira-style REST shapes; not affiliated with,
endorsed by, or claiming parity with Atlassian. All content synthetic.

## Read endpoints (static JSON, GET only)

| Path | Returns |
|------|---------|
| `rest/api/2/search.json` | `{"total": N, "issues": [...]}` - every issue across all projects |
| `rest/api/2/search/ENG.json` | Same shape, only `ENG` issues |
| `rest/api/2/search/OPS.json` | Same shape, only `OPS` issues |
| `rest/api/2/project.json` | Array of the 2 project objects |
| `rest/api/2/issue/<KEY>.json` | One issue object, e.g. `issue/ENG-101.json` |

### Issue shape

```json
{
  "id": "3c2c4b3e-...",
  "key": "ENG-101",
  "self": "https://issues.asterlane.example/rest/api/2/issue/ENG-101",
  "fields": {
    "summary": "License renewal flow cannot generate a quote before expiration",
    "description": "...",
    "status":    {"name": "In Progress"},
    "priority":  {"name": "Highest"},
    "issuetype": {"name": "Bug"},
    "assignee":  {"displayName": "Alex Kim"},
    "reporter":  {"displayName": "Taylor Brooks"},
    "project":   {"key": "ENG"},
    "created":   "2026-04-29T09:00:00.000+0000",
    "updated":   "2026-05-03T09:00:00.000+0000",
    "labels":    ["licensing", "cross-ref-cas-260134"]
  }
}
```

Enumerations: status `To Do | In Progress | In Review | Done`; priority
`Highest | High | Medium | Low`; issuetype `Bug | Task | Story`.

Simulator policy: `id` is a UUIDv5 (`uuid5(namespace, "static-issue-tracker/issues/<KEY>")`)
rather than a numeric Jira id; issue numbers are positional per project (`ENG` from 101,
`OPS` from 201). `issueCount` on project objects is a convenience field.

### Cross-system joins (the point)

| Issue | Joins | In |
|-------|-------|----|
| `ENG-101` | service case `CAS-260134` | [static-dynamics-365](https://kody-w.github.io/static-dynamics-365/api/data/v9.2/incidents.json) |
| `ENG-108` | service case `CAS-260135` | static-dynamics-365 |
| `OPS-203` | service case `CAS-260128` | static-dynamics-365 |
| `OPS-201` | ITSM incident `INC0010001` | [static-itsm](https://kody-w.github.io/static-itsm/api/now/table/incident.json) |
| `OPS-202` | ITSM incident `INC0010027` | static-itsm |

## Write API (GitHub Issues bridge)

Open a GitHub issue on this repository titled `[ISSUE] ...` with a fenced ` ```json `
command in the body. Schema is `issue-write/1.0`. The workflow validates, rebuilds,
tests, commits, comments a receipt, and closes the issue; Pages redeploys in ~1 minute.

### Create an issue

```json
{
  "schema": "issue-write/1.0",
  "operation": "create",
  "entity": "issue",
  "record": {
    "project": "ENG",
    "summary": "Export job stalls on very large workspaces",
    "description": "Optional, at most 500 characters.",
    "issuetype": "Bug",
    "priority": "High",
    "assignee": "Casey Rivera",
    "labels": ["export"]
  }
}
```

Defaults: `issuetype` `Task`, `priority` `Medium`, `assignee` Casey Rivera, status
`To Do`. `assignee` must be one of the ten Aster Lane identities. Duplicate summaries
within a project are rejected.

### Transition a status

```json
{
  "schema": "issue-write/1.0",
  "operation": "transition",
  "entity": "issue",
  "record": {"key": "ENG-103", "status": "In Review"}
}
```

Everything else (delete, project create, field edits) is out of v1 scope and rejected
with a clear error naming the supported operations.
