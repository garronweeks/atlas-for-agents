# Contributing to Atlas

Start with Python 3.11 or later and a fresh checkout.

```sh
python3 -IB test_atlas.py
python3 -IB atlas.py start --demo
python3 -IB atlas.py check --demo --json
```

Tests create synthetic directories under `.test-work/` in the checkout.
They leave these ignored fixtures for inspection. No real project, account
or credential is needed.

## Report a problem

Share the Python version, operating system, command, expected behavior and
observed exit code. Reproduce the issue with fictional directory names and
invented instructions. Keep real project maps, machine paths, logs, credentials
and screenshots of private projects out of issues and pull requests.

## Submit a change

Keep scans read-only and the runtime dependency-free. Preserve opt-in inspection,
exclusive registry creation, create-only starter drafts and preview-bound changes. Include
a regression test that fails before the fix and passes after it. Update the
README when commands, output, privacy boundaries or exit codes change.
Use synthetic fixtures for all tests and examples.
