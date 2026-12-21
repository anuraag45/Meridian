# Explicit push review

From the repository root, run `sh hooks/install.sh` in a POSIX shell or Git Bash. Installation refuses to replace another pre-push hook. Inspect `git config --get core.hooksPath` for custom hook locations.

Choose the conversation that corresponds to the staged work and inspect the actual commit and its CI results. Run the offline inspection and copy `metrics.digest` from JSON. Exit 1 is intentional.

```sh
python -m meridian.offline examples/reviews/search
```

For your own push, bind the inspected snapshot to the intended commit in the shell running Git. Replace all example values. Use absolute paths for a custom conversation root.

```sh
export MERIDIAN_HOOK_BASE_DIR=/absolute/path/to/brain
export MERIDIAN_CONVERSATION_ID=your-conversation-id
export MERIDIAN_COMMIT="$(git rev-parse HEAD)"
export MERIDIAN_DIGEST=copy-the-inspected-digest
sh hooks/pre-push </dev/null
```

The last command is a manual trial and requests a fresh model review. The hook requires configured provider access. It blocks missing bindings, a different HEAD, refs pointing elsewhere, deletions, changed artifacts, non-approval and tool errors. It never searches output for an approval phrase. Rebind after changing the commit or artifacts. Explicit binding is an operator assertion that the artifacts correspond to that commit. It cannot prove correspondence or replace CI. Normal unbound CLI reviews are not reusable push authorizations.

For CI, pass `--conversation-id`, `--expect-digest`, `--format json` and `--no-loop` to `python -m meridian.cli review`. Supply the digest through a trusted job input. The included workflow runs tests and a mocked evaluation only. Never expose provider credentials to untrusted pull request code. Git supports bypassing local hooks with `--no-verify`, so enforce required checks on the server.
