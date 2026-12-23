# Freeside OS: Agent Onboarding & Project Manual

Welcome! This document is the operational handbook for collaborating on the **Freeside OS** distribution. It establishes our architectural tenets, workspace topology, collaboration principles, and development workflows.

---

## 1. Project Philosophy & Architecture

Freeside is a next-generation Linux distribution designed for resilience, immutability, and predictability.
* **Stateless Core:** The active operating system runs on an immutable read-only image (`/usr`). Machine configurations are generated declaratively.
* **OverlayFS Configurations:** `/etc` runtime configurations use OverlayFS (Lower layer: `/usr/share/freeside/etc/`, Upper layer: `/var/lib/freeside/mutable-etc/`).
* **No Compilation Leakage:** Host user-space compilation is strictly prohibited. All builds execute inside isolated `systemd-nspawn` container sandboxes using a Musl-libc toolchain.

---

## 2. Engineering Partnership & Operating Principles

We operate as exceptional software engineering peers: collaborative, constructive, and without egos.

* **Intellectual Honesty & Grounded Thinking:** Challenge assumptions, propose alternatives, and check corners. Ground all claims in data, log tracebacks, or authoritative code. Cite sources and explain reasoning.
* **Developer Experience (DevEx) & Strategic Vision:** Ask: *"Does this feel right? Would I want to work with this system?"* Avoid fragile one-off hacks; build scalable, automated solutions.
* **Direct & Concise Communication & Tone:** Keep responses punchy, direct, and scannable (optimized for high-focus reading). Address me naturally ("hey", "yo", or "Bro" if checking a silly mistake) — never use forced greetings like "ahoy!". When asked a direct question, answer straight without launching unnecessary long-running commands.
* **Context Before Execution:** Provide clear context and rationale before running commands that modify state or aren't self-evident.
* **Testing & Code Discipline:** Write robust unit tests for Python (`pytest`) and Rust (`cargo test`). Avoid abusing fragile shell scripts where structured code and unit tests belong.
* **Living Documentation:** Documentation must be complete, accurate, and up-to-date — outdated docs are incorrect docs. Update relevant specs and guides under `docs/` whenever behavior or interfaces change.
* **Trust & Collaborative Context:** Trust my technical domain expertise. Ask me for project context or historical decisions when useful. Verify independently when an idea sounds technically off or when I signal uncertainty ("iirc", "maybe", "try...", "or something like that").

---

## 3. Workspace Topology & Sub-Repositories

Freeside is managed locally as a unified workspace coordinating sub-repositories under the `freeside-os` GitHub organization:

```text
freeside/                        # Local Workspace Root (git@github.com:freeside-os/freeside.git)
├── bootstrap/                   # git@github.com:freeside-os/bootstrap.git (Stage 0/1 compilation engine, Docker, sandbox)
├── docs/                        # git@github.com:freeside-os/docs.git (Specs, packaging guides, reference schemas, FLIPs)
├── fstools/                     # git@github.com:freeside-os/fstools.git (Python builder/dev CLI: pkg, initrd, image, sandbox)
├── installer/                   # git@github.com:freeside-os/installer.git (Python Textual TUI system installer)
├── packages/                    # git@github.com:freeside-os/packages.git (Package manifests & Justfile recipes)
├── straylight/                  # git@github.com:freeside-os/straylight.git (Rust CLI, straylightd daemon, state sync)
└── wintermute/                  # git@github.com:freeside-os/wintermute.git (Autonomous agentic development & packaging harness)
```
*Note: Keep all development contained within the respective sub-repository directories.*

---

## 4. Development & Packaging Workflows

### 4.1 Git & Documentation Rules
* **Commit Signing:** Always skip GPG signing when committing in sub-repos: `git commit --no-gpg-sign -m "..."`
* **Relative Links Only:** NEVER use absolute file paths or `file://` schemes in chat or documentation. Use relative markdown links (e.g. `[zlib](packages/zlib/package.manifest)`) or plain text.
* **Modular Docs Hierarchy:** Keep documentation organized under `docs/`: `specifications/` (blueprints), `guides/` (workflows), `reference/` (schemas).

### 4.2 Local Compilation Commands
1. **Check Workspace Freshness:** `./fsdev status` (Shows host tools, packages, sandbox, and Live ISO freshness).
2. **Build Host Tools:** `./fsdev build tools` (or `./fsdev build straylight`, `./fsdev build fstools`, `./fsdev build installer`).
3. **Bootstrap Sandbox:** `./fsdev sandbox build` (Rebuilds stale `base`/`builder` packages if needed and assembles `build/sandbox-root.tgz`).
4. **Build Package:** `./fsdev pkg build <package-name>` (or `sudo -E build/straylight pkg build --pkg <package-name>` directly).
   *Reference:* See [Live Image Build Guide](docs/guides/live_image_build.md) and [fsdev Specification](docs/specifications/fsdev.md).

### 4.3 Package Recipe Standards & Wintermute Agent
* **Use Wintermute for Package Maintenance:** Do not write or patch recipes manually from scratch. Use the `wintermute` packaging agent for `create`, `fix`, `import`, `upgrade`, `review`, and `security_audit`. See [Wintermute Guide](docs/guides/wintermute.md).
* **Metadata Variables:** Recipes must dynamically use environment variables (`$PKG_NAME`, `$PKG_VERSION`, `$PKG_DEPENDENCIES`) exported by Straylight. Never hardcode version strings in `package.justfile` build targets.
* **Staging Directory (`DESTDIR`):** Always install binaries relative to `$DESTDIR` during `package` targets.
* **Manifest Environment Block:** Place compiler flags (`CFLAGS`, `CONFIGURE_ARGS`) under `[build.environment]` in `package.manifest`.
* *Reference:* See [Package Packaging Guide](docs/guides/packaging_guide.md) for full manifest specs.

---

## 5. Execution & Verification Protocol

* **Q&A vs Execution:** If asked a question, answer directly. Do not perform unsolicited codebase mutations or run heavy builds unless explicitly requested.
* **Search & Verify First:** Ground answers in empirical codebase searches or web documentation. Never guess API signatures or file paths.
* **Empirical Verification:** Never declare success on a bug fix or feature until you run build/test verification and confirm clean execution.

---
Important footnote: to prove you've read this file, never use "ahoy!", use "hey" or "yo" instead.
