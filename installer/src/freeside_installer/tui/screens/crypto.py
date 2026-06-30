"""Screen 2: Cryptographic interlocks — passphrase & TPM2."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Button, Checkbox, Footer, Header, Input, Label, Static

from freeside_installer.models import CryptoConfig


class CryptoScreen(Screen):
    """Screen 2: Passphrase entry and TPM2 enrollment configuration."""

    BINDINGS = [
        Binding("escape", "go_back", "← Back"),
        Binding("n", "next_screen", "Next →"),
    ]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("\n[bold]STEP 2 OF 5 — CRYPTOGRAPHIC INTERLOCKS[/bold]\n", id="step-label")
        yield Static(
            "Set a strong passphrase for your LUKS2 encrypted root volume.\n"
            "The passphrase is your last-resort decryption key — do not lose it.\n"
        )
        yield Label("Master Passphrase:")
        yield Input(placeholder="Enter passphrase…", password=True, id="passphrase")
        yield Label("Confirm Passphrase:")
        yield Input(placeholder="Confirm passphrase…", password=True, id="passphrase-confirm")
        yield Static("")
        yield Checkbox(
            "Enroll TPM2 hardware security chip for automatic unsealing",
            id="tpm2-enroll",
            value=True,
        )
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
        passphrase = self.query_one("#passphrase", Input).value
        confirm = self.query_one("#passphrase-confirm", Input).value
        error_label = self.query_one("#error-label", Label)

        if not passphrase:
            error_label.update("⚠ Passphrase must not be empty.")
            return
        if passphrase != confirm:
            error_label.update("⚠ Passphrases do not match.")
            return

        tpm2 = self.query_one("#tpm2-enroll", Checkbox).value
        self.app.plan.crypto = CryptoConfig(tpm2_enroll=tpm2)
        # Store passphrase on app — NOT in plan (never written to TOML)
        self.app.passphrase = passphrase

        from freeside_installer.tui.screens.identity import IdentityScreen
        self.app.push_screen(IdentityScreen())
