# Freeside OS — Public Launch Roadmap (Dec 2026 – Jan 2027)

**Target Window:** Dec 12 – Jan 3 (3 weeks PTO, ~2–4 hrs/day ≈ 50–80 hrs)  
**Launch Goal:** Ready to share Freeside publicly (internal `#linux` dry-run first, then HackerNews) with:
1. Self-hosting Freeside development running from an external SSD installation (bootable bare-metal and via KVM+QEMU).
2. Working end-to-end two-stage installation (`Stage 1` Live ISO → `Stage 2` `straylight sync` hydration).
3. Up-to-date, reviewed, and complete documentation (`docs/`).
4. Live public website at `https://freeside-os.github.io`.

---

## Key Architectural Decisions

* **Networking Stack:** `NetworkManager` (`wifi.backend=iwd`) + `iwd` + `systemd-resolved` + `systemd-timesyncd` (aligned with the Arch Wiki NetworkManager setup for future Desktop integration). Keep `systemd-networkd` disabled (or scoped strictly to virtual/container links) to avoid DHCP/routing conflicts on physical NICs.
* **SSH:** `openssh` (minimal extra deps on top of `openssl` + `zlib` in `base`, full `~/.ssh/config`, Ed25519, and `git` compatibility).
* **Stage 2 Installer Lifecycle (`freeside-post-install.service`):**
  * Package `freeside-installer` in the `live-image` package group.
  * Bundle `freeside-post-install.service` enabled via `/usr/lib/systemd/system/multi-user.target.wants/freeside-post-install.service` (not `/etc/systemd/system/`).
  * Stage 1 installs `freeside-installer` onto the newly provisioned target root.
  * Stage 2 runs `freeside-install post-install` → `straylight sync --profile <profile>`. Because `freeside-installer` is not part of the target profile, `straylight sync` omits it from the next `@usr_<hash>` generation—cleanly removing both the package and unit symlink on reboot with zero leftover state in `/var/lib/freeside/mutable-etc` (no `systemctl disable` needed).
* **Package Distribution MVP:** Serve `channel.toml`, `trees/<tree_hash>.toml`, and compiled `.tar.gz` packages (+ SHA256 verification) over HTTP(S), running `straylight sync` directly as root. Defer `casync` chunking and the socket-activated `straylightd` daemon until post-launch unless ahead of schedule.

---

## Pre-PTO Prep (Dec 5 – Dec 11) — Complete ✅

**Goal:** Clean, verified base-system boot into a working login shell before PTO starts.

- [x] Verify base-system login fixes (`util-linux` login binary, `pambase` `/etc/pam.d/login`, `systemd` `-Dpam=enabled`).
- [x] Confirm clean Stage 1 install → LUKS unlock → boot → local shell login in QEMU.

---

## Milestone 1: Networking, Stage 2 & `straylight sync` MVP (Week 1: Dec 12 – Dec 18, ~18–24 hrs)

**Goal:** Full Stage 1 → Stage 2 → atomic Btrfs generation swap working end-to-end in QEMU.

### Networking & Core Dev Packages
- [ ] Package `NetworkManager` (via `wintermute`) configured with `wifi.backend=iwd` + `systemd-resolved`, and enable `systemd-timesyncd`. *(Time-box: if NM hits musl snags, fall back temporarily to `systemd-networkd` + `iwd` to keep momentum and revisit NM once `sync` works.)*
- [ ] Package `openssh` (via `wintermute`).
- [ ] Check remaining self-hosting tools (`uv` / Python venv tooling, `run0` vs `sudo` for `straylight build`).

### `freeside-installer` Package & Stage 2 Wiring
- [ ] Create `packages/freeside-installer/` in the `live-image` group, shipping `freeside-install` and `freeside-post-install.service` (enabled in `/usr/lib/systemd/system/multi-user.target.wants/`).
- [ ] Update [installer/src/freeside_installer/services/hydration.py](installer/src/freeside_installer/services/hydration.py) and [installer/src/freeside_installer/usecases/hydrate.py](installer/src/freeside_installer/usecases/hydrate.py) to remove the `systemctl disable` step (unit is removed by `straylight sync`).
- [ ] Update Stage 1 ([bootstrap.py](installer/src/freeside_installer/usecases/bootstrap.py)) to install `freeside-installer` onto the target root and seed initial `/etc/freeside/packages.toml` + `/etc/freeside/tree.toml`.

### Profiles, Minimal Repo Generator & `straylight sync`
- [ ] Create `system/profiles.toml` with inheritance: `core` → `server` → `dev` (where `dev` includes `builder` + `server` + `openssh`).
- [ ] Build a lightweight release metadata generator (in `fstools` or `straylight`) that emits `channel.toml` and `trees/<tree_hash>.toml` referencing `.tar.gz` artifacts + SHA256 hashes, served over HTTP (local dev server or bucket).
- [ ] Implement `straylight sync [--profile <name>]` in `straylight`:
  1. Fetch `trees/<tree_hash>.toml` and compute package delta against `/etc/freeside/tree.toml`.
  2. CoW-snapshot active `/usr` → `/usr.next` and set `ro = false`.
  3. Download missing/updated `.tar.gz` packages and apply them via the differential copy + hook engine in [straylight/src/install.rs](straylight/src/install.rs); remove files belonging to dropped packages (e.g. `freeside-installer`).
  4. Align `/usr.next/share/freeside/etc`.
  5. Write read-only (`0444`) `/var/lib/freeside/mutable-etc/freeside/tree.toml`.
  6. Set `/usr.next` `ro = true`, rename to `@usr_<tree_hash>`, run `btrfs subvolume set-default`, and update UKI if kernel changed.
  7. Clean up `/usr.next` on any error without mutating the default subvolume.
- [ ] End-to-end QEMU test: Live ISO → Stage 1 → Reboot → `systemd-firstboot` → `freeside-post-install.service` → `straylight sync --profile dev` → Reboot → verify `freeside-post-install.service` is gone and new generation is active.

**Exit Criteria:** A fresh QEMU install automatically hydrates into the `dev` profile via `straylight sync` and boots cleanly into the new Btrfs generation.

---

## Milestone 2: Real SSD Install & Self-Hosting Dogfooding (Week 2: Dec 19 – Dec 25, ~18–24 hrs)

**Goal:** Daily-drive Freeside development from an external SSD installation (both bare-metal and KVM+QEMU).

- [ ] Install Freeside onto the external SSD enclosure using the Live ISO (Stage 1) and hydrate the `dev` profile via Stage 2.
- [ ] Verify bare-metal UEFI boot (LUKS unlock + TPM2 if applicable + NetworkManager/Wi-Fi + SSH) and KVM+QEMU passthrough boot of the same SSD.
- [ ] Clone the `freeside` workspace on the running SSD installation.
- [ ] Run real dev workflows inside Freeside:
  - [ ] `just straylight::build`
  - [ ] `straylight build --pkg <package>` inside `systemd-nspawn`
  - [ ] `git commit --no-gpg-sign` and `git push` over SSH (`openssh`)
  - [ ] Perform a live `straylight sync` update + verify Btrfs generation rollback works cleanly.
- [ ] Fix rough edges, missing runtime deps, and ergonomics bugs discovered while dogfooding.

**Exit Criteria:** You can comfortably build packages, edit code, commit/push, and update Freeside entirely from the running SSD installation.

---

## Milestone 3: Docs, Website & Launch (Week 3: Dec 26 – Jan 3, ~16–24 hrs)

**Goal:** Accurate, complete documentation, live `freeside-os.github.io`, and a crisp launch post.

### Documentation Audit (`docs/`)
- [ ] Update [package_management.md](docs/specifications/package_management.md), [system_architecture.md](docs/specifications/system_architecture.md), and [profiles_registry.md](docs/reference/profiles_registry.md) so every spec clearly reflects what is implemented vs. roadmap.
- [ ] Update [installer/README.md](installer/README.md) (`--finish-install` → `post-install`, `freeside-hydrate.service` → `freeside-post-install.service`, fix broken spec link).
- [ ] Add a concise "Try Freeside in QEMU / Install to SSD" quickstart guide under `docs/guides/`.
- [ ] Review all docs for broken links, outdated commands, or stale schemas.

### Website (`freeside-os.github.io`)
- [ ] Publish `docs/` to `https://freeside-os.github.io/docs` via GitHub Pages (already configured with Jekyll `just-the-docs` and the `wintermute` theme in [docs/_config.yml](docs/_config.yml)).
- [ ] Verify Mermaid diagrams, search, and navigation render cleanly on GitHub Pages.
- [ ] Build a focused landing page in the `freeside-os.github.io` repo:
  - 30-second pitch & architectural highlights (`musl` + `uutils` + `systemd`/UKI + Btrfs/OverlayFS + `straylight` + `wintermute`).
  - Architecture diagram + short terminal/QEMU demo (install → Stage 2 hydration → atomic Btrfs update).
  - Direct links to `/docs`, GitHub org, and current status.

### Staged Launch
- [ ] **Jan 1–2:** Share in company internal `#linux` channel; gather feedback and tighten README/FAQ/landing page.
- [ ] **Jan 3 (or right after PTO):** Publish Show HN post highlighting the self-hosting SSD story, immutable architecture, and honest "what works today vs. what's next."

**Exit Criteria:** `freeside-os.github.io` and `/docs` are live, verified, and publicly shared.

---

## Deferred (Post-Launch / Stretch Goals)

Keep these out of the 3-week critical path unless Milestone 1 & 2 finish early:
* `straylightd` socket-activated daemon (`/run/straylightd.sock` + `SO_PEERCRED`).
* `casync` chunking and `.caidx` distribution pipeline.
* `desktop` Wayland profile.
* `straylight add`, `straylight diff`, and `straylight reset` commands.
