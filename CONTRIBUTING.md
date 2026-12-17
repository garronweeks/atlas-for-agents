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

### Protect your email before committing

This repository is public. Use your own GitHub no-reply address for both the
author and committer. In [GitHub email settings](https://github.com/settings/emails),
enable email privacy and push blocking. Copy the exact no-reply address shown there.
For each fresh clone, replace the placeholder below and run these commands.

```sh
git config --local user.email "YOUR_GITHUB_NOREPLY_ADDRESS"
git config --local core.hooksPath .githooks
python3 -IB tools/check_identity.py --identity
python3 -IB tools/check_identity.py
```

If you already use custom hooks, integrate both checks with them before changing
the hooks path. The hooks require Python 3.11+ as `python3` and a full clone.
They check the current identity before a commit and every outgoing history
before a push, including merge parents, taggers, sign-offs and co-author lines.
Use no-reply addresses in commit messages too. Review files and free text separately.

For API and automated changes, set both identities explicitly and verify the
result before publishing a ref. Avoid file editors that cannot set both fields.
Work on a branch and wait for **Commit email privacy** to pass before updating
`main`. CI runs after upload, so use the local checks before the first push.

### Test the change

Keep scans read-only and the runtime dependency-free. Preserve opt-in inspection,
exclusive registry creation, create-only starter drafts and preview-bound changes. Include
a regression test that fails before the fix and passes after it. Update the
README when commands, output, privacy boundaries or exit codes change.
Use synthetic fixtures for all tests and examples.
