# Freeside OS: Desktop Group & Profile Plan

**Goal:** Provide a Wayland + COSMIC + Flatpak desktop experience under the `desktop` package group and `desktop` system profile.

---

## Existing Foundation

Freeside already ships a significant portion of the core plumbing in `base`, `builder`, and `system`:

- **Toolchain & Build:** `llvm` (23.1.8), `rust` (1.101.0), `meson`, `ninja`, `cmake`, `just`, `pkgconf`, `python3`, `python-jinja2`, `bison`, `flex`, `gperf`, `gettext`
- **System & Session:** `systemd` (263, with `logind`, `udev`, `libsystemd`, `pam`), `dbus-broker`, `polkit`, `glib2`, `libexpat`, `libffi`, `libarchive`, `curl`, `openssl`, `sqlite`, `zlib`, `zstd`, `xz`, `bzip2`, `json-c`, `iwd`

> **Why Flatpak + musl works well here:** Flatpak runtimes bundle their own glibc (`org.freedesktop.Platform`), allowing standard Linux GUI applications to run cleanly on top of Freeside's musl + immutable `/usr` core without host glibc or `gcompat` workarounds.

---

## Phase 0: Prerequisites & Tweaks to Existing Packages

Before adding new packages, adjust a few existing recipes and configs:

1. **`llvm`** ([packages/llvm/package.justfile](packages/llvm/package.justfile)):
   - Currently built with `-DLLVM_TARGETS_TO_BUILD="X86"` and static libraries only.
   - Add `AMDGPU` to `LLVM_TARGETS_TO_BUILD` (for Mesa `radeonsi`/`radv`).
   - Enable `-DLLVM_BUILD_LLVM_DYLIB=ON -DLLVM_LINK_LLVM_DYLIB=ON` so Mesa dynamically links `libLLVM.so` instead of statically embedding LLVM into every driver.
2. **`linux-mainline` / `linux-modules`** ([packages/linux-mainline/package.manifest](packages/linux-mainline/package.manifest)):
   - Verify kernel config enables DRM/KMS drivers (`amdgpu`, `i915`/`xe`, `virtio-gpu`, `simpledrm`), `evdev`/`uinput`, ALSA/SOF audio, `CONFIG_FUSE_FS` (for Flatpak's `xdg-document-portal`), and `CONFIG_USER_NS` (for `bubblewrap`).
3. **`base-files` / `freeside-units`**:
   - Export `/var/lib/flatpak/exports/share` and `~/.local/share/flatpak/exports/share` in `XDG_DATA_DIRS` (via `/usr/share/freeside/etc/profile.d/`) so `cosmic-launcher` and `cosmic-applibrary` discover installed Flatpaks.
   - Add PAM and sysusers configuration for `greetd` / `cosmic-greeter` (and ensure `seat`/`video`/`input`/`render` groups exist).

---

## Phase 1: Low-Level Libraries & Build Helpers

*(Minimal or zero new dependencies; required by Mesa, Wayland, and Flatpak)*

1. **Build helpers (for Mesa & Vulkan):**
   - `python-mako`
   - `python-pyyaml`
   - `spirv-headers` → `spirv-tools` → `glslang`
2. **XML / Metadata:**
   - `libxml2`
   - `libxmlb`
   - `json-glib`
   - `libyaml`
3. **Sandbox & Crypto (for Flatpak / OSTree):**
   - `libseccomp`
   - `fuse3`
   - `libgpg-error` → `libassuan` → `libgcrypt` → `gpgme`
4. **Hardware & Input Primitives:**
   - `libpciaccess`
   - `hwdata`
   - `libdisplay-info`
   - `libevdev`
   - `mtdev`
   - `libwacom` *(optional)*
   - `libseat` *(built with `logind` backend)*
5. **Image & 2D Primitives:**
   - `libpng`
   - `libjpeg-turbo`
   - `libwebp`
   - `pixman`

---

## Phase 2: Wayland & Input Stack

1. `wayland` *(depends on `libffi`, `libexpat`, `libxml2`)*
2. `wayland-protocols` *(depends on `wayland`)*
3. `xkeyboard-config`
4. `libxkbcommon` *(depends on `xkeyboard-config`, `wayland`, `wayland-protocols`; build without X11 initially)*
5. `libinput` *(depends on `mtdev`, `libevdev`, `systemd`/udev; optional `libwacom`)*

---

## Phase 3: Graphics, DRM, Mesa & Vulkan

*(COSMIC's `iced`/`wgpu` stack prefers Vulkan with OpenGL ES fallback)*

1. `libdrm` *(depends on `libpciaccess`)*
2. `vulkan-headers` → `vulkan-loader`
3. `mesa` *(depends on `libdrm`, `wayland`, `wayland-protocols`, `llvm`, `elfutils`, `python-mako`, `python-pyyaml`, `spirv-tools`, `glslang`, `vulkan-loader`)*
   - Configure with: `platforms=wayland`, `egl`, `gles2`, `gbm`, `gallium-drivers=radeonsi,iris,virgl,llvmpipe`, `vulkan-drivers=amd,intel,swrast`.

> **Optional Phase 3b (XWayland):** Skip X11/XWayland for Milestone 1 to avoid ~15 X11 packages (`xorgproto`, `libXau`, `libxcb`, `libX11`, `libXext`, `libXfixes`, `libxshmfence`, `libXfont2`, `libxkbfile`, `libxcvt`, `xkbcomp`, `xwayland`). Add later if legacy X11-only apps are needed.

---

## Phase 4: Fonts, Text & MIME

1. `freetype2` *(Pass 1: build without `harfbuzz`)*
2. `harfbuzz` *(depends on `freetype2`, `glib2`)* → rebuild `freetype2` with `harfbuzz`
3. `fontconfig` *(depends on `freetype2`, `libexpat`)*
4. `shared-mime-info` *(needed by portals, `cosmic-files`, `flatpak`)*
5. **Fonts & Base Icons:**
   - `fira-sans`, `fira-mono` *(COSMIC defaults)*
   - `noto-fonts`, `noto-fonts-emoji`
   - `hicolor-icon-theme`

---

## Phase 5: Audio & Desktop System Services

1. **Audio & Screencast:**
   - `alsa-lib`, `alsa-ucm-conf`
   - `pipewire` *(provides audio, `pipewire-pulse`, and DMA-BUF screencasting for `xdg-desktop-portal-cosmic`)*
   - `lua` → `wireplumber` *(PipeWire session manager)*
2. **Desktop Daemons (for COSMIC applets & settings):**
   - `upower` *(battery/power status)*
   - `networkmanager` *(COSMIC's network applet and `cosmic-settings` talk to NetworkManager over D-Bus; configure with `wifi.backend=iwd` to reuse Freeside's existing `iwd`)*
   - `iso-codes` *(locale names for `cosmic-settings`)*
   - `bluez`, `power-profiles-daemon` *(optional, for Bluetooth & power-profile applets)*

---

## Phase 6: Flatpak & XDG Portals

1. `bubblewrap` *(depends on `libcap`, `libseccomp`)*
2. `xdg-dbus-proxy` *(depends on `glib2`)*
3. `ostree` *(depends on `glib2`, `curl`, `libarchive`, `gpgme`, `fuse3`, `openssl`, `xz`, `zlib`, `systemd`)*
4. `appstream` *(depends on `glib2`, `libxml2`, `libxmlb`, `libyaml`, `curl`, `zstd` — required for `cosmic-store`)*
5. `flatpak` *(depends on `ostree`, `bubblewrap`, `xdg-dbus-proxy`, `polkit`, `libseccomp`, `fuse3`, `libarchive`, `gpgme`, `curl`, `libxml2`, `json-glib`, `appstream`, `socat`)*
6. `xdg-desktop-portal` *(depends on `glib2`, `fuse3`, `pipewire`, `json-glib`, `systemd`)*

---

## Phase 7: COSMIC Desktop (Rust)

*(Note: All COSMIC crates will need vendored Cargo dependencies for offline sandbox builds.)*

### 7a. Minimum Viable COSMIC (Pixels + Login + Flatpak Portals)
1. `greetd`
2. `cosmic-comp` *(Wayland compositor — depends on `wayland`, `libxkbcommon`, `libinput`, `libdrm`, `mesa`, `libdisplay-info`, `pixman`, `libseat`, `systemd`)*
3. `cosmic-greeter` *(depends on `pam`, `cosmic-comp`, `greetd`)*
4. `cosmic-session`
5. `xdg-desktop-portal-cosmic` *(connects COSMIC to `xdg-desktop-portal` + PipeWire)*
6. `cosmic-term`

### 7b. Full COSMIC Shell & Core Apps
7. `cosmic-icons`
8. `cosmic-bg`, `cosmic-panel`, `cosmic-applets`, `pop-launcher` → `cosmic-launcher`
9. `cosmic-notifications`, `cosmic-osd`, `cosmic-workspaces-epoch`, `cosmic-applibrary`, `cosmic-idle`, `cosmic-randr`, `cosmic-settings-daemon`
10. `cosmic-settings`, `cosmic-files`, `cosmic-store` *(Flatpak GUI)*, `cosmic-screenshot`, `cosmic-edit`

---

## Rollout Milestones

1. **Milestone 1 (Wayland + Mesa):** Phases 0–3 + `cosmic-comp` + `cosmic-term` — verify hardware/`virtio-gpu` rendering in QEMU.
2. **Milestone 2 (Flatpak + Portals):** Phases 4–6 + `xdg-desktop-portal-cosmic` — verify `flatpak install flathub ...` and launching a GUI Flatpak inside `cosmic-comp`.
3. **Milestone 3 (Full COSMIC):** Phase 7b + `cosmic-greeter` + add `[profiles.desktop]` to `system/profiles.toml` (see [docs/reference/profiles_registry.md](docs/reference/profiles_registry.md)).
