# Static Issue Tracker

**Deterministic, zero-dependency, standalone issue tracker fixtures in Jira-style REST shapes.**

Static Issue Tracker is an independently authored, static environment for demos, tests,
training, and integration prototyping. It serves a fixed set of software issues for the
fictional **Aster Lane Office Systems** world as plain JSON on GitHub Pages - no server,
no credentials, works from anywhere.

> Independently authored simulator serving Jira-style REST shapes. Not affiliated with,
> endorsed by, or claiming parity with Atlassian. All records are synthetic: customer
> domains use `.example`, phone data uses reserved 555 numbers, and every person is
> fictional.

**Live API:** https://kody-w.github.io/static-issue-tracker/

Two projects share the tracker:

| Key | Project | What it holds |
|-----|---------|---------------|
| `ENG` | Summit Trail Product Engineering | Summit Trail Software's product backlog - licensing, onboarding, customer-feedback themes |
| `OPS` | Aster Lane Internal Tooling | Aster Lane's internal work - service portals, telemetry pipelines, back-office jobs |

The issues deliberately cross-reference the sibling simulators so agents can join across
systems: `ENG-101` links service case `CAS-260134` and `OPS-203` links `CAS-260128` in
[static-dynamics-365](https://kody-w.github.io/static-dynamics-365/), while `OPS-201` and
`OPS-202` track the benefits-portal ITSM incidents `INC0010001` / `INC0010027` in
[static-itsm](https://kody-w.github.io/static-itsm/). Assignees are the shared ten
Aster Lane identities.

## Quickstart

Requires Python 3.11+. There is nothing to install.

```sh
python3 build.py --check
python3 -m http.server --directory site 8000
```

To regenerate committed fixtures after editing `data/source.json`:

```sh
python3 build.py
python3 -m unittest discover -s tests -p 'test_*.py'
```

The build uses only the Python standard library: a fixed UTC epoch, UUIDv5 identifiers,
canonical sorted JSON, and index-derived dates - no wall clock, no randomness. Two builds
of the same source are byte-identical, and CI enforces it with `build.py --check`.

## Fixture example

```sh
curl 'https://kody-w.github.io/static-issue-tracker/rest/api/2/search.json'
curl 'https://kody-w.github.io/static-issue-tracker/rest/api/2/search/ENG.json'
curl 'https://kody-w.github.io/static-issue-tracker/rest/api/2/issue/ENG-101.json'
```

```js
const response = await fetch("https://kody-w.github.io/static-issue-tracker/rest/api/2/search.json");
const data = await response.json();
console.log(data.total, data.issues[0].key, data.issues[0].fields.summary);
```

## Write API

Writes are GitHub Issues. Open an issue titled `[ISSUE] ...` whose body carries a fenced
` ```json ` command with schema `issue-write/1.0`. The workflow validates the command,
mutates `data/source.json`, rebuilds deterministically, runs the tests, commits, and
redeploys Pages - the write becomes globally readable JSON in about a minute.

v1 scope (everything else is rejected with a clear error):

* `create` a new issue in a project (`ENG` or `OPS`)
* `transition` an existing issue's status by key (`To Do`, `In Progress`, `In Review`, `Done`)

See [API.md](API.md) for the endpoint table and full command shapes.

## Layout

```
data/source.json              compact authored truth (epoch, namespace, users, projects, issues)
build.py                      stdlib-only deterministic expansion -> site/
site/rest/api/2/              generated Jira-style REST fixtures
tests/test_build.py           stdlib unittest gate (determinism, counts, ids, cross-refs)
scripts/process_write_issue.py  Issues-as-CRUD bridge
.github/workflows/            ci.yml, pages.yml, write-api.yml
```

`site/` is generated - never hand-edit it. Part of the Aster Lane synthetic world;
browse related agents at the [RAR store](https://kody-w.github.io/RAR/).

## License

MIT - see [LICENSE](LICENSE).
