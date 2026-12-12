# Atlas

**Catch outdated instructions before an AI coding agent starts work.**

A team splits order processing out of its storefront. The new repository has no
agent instructions, and the catalog has grown an import tool since its description
was written. Atlas checks a local workspace for changes like these.

Run the example with Python 3.11 or newer. The demo uses three fictional projects
in memory and needs no GitHub account, API key or installation.

```sh
python3 -IB atlas.py check --demo
```

```text
catalog  review  (scope changed)
orders-api  review  (missing header)
storefront  ok
Review changes before copying a new header or baseline.
```

Atlas is one Python file with no third-party dependencies. It reads local files
and prints results. It doesn't call a model, run Git, make network requests or
edit a project. You can copy `atlas.py` into a trusted tools directory. On
macOS and Linux you can also run the executable as `./atlas.py`.

## Map your first workspace

Choose a directory containing sibling Git checkouts. The workspace itself does
not need to be a Git repository. These examples use `./workspace` as a placeholder.

**1. Discover the projects.**

```sh
python3 -IB atlas.py discover ./workspace
```

Discovery checks for a `.git` file or directory in each visible immediate child.
It skips hidden and linked directories. Project names must start with a letter
or digit and contain only ASCII letters, digits, dots, underscores or hyphens.

**2. Review the output and save it as `./workspace/.atlas.toml`.**

Replace the placeholders. Keep one entry per checkout. Only opt in to content
checks for projects you are allowed to inspect.

```toml
[[project]]
name = "storefront"
owner = "Web team"
purpose = "Render the catalog and route purchases to the orders API."
related = ["orders-api"]
inspect = true

[[project]]
name = "orders-api"
owner = "Orders team"
purpose = "Create orders and track fulfillment."
inspect = false
```

With `inspect = false` (the default), Atlas checks membership only. The map
still shows the project name, owner, purpose and relationships you supplied.

**3. Preview the instructions and record the starting point.**

```sh
python3 -IB atlas.py header ./workspace storefront
python3 -IB atlas.py baseline ./workspace storefront
```

Review the first command's output and copy the entire marked block into **one**
root `AGENTS.md`, `CLAUDE.md` or `GEMINI.md`. Keep your existing instructions.
If a block already exists, replace just that block. The other files can refer
to it. The block contains the declared project name, owner and purpose.

Copy the second command's 64-character result into the **storefront** entry
as `baseline = "<paste digest here>"`. Keep it above the next `[[project]]`.

**4. Check for changes.**

```sh
python3 -IB atlas.py map ./workspace
python3 -IB atlas.py check ./workspace
python3 -IB atlas.py check ./workspace --strict --json
```

| Result | What to do |
| --- | --- |
| `ok` | The header and baseline match. |
| `skipped` | Membership was checked. File inspection is off. |
| `review` | Inspect the reported change before updating the header or baseline. |
| `missing` | A registered checkout is absent. Check the workspace path and directory name. |
| `unregistered` | Compare discovery output with your registry and review the new project. |

## What triggers a review?

Atlas compares the project purpose, visible top-level entry names and the bytes
of the root `README.md` with the saved baseline. It ignores the three instruction
files, hidden entries, `node_modules`, `__pycache__`, `dist`, `build`, `target`,
`venv` and `coverage`. A new root directory can trigger a review. An edit
inside an existing source directory alone will not. A human decides whether
the description needs updating.

Header checks detect missing, changed, broken or duplicate Atlas blocks. Atlas
does not judge the surrounding instructions, control file access or guarantee
that an agent follows them.

## Automation

Use `--json` for a single object containing a `projects` list. Each item contains
`name`, `status` and `issues`. The exit code works with or without JSON.

| Exit | Meaning |
| --- | --- |
| 0 | Inventory matches. Warnings are allowed unless you use `--strict`. |
| 1 | Missing or unregistered projects, or a review warning in strict mode. |
| 2 | Invalid input or incomplete check. Diagnostics go to stderr. |

For a quick integration test, `check --demo --strict` intentionally exits 1.
The included GitHub workflow runs only synthetic tests and the demo.

## Privacy

Keep your real registry and generated output outside public repositories.
Discovery and check results include directory names. Maps and headers can
reveal additional project details. Review them before sharing, including in CI
logs. Use a trusted workspace and keep it stable while a check runs. Atlas
rejects linked input files and files larger than 1 MiB. It does not sandbox
a hostile filesystem.

See [Contributing](CONTRIBUTING.md) for tests and safe bug reports. [MIT license](LICENSE).
