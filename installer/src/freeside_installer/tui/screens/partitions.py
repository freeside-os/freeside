"""Screen 1: Partition strategy selection."""

from __future__ import annotations

import subprocess

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Button, Checkbox, DataTable, Footer, Header, Label, Static

from freeside_installer.models import StorageConfig
from freeside_installer.utils.block_devices import BlockDevice, enumerate_block_devices


MOTD = """\
╔══════════════════════════════════════════════════════════════════╗
║   ███████╗██████╗ ███████╗███████╗███████╗██╗██████╗ ███████╗   ║
║   ██╔════╝██╔══██╗██╔════╝██╔════╝██╔════╝██║██╔══██╗██╔════╝   ║
║   █████╗  ██████╔╝█████╗  █████╗  ███████╗██║██║  ██║█████╗     ║
║   ██╔══╝  ██╔══██╗██╔══╝  ██╔══╝  ╚════██║██║██║  ██║██╔══╝     ║
║   ██║     ██║  ██║███████╗███████╗███████║██║██████╔╝███████╗   ║
║   ╚═╝     ╚═╝  ╚═╝╚══════╝╚══════╝╚══════╝╚═╝╚═════╝ ╚══════╝   ║
╠══════════════════════════════════════════════════════════════════╣
║          SYSTEM CONSTRUCT DEPLOYMENT INTERFACE  v0.1.0           ║
╚══════════════════════════════════════════════════════════════════╝"""


class PartitionsScreen(Screen):
    """Screen 1: Select EFI partition, root partition, and home layout."""

    BINDINGS = [
        Binding("c", "launch_cfdisk", "Launch cfdisk"),
        Binding("n", "next_screen", "Next →"),
        Binding("q", "app.quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._devices: list[BlockDevice] = []
        self._efi_device: str = ""
        self._root_device: str = ""

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(MOTD, id="motd")
        yield Static("\n[bold]STEP 1 OF 5 — PARTITION STRATEGY[/bold]\n", id="step-label")
        yield Static("Select block devices for EFI and root. Press [bold]C[/bold] to launch cfdisk.\n")
        yield DataTable(id="device-table", cursor_type="row")
        yield Static("")
        yield Label("EFI Partition:  [dim](highlight row, press E)[/dim]", id="efi-label")
        yield Label("Root Partition: [dim](highlight row, press R)[/dim]", id="root-label")
        yield Checkbox("Format ESP (mkfs.vfat)", id="format-efi", value=False)
        yield Checkbox("Create @home Btrfs subvolume (no dedicated partition)", id="btrfs-home", value=True)
        yield Static("")
        yield Button("Next →", id="btn-next", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self._load_devices()
        table = self.query_one("#device-table", DataTable)
        table.add_columns("Device", "Size", "FS", "UUID", "Part Type")

    def _load_devices(self) -> None:
        try:
            self._devices = enumerate_block_devices()
        except Exception:
            self._devices = []
        self._refresh_table()

    def _refresh_table(self) -> None:
        table = self.query_one("#device-table", DataTable)
        table.clear()
        for dev in self._devices:
            table.add_row(
                dev.path,
                dev.size,
                dev.fstype or "—",
                (dev.uuid or "—")[:16],
                dev.parttypename or "—",
                key=dev.path,
            )

    def on_key(self, event) -> None:
        table = self.query_one("#device-table", DataTable)
        if event.key == "e" and table.cursor_row is not None:
            row_key, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
            self._efi_device = str(row_key.value)
            self.query_one("#efi-label", Label).update(
                f"EFI Partition:  [bold green]{self._efi_device}[/bold green]"
            )
        elif event.key == "r" and table.cursor_row is not None:
            row_key, _ = table.coordinate_to_cell_key((table.cursor_row, 0))
            self._root_device = str(row_key.value)
            self.query_one("#root-label", Label).update(
                f"Root Partition: [bold green]{self._root_device}[/bold green]"
            )

    def action_launch_cfdisk(self) -> None:
        """Suspend TUI, launch cfdisk, then re-enumerate devices on return."""
        with self.app.suspend():
            try:
                subprocess.run(["cfdisk"], check=False)
            except FileNotFoundError:
                pass
        self._load_devices()

    def action_next_screen(self) -> None:
        self._commit_and_advance()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-next":
            self._commit_and_advance()

    def _commit_and_advance(self) -> None:
        format_efi = self.query_one("#format-efi", Checkbox).value
        btrfs_home = self.query_one("#btrfs-home", Checkbox).value

        self.app.plan.storage = StorageConfig(
            efi_partition=self._efi_device,
            root_partition=self._root_device,
            format_efi=format_efi,
            create_btrfs_home_subvolume=btrfs_home,
        )
        from freeside_installer.tui.screens.crypto import CryptoScreen
        self.app.push_screen(CryptoScreen())
