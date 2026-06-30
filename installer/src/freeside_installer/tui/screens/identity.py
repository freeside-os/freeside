"""Screen 3: Identity & cowboy account registration."""

from __future__ import annotations

import re

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, RadioButton, RadioSet, Static

from freeside_installer.models import IdentityConfig, UserConfig
from freeside_installer.utils.password import hash_password


class IdentityScreen(Screen):
    """Screen 3: Hostname, profile selection, and admin account creation."""

    BINDINGS = [
        Binding("escape", "go_back", "← Back"),
        Binding("n", "next_screen", "Next →"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("\n[bold]STEP 3 OF 5 — IDENTITY & COWBOY REGISTRATION[/bold]\n")
        yield Label("Hostname:")
        yield Input(placeholder="wintermute", id="hostname")
        yield Static("")
        yield Label("Target Profile:")
        with RadioSet(id="profile-select"):
            yield RadioButton("Desktop", value=True, id="profile-desktop")
            yield RadioButton("Server", id="profile-server")
        yield Static("")
        yield Label("Admin Username:")
        yield Input(placeholder="case", id="username")
        yield Label("Password:")
        yield Input(placeholder="Enter password…", password=True, id="password")
        yield Label("Confirm Password:")
        yield Input(placeholder="Confirm password…", password=True, id="password-confirm")
        yield Static("")
        yield Label("", id="error-label", classes="error")
        yield Static("")
        yield Button("Next →", id="btn-next", variant="primary")
        yield Footer()

    def action_go_back(self) -> None:
        self.app.pop_screen()

    def action_next_screen(self) -> None:
        self._commit_and_advance()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-next":
            self._commit_and_advance()

    def _commit_and_advance(self) -> None:
        error_label = self.query_one("#error-label", Label)
        hostname = self.query_one("#hostname", Input).value.strip()
        username = self.query_one("#username", Input).value.strip()
        password = self.query_one("#password", Input).value
        confirm = self.query_one("#password-confirm", Input).value

        # Validate hostname
        hostname_re = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$", re.IGNORECASE)
        if not hostname or not all(hostname_re.match(p) for p in hostname.split(".")):
            error_label.update("⚠ Invalid hostname.")
            return
        if not username:
            error_label.update("⚠ Username must not be empty.")
            return
        if not password:
            error_label.update("⚠ Password must not be empty.")
            return
        if password != confirm:
            error_label.update("⚠ Passwords do not match.")
            return

        radio_set = self.query_one("#profile-select", RadioSet)
        profile = "desktop" if radio_set.pressed_index == 0 else "server"

        password_hash = hash_password(password)
        self.app.plan.identity = IdentityConfig(hostname=hostname, profile=profile)
        self.app.plan.user = UserConfig(
            username=username,
            password_hash=password_hash,
            home_dir=f"/home/{username}",
            shell="/bin/fish",
        )

        from freeside_installer.tui.screens.locales import LocalesScreen
        self.app.push_screen(LocalesScreen())
