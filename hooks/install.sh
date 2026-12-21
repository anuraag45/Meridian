#!/bin/sh

# Determine repository root
REPO_ROOT=$(git rev-parse --show-toplevel 2>/dev/null)
if [ -z "$REPO_ROOT" ]; then
    echo "❌ Error: Not inside a git repository." >&2
    exit 1
fi

HOOKS_DIR=$(git rev-parse --git-path hooks)
if [ ! -d "$HOOKS_DIR" ]; then
    echo "❌ Error: Git hooks directory not found at $HOOKS_DIR" >&2
    exit 1
fi

SOURCE_HOOK="$REPO_ROOT/hooks/pre-push"
TARGET_HOOK="$HOOKS_DIR/pre-push"

# Copy hooks/pre-push to .git/hooks/pre-push
# Copy is used instead of symlink to ensure maximum compatibility on Windows git-bash configurations
if [ -e "$TARGET_HOOK" ] || [ -L "$TARGET_HOOK" ]; then
    echo "Existing pre-push hook found. Integrate hooks/pre-push manually." >&2
    exit 1
fi
cp "$SOURCE_HOOK" "$TARGET_HOOK"
if [ $? -ne 0 ]; then
    echo "❌ Error: Failed to copy pre-push hook to $TARGET_HOOK" >&2
    exit 1
fi

# Make the copied hook executable
chmod +x "$TARGET_HOOK"
if [ $? -ne 0 ]; then
    echo "⚠️  Warning: Failed to make the hook executable via chmod. You may need to run 'chmod +x .git/hooks/pre-push' manually."
fi

echo "✅ Meridian: git pre-push hook successfully installed at .git/hooks/pre-push"
echo "ℹ️  To temporarily bypass this check during push, use 'git push --no-verify'."
