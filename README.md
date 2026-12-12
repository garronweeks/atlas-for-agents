# Atlas for Agents

**Get a map of your Git projects and a briefing for the one you're about to change.**

Atlas reads selected local projects, finds dependencies across checkouts and
prepares instructions for Codex, Claude Code and Gemini CLI. No account, model,
background service or runtime dependency. Python 3.11 or newer.

## Try it in 30 seconds

From a downloaded source release, run the fictional demo without installing anything.

```sh
python3 -IB atlas.py check --demo
```

```text
catalog  review  (scope changed)
orders-api  review  (missing header)
storefront  ok
Review changes before copying a new header or baseline.
```

Install from the directory containing the downloaded wheel. The command below
works offline with a compatible Python already installed.

```sh
uv tool install --offline ./atlas_repos-0.2.0-py3-none-any.whl
atlas-repos --version
```

Prefer pip? Run `python -m pip install --no-deps ./atlas_repos-0.2.0-py3-none-any.whl`
in a virtual environment. From source, substitute `python3 -IB atlas.py` for
`atlas-repos` in any example.

## Organize a workspace

Pick the **parent directory** of your sibling Git checkouts. Here, `./workspace`
contains `storefront`, `orders-api` and a project named `personal`. Substitute your own names.
Start with a folder you trust. Keep reports out of shared folders.

```sh
atlas-repos init ./workspace --inspect-all --exclude personal --preview
atlas-repos init ./workspace --inspect-all --exclude personal
atlas-repos map ./workspace --html > .atlas-map.html
atlas-repos brief ./workspace storefront
```

Open the HTML file locally and follow a link to highlight a related project.
The map is a snapshot. Generate it again after updating your registry.

- For **one selected project**, use `init ./workspace --inspect storefront`.
  Repeat `--inspect NAME` for more. Use `--inspect-all` to opt in every checkout.
- With no inspection flags, `init` records names only. Excluded projects stay
  visible in the inventory, with content inspection disabled.
- `--preview` prints the proposed TOML. Running without it creates a new
  `.atlas.toml` in the workspace, never replacing an existing one. Owners start
  as `Unassigned`. You can supply a team name in the registry.

## Make it part of your routine

| Command | When to use it |
| --- | --- |
| `init ROOT` | Create a private registry. The inspection choices above control which files can be read. |
| `scan ROOT --json` | See current suggestions, languages, sources, test indicators and local package matches. Omit `--json` for text. |
| `map ROOT` | Print the saved Markdown map. Add `--html` for a standalone browser view. |
| `brief ROOT NAME` | See the purpose, likely dependencies, downstream users and current warnings before editing. |
| `check ROOT --strict --json` | Run a repeatable workspace check in a private job with the checkouts present. |
| `sync ROOT NAME` | Preview a project instruction block. No write occurs until you approve that exact plan. |

### Connect an agent

```sh
atlas-repos sync ./workspace storefront --agent codex
```

Read the proposed block. If it is accurate and appropriate to share, repeat
the same command with `--apply` followed by the printed digest. Atlas checks
the plan again, edits one file and verifies the result. If the inputs changed,
preview again. Run `atlas-repos check ./workspace` afterward.

Choose `codex` for AGENTS.md, `claude` for CLAUDE.md or `gemini` for GEMINI.md.
Without a selection, Atlas prefers an existing managed block, then a sole
instruction file, then AGENTS.md. Keep one block per project. Other tools can
use the output of `brief` or reference the managed instructions where supported.
Atlas does not change global agent settings or guarantee that a client loads a file.

### Keep the registry current

Use the same preview and approval flow for these single-project updates.

- `sync ROOT NAME --register` inspects and adds one newly discovered checkout.
- `sync ROOT NAME --organize` explicitly opts the named project into inspection,
  rebuilds its generated description and links, and retains its owner. Review
  suggested replacements for any manual edits. Custom TOML may require manual changes.
- `sync ROOT NAME --refresh` records a reviewed scope while keeping your current
  description and links. Review `scan` first. Recheck any affected consumers when
  a package changes. Run a separate header preview after editing a description.

## What the results mean

Atlas discovers immediate nonhidden directories containing a `.git` file or
directory. Names start with an ASCII letter or digit and may contain letters,
digits, dots, underscores and hyphens. Linked directories are skipped.

For opted-in projects Atlas looks at root filenames, README.md, pyproject.toml,
package.json, Cargo.toml and the three instruction files. It matches declared
package names within each ecosystem. Ambiguous providers are skipped. These
links do not prove which version is installed. Nested packages, malformed
manifests and custom build systems can hide relationships. Test signals indicate
a conventional directory or npm script. Atlas runs no project commands.

The baseline covers the purpose, top-level entry names, README.md and the three
package manifests. It ignores hidden entries, instruction files and common
build directories. Changes inside an existing source folder alone may go
undetected. Users upgrading from 0.1 may see a scope warning for a newly
covered manifest. The original `discover`, `header` and `baseline` commands
remain available for manual workflows.

`check --json` returns a `projects` list with `name`, `status` and `issues`.
Exit 0 means the inventory matched. A `skipped` project received no file checks.
Missing or unregistered projects give exit 1. Review warnings also give exit 1
with `--strict`. Invalid input and incomplete reads give exit 2.

## Privacy and safe use

Discovery and reports expose local project names. Scans can include snippets
from local files. Treat generated descriptions as untrusted suggestions.
Inspect them for secrets and misleading instructions before sharing or applying.
Keep the registry, temporary files, maps and logs private. Agent files can be
tracked by Git. Check the diff before committing.

Use a stable local filesystem. Atlas rejects linked input files and limits each
read to 1 MiB. It cannot protect against concurrent edits or a hostile workspace.
An interrupted write can leave a temporary file. Inspect the destination before
retrying. No scheduler or telemetry is installed.

[Contributing](CONTRIBUTING.md) · [MIT license](LICENSE)
