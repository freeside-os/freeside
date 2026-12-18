# Straylight Security, `unsafe` & Architecture Audit Report

**Date:** 2026-12-17  
**Scope:** `straylight` (`src/`, `systemd/`, `polkit/`, `varlink/`, `justfile`, `.github/workflows/ci.yml`) and cross-repository integration points (`docs/`, `fstools/`, `installer/`, `packages/straylight/`).  
**Status:** Audit complete; Architectural Decisions **#1–#5** aligned and ready for implementation.

---

## Executive Summary

A two-pass security, soundness, and systems-engineering audit of `straylight` and `straylightd` identified **28 distinct findings** across five categories:
1. **Rust `unsafe` & FFI Soundness** (19 `unsafe` blocks, including an `OwnedFd` I/O-safety violation and `FD_CLOEXEC` socket leak on systemd socket activation, unnecessary `libc::lchown` stripping `setuid` bits, and manual `extern "C"` declarations).
2. **Polkit & Privilege-Boundary Security** (deprecated `unix-process` `/proc/<pid>/stat` TOCTOU/PID-reuse race, single-threaded `0666` socket freeze & unbounded-allocation root OOM DoS, double password prompts, and overloaded Polkit actions).
3. **Filesystem, Btrfs & Generation State Bugs** (`parse_root_mountinfo` reading the wrong kernel column and always returning `@rootfs_gen0`, package upgrades leaking retired files permanently in `/usr`, crash-recovery deleting newly committed UKIs, pre-reboot re-sync duplicating generations, and `SIGTERM` bypassing `BtrfsPoolGuard` unmount).
4. **Supply-Chain, Archive Extraction & Sandbox Isolation** (unsigned repo manifests, unconfined root `meta/hooks/*` execution, tarball `..`/symlink traversal and unverified payload extraction, `0644` `flock(2)` local starvation DoS, world-traversable `subvolid=5` mounts exposing historical setuid binaries, `/boot` ESP exhaustion, and read-write `systemd-nspawn` bind mounts / host glibc leakage).
5. **Protocol, Dependency & CI Hygiene** (ephemeral `BufReader` frame loss in `VarlinkClient`, string-prefix error dispatch bugs, compile-time TLS roots, version drift, single-threaded test temp dirs, and unpinned CI actions).

Roughly **70%** of findings are localized tactical fixes; the remaining **30%** map to **5 architectural decisions** documented in [Part II](#part-ii-locked-in-architectural-decisions) (including [FLIP-0002](docs/flips/FLIP-0002-secure-boot-generation-rollback.md)).

---

## Master Findings & Priority Matrix

| ID | Sev | Category | Finding Summary | Location | Resolution Path |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **F-01** | **P0** | `unsafe` / I/O Safety | `UnixListener::from_raw_fd(3)` skips `LISTEN_PID` & socket check, omits `FD_CLOEXEC` (leaking FD 3 to children), and spins on `POLLNVAL` | [straylightd.rs](straylight/src/bin/straylightd.rs#L13-L20), [straylightd.rs](straylight/src/bin/straylightd.rs#L345-L362) | Tactical (`listenfd` / `FD_CLOEXEC`) |
| **F-02** | **P0** | Polkit Auth | Deprecated `unix-process` `/proc/<pid>/stat` read at request time (PID-reuse TOCTOU, silent `start-time = 0` fallback, `pid == 0` accepted) | [polkit.rs](straylight/src/polkit.rs#L15-L93), [straylightd.rs](straylight/src/bin/straylightd.rs#L45-L62) | Arch #1 (`SO_PEERPIDFD` + `pidfd`) |
| **F-03** | **P0** | Archive Security | Tarball extraction lacks `..` & parent-symlink escape checks, extracts unlisted files, and skips SHA-256 verification of extracted bytes | [install.rs](straylight/src/install.rs#L485-L492), [install.rs](straylight/src/install.rs#L661-L859) | Tactical |
| **F-04** | **P0** | Supply Chain | Unsigned `channel.toml` / `trees/<hash>.toml` (over HTTP/HTTPS) + unconfined host-root `meta/hooks/*` execution | [repo.rs](straylight/src/repo.rs#L30-L133), [install.rs](straylight/src/install.rs#L915-L973) | Arch #3 (Ed25519 + Triggers) |
| **F-05** | **P0** | Btrfs Logic | `parse_root_mountinfo` parses Field 6 (VFS flags) instead of Field 4 / Field 11 — always falls back to `"@rootfs_gen0"`, breaking `prune` & `sync` on gen >= 1 | [btrfs.rs](straylight/src/btrfs.rs#L19-L38), [btrfs.rs](straylight/src/btrfs.rs#L178-L184) | Tactical |
| **F-06** | **P0** | Upgrade Logic | Package updates overwrite `<pkg>.files` without removing retired files from the previous version, leaving permanent untracked orphans in `/usr` | [sync.rs](straylight/src/sync.rs#L607-L632), [install.rs](straylight/src/install.rs#L903-L912) | Tactical |
| **F-07** | **P1** | Daemon DoS / OOM | `SocketMode=0666` + single-threaded blocking `handle_client` (no timeout) + unbounded `read_until(0)` enables trivial local freeze & root OOM | [straylightd.socket](straylight/systemd/straylightd.socket#L7), [straylightd.rs](straylight/src/bin/straylightd.rs#L344-L367), [varlink.rs](straylight/src/varlink.rs#L91-L110) | Arch #1 (Bounded threads + caps) |
| **F-08** | **P1** | Local Lock DoS | `/run/straylight-sync.lock` created `0644` in `/run`; Linux allows `flock(LOCK_EX)` on `O_RDONLY` FDs, letting any unprivileged user starve root | [sync.rs](straylight/src/sync.rs#L38), [sync.rs](straylight/src/sync.rs#L142-L159) | Arch #1 / Tactical (`0700` `/run/straylight`) |
| **F-09** | **P1** | Privilege Escalation | `/run/straylight/pool` mounted `0755` in host namespace without `nosuid,nodev`, exposing old rollback snapshots' vulnerable setuid binaries | [btrfs.rs](straylight/src/btrfs.rs#L5), [btrfs.rs](straylight/src/btrfs.rs#L86-L95), [btrfs.rs](straylight/src/btrfs.rs#L163-L171) | Tactical (`nosuid,nodev` + `0700` + `PrivateMounts=yes`) |
| **F-10** | **P1** | Boot / Recovery | `recover_interrupted` deletes newly committed UKI if run pre-reboot; generic out-of-band UKIs don't bind `subvol=`; `prune` leaks `/boot` UKIs forever | [sync.rs](straylight/src/sync.rs#L309-L382), [sync.rs](straylight/src/sync.rs#L579-L690) | Arch #2 ([FLIP-0002](docs/flips/FLIP-0002-secure-boot-generation-rollback.md)) |
| **F-11** | **P1** | Boot Ordering | `straylight-recover.service` runs IPC client `straylight prune` at `Before=sysinit.target` before `straylightd.socket`/`polkit` exist; `straylightd.service` blocks on `network-online.target` | [straylight-recover.service](straylight/systemd/straylight-recover.service), [straylightd.service](straylight/systemd/straylightd.service#L4) | Arch #4 (Offline daemon + direct `--recover`) |
| **F-12** | **P1** | `unsafe` / Metadata | Unnecessary `unsafe { libc::lchown }` corrupts non-UTF-8 paths, ignores `EPERM` even as root, and runs *after* `chmod` (stripping `S_ISUID`/`S_ISGID`) | [install.rs](straylight/src/install.rs#L368-L395) | Tactical (`std::os::unix::fs::lchown` before `chmod`) |
| **F-13** | **P1** | Build Sandbox | `pkg build` mounts recipes & entire `builder_root` (`fstools`, `sandbox-root.tgz`, `sandbox/`) read-write, leaks `sudo -E` env, and copies host glibc `libgcc_s.so.1` / `lib/libc.so` | [build.rs](straylight/src/build.rs#L170-L236), [build.rs](straylight/src/build.rs#L293-L338), [lib/libc.so](straylight/lib/libc.so), [justfile](straylight/justfile#L8) | Arch #5B |
| **F-14** | **P2** | Polkit UX & Policy | `install`/`uninstall` prompts password twice (no `imply`); `Prune` reuses `sync` action (`keep=0` wipes rollbacks); `sync -n` mutates disk & requires auth; `details` empty; no `cancellation_id` | [org.freeside.straylight.policy](straylight/polkit/org.freeside.straylight.policy), [straylightd.rs](straylight/src/bin/straylightd.rs#L237-L318), [sync.rs](straylight/src/sync.rs#L389-L390) | Tactical + Arch #1 |
| **F-15** | **P2** | Local Overrides | `[packages.local]` written by `pkg install` is ignored/wiped by `SyncEngine::sync`; `pkg install` falls back to world-writable `/tmp/straylight_staging_root` | [install.rs](straylight/src/install.rs#L178-L182), [install.rs](straylight/src/install.rs#L1128-L1153), [sync.rs](straylight/src/sync.rs#L476-L511) | Arch #5A |
| **F-16** | **P2** | Decompression / Disk | Unbounded gzip `read_to_end` on tar metadata/hooks, unbounded `download_verified` stream, and missing `/boot` free-space check | [install.rs](straylight/src/install.rs#L585-L604), [repo.rs](straylight/src/repo.rs#L90-L112), [sync.rs](straylight/src/sync.rs#L548) | Arch #2 + Arch #3 (`size: u64` caps) |
| **F-17** | **P2** | Tarball TOCTOU & Edge Cases | Triple-open TOCTOU on external `tarball_path`; `remove_dir_all` clobbers shared dirs on symlink replacement; `EISDIR` on dir-to-file; `\n` injection in `<pkg>.files`; special entries ignored; unvalidated `pkg_name`/`tree` | [install.rs](straylight/src/install.rs#L676-L912), [install.rs](straylight/src/install.rs#L1219-L1282), [sync.rs](straylight/src/sync.rs#L275-L300) | Tactical |
| **F-18** | **P2** | Crash Consistency | Predictable `.{name}.straylight_tmp` without `O_EXCL` and `.flush()` without `.sync_all()` (`fsync`) before `fs::rename`; unlocked `packages.toml` RMW in `pkg install` | [install.rs](straylight/src/install.rs#L504-L533), [install.rs](straylight/src/install.rs#L1159-L1173), [schema.rs](straylight/src/schema.rs#L133-L166) | Tactical (`tempfile` + `sync_all()`) |
| **F-19** | **P2** | Signal Lifecycle | `straylightd` lacks `SIGTERM`/`SIGINT` handlers; kernel termination skips `BtrfsPoolGuard::drop`, leaving `/run/straylight/pool` mounted | [btrfs.rs](straylight/src/btrfs.rs#L163-L171), [straylightd.rs](straylight/src/bin/straylightd.rs#L332-L368) | Tactical |
| **F-20** | **P2** | Varlink Protocol | `VarlinkClient` creates/drops ephemeral `BufReader` per call (discarding buffered bytes across frames); server ignores `"oneway": true`; `Hello` allows journal newline log injection | [varlink.rs](straylight/src/varlink.rs#L14-L20), [varlink.rs](straylight/src/varlink.rs#L154), [straylightd.rs](straylight/src/bin/straylightd.rs#L132-L145) | Tactical |
| **F-21** | **P2** | State & Drift Reporting | Pre-reboot `status`/`sync` reads live `/usr/lib/freeside/tree.toml` instead of staged default generation; `status()` misses drift after `straylight remove` | [sync.rs](straylight/src/sync.rs#L34), [sync.rs](straylight/src/sync.rs#L237-L273) | Tactical + Arch #2 |
| **F-22** | **P3** | FFI & Code Hygiene | Manual `unsafe extern "C" { fn geteuid() -> u32; }`, `mem::zeroed()` + ignored `statvfs` error, `Result<T, String>` prefix bugs, daemon `println!`, `webpki-roots` vs OS certs, `0.1.0` vs `1.0.0` drift, PID-only test dirs, unpinned CI actions | [build.rs](straylight/src/build.rs#L5-L11), [sync.rs](straylight/src/sync.rs#L187-L212), [Cargo.toml](straylight/Cargo.toml), [ci.yml](straylight/.github/workflows/ci.yml) | Tactical |

---

## Part I: Detailed Technical Audit Findings

### 1. Rust `unsafe` Soundness & FFI Misuse

All 19 `unsafe` blocks (9 production, 10 test) lack `// SAFETY:` comments and `#![deny(unsafe_op_in_unsafe_fn)]`. Notably, `listenfd` (`1.0.2`), `rustix` (`1.1.4`), and `tempfile` (`3.27.0`) are **already compiled transitively in [Cargo.lock](straylight/Cargo.lock)**, so nearly every manual `unsafe` block can be eliminated with zero added dependency weight.

1. **Unvalidated `UnixListener::from_raw_fd(3)` & FD Leak ([straylightd.rs](straylight/src/bin/straylightd.rs#L13-L20), [straylightd.rs](straylight/src/bin/straylightd.rs#L345-L362)):**
   * `FromRawFd::from_raw_fd(3)` requires exclusive ownership of an open Unix socket FD. `obtain_listener()` checks `LISTEN_FDS >= 1` without checking `LISTEN_PID == std::process::id()` or validating FD `3` via `fstat`/`SO_ACCEPTCONN`. If `LISTEN_FDS` leaks into a process where FD `3` is closed, later `File::open` or `zbus::blocking::Connection::system()` calls allocate FD `3`, creating aliased `OwnedFd` Undefined Behavior; if FD `3` stays closed, `libc::poll` returns `1` with unchecked `POLLNVAL`, causing a 100%-CPU infinite loop.
   * Systemd passes socket-activated FDs with `FD_CLOEXEC` cleared across `execve`. Because `obtain_listener()` never sets `FD_CLOEXEC` or clears `LISTEN_FDS`/`LISTEN_PID`, every child process (`mount`, `btrfs`, triggers) inherits the live `/run/straylightd.sock` listening socket.
2. **Unnecessary `unsafe { libc::lchown }` & Setuid Bit Stripping ([install.rs](straylight/src/install.rs#L368-L395)):**
   * Safe `std::os::unix::fs::lchown` has been in `std` since Rust 1.73 (`edition = "2024"` requires >= 1.85).
   * `CString::new(path.to_string_lossy().as_bytes())` corrupts non-UTF-8 Unix paths (instead of `OsStrExt::as_bytes()`).
   * `apply_owner` logs a warning and returns `Ok(())` on error even when `straylightd` runs as `root`.
   * `apply_mode_and_owner` executes `fs::set_permissions` (`chmod`) **before** `lchown`. On Linux, `chown`/`lchown` clears `S_ISUID` (`04000`) and `S_ISGID` (`02000`), silently stripping setuid/setgid bits from packaged helpers (`polkit-agent-helper-1`, `sudo`, `dbus-daemon-launch-helper`).
3. **Hand-Rolled `extern "C"` for `geteuid` ([build.rs](straylight/src/build.rs#L5-L11)):**
   * Manually declares `unsafe extern "C" { fn geteuid() -> u32; }` despite `libc = "0.2"` already being in [Cargo.toml](straylight/Cargo.toml#L26), hardcoding `u32` rather than `libc::uid_t`.
4. **`std::mem::zeroed()` & Ignored `statvfs` Failure ([sync.rs](straylight/src/sync.rs#L196-L211)):**
   * Uses `unsafe { std::mem::zeroed() }` instead of `MaybeUninit::uninit()`, corrupts non-UTF-8 paths via `to_string_lossy()`, and silently returns `Ok(())` when `statvfs` fails (`ret != 0`).
5. **Minor FFI Hygiene ([polkit.rs](straylight/src/polkit.rs#L15-L42), [sync.rs](straylight/src/sync.rs#L154-L157), tests):**
   * `getsockopt(SO_PEERCRED)` does not assert `len as usize == size_of::<libc::ucred>()` or reject `ucred.pid <= 0` (cross-PID-namespace peers report `pid = 0`).
   * `libc::flock` maps all failure `errno`s (not just `EWOULDBLOCK`) to `"SyncInProgress"`.
   * `unsafe { libc::getuid() }` / `getgid()` is duplicated 10 times across test helpers in [sync.rs](straylight/src/sync.rs#L803-L804) and [install.rs](straylight/src/install.rs#L1360-L1361).

---

### 2. Polkit Integration & `straylightd` Privilege-Boundary Security

1. **Deprecated `unix-process` Subject & Deferred `/proc/<pid>/stat` TOCTOU ([polkit.rs](straylight/src/polkit.rs#L44-L93)):**
   * `handle_client` captures `SO_PEERCRED` (`pid`, `uid`, `gid`) once at `accept()`, while `authorize()` reads `/proc/<creds.pid>/stat` lazily on each later Varlink request.
   * If `/proc/<pid>/stat` is missing (e.g., connecting parent exited after passing the socket FD to a child), `read_proc_start_time` **returns `0`** instead of failing.
   * If the original PID `P` exits and is recycled before the child sends a request, `read_proc_start_time(P)` reads the **new** process's `start-time`. Polkit maps `(pid, start-time)` to `systemd-logind` seat sessions (`allow_active` vs `allow_any`) and keys `auth_admin_keep` temporary authorizations by subject.
   * Fix: Capture an unforgeable `pidfd` at `accept()` via `SO_PEERPIDFD` and pass `"pidfd": Value::Fd(...)` + `"uid": Value::U32(...)` to `polkitd` (Polkit >= 124, Linux >= 6.5).
2. **Unauthenticated Freeze DoS, Root OOM & Orphan Prompts via `SocketMode=0666` ([straylightd.socket](straylight/systemd/straylightd.socket#L7), [straylightd.rs](straylight/src/bin/straylightd.rs#L344-L367), [varlink.rs](straylight/src/varlink.rs#L91-L110)):**
   * **Single-thread freeze:** `handle_client` blocks the main thread with no read timeout; any local user running `nc -U /run/straylightd.sock` and sending nothing wedges `straylightd` indefinitely (`poll()`'s 60s idle timeout only runs *between* connections).
   * **Root OOM:** `reader.read_until(0, &mut buf)` has no size bound; streaming non-NUL bytes before any Polkit call exhausts host RAM as `root`.
   * **Orphan Polkit dialogs:** `CheckAuthorization` is called with `flags = 1` (`AllowUserInteraction`) and `cancellation_id = ""`, so client `Ctrl+C` disconnects never call `CancelCheckAuthorization`.
   * **Journal log injection:** Unauthenticated `Hello` prints raw `client_name` and `client_version` via `eprintln!` ([straylightd.rs](straylight/src/bin/straylightd.rs#L132-L145)).
3. **Policy Granularity & UX Bugs ([org.freeside.straylight.policy](straylight/polkit/org.freeside.straylight.policy), [straylight.rs](straylight/src/bin/straylight.rs#L317-L326), [straylightd.rs](straylight/src/bin/straylightd.rs#L237-L318)):**
   * **Double password prompt:** `straylight install` and `straylight uninstall` call `AddPackages`/`RemovePackages` (`org.freeside.straylight.manage-packages`) and then `Sync` (`org.freeside.straylight.sync`). Without `<annotate key="org.freedesktop.policykit.imply">`, Polkit's per-action `auth_admin_keep` cache prompts the user twice in a row.
   * **`Prune` overloads `sync` action:** Authorizing `org.freeside.straylight.sync` allows `Prune(keep: 0)` to wipe all rollback snapshots with a misleading authentication prompt.
   * **`Sync(dry_run: true)` mutates state & demands admin auth:** `engine.sync(true, ...)` ([sync.rs](straylight/src/sync.rs#L389-L390)) acquires the sync lock and runs `recover_interrupted()` (mounting Btrfs and deleting `@rootfs.next`/UKIs/WAL) *before* checking `if dry_run` at line 534, and requires full Polkit `auth_admin`.
   * **Empty `details` map:** `authorize()` passes empty `details` ([polkit.rs](straylight/src/polkit.rs#L76)), preventing fine-grained Polkit `.rules` inspection.

---

### 3. Critical Filesystem, Btrfs & Generation Logic Bugs

1. **`parse_root_mountinfo` Column Bug ([btrfs.rs](straylight/src/btrfs.rs#L19-L38), [btrfs.rs](straylight/src/btrfs.rs#L178-L184)):**
   * Reads `left_parts[5]` (Field 6 of `/proc/self/mountinfo`: VFS per-mount flags like `rw,relatime`) instead of Field 4 (`left_parts[3]`, mounted subvolume root `/@rootfs_...`) or Field 11 (`right_parts[2]`, superblock options `subvol=/@rootfs_...`).
   * Because `subvol=` never appears in Field 6, `find_map` always returns `None` and hits `.unwrap_or_else(|| "@rootfs_gen0")`. The unit test at line 179 used `@rootfs_gen0` and passed by accident.
   * On any system booted into Generation `>= 1`, `active_subvolume()` returns `"@rootfs_gen0"`, `sync` snapshots `@rootfs_gen0`, and `prune` can delete the **currently running active root subvolume**.
2. **Package Upgrades Leak Retired Files Forever ([sync.rs](straylight/src/sync.rs#L607-L632), [install.rs](straylight/src/install.rs#L903-L912)):**
   * `remove_package` only runs for `to_remove`. For `to_update`, `apply_package_tarball` extracts the new tarball and overwrites `usr/lib/freeside/db/<pkg>.files` with the new file list without deleting paths that existed only in the old `<pkg>.files`. Retired binaries, libraries, units, and rules remain in `/usr` across all future snapshots untracked.
3. **WAL `"committing"` Recovery Window & Pre-Reboot State Divergence ([sync.rs](straylight/src/sync.rs#L309-L339), [sync.rs](straylight/src/sync.rs#L672-L690)):**
   * `commit_generation` flips `btrfs subvolume set-default` (line 689) before unlinking `sync-state.toml` (line 690). If interrupted in between — or if recovery runs before rebooting — `active_subvolume()` is still the pre-reboot subvolume, so `committed_active` evaluates `false` and `recover_interrupted` deletes the committed generation's UKI from `/boot`.
   * Pre-reboot `status()` and `sync()` read `/usr/lib/freeside/tree.toml` from `/` instead of the staged default generation, reporting false drift after a successful sync and creating duplicate generations if `sync` is re-run before reboot.
4. **False-Negative Drift on Package Removal ([sync.rs](straylight/src/sync.rs#L251-L262)):**
   * `status()` checks whether all `desired.packages.apps` are in `installed.packages`, but never checks whether packages removed from `desired.packages.apps` (or `profile`) are still installed, falsely reporting `Drift Detected: no` after `straylight remove <pkg>`.
5. **`SIGTERM` Bypasses `BtrfsPoolGuard::drop` ([btrfs.rs](straylight/src/btrfs.rs#L163-L171), [straylightd.rs](straylight/src/bin/straylightd.rs#L332-L368)):**
   * Without `SIGTERM`/`SIGINT` signal handling, `systemctl stop straylightd` terminates the process without unwinding, leaving `/run/straylight/pool` mounted and uncommitted `@rootfs.next` snapshots behind. `Drop` also ignores `umount` failures (`EBUSY`).

---

### 4. Supply-Chain, Archive Extraction, Lockfile & Sandbox Vulnerabilities

1. **Tarball Path Traversal, Symlink Escape & Unverified Payload Bytes ([install.rs](straylight/src/install.rs#L485-L492), [install.rs](straylight/src/install.rs#L661-L859)):**
   * `normalize_rel_path` strips leading `./` and `/` but **never rejects `..` (`Component::ParentDir`)**, and `tar::Entry::path()` does not block `..`. Archive entries with `../../...` write directly outside `target_root` onto the host.
   * An earlier tar entry can create a directory symlink pointing outside `target_root` (`usr/local -> /var/lib/freeside/mutable-etc`), and subsequent entries follow it onto the host.
   * Payload files omitted from `meta/files.toml` are still extracted (`rec` is `None`), and even for listed files, `io::copy(&mut entry, &mut tmp_file)` **never hashes the extracted bytes** against `rec.sha256` (`expected_sha256` is only checked against pre-existing files on disk).
   * Special tar entry types (`Char`, `Block`, `Fifo`) are silently skipped instead of rejected; filenames containing `\n`/`\r` corrupt the newline-delimited `usr/lib/freeside/db/<pkg>.files` ledger; `pkg_name`, `add_packages`, and `system.tree` identifiers are not validated against `/` or `..`.
   * Directory transitions: replacing an existing directory with a symlink calls `fs::remove_dir_all(&dest_path)` (wiping files owned by other packages), while replacing a directory with a regular file fails with `EISDIR` and leaks `.straylight_tmp`.
   * `install_package_impl` ([install.rs](straylight/src/install.rs#L1219-L1282)) opens external `tarball_path`, copies it to `cached_path`, and then extracts from the mutable external `tarball_path` (3 separate opens by path — classic TOCTOU).
2. **Unprivileged Lock Starvation via `0644` `/run/straylight-sync.lock` ([sync.rs](straylight/src/sync.rs#L38), [sync.rs](straylight/src/sync.rs#L142-L159)):**
   * Linux `flock(fd, LOCK_EX)` succeeds on read-only file descriptors (`O_RDONLY`). Because `/run/straylight-sync.lock` is created `0644`, any unprivileged local user can run `flock -x /run/straylight-sync.lock sleep infinity` and block all package operations even for `root`.
3. **Historical Setuid Binary Exposure via `/run/straylight/pool` ([btrfs.rs](straylight/src/btrfs.rs#L86-L95)):**
   * Mounts Btrfs `subvolid=5` at world-traversable `0755` `/run/straylight/pool` in the global mount namespace without `nosuid,nodev`. During `Sync`, any local user can traverse into `/run/straylight/pool/@rootfs_<old>/usr/bin/...` and execute an old generation's unpatched setuid binary.
4. **Temp-File Races & Missing `fsync` ([install.rs](straylight/src/install.rs#L178-L182), [install.rs](straylight/src/install.rs#L504-L533), [schema.rs](straylight/src/schema.rs#L133-L166)):**
   * `resolve_rw_system_root` defaults to `/tmp/straylight_staging_root` in world-writable `/tmp`.
   * `install.rs` writes deterministic `.{name}.straylight_tmp` files via `File::create` (no `O_EXCL`) and calls `.flush()` (a no-op on unbuffered `File`) **without `.sync_all()`** before `fs::rename`, risking zero-byte files after power loss. `register_package` also mutates `packages.toml` without a lock.
5. **`systemd-nspawn` Sandbox Poisoning & Host Glibc Leakage ([build.rs](straylight/src/build.rs#L170-L236), [build.rs](straylight/src/build.rs#L293-L338), [lib/libc.so](straylight/lib/libc.so), [justfile](straylight/justfile#L8)):**
   * Mounts `packages_dir` and the entire `builder_root` (`fstools`, `sandbox-root.tgz`, `sandbox/`) **read-write** inside `systemd-nspawn`, allowing a build to poison host `fstools` or other package recipes; omits `:`/`\` escaping in `--bind` specs.
   * Inherits caller `sudo -E` environment variables without `.env_clear()`.
   * Copies host GNU glibc `/usr/lib/x86_64-linux-gnu/libgcc_s.so.1` into the Musl sandbox, dereferences symlinks during `UsrMerge` via `fs::copy`, and links `straylight` on the host against a committed GNU glibc linker script (`lib/libc.so`).

---

### 5. Protocol, Dependency & CI Hygiene

* **Varlink `BufReader` Data Loss & Missing `oneway` ([varlink.rs](straylight/src/varlink.rs#L14-L20), [varlink.rs](straylight/src/varlink.rs#L154), [varlink.rs](straylight/src/varlink.rs#L218)):** `VarlinkClient` constructs and drops a temporary `BufReader::new(&self.stream)` per call, discarding any bytes pre-buffered past `\0` from a subsequent frame. `VarlinkRequest` also ignores `"oneway": true`.
* **Fragile `Result<T, String>` Error Dispatch ([straylightd.rs](straylight/src/bin/straylightd.rs#L268-L276), [repo.rs](straylight/src/repo.rs#L36-L40)):** `straylightd` maps Varlink errors via `e.starts_with("NetworkError")`, etc., while body-read failures in `repo.rs` format `"Failed reading ..."` without the `"NetworkError"` prefix, misclassifying network drops as `TransactionFailed`.
* **Daemon Log Pollution ([install.rs](straylight/src/install.rs#L712)):** Library functions emit CLI banners and per-file `println!` directly to `stdout`/`stderr` inside `straylightd`.
* **Compile-Time TLS Roots ([Cargo.toml](straylight/Cargo.toml#L23)):** `ureq` uses static `webpki-roots` rather than OS `/etc/ssl/certs`, rejecting custom/local CAs and ignoring OS CA revocations until recompile.
* **Version Drift:** [Cargo.toml](straylight/Cargo.toml#L3) declares `0.1.0`, while [packages/straylight/package.manifest](packages/straylight/package.manifest#L3) declares `1.0.0`.
* **Serial Test Bottleneck ([justfile](straylight/justfile#L13), [install.rs](straylight/src/install.rs#L1323-L1333)):** Test temp dirs use `<name>_<pid>` (colliding across threads in one test process), forcing `--test-threads=1`.
* **CI & Systemd Hardening ([ci.yml](straylight/.github/workflows/ci.yml), [straylightd.service](straylight/systemd/straylightd.service)):** GitHub Actions use floating tags (`@v4`, `@v2`, `@stable`) with no `cargo audit`/`cargo deny`; `straylightd.service` lacks `UMask=0077`, `PrivateTmp=yes`, `PrivateMounts=yes`, `ProtectHome=yes`, `MemoryMax=`, and `RestrictAddressFamilies=`.

---

## Part II: Locked-In Architectural Decisions

### Decision #1: Varlink IPC, Bounded Thread-Per-Connection & `SO_PEERPIDFD` Polkit Auth

1. **Keep Varlink over `/run/straylightd.sock`:** Retain lightweight Varlink IPC between `straylight` and `straylightd` (do not migrate client IPC to D-Bus).
2. **Bounded Stdlib Thread-Per-Connection (No `tokio` Runtime):**
   * **Per-UID & total connection admission control at `accept()`:** Inspect peer credentials immediately on `accept()`. Enforce `MAX_TOTAL_CONNS = 16` and `MAX_CONNS_PER_UID = 4`, reserving slots exclusively for `uid == 0` so unprivileged users on the `0666` socket can never starve `root`.
   * **Timeouts & frame caps:** Set `stream.set_read_timeout(Some(Duration::from_secs(10)))` for idle request reads and cap Varlink frame reads (`read_until(0, ...)`) to `64 KiB`.
   * **Concurrent reads, fail-fast serialized mutations:** Execute `Status`, `Hello`, `GetInfo`, and `GetInterfaceDescription` concurrently without waiting on active syncs. Serialize `AddPackages`, `RemovePackages`, `Sync` (non-dry-run), and `Prune` behind an in-process `Mutex<()>` + non-blocking `0600` `/run/straylight/sync.lock` (inside `0700` `/run/straylight/`), returning `org.freeside.straylight.SyncInProgress` immediately on contention.
   * **Idle-exit guard:** Track `active_clients: Arc<AtomicUsize>` across worker threads; `main()` exits on `poll()` idle timeout **only** when `active_clients == 0`.
3. **Race-Free Polkit Integration & Policy Cleanup:**
   * Obtain peer `pidfd` at `accept()` via `SO_PEERPIDFD` and authenticate to `polkitd` using `unix-process` with `"pidfd": Value::Fd(...)` + `"uid": Value::U32(...)`, passing a unique `cancellation_id` (cancelled if the client disconnects) and structured `details`.
   * Add a distinct `org.freeside.straylight.prune` action, add `<annotate key="org.freedesktop.policykit.imply">` so `install`/`uninstall` prompts once, and make `Sync(dry_run: true)` strictly read-only.

---

### Decision #2: UKI & `systemd-boot` Generation Boot/Rollback ([FLIP-0002](docs/flips/FLIP-0002-secure-boot-generation-rollback.md) Phase 1)

1. **Single UKI Source of Truth (`/usr/lib/kernel/uki-<kver>.efi` from `linux-uki`):**
   * Remove out-of-band `uki_path` / `latest_uki_sha256` downloads from `straylight` and deprecate `--uki` / `uki_path` in `fstools repo generate` ([fstools/src/fstools/repo.py](fstools/src/fstools/repo.py)). Eliminates duplicate ~80 MiB UKI downloads, works identically on pinned trees (`system.tree`), and guarantees kernel/`/usr/lib/modules` parity.
2. **Deduplicated Kernel Staging on `/boot/EFI/freeside/`:**
   * During `straylight sync`, locate `@rootfs.next/usr/lib/kernel/uki-<kver>.efi`.
   * If `/boot/EFI/freeside/uki-<kver>.efi` is not already present, preflight-check free space on `/boot` and copy it atomically (`tmp` + `fsync` + `rename`). Storing under `/boot/EFI/freeside/` (outside `/boot/EFI/Linux/`) prevents `systemd-boot` Type #2 auto-discovery from synthesizing duplicate raw `.efi` entries.
3. **Per-Generation `systemd-boot` Type #1 Entries (`/boot/loader/entries/`):**
   * On committing `@rootfs_<N>_<short_hash>`, atomically write `/boot/loader/entries/freeside-<N>-<short_hash>.conf`:
     ```ini
     title      Freeside OS (Generation <N> - <short_hash>)
     version    <N>
     sort-key   freeside
     efi        /EFI/freeside/uki-<kver>.efi
     options    rootflags=subvol=@rootfs_<N>_<short_hash>
     ```
   * `systemd-gpt-auto-generator` in `base-initramfs` ([fstools/src/fstools/initrd.py](fstools/src/fstools/initrd.py)) combines the UKI's embedded `root=gpt-auto` with `rootflags=subvol=...` when mounting `/sysroot` (keeping `btrfs subvolume set-default` updated on commit as fallback).
   * Align `installer` ([installer/src/freeside_installer/services/bootloader.py](installer/src/freeside_installer/services/bootloader.py)) on `/boot/EFI/freeside/uki-<kver>.efi` and `/boot/loader/entries/freeside-gen0.conf` (`options rootflags=subvol=@rootfs_gen0`).
   * Reconcile `status()` and pre-reboot `sync()` against the staged default generation so pre-reboot workflows don't report false drift or duplicate generations.
4. **Deterministic ESP Garbage Collection (`straylight prune`):**
   * Delete `/boot/loader/entries/freeside-<old>.conf` alongside pruned `@rootfs_<old>` Btrfs subvolumes.
   * Garbage-collect any `/boot/EFI/freeside/uki-*.efi` binary no longer referenced by any remaining `.conf` file in `/boot/loader/entries/`.
5. **Phase 2 Deferred:** Upstream Secure Boot PE signing, `+3` boot counting, and the `LoaderEntrySelected` initramfs generator remain deferred per [FLIP-0002](docs/flips/FLIP-0002-secure-boot-generation-rollback.md).

---

### Decision #3: Supply-Chain Trust, Dual Transport & Declarative Triggers

1. **Dual Transport Coexistence (`tarball` + `caidx`):**
   * Retain both `tarball` and `caidx` fields on `RepoPackage` ([schema.rs](straylight/src/schema.rs#L101-L108)) under a single authenticated metadata record.
2. **Ed25519 + Merkle Tree Repository Signing (`ed25519-dalek`, Zero GPG):**
   * **Pinned keys & rotation:** Install trusted Ed25519 public keys in `/usr/lib/freeside/keys/<key_id>.pub` (`key_id` = 8-byte hex fingerprint; multiple `.pub` files supported for rotation). Support `/etc/freeside/keys/` or explicit `allow_unsigned = true` in `repos.toml` (with loud warning) for local QEMU/dev repos; local `pkg install` stays unsigned.
   * **Pre-parse detached signatures:** Verify detached Ed25519 signatures over raw bytes **before** `toml::from_str` for both `channel.toml.sig` (domain prefix `"freeside-channel-v1\n"`) and `trees/<tree_hash>.toml.sig` (domain prefix `"freeside-tree-v1\n"`), verify `tree_sha256`, and recompute/verify the deterministic Merkle root matching `compute_merkle_tree_hash` in [fstools/src/fstools/repo.py](fstools/src/fstools/repo.py).
   * **Anti-rollback (`sequence: u64`):** Add monotonic `sequence: u64` and `tree_sha256: String` to `ChannelManifest`, persist `channel_sequence` in `usr/lib/freeside/tree.toml`, and enforce `remote.sequence >= installed.channel_sequence` on unpinned syncs.
   * **Stream byte caps (`size: u64`):** Add `size: u64` to `RepoPackage` and enforce hard byte limits during `download_verified` and tar metadata decompression.
3. **Pure-Data Packages & Two-Phase Declarative Triggers (`meta/hooks/*` Removed):**
   * Remove arbitrary `meta/hooks/*` script execution from tarballs completely.
   * **Phase A — Offline `/usr` Cache Triggers:** Base packages ship declarative TOML specs in `/usr/lib/freeside/triggers/*.toml` (`watch` path globs + `exec` argv, e.g., `depmod`, `glib-compile-schemas`, `systemd-hwdb`, MIME/icon/font caches). At the end of `Sync` (before setting `@rootfs.next` `ro = true`), `straylightd` matches the union of touched paths (`added ∪ updated ∪ removed`) and executes each matched trigger **once** isolated inside `@rootfs.next` (no `/var`, `/boot`, or host `/etc` access).
   * **Phase B — Boot-Time Mutable `/var` & Users:** Packages ship `/usr/lib/sysusers.d/*.conf` and `/usr/lib/tmpfiles.d/*.conf` materialized at boot by `systemd-sysusers` and `systemd-tmpfiles-setup`, keeping Btrfs generation rollbacks side-effect-free.

---

### Decision #4: Offline-First `straylightd.service` & Early-Boot Recovery

1. **Offline Daemon Readiness ([straylightd.service](straylight/systemd/straylightd.service)):**
   * Drop `network-online.target` from `After=` so `straylightd` activates immediately without waiting on network link timeouts — allowing `status`, `add`, `remove`, `prune`, and local tarball `install` to work completely offline.
2. **Self-Contained Early-Boot Crash Recovery ([straylight-recover.service](straylight/systemd/straylight-recover.service)):**
   * Decouple `Before=sysinit.target` crash recovery from `/run/straylightd.sock` IPC and Polkit by invoking a direct root oneshot recovery entrypoint (`/usr/libexec/straylightd --recover`) that acquires `SyncLock` and runs `recover_interrupted()` locally.

---

### Decision #5: First-Class `[packages.local]` Overrides & Isolated `pkg build` Sandboxes

1. **First-Class Layered `[packages.local]` Overrides (`#5A`):**
   * **Schema:** Extend `LocalPackageEntry` ([schema.rs](straylight/src/schema.rs#L41-L45)) with `sha256: String` alongside `path` and `version`; require `path` to reside inside root-owned `/var/cache/straylight/packages/` (`0755` `root:root`) and verify `sha256` before extraction.
   * **Reconciliation:** Union `desired.packages.local` into `target_set` in `SyncEngine::sync` and `status()`, giving `[packages.local.<pkg>]` override precedence over matching names in `profile` or `apps`. Removing `<pkg>` via `straylight remove <pkg>` drops the local override and reverts `<pkg>` to upstream `profile` (or uninstalls it) on next `sync`.
   * **CLI boundary:**
     * `straylight install ./foo-1.0.0-1.tar.gz` (live OS via `straylightd`): imports into `/var/cache/straylight/packages/`, registers `[packages.local.<pkg>]` with `sha256`, and runs atomic `Sync`.
     * `straylight pkg install --root <DIR> <tarball>` (offline rootfs staging only): requires explicit `--root <DIR>` or `STRAYLIGHT_RW_SYSTEM_ROOT` (removing `/tmp/straylight_staging_root`) and does not write host cache paths into `<DIR>/etc/freeside/packages.toml`.
2. **Hardened `straylight pkg build` Sandbox & Zero Glibc Leakage (`#5B`):**
   * Mount package recipes read-only (`--bind-ro <packages_dir>:/workspace/packages`).
   * Stop bind-mounting top-level `build/` (`STRAYLIGHT_BUILDER_ROOT`); bind only scoped sub-mounts (`workspace` or `--tmpfs=/workspace/build/workspace` when `!keep_sandbox`, `meta`, `logs`, and `packages_output`), properly escaping `\` and `:` in host paths.
   * Call `cmd.env_clear()` (preserving minimal `PATH`/`TERM`) and separate host source fetching from `--private-network` container compilation where practical.
   * Delete [straylight/lib/libc.so](straylight/lib/libc.so), the `RUSTFLAGS` override in [straylight/justfile](straylight/justfile#L8), and the host glibc `libgcc_s.so.1` copy fallback and `fs::copy` `UsrMerge` block in [straylight/src/build.rs](straylight/src/build.rs#L170-L236).

---

## Part III: Cross-Repository Implementation Checklist

### 1. `straylight/`
- [ ] **Dependencies & `unsafe` cleanup:** Promote `listenfd`, `rustix`, `tempfile`, `ed25519-dalek` in [Cargo.toml](straylight/Cargo.toml); enable OS TLS trust store; sync crate version with package manifest; remove manual `extern "C" geteuid`, `libc::lchown`, `mem::zeroed()`, and `from_raw_fd(3)`; add `#![deny(unsafe_op_in_unsafe_fn)]` and `// SAFETY:` comments for any remaining FFI.
- [ ] **Polkit & Varlink daemon (`straylightd`):** Implement `SO_PEERPIDFD` + Polkit `pidfd` auth with `cancellation_id` and `details`; add `org.freeside.straylight.prune` + `imply` in [org.freeside.straylight.policy](straylight/polkit/org.freeside.straylight.policy); implement bounded thread-per-connection (`MAX_TOTAL_CONNS`, `MAX_CONNS_PER_UID`, root slot reservation, `active_clients` idle guard), 10s read timeout, 64 KiB frame limit, persistent `BufReader`, `"oneway"` handling, log sanitization, `SIGTERM`/`SIGINT` graceful shutdown, and `--recover` oneshot flag.
- [ ] **Btrfs & Bootloader (`btrfs.rs`, `sync.rs`):** Fix `parse_root_mountinfo` (Field 4 / Field 11); mount `subvolid=5,nosuid,nodev` under `0700` `/run/straylight/pool`; move lock to `0600` `/run/straylight/sync.lock`; stage deduplicated `/usr/lib/kernel/uki-<kver>.efi` to `/boot/EFI/freeside/` with `/boot` space check; emit `/boot/loader/entries/freeside-<N>-<hash>.conf`; GC pruned `.conf` + unreferenced `uki-*.efi` in `prune()`; fix pre-reboot default-generation `tree.toml` lookup, `status()` removal drift, pure read-only `sync --dry-run`, and `"committing"` WAL recovery.
- [ ] **Repo Signing, Archive Hardening & Triggers (`repo.rs`, `install.rs`, `schema.rs`):** Verify Ed25519 `.sig` pre-parse + Merkle root + monotonic `sequence` + `size` caps; enforce strict tar path normalization (no `..`, no parent-symlink escape, no control chars, reject device/FIFO entries), stream-hash extracted files against `meta/files.toml`, `chown` before `chmod` via `tempfile` + `sync_all()`, diff old `<pkg>.files` on package upgrades, remove `meta/hooks/*`, implement isolated `/usr/lib/freeside/triggers/*.toml` runner, and wire `[packages.local]` overrides + `install <tarball>` vs `pkg install --root`.
- [ ] **Build Sandbox & Systemd Units (`build.rs`, `systemd/`, `justfile`):** Switch to `--bind-ro` recipes + scoped `build/` sub-mounts + `env_clear()`; delete `lib/libc.so` and host glibc fallbacks; remove `network-online.target` and add systemd sandboxing (`RuntimeDirectory=straylight`, `RuntimeDirectoryMode=0700`, `UMask=0077`, `PrivateMounts=yes`, `PrivateTmp=yes`, `ProtectHome=yes`, `MemoryMax=`) to [straylightd.service](straylight/systemd/straylightd.service); point [straylight-recover.service](straylight/systemd/straylight-recover.service) to `/usr/libexec/straylightd --recover`; switch tests to `tempfile::TempDir` and pin CI action SHAs + `cargo audit`.

### 2. `fstools/`
- [ ] Update [fstools/src/fstools/repo.py](fstools/src/fstools/repo.py) to emit `sequence`, `tree_sha256`, package `size`, and Ed25519 detached `.sig` files (`channel.toml.sig`, `trees/<hash>.toml.sig`), and deprecate `--uki` / `uki_path`.
- [ ] Align build log paths with scoped `build/logs/` sub-mount for `straylight pkg build`.

### 3. `installer/`
- [ ] Update [installer/src/freeside_installer/services/bootloader.py](installer/src/freeside_installer/services/bootloader.py) to stage initial UKI at `/boot/EFI/freeside/uki-<kver>.efi` and write `/boot/loader/entries/freeside-gen0.conf` with `options rootflags=subvol=@rootfs_gen0`.

### 4. `packages/` & `docs/`
- [ ] Add declarative `/usr/lib/freeside/triggers/*.toml` definitions to relevant base packages and align [packages/straylight/package.manifest](packages/straylight/package.manifest) + [packages/straylight/package.justfile](packages/straylight/package.justfile) (including trusted release public key installation under `/usr/lib/freeside/keys/`).
- [ ] Update [docs/specifications/package_management.md](docs/specifications/package_management.md) and [docs/reference/file_schemas.md](docs/reference/file_schemas.md) to reflect Varlink + `SO_PEERPIDFD` Polkit auth, Ed25519 repo signing, `[packages.local]`, declarative triggers, and [FLIP-0002](docs/flips/FLIP-0002-secure-boot-generation-rollback.md) Phase 1 boot layout.
