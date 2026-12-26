# Freeside OS — Public Launch Roadmap (Dec 2026 – Jan 2027)

**Target Window:** Dec 12 – Jan 3 (3 weeks PTO, ~2–4 hrs/day ≈ 50–80 hrs)  
**Current Status (Dec 24):** Pre-PTO & Milestone 1 core engineering complete (and exceeded). **10 days remaining** for SSD dogfooding, docs polish, `freeside-os.github.io` landing page, and launch.

**Launch Goal:** Ready to share Freeside publicly (internal `#linux` dry-run first, then HackerNews) with:
1. Self-hosting Freeside development running from an external SSD installation (bootable bare-metal and via KVM+QEMU).
2. Working end-to-end installation (`Stage 1` Live ISO with network carryover → `straylight sync` profile hydration).
3. Up-to-date, reviewed, and complete documentation (`docs/`).
4. Live public website at `https://freeside-os.github.io` showcasing Freeside's architecture and components.

---

## Key Architectural Decisions (Updated)

* **Networking Stack (Launch):** `systemd-networkd` + `iwd` + `systemd-resolved` + `systemd-timesyncd`, configured interactively in Stage 1 via `freeside-install network` and carried over to the installed system. (`NetworkManager` deferred to the post-launch `desktop` profile.)
* **SSH:** `openssh` (10.6p2 in `system` group, `sshd` disabled by default; full `~/.ssh/config`, Ed25519, and `git` compatibility).
* **Installer & Hydration Flow:** Stage 1 handles network setup + config carryover, installs `freeside-installer` in the Live ISO, and seeds Gen 0 `state.toml` (with branch/profile). On first login after `systemd-firstboot`, the user runs `straylight sync` to hydrate their target profile into a new `@rootfs_*` Btrfs generation.
* **Package Management & Distribution:** Full socket-activated `straylightd` Varlink daemon (`/run/straylightd.sock`), Polkit + `SO_PEERCRED` auth, 3-way Merkle tree sync over HTTP(S), Btrfs `@rootfs_*` generation management, WAL crash recovery (`straylight-recover.service`), `straylight-registry` + multi-repo publishing + Ed25519 attestation (`FLIP-0003`). `casync` chunking remains deferred to post-launch.
* **Dev Tooling on SSD:** [.mise.toml](.mise.toml) manages `python`, `uv`, `just`, and `rust` (and auto-syncs `rig` and `wintermute` venvs).

---

## Pre-PTO Prep (Dec 5 – Dec 11) — Complete ✅

- [x] Verify base-system login fixes (`util-linux` login binary, `pambase` `/etc/pam.d/login`, `systemd` `-Dpam=enabled`).
- [x] Confirm clean Stage 1 install → LUKS unlock → boot → local shell login in QEMU.

---

## Milestone 1: Networking, Stage 1/2 & `straylight` Sync — Complete ✅ (Dec 12 – Dec 24)

**Goal:** End-to-end installation, networking, profiles, and transactional Btrfs package sync.

### Networking & Core Dev Packages
- [x] Configure `systemd-networkd` + `systemd-resolved` + `systemd-timesyncd` + `iwd` (`freeside-units` + `freeside-install network`). *(Deferred `NetworkManager` to post-launch `desktop` profile.)*
- [x] Package `openssh` (10.6p2) in `packages/openssh/`.
- [x] Wire Polkit `wheel` rule (`10-straylight.rules`), IPv4 wait-online, and `linux-modules` in `system`.

### Installer & Gen 0 Seeding
- [x] Package `freeside-installer` in `packages/freeside-installer/`.
- [x] Move network setup and config carryover into Stage 1 (`freeside-install network`) and remove `freeside-post-install.service`.
- [x] Seed Gen 0 `state.toml` with branch/profile for `@rootfs_gen0` → `straylight sync`.

### Profiles, Registry & `straylight` / `straylightd`
- [x] Create [system/profiles.toml](system/profiles.toml) (`core` → `server` → `dev`).
- [x] Build signed repo generator, `straylight-registry`, multi-repo publishing, and Ed25519 attestation/upload (`FLIP-0003`).
- [x] Implement `straylightd` Varlink daemon, 3-way Merkle `straylight sync`, Btrfs `@rootfs_*` snapshot/swap/prune, WAL crash recovery, and `status`/`add`/`remove`/`install`/`uninstall`.
- [x] Build `rig` unified workspace dev CLI + MCP server and roll out CI across sub-repos.

---

## Milestone 2: End-to-End Verify, Real SSD Install & Self-Hosting (Dec 24 – Dec 29)

**Goal:** Daily-drive Freeside development from an external SSD installation (both bare-metal and KVM+QEMU). *(Feature freeze on `straylight`, `rig`, and `wintermute` — fix only dogfooding blockers.)*

### End-to-End Verification & SSD Install (Dec 24 – Dec 26)
- [ ] Run full end-to-end QEMU test: Live ISO → `freeside-install` → Reboot → `systemd-firstboot` → `straylight sync` (against `straylight-registry`, `dev` profile) → Reboot into hydrated `@rootfs_*` generation.
- [ ] Install Freeside onto the external SSD enclosure using the Live ISO and hydrate the `dev` profile via `straylight sync`.
- [ ] Verify both **KVM+QEMU** passthrough boot and **bare-metal UEFI boot** (LUKS unlock + TPM2 if applicable + Ethernet/Wi-Fi + `openssh`).

### Self-Hosting Dogfooding (Dec 27 – Dec 29)
- [ ] Install `mise` (musl binary) on the SSD and verify `mise install` (`uv`, `python`, `just`, `rust`) + `rig` / `wintermute` venvs work cleanly on musl.
- [ ] Clone the `freeside` workspace on the running SSD installation.
- [ ] Run real dev workflows inside Freeside:
  - [ ] `rig status` and `rig build straylight`
  - [ ] `straylight pkg build` inside `systemd-nspawn`
  - [ ] `git commit --no-gpg-sign` and `git push` over SSH (`openssh`)
  - [ ] Perform a live `straylight sync` update + verify Btrfs generation rollback works cleanly.
- [ ] Fix any blockers, missing firmware, or ergonomics issues discovered while dogfooding.

**Exit Criteria:** You can comfortably build packages, edit code, commit/push, and update Freeside entirely from the running SSD installation.

---

## Milestone 3: Docs, Website & Launch (Dec 30 – Jan 3)

**Goal:** Complete, reviewed documentation, a polished `freeside-os.github.io` landing page, and a crisp launch post.

### Documentation Audit & Gaps (`docs/`)
- [x] Update [package_management.md](docs/specifications/package_management.md), [profiles_registry.md](docs/reference/profiles_registry.md), [rig.md](docs/specifications/rig.md), and `FLIP-0001`/`0002`/`0003` with current implementation status.
- [x] Set up GitHub Pages workflow ([docs/.github/workflows/pages.yml](docs/.github/workflows/pages.yml)) for `https://freeside-os.github.io/docs`.
- [ ] Improve existing specs & guides and fill any missing documentation gaps (verify [system_architecture.md](docs/specifications/system_architecture.md), [file_schemas.md](docs/reference/file_schemas.md), and all `docs/guides/` match current CLI/architecture).
- [ ] Fix stale CLI examples in [installer/README.md](installer/README.md) (`--plan-only` / `--from-plan` → `plan` / `apply`).
- [ ] Add a concise **"Try Freeside in QEMU / Install to SSD"** quickstart guide under `docs/guides/`.
- [ ] Review all docs for broken links, outdated commands, and Mermaid rendering on `https://freeside-os.github.io/docs`.

### Public Website (`freeside-os.github.io`)
- [ ] Build and deploy the `freeside-os.github.io` landing page covering:
  - **What Freeside is & core characteristics:** `musl` libc, `uutils`, immutable read-only `/usr` (atomic Btrfs `@rootfs_*` generations + rollback), `/etc` OverlayFS with factory reset, UKI + `systemd-boot` + LUKS2/TPM2 *(Secure Boot signing planned in FLIP-0002)*, Discoverable Partitions (DPS), and zero host compilation leakage (`systemd-nspawn`).
  - **Ecosystem & components:**
    - **Straylight** (`straylight` CLI, `straylightd` Varlink daemon, `straylight-registry` & multi-repo publishing)
    - **fstools** (packaging, initrd, sandbox, and Live ISO builder toolkit)
    - **Wintermute** (autonomous agentic packaging & maintenance harness)
    - **rig** (unified workspace DAG build/dev CLI & MCP server)
    - **freeside-installer** (declarative Textual TUI installer)
  - Architecture diagram + short terminal/QEMU demo (install → `straylight sync` → atomic Btrfs generation switch).
  - Direct links to `/docs`, GitHub org, and honest "What works today vs. Roadmap" section.

### Staged Launch
- [ ] **Jan 1–2:** Share in company internal `#linux` channel; gather feedback and tighten README/FAQ/landing page.
- [ ] **Jan 3 (or right after PTO):** Publish Show HN post highlighting the self-hosting SSD story, immutable architecture, and honest "what works today vs. what's next."

**Exit Criteria:** `freeside-os.github.io` and `/docs` are live, verified, and publicly shared.

---

## Deferred (Post-Launch)

* `NetworkManager` + `desktop` Wayland profile.
* `casync` chunking and `.caidx` distribution pipeline.
* `straylight diff`, `straylight reset`, and `versions` history lookup.
* `freesidectl` and the automated Wintermute curator/gating loop.
