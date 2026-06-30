Freeside OS: Declarative Installation & Hydration Pipeline Spec

Document Code: FS-SPEC-007

Status: Approved for Implementation

Theme: Cybernetic Sprawl Deployment (Neuromancer Paradigm)

1. Architectural Philosophy

Traditional Linux installers are fragile, imperatively driven shell-wrapper scripts. They perform heavy package downloads, system compilation, and disk slicing while running on volatile Live media environments. If a network socket drops or a drive sector stutters, the installation fails, leaving a corrupt, half-baked storage mapping.

Freeside completely rejects this model. We enforce a pushed-state, two-stage decoupled installation framework:

[ LIVE ISO MEDIA ] (Offline)
       │
       ▼ (TUI Wizard / Plan Ingestion)
┌─────────────────────────────────────────────────────────────┐
│ STAGE 1: Offline Seeding & Hardware Topology Mapping        │
├─────────────────────────────────────────────────────────────┤
│ 1. Disk Partitioning Escape-Hatch (cfdisk drop-in)          │
│ 2. TPM2 Cryptographic Interlocking & LUKS2 Formatting       │
│ 3. Btrfs Pool Assembly & Subvolume Allocations              │
│ 4. Extracts complete local "base" & "system" package groups │
│ 5. Provisions identity, locale, and user accounts OFFLINE   │
│    using systemd-firstboot and native target isolation      │
│ 6. Deploys native systemd-boot & Unified Kernel Image (UKI)  │
└─────────────────────────────┬───────────────────────────────┘
                              │ (Reboot into Local Drive)
                              ▼
┌─────────────────────────────────────────────────────────────┐
│ MIDPOINT: First Cold Boot & systemd Initialization         │
├─────────────────────────────────────────────────────────────┤
│ 1. Motherboard TPM2 automatically unseals LUKS2 root volume  │
│ 2. systemd boots directly into pristine configured state     │
│ 3. Zero custom transitional first-boot scripts required     │
└─────────────────────────────┬───────────────────────────────┘
                              │
                              ▼ (No user input except network)
┌─────────────────────────────────────────────────────────────┐
│ STAGE 2: Online Profile Payload Hydration (straylight)       │
├─────────────────────────────────────────────────────────────┤
│ 1. Boots directly into functional native base terminal       │
│ 2. Fires up isolated hydration interface (Wi-Fi or Ethernet)│
│ 3. straylight reads target profile value from staged plan   │
│ 4. Computes target checksums, pulls delta profile chunks   │
│ 5. Switches active Btrfs generation default to fresh state  │
└─────────────────────────────────────────────────────────────┘


This model guarantees:

Un-brickable Hardware Targets: Stage 1 installs a complete, bootable CLI operating system completely offline. If Stage 2 network links drop, the system is still perfectly operational at a local terminal prompt.

Stateless Declarative Integration: By executing all system baseline configurations offline inside Stage 1, the target drive's /etc parameters are stamped before the first cold boot. Phase 2 only requires the user to declare a physical network interface, keeping configuration clean and centralized.

2. Phase 1: Interactive TUI & Core Seeding (Live ISO)

When booting the Freeside live image, the console prints a dedicated, themed MOTD before launching a clean shell.

2.1 The Cyberdeck Boot Prompt

ONO-SENDAI CYBERSPACE VII ─────────────────────────────────── [RECOVERY BOOT]
Freeside OS (musl-atomic-v2026)

[  OK  ] Trodes aligned.
[  OK  ] EEG carrier signal locked.

Welcome back to the grid, Cowboy. You've hit the deck.
To carve out the local storage fabric and flash the foundational constructs 
offline, execute the provisioning terminal:

    freeside-install

case@freeside:~ >


2.2 CLI Interface & Declarative Flags

The freeside-install CLI is written in Python using the click argument framework. It supports three distinct operation modes:

freeside-install [OPTIONS]

Options:
  --plan-only          Runs the interactive Textual TUI wizard to collect
                       system layouts, locales, user accounts, and target
                       profiles. Writes 'installation-plan.toml' to disk
                       and exits cleanly without touching disk storage.

  --from-plan <FILE>   Bypasses the interactive TUI wizard entirely. Parses
                       the passed TOML layout file directly into system memory
                       and executes Stage 1 physical provisioning immediately.

  -h, --help           Show this message and exit.


2.3 Interactive Python Textual Layout

The wizard runs a fullscreen, high-contrast monochrome TUI (defaulting to a dark retro-green palette). It is divided into sequential layout screen views:

Screen 1: Partition Strategy Selection

Enumerate all block devices using JSON parsed from lsblk --json -o NAME,SIZE,TYPE,FSTYPE,UUID,PARTTYPENAME.

User highlights a physical partition to assign its mount target role.

The cfdisk Escape Hatch: If the cowboy selects a drive and presses C, Textual suspends its draw loop and invokes cfdisk /dev/sdX in the foreground. On exit, Textual restores itself, triggers partx -u /dev/sdX to update kernel state tables, and refreshes the drive mapping grid.

The Partition Mapping Form:

EFI System Partition (ESP): User selects a FAT32 partition. Toggle: [X] Format ESP? (Warning: destructive).

System Root Partition: User selects the block targeted for the core OS rootfs.

Discovered Dedicated Home Partition: If the installer discovers a partition stamped with the systemd Home GPT GUID (933ac6e1-2ba2-4f15-85f6-3affd100751b), it marks it to auto-discover post-reboot. If no physical home partition matches this GUID, it flags a parameter to instantiate an elastic @home subvolume within the root Btrfs filesystem tree.

Screen 2: Cryptographic Interlocks

Input fields for the Master passphrase.

TPM2 Interlock: Binary toggle [X] Enroll hardware TPM2 security chip for automated unsealing? (Default: ON).

Screen 3: Identity, Persona, and Cowboy Registration

Host Identity: Hostname (Text Input, e.g., wintermute).

Target Profile: Toggle selector [ Desktop Profile ] vs [ Server Profile ]. (Note: This does not affect Stage 1 offline execution, but dictates the profile delta targets straylight fetches in Stage 2).

Cowboy Accounts: Text input for Username, masked input for Password. Default shell is hardcoded to /bin/fish and home is mapped to /home/<username>.

Screen 4: Locales & Chronos

Interactive filter-search drop-down list reading zoneinfo paths from /usr/share/zoneinfo/.

Drop-down keyboard terminal layout layout matrices (e.g., us, uk, dvorak).

3. The Installation Configuration Ledger

Before committing the Stage 1 layout parameters to disk, the installer combines all gathered inputs into a clean, human-readable configuration specification. If running under --plan-only, the installer writes this structure out to /tmp/installation-plan.toml and halts execution cleanly.

installation-plan.toml Structural Layout

# FREESIDE SYSTEM CONSTRUCT DEPLOYMENT BLUEPRINT
# Generated dynamically by freeside-install

[storage]
efi_partition = "/dev/nvme0n1p1"
format_efi = false
root_partition = "/dev/nvme0n1p2"
dedicated_home_partition = "/dev/nvme0n1p3"  # Empty if using Btrfs subvolume
create_btrfs_home_subvolume = false          # True if no dedicated GUID partition found

[crypto]
tpm2_enroll = true

[identity]
hostname = "wintermute"
profile = "desktop"

[user]
username = "case"
password_hash = "$6$rounds=656000$saltsaltsalt$hashhashhash..." # Securely encrypted on the ISO TUI side
home_dir = "/home/case"
shell = "/bin/fish"

[localization]
timezone = "America/New_York"
keymap = "us"
locale = "en_US.UTF-8"


UI Verification Screen: Displays the generated TOML structure inside a highlighted Rich.syntax window.

Controls: [F2] Export Blueprint File | [Enter] Commit Construct to Metal.

4. Phase 1 Execution Pipeline (100% Offline)

Once committed, the TUI drops into a non-interactive, multi-process task worker screen. The installer performs these steps sequentially over the hardware blocks:

Step 1: Storage Sanitation & Partition Layout

Formats the ESP partition to FAT32 if specified:

mkfs.vfat -F32 /dev/nvme0n1p1


Initializes the core cryptographic block wrapper using LUKS2 integrity structures:

cryptsetup luksFormat --type luks2 --pbkdf argon2id /dev/nvme0n1p2


Opens the LUKS container as a temporary block device mapper:

cryptsetup open /dev/nvme0n1p2 freeside_crypt


Step 2: Btrfs Pool & Subvolume Slicing

Formats the mapped block device as a master Btrfs pool:

mkfs.btrfs -L freeside_system /dev/mapper/freeside_crypt


Mounts the master pool temporarily at /mnt/freeside-install:

mount -o compress=zstd:3 /dev/mapper/freeside_crypt /mnt/freeside-install


Instantiates the decoupled subvolume topology trees:

btrfs subvolume create /mnt/freeside-install/@usr_gen0
btrfs subvolume create /mnt/freeside-install/@var


Conditional Evaluation: If create_btrfs_home_subvolume = true, builds the home data path inside the pool:

btrfs subvolume create /mnt/freeside-install/@home


Unmounts the parent directory path:

umount /mnt/freeside-install


Step 3: Offline Core Seeding

Mounts the execution subvolumes to their respective targets under the transient staging workspace root at /mnt/freeside-target:

mount -o subvol=@usr_gen0,compress=zstd:3 /dev/mapper/freeside_crypt /mnt/freeside-target
mkdir -p /mnt/freeside-target/var
mount -o subvol=@var,compress=zstd:3 /dev/mapper/freeside_crypt /mnt/freeside-target/var


The Offline Extract: Rather than pulling files over the wire, the installer streams the compressed core system archives (freeside-base-v1.tar.zst and freeside-system-v1.tar.zst) packed directly within the Live ISO storage architecture. This includes the complete system binary tree, compilers, and dependencies:

tar --zstd -xf /usr/lib/freeside/images/freeside-base-v1.tar.zst -C /mnt/freeside-target
tar --zstd -xf /usr/lib/freeside/images/freeside-system-v1.tar.zst -C /mnt/freeside-target


Extracts user-space symlinks inside the target directory:

# Populates critical symlink paths inside the read-only host layout
ln -sf usr/bin /mnt/freeside-target/bin
ln -sf usr/sbin /mnt/freeside-target/sbin
ln -sf usr/lib /mnt/freeside-target/lib


Step 4: Offline Declarative Provisioning (Systemd Primitives)

To maintain a perfectly clean first boot, the installer provisions localization, keymaps, and host configuration offline using native systemd utilities:

Systemd-firstboot Offline Mapping: The installer invokes systemd-firstboot isolated to the mounted target path, writing /etc/hostname, /etc/locale.conf, /etc/vconsole.conf, and configuring the physical timezone symlink directly under /mnt/freeside-target/etc:

systemd-firstboot --root=/mnt/freeside-target \
                  --locale="en_US.UTF-8" \
                  --timezone="America/New_York" \
                  --hostname="wintermute" \
                  --keymap="us"


Offline Admin Account Creation: Rather than spinning up dynamic scripts on cold boot, the admin account is fully structured and baked directly onto the target /etc/passwd ledger offline:

useradd --root /mnt/freeside-target \
        --create-home \
        --home-dir /home/case \
        --shell /bin/fish \
        --groups wheel,video,audio,render \
        --password "$6$rounds=656000$saltsaltsalt$hashhashhash..." \
        case


Step 5: Staging the Integration Ledger & Hardware Keys

Stages our completed configuration blueprint to /mnt/freeside-target/var/lib/freeside/installation-plan.toml (where straylight can parse it during Phase 2 profile hydration):

mkdir -p /mnt/freeside-target/var/lib/freeside
cp /tmp/installation-plan.toml /mnt/freeside-target/var/lib/freeside/installation-plan.toml


Installs systemd-boot onto the target unencrypted EFI System Partition:

bootctl --path=/mnt/freeside-target/boot install


Copies our precompiled, signed Unified Kernel Image (UKI) from the extracted tree directly into the open ESP target folder path:

mkdir -p /mnt/freeside-target/boot/EFI/Linux/
cp /mnt/freeside-target/usr/lib/kernel/uki.efi /mnt/freeside-target/boot/EFI/Linux/freeside-atomic.efi


TPM2 Hardware Interlock Enrollment: If TPM2 enrollment is true, binds the cryptographic container to the motherboard security layout:

systemd-cryptenroll --tpm2-device=auto --tpm2-pcrs=0+7 /dev/nvme0n1p2


Stage 1 is now complete. The installer unmounts all partitions, closes the LUKS mapper, and prints a success prompt.

5. First Cold Boot & Native Initialization

Because the offline installer has fully provisioned the system's baseline configurations inside /mnt/freeside-target/etc, first boot requires no custom setup services or transitional scripts.

Hardware Unsealing: systemd-cryptsetup detects the root volume, interrogates the physical TPM2 device, verifies secure boot platform keys, and automatically unseals the LUKS2 root volume.

Stateless Service Evaluation: systemd initializes natively. Because /etc/hostname, /etc/locale.conf, /etc/vconsole.conf, and /etc/passwd are already populated and valid, systemd proceeds straight to multi-user targets.

Pristine Boot Execution: The Cowboy boots instantly into an authenticated, fully personalized native terminal environment with a localized keyboard and timezone setting.

6. Phase 2: Post-boot Profile Hydration (Straylight Sync)

With system configurations mapped offline, the cowboy boots straight into a native terminal prompt. However, they lack heavy user-space targets (like COSMIC desktop modules, system engines, and dev tooling) which were omitted from the live ISO images.

Step 1: Triggering the Hydration Dialog

On the final boot target initialization, systemd kicks off freeside-hydrate.service, which loads an isolated Textual screen directly over the primary TUI console:

FREESIDE PROFILE HYDRATION INTERFACE ─────────────────────────── [STAGE 2]
Hardware Target: wintermute ('desktop')

The core system construct has initialized successfully offline. 
Your terminal has mapped bare metal topology cleanly.

To complete your persona profile deployment and pull delta packages,
please establish an active network link.


Step 2: The Network Link Selection

Since all identity metadata (profile target, username, password) was captured in Stage 1, this is the only user interaction required in Stage 2.

The user is presented with a listing of physical interfaces:

Ethernet Link Detected: The TUI auto-advances.

Wi-Fi Interface Selected: The TUI suspends, drops the cowboy into nmtui in the foreground to input security keys and handshake local access points, and resumes cleanly on success.

Step 3: Straylight Sync Ingestion

Once an active internet routing gateway is validated, the hydration script fires our native package manager to close the target generation delta:

straylight sync --profile desktop


                          DEDUPLICATED STREAMING LIFE-CYCLE
                          
      [ GCS Registry ] (Global Content-Addressable Chunks Pool)
             │
             │ (Only streams delta chunk boundaries)
             ▼
┌─────────────────────────────────────────────────────────────┐
│ straylight Client Engine                                    │
├─────────────────────────────────────────────────────────────┤
│ 1. Parses 'installation-plan.toml' Profile ("desktop")      │
│ 2. Queries system local SHA256 index against server ledger  │
│ 3. Identifies that "base" & "system" blocks exist locally   │
│ 4. Streams *exclusively* desktop user-space delta packages   │
│ 5. Writes block layers to fresh Btrfs snapshot: @usr_gen1   │
└─────────────────────────────┬───────────────────────────────┘
                              │
                              ▼
┌─────────────────────────────────────────────────────────────┐
│ System Target Alignment                                     │
├─────────────────────────────────────────────────────────────┤
│ 1. Automatically points default boot gen subvol to @usr_gen1│
│ 2. Disables 'freeside-hydrate.service' startup hooks        │
│ 3. Triggers clean runtime reboot command loop                │
└─────────────────────────────────────────────────────────────┘


The system reboot initializes directly into a pristine, fully hydrated, un-brickable Freeside desktop environment.