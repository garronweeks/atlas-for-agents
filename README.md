# Atlas for Agents

Start a project in one folder, save decisions locally and pick up where you left off. Atlas also maps related repositories and prepares handoffs for coding assistants. It runs on your computer with Python 3.11 or newer. No account, model or background service is required.

**[Download Atlas 0.4.0](https://github.com/garronweeks/atlas-for-agents/releases/download/v0.4.0/atlas-repos-0.4.0-source.zip)** · [Release notes and checksums](https://github.com/garronweeks/atlas-for-agents/releases/tag/v0.4.0) · [Project Memory guide](#pick-up-where-you-left-off)

## Try Project Memory in 0.4.0

From a source checkout or the extracted **release ZIP**, you can try the demo without installing Atlas. Open `Start Atlas.command` on macOS or `Start Atlas.cmd` on Windows and choose **Return to this project or manage memory**. To try it with a fictional project, run this from the Atlas folder (on Windows use `py -3` in place of `python3`).

```sh
python3 -IB atlas.py resume --demo
```

Memory is off by default. If you enable it, notes are stored as local plain text. Keep private information out of them.

## Start your first project

If you downloaded the source ZIP, extract it first. On macOS open
`Start Atlas.command`. On Windows open `Start Atlas.cmd`. These shortcuts open a
text guide and require an installed copy of Python. If your system blocks a
launcher, review the source and use the Python command below from the extracted
folder. On Windows, substitute `py -3` for `python3`.

```sh
python3 -IB atlas.py start
```

**Try it first.** Press Enter at the folder prompt to see a fictional hiking
journal. The demo works without touching your projects. To use a real project,
run the guide again and paste the path to an existing folder. A new empty folder
is fine. Pick a single project rather than your home or downloads folder.

1. Choose a goal. To learn without making files, select the save-only lesson.
2. Pick GitHub Desktop for click-by-click guidance or the terminal for commands.
3. Confirm the project type, add a title and goal, then choose any AI assistance.
4. Review the suggestions. Type `?` when offered for help. Only typing
   `CREATE` at the final prompt authorizes new files. Press Enter there to cancel.
5. Follow the local save instructions. Atlas never runs Git or publishes to GitHub.

| Suggested file | Why you might want it |
| --- | --- |
| `README.md` | Explain your idea and how to check the first milestone. |
| `.gitignore` | Tell Git to skip common private files and build outputs. |
| `TODO.md` | Get a short list of next steps tailored to your project. |
| One optional agent file | Give Codex, Claude Code or Gemini a goal and working rules. |

The starter uses names and file types, including Git markers. It doesn't read
existing project contents or scan for secrets. Use only wording you would be
comfortable sharing. It skips existing drafts, including common README variants,
and leaves existing agent instructions alone. Each new file is verified after
creation. If interrupted, check the folder for partial results before continuing.

A **repository** is a project with a history. A **commit** records one version.
GitHub can host a copy later. Before sharing, review existing history and every
file you intend to include. Ignore rules do not protect files already committed.

## Install the command

Download the wheel from [the 0.4.0 release](https://github.com/garronweeks/atlas-for-agents/releases/tag/v0.4.0). From the directory containing the wheel, install offline with Python 3.11 or newer.

```sh
uv tool install --offline ./atlas_repos-0.4.0-py3-none-any.whl
atlas-repos start --demo
```

Prefer pip? Run `python -m pip install --no-deps ./atlas_repos-0.4.0-py3-none-any.whl`
in a virtual environment. From source, substitute `python3 -IB atlas.py` for
`atlas-repos` in any example.

### One project

Run `atlas-repos start .` inside a project. Use `--guide-only` for instructions
or `--preview` to print drafts without prompts. If standard input is redirected,
the default is preview only. The following command uses a fictional example.

```sh
atlas-repos start . --kind website --title "Trail Notes" --purpose "Record a hike" --workflow desktop --agent codex --preview
```

Use `--only README.md` to limit creation to that file. Repeat `--only` to select
more files. To apply a non-interactive preview, keep the same options, remove
`--preview` and add `--apply` followed by the displayed digest. The digest is
bound to the chosen folder, its top-level names and types, and the proposed bytes.
If anything no longer matches, review a fresh preview. For a list of choices,
run `atlas-repos start --help`.

## Pick up where you left off

Try `atlas-repos resume --demo` for a fictional return visit. In the starter,
choose **Return to this project or manage memory**. Enable memory only in a
trusted project. You can record a note, compare a later visit or pause recording.
In a terminal, run these commands from the project folder.

```sh
atlas-repos memory . on
atlas-repos note .
atlas-repos resume .
```

The note prompts ask what you finished, why you made a decision, what's
blocked, what to do next and what you checked. Skip any field. Set
`note . --clear-blocker` or `note . --clear-next` to retire an old reminder.
Earlier entries stay in history. Text supplied via flags can enter shell history.

Once enabled, `resume` compares visible file metadata with the last snapshot.
It automatically records a new snapshot when the metadata changes. Use
`resume . --no-record` to compare without writing. Nothing runs in the background.
Observations, your notes and suggestions appear separately. A change to file
size or modification time cannot establish what happened inside a file.
Changes preserving both can be missed. A rename counts as a removal and addition.

### Turn a mistake into a future check

Run `atlas-repos lesson .` to record the problem, the fix, evidence and a check
that would catch a repeat. Use a note for an unresolved theory. Atlas treats
all descriptions and evidence as user reports. It never runs a proposed check.

```sh
atlas-repos recall . "blank filter hides results"
atlas-repos memory . history --find filter
atlas-repos coach fix
atlas-repos brief .
```

When a blocker is active, `resume` looks for a matching earlier problem and shows
its fix, evidence and prevention check. Use `recall` to try a symptom without
adding it to Atlas history. Keep sensitive text out of shell arguments.
Atlas compares words locally. It requires an exact problem with a useful term
or at least two shared terms covering a quarter of the distinct useful terms
across both descriptions. Higher overlap wins, then recency breaks ties.
A match is a lead. Verify the fix on today's version.

Use `coach` by itself to see nine situations, from a failed lookup to a release.
The single-project `check`, `scan`, `map` and `brief` commands work without a
registry. They inspect top-level names and types only. A present file may still
need work. A plain brief excludes private notes. Use `brief . --with-notes`
to review a fuller handoff locally before sharing any part of it. No AI service
is contacted. The workspace form `brief ROOT NAME` never includes notes.

### Memory controls

Memory is off by default. `memory . status` shows the state. `memory . off`
pauses collection and hides notes from the ordinary views. It keeps past records.
Re-enabling starts a fresh comparison and makes old notes available again.
`memory . history` lists entries while enabled. `memory . location` shows the
private project folder so you can manage or remove the whole history yourself.
Do not share its path or edit individual records.

By default the store is in `~/.atlas-repos-memory`. To change it, set
`ATLAS_MEMORY_HOME` to an absolute, dedicated private folder outside your projects
with an existing parent. Use the same location for every visit. A different
checkout, a move or a replacement directory can start a separate history.
Notes are plaintext. Some obvious sensitive strings are refused, but the filter
is incomplete. Never enter private data. Each project's memory folder includes a
verified Git ignore rule as a precaution against accidental staging. This cannot
protect against forced adds, tracked files or backup services. Keep the folder
outside all checkouts and synced locations. Choose a private Windows account folder.
On POSIX, directories must have mode 0700 and files 0600.

Automatic observations store hashes of relative names and file metadata plus
counts, project type and Git presence. They do not store file text or run Git.
Hidden entries, common generated folders, likely credential files, links and
nested repositories are skipped. Scans stop beyond six nested folders, 1,600
visible regular files or 10,000 directory entries. Missing intermediate records,
invalid records and storage limits stop the operation. Atlas reserves room for
a pause within the 4,096-record and 32 MiB limits. At the limit, run
`atlas-repos memory . off` before changing the memory location. Keep the old
history. If an earlier version already filled the store, Atlas can append one
final pause beyond the limit. Older versions cannot read that extended history.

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
The single-project starter creates plain guidance. This separate workspace
command can later add a managed block while retaining that guidance.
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
digits, dots, internal spaces, underscores and hyphens. Quote names with spaces.
Linked directories are skipped.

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
