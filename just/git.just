# Freeside Workspace Git Management
set dotenv-load := false
set working-directory := ".."

git_repos := "bootstrap packages straylight docs .github wintermute installer fstools"

# List git status of all configured repositories
status:
    @echo "=== Workspace ==="
    @git status -sb; echo ""
    @for dir in {{git_repos}}; do \
        if [ -d "$dir/.git" ]; then \
            echo "=== Repository: $dir ==="; \
            git -C "$dir" status -sb; \
            echo ""; \
        fi \
    done

# Show git diff of all configured repositories
diff:
    @echo "=== Workspace ==="
    @git diff --stat; git diff; echo ""
    @for dir in {{git_repos}}; do \
        if [ -d "$dir/.git" ]; then \
            echo "=== Diff for: $dir ==="; \
            git -C "$dir" diff --stat; \
            git -C "$dir" diff; \
            echo ""; \
        fi \
    done

# Create and push a git tag across all repositories (fails if there are uncommitted changes)
# Note: Uses bash shebang with set -euo pipefail for atomic multi-repo status auditing
# to prevent partial tag creation/pushing if any repo has uncommitted changes.
tag tag_name:
    #!/usr/bin/env bash
    set -euo pipefail

    echo "=== Checking for uncommitted changes ==="
    if [ -n "$(git status --porcelain)" ]; then
        echo "Error: Parent workspace has uncommitted changes." >&2
        git status -s
        exit 1
    fi

    for dir in {{git_repos}}; do
        if [ -d "$dir/.git" ]; then
            if [ -n "$(git -C "$dir" status --porcelain)" ]; then
                echo "Error: Repository '$dir' has uncommitted changes." >&2
                git -C "$dir" status -s
                exit 1
            fi
        fi
    done
    echo "✓ All repositories are clean."

    echo "=== Creating and pushing tag: {{tag_name}} ==="
    echo "Tagging parent workspace..."
    git tag "{{tag_name}}"
    git push origin "{{tag_name}}"

    for dir in {{git_repos}}; do
        if [ -d "$dir/.git" ]; then
            echo "Tagging repository '$dir'..."
            git -C "$dir" tag "{{tag_name}}"
            git -C "$dir" push origin "{{tag_name}}"
        fi
    done
    echo "✓ Tag {{tag_name}} created and pushed successfully across all repositories."

# Fast-forward pull changes across the workspace and all configured repositories
pull:
    #!/usr/bin/env bash
    set -uo pipefail

    succeeded=()
    failed=()

    pull_repo() {
        local label="$1"
        local dir="$2"
        echo "=== Pulling: $label ==="
        if git -C "$dir" pull --ff-only; then
            succeeded+=("$label")
        else
            failed+=("$label")
        fi
        echo ""
    }

    if [ -d ".git" ]; then
        pull_repo "workspace" "."
    fi

    for dir in {{git_repos}}; do
        if [ -d "$dir/.git" ]; then
            pull_repo "$dir" "$dir"
        fi
    done

    echo "=== Pull Summary ==="
    if [ ${#succeeded[@]} -gt 0 ]; then
        echo "✓ Succeeded (${#succeeded[@]}): ${succeeded[*]}"
    else
        echo "✓ Succeeded (0)"
    fi
    if [ ${#failed[@]} -gt 0 ]; then
        echo "✗ Failed (${#failed[@]}): ${failed[*]}" >&2
        exit 1
    fi
    echo "✗ Failed (0)"
