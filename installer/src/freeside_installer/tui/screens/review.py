"""Review screen: TOML plan preview before committing to execution."""

from __future__ import annotations

from pathlib import Path

import tomli_w
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, RichLog, Static

from freeside_installer.plan_io import _plan_to_dict, write_plan


class ReviewScreen(Screen):
    """Review and confirm the installation plan before executing."""

    BINDINGS = [
        Binding("escape", "go_back", "← Back"),
        Binding("f2", "export_plan", "F2 Export Blueprint"),
        Binding("enter", "commit", "Enter Commit to Metal"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("\n[bold]STEP 5 OF 5 — REVIEW & CONFIRMATION[/bold]\n")
        yield Static(
            "Review your installation blueprint. Press [bold]F2[/bold] to export,\n"
            "[bold]Enter[/bold] to commit and begin installation, or [bold]Esc[/bold] to go back.\n"
        )
        yield RichLog(id="plan-log", highlight=True, markup=True, wrap=False)
        yield Static("")
        yield Static("", id="status-label")
        yield Static("")
        yield Button("◀ Back", id="btn-back", variant="default")
        yield Button("▶ Commit to Metal", id="btn-commit", variant="primary")
        yield Footer()

    def on_mount(self) -> None:
        self._render_plan()

    def _render_plan(self) -> None:
        log = self.query_one("#plan-log", RichLog)
        log.clear()
        plan_dict = _plan_to_dict(self.app.plan)
        toml_str = tomli_w.dumps(plan_dict)
        # Strip password hash for display
        safe_toml = toml_str.replace(
            self.app.plan.user.password_hash,
            "<SHA-512 hash hidden>",
        )
        log.write("[dim]# FREESIDE SYSTEM CONSTRUCT DEPLOYMENT BLUEPRINT[/dim]")
        for line in safe_toml.splitlines():
            if line.startswith("["):
                log.write(f"[bold cyan]{line}[/bold cyan]")
            elif "=" in line:
                key, _, val = line.partition("=")
                log.write(f"[green]{key}[/green]=[yellow]{val}[/yellow]")
            else:
                log.write(line)

    def action_go_back(self) -> None:
        self.app.pop_screen()

    def action_export_plan(self) -> None:
        export_path = Path("/tmp/installation-plan.toml")
        write_plan(self.app.plan, export_path)
        self.query_one("#status-label", Static).update(
            f"[green]Blueprint exported to {export_path}[/green]"
        )

    def action_commit(self) -> None:
        self.app.result_plan = self.app.plan
        self.app.exit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-back":
            self.action_go_back()
        elif event.button.id == "btn-commit":
            self.action_commit()
