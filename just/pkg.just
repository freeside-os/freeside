# Freeside OS Package Compilation & Lifecycle
import 'common.just'

set dotenv-load := false
set working-directory := ".."

keep_sandbox := "false"

flags := if keep_sandbox == "true" { "--keep-sandbox" } else { "" }

# Compile a user-space package by name
build pkg_name:
    {{ ensure_artifact("build/straylight", "straylight::build") }}
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    sudo -E build/straylight pkg build --pkg "{{pkg_name}}" {{flags}}

# Compile all user-space packages belonging to a specific group inside a single sandbox
build-group group_name:
    {{ ensure_artifact("build/straylight", "straylight::build") }}
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    sudo -E build/straylight pkg build --group "{{group_name}}" {{flags}}

alias group := build-group

# Compile all packages that depend on a given package inside a single sandbox
build-dependents pkg_name:
    {{ ensure_artifact("build/straylight", "straylight::build") }}
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    sudo -E build/straylight pkg build --dependents "{{pkg_name}}" {{flags}}

alias dependents := build-dependents

# Recompile all stale packages and their built dependents inside a single sandbox
build-stale:
    {{ ensure_artifact("build/straylight", "straylight::build") }}
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    sudo -E build/straylight pkg build --stale {{flags}}

alias stale := build-stale

# Create a new package skeleton in packages/<pkg_name>
create pkg_name version="1.0.0" group="extra" description="":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg create "{{pkg_name}}" --version "{{version}}" --group "{{group}}" --description "{{description}}"

# Convert an Arch Linux PKGBUILD into a Freeside package
convert pkg_name:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    cd packages && ../build/fstools pkg convert "{{pkg_name}}"

# Verify manifest and justfile compliance for a single package
verify pkg_name:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg verify "{{pkg_name}}"

# Verify manifest and justfile compliance across all packages
verify-all:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg verify --all

# Inspect package metadata, dependencies, sources, and build environment
info pkg_name:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg info "{{pkg_name}}"

# Resolve topological build order for a package and its dependencies
resolve pkg_name:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg resolve --pkg "{{pkg_name}}"

# Resolve topological build order for all packages that depend on a given package
resolve-dependents pkg_name:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg resolve --dependents "{{pkg_name}}"

# Resolve topological build order for all stale packages and their built dependents
resolve-stale:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg resolve --stale

# List packages and package groups
list group="":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    @if [ -n "{{group}}" ]; then build/fstools pkg list --group "{{group}}"; else build/fstools pkg list; fi

# Check upstream versions in parallel for a package group (or all packages)
check-updates group="":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    @if [ -n "{{group}}" ]; then build/fstools pkg check-updates --group "{{group}}"; else build/fstools pkg check-updates --all; fi

# Audit a package (or '--all') against OSV security feeds
audit target="--all":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg audit {{target}}

# Fetch a source URL or local file and compute its SHA256 checksum
checksum target:
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg checksum "{{target}}"

# Read and scan the latest build failure log for a package
logs pkg_name tail="120":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg logs "{{pkg_name}}" --tail "{{tail}}"

# Populate build/meta/packages-info.toml from existing compiled tarballs
init-meta *args="":
    {{ ensure_artifact("build/fstools", "fstools::build") }}
    build/fstools pkg init-meta {{args}}

# Clean compiled user-space packages
clean:
    @echo "=== [Root Coordinator] Purging compiled user-space packages ==="
    sudo rm -rf build/packages build/meta/packages-info.toml
