# Meridian Git Hooks

This directory contains version-controlled git hooks and setup utilities for Meridian.

## Pre-Push Hook (`pre-push`)

The pre-push hook runs Meridian's automated review command (`review --no-loop`) before a `git push` is executed. It validates the latest Antigravity conversation and gates the push based on the review verdict.

### Exit Conditions & Handling
1. **APPROVED (Exit 0)**: The push is allowed.
2. **CHANGES REQUESTED / REJECTED (Exit 1)**: The push is blocked. You must resolve outstanding checklist tasks or missing walkthrough/plan artifacts.
3. **TOOL FAILURE (Exit 2)**: The push is blocked (fails closed) to ensure unverified code is not pushed.
4. **NO CONVERSATIONS / FAIL OPEN**: If no Antigravity conversations are present, it treats it as a non-Antigravity project, prints an information notice, and allows the push.

### Installation

To install the hook, run the installation script from the root of the repository:
```sh
sh hooks/install.sh
```

*(Alternatively, you can manually copy `hooks/pre-push` to `.git/hooks/pre-push` and make it executable with `chmod +x .git/hooks/pre-push`)*

### Environment Variables

The review hook requires the `GEMINI_API_KEY` environment variable to be available in the shell execution context where you run `git push`. If you use GUI-based git clients (like GitKraken, VS Code, or Sourcetree) or run git commands from terminal sessions without your shell profile loaded, ensure that `GEMINI_API_KEY` is exported globally or loaded where git is run.

### Bypassing Checks

If you need to intentionally override or skip the pre-push hook check, use the `--no-verify` flag:
```sh
git push --no-verify
```

### Manual Testing

You can manually test the hook behavior without triggering a real `git push` by using the `MERIDIAN_HOOK_BASE_DIR` environment variable. This overrides the brain directory checked by the hook.

> [!IMPORTANT]
> The `MERIDIAN_HOOK_BASE_DIR` environment variable (and `--base-dir` in Meridian's CLI) expects the **parent directory** containing conversation-id subfolders (e.g. the `brain` folder), not the path to one specific conversation folder directly.

#### Concrete Examples:

- **Scenario A (approved)**:
  ```sh
  MERIDIAN_HOOK_BASE_DIR=/path/to/a/real/approved/conversation/parent/dir sh hooks/pre-push
  ```
- **Scenario B (changes_requested/rejected)**:
  ```sh
  MERIDIAN_HOOK_BASE_DIR=/path/to/a/real/changes-requested/conversation/parent/dir sh hooks/pre-push
  ```
- **Scenario C (fail-open, no conversations)**:
  ```sh
  MERIDIAN_HOOK_BASE_DIR=/path/to/an/empty/temp/dir sh hooks/pre-push
  ```
