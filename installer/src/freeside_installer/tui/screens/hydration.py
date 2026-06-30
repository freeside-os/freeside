"""Stage 2 hydration screen: network selection and straylight sync progress."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Label, RichLog, Static


class HydrationScreen(Screen):
    """Stage 2 post-boot hydration interface.

    Displays hardware target, network interface status, and
    live straylight sync progress output.
    """

    BINDINGS = [
        Binding("b", "begin_hydration", "Begin Hydration"),
        Binding("q", "app.quit", "Quit"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(
            "\n[bold cyan]FREESIDE PROFILE HYDRATION INTERFACE[/bold cyan]"
            "  ─────────────────────────────────  [bold][STAGE 2][/bold]\n"
        )

        plan = getattr(self.app, "plan", None)
        if plan:
            yield Static(
                f"Hardware Target: [bold]{plan.identity.hostname}[/bold] "
                f"([green]'{plan.identity.profile}'[/green])\n"
            )

        yield Static(
            "The core system construct has initialized successfully offline.\n"
            "Your terminal has mapped bare metal topology cleanly.\n\n"
            "To complete your persona profile deployment and pull delta packages,\n"
            "please establish an active network link.\n"
        )
        yield Label("[bold]Network Interfaces:[/bold]", id="nic-label")
        yield Static("", id="nic-list")
        yield Static("")
        yield Static("[bold]Sync Progress:[/bold]")
        yield RichLog(id="sync-log", highlight=True, markup=True, wrap=True)
        yield Static("")
        yield Static("", id="status-label")
        yield Static("")
        yield Button("▶ Begin Hydration", id="btn-begin", variant="primary")
        yield Button("Skip (manual setup)", id="btn-skip", variant="default")
        yield Footer()

    def on_mount(self) -> None:
        self._detect_interfaces()

    def _detect_interfaces(self) -> None:
        try:
            from freeside_installer.services.runner import CommandRunner
            from freeside_installer.services.hydration import HydrationService
            runner = CommandRunner(dry_run=False)
            hydration = HydrationService(runner)
            interfaces = hydration.detect_interfaces()
            lines = []
            for iface in interfaces:
                state_color = "green" if iface.state == "UP" else "dim"
                wl = " 📶" if iface.is_wireless else ""
                lines.append(
                    f"  [{state_color}]● {iface.name}[/{state_color}]  "
                    f"{iface.state}{wl}  {iface.mac}"
                )
            self.query_one("#nic-list", Static).update("\n".join(lines) or "  [dim]No interfaces detected[/dim]")
        except Exception as exc:
            self.query_one("#nic-list", Static).update(f"  [red]Could not detect interfaces: {exc}[/red]")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-begin":
            self.run_worker(self._run_hydration(), exclusive=True)
        elif event.button.id == "btn-skip":
            self.app.exit()

    async def _run_hydration(self) -> None:
        log = self.query_one("#sync-log", RichLog)
        status = self.query_one("#status-label", Static)
        try:
            from freeside_installer.usecases.stage2 import execute_stage2
            status.update("[yellow]Running Stage 2 hydration…[/yellow]")
            execute_stage2()
            log.write("[green]✓ Hydration complete. Please reboot.[/green]")
            status.update("[green]✓ Done[/green]")
        except Exception as exc:
            log.write(f"[red]✗ Hydration failed: {exc}[/red]")
            status.update("[red]✗ Failed — see log above[/red]")
