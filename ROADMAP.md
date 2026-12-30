# Freeside OS — Public Launch Roadmap (Dec 2026 – Jan 2027)

**Target Window:** Dec 12 – Jan 3 (3 weeks PTO, ~2–4 hrs/day ≈ 50–80 hrs)  
**Current Status (Dec 29):** Core OS, `straylight` 1.1.0, self-hosting SSD dev, docs, and `website/` landing page are built. **5 days remaining** to clear the two final launch blockers (public static package/ISO hosting + `straylight pkg create-sandbox`), add the quickstart to [docs/user-guide/index.md](docs/user-guide/index.md), and execute the staged launch.

**Launch Goal:** Ready to share Freeside publicly (internal `#linux` dry-run first, then HackerNews) with:
1. Self-hosting Freeside development running from an external SSD installation (bootable bare-metal and via KVM+QEMU).
2. Publicly hosted signed package repository + Live ISO, plus `straylight pkg create-sandbox` for zero-bootstrap developer onboarding.
3. Up-to-date, reviewed, and complete documentation (`docs/`).
4. Live public website at `https://freeside-os.github.io` showcasing Freeside's architecture and components.

---

## Key Architectural Decisions

* **Networking Stack (Launch):** `systemd-networkd` + `iwd` + `systemd-resolved` + `systemd-timesyncd`, configured interactively in Stage 1 via `freeside-install network` and carried over to the installed system. (`NetworkManager` deferred to the post-launch `desktop` profile.)
* **SSH:** `openssh` (10.6p2 in `system` group, `sshd` disabled by default; full `~/.ssh/config`, Ed25519, and `git` compatibility).
* **Installer & Hydration Flow:** Stage 1 handles network setup + config carryover, seals `@rootfs_gen0` read-only, mounts `/etc` overlay with `index=off`, and seeds Gen 0 `state.toml` (with branch/profile). On first login after `systemd-firstboot`, the user runs `straylight sync` to hydrate their target profile into a new `@rootfs_*` Btrfs generation.
* **Package Management & Distribution:** Socket-activated `straylightd` Varlink daemon (`/run/straylightd.sock`), Polkit + `SO_PEERCRED` auth, 3-way Merkle tree sync over HTTP(S), Btrfs `@rootfs_*` generation management (`gen list/diff/rollback/pin/prune`), package-db v2 ledger + `straylight restore`, `search`/`list`/`show` + 6h `straylight-check.timer`, WAL crash recovery (`straylight-recover.service`), `straylight-registry`, and Ed25519 attestation (`FLIP-0003`).
* **Public Hosting (Launch Shortcut):** Serve the signed static repo (`branches/*`, `trees/*`, `objects/tgz/*`) from a public-read GCS bucket matching the [FLIP-0004](docs/flips/FLIP-0004-gcp-registry-hosting.md) layout, and host `freeside-live.iso` (+ `.sha256`) on GitHub Releases or GCS. Defer the Cloud Run control plane + OpenTofu automation to post-launch.
* **Dev Tooling on SSD:** `packages/mise` (included in `dev` profile) + [.mise.toml](.mise.toml) manages `python`, `uv`, `just`, and `rust` (with `CC=clang/cc` for `uv sync` on musl).

---

## Pre-PTO Prep (Dec 5 – Dec 11) — Complete ✅

- [x] Verify base-system login fixes (`util-linux` login binary, `pambase` `/etc/pam.d/login`, `systemd` `-Dpam=enabled`).
- [x] Confirm clean Stage 1 install → LUKS unlock → boot → local shell login in QEMU.

---

## Milestone 1: Networking, Stage 1/2 & `straylight` 1.1.0 — Complete ✅ (Dec 12 – Dec 28)

- [x] Configure `systemd-networkd` + `systemd-resolved` + `systemd-timesyncd` + `iwd` (`freeside-units` + `freeside-install network`).
- [x] Package `openssh`, `freeside-installer`, `mise`, and upgrade kernel/modules/UKI to 7.4 + base/builder/system packages.
- [x] Wire Polkit `wheel` rule (`10-straylight.rules`), IPv4 wait-online, `linux-modules`, Grype SBOM `[security]` metadata.
- [x] Move network setup & config carryover into Stage 1, seal `@rootfs_gen0` RO, fix `/etc` overlay `index=off`, and seed Gen 0 `state.toml`.
- [x] Create [system/profiles.toml](system/profiles.toml) (`core` → `server` → `dev`).
- [x] Ship `straylight` 1.1.0 + `straylightd` Varlink daemon + `straylight-registry` (`sync`, `gen`, `restore`, `search`/`list`/`show`, `status --refresh`, 6h check timer, WAL recovery, multi-repo publishing, Ed25519 attestation).
- [x] Build `rig` unified workspace DAG CLI + MCP server (using `run0`) and roll out CI across all sub-repos.

---

## Milestone 2: Self-Hosting SSD & Public Launch Blockers (Dec 29 – Dec 30)

**Goal:** Clear the two remaining blockers so external users and developers can boot the Live ISO, sync packages, and build inside a sandbox without Stage 0 bootstrapping.

### Self-Hosting Verification
- [x] Dogfood Freeside dev workflow (`mise` + `uv sync` on musl, `rig` with `run0`, `straylight pkg build`, `git`).
- [ ] Final sanity check: bare-metal UEFI boot + live `straylight sync` / generation rollback against the public repo URL.

### Remaining Launch Blockers
- [ ] **Public static package & ISO hosting:** Publish the signed repository (`branches/*`, `trees/*`, `objects/tgz/*`) to a public-read GCS bucket (matching [FLIP-0004](docs/flips/FLIP-0004-gcp-registry-hosting.md) paths) and publish `freeside-live.iso` (+ `.sha256`) on GCS or GitHub Releases.
- [ ] **`straylight pkg create-sandbox`:** Implement downloading and SHA-256 verifying `base` + `builder` tarballs from the public repo for the pinned tree and assembling `build/sandbox-root.tgz` (eliminating Stage 0/1 bootstrapping for new contributors).
- [ ] Verify clean-slate `straylight pkg create-sandbox` + package build against the live public bucket.

---

## Milestone 3: Final Docs Polish, Website Verification & Launch (Dec 31 – Jan 3)

### Documentation & Website
- [x] Build and push `website/` landing page (`index.html`, S2 brand assets, characteristics, components, links to `/docs`).
- [x] Update specs, guides, `FLIP-0001`–`0005`, live FLIPs index, and GitHub Pages workflow ([docs/.github/workflows/pages.yml](docs/.github/workflows/pages.yml)).
- [x] Fix stale CLI flags in [installer/README.md](installer/README.md) (`plan` / `apply`).
- [ ] Update [docs/user-guide/index.md](docs/user-guide/index.md) with direct public ISO download + QEMU / SSD quickstart instructions.
- [ ] Final click-through of `https://freeside-os.github.io` and `https://freeside-os.github.io/docs` (links, Mermaid diagrams, search).

### Staged Launch
- [ ] **Jan 1–2:** Share in company internal `#linux` channel; fold real reader feedback into the landing page, README, and user guide.
- [ ] **Jan 3:** Publish Show HN post highlighting the self-hosting SSD story, immutable architecture, and honest "what works today vs. what's next."

---

## Deferred (Post-Launch)

* Full [FLIP-0004](docs/flips/FLIP-0004-gcp-registry-hosting.md) Cloud Run control plane (`--role public|admin`), Secret Manager, and OpenTofu automation.
* Automated [FLIP-0005](docs/flips/FLIP-0005-tree-pinned-sandbox-distribution.md) GitHub Actions sandbox publishing.
* Non-blocking `straylight` improvements, `diff` / `reset` / `versions`, and `casync` chunking.
* `NetworkManager` + `desktop` Wayland profile.
* [FLIP-0002](docs/flips/FLIP-0002-secure-boot-generation-rollback.md) UEFI Secure Boot signing and automated Wintermute curator/gating loop.
