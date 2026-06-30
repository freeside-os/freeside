"""Screen 4: Locale and timezone configuration."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, Select, Static

from freeside_installer.models import LocaleConfig
from freeside_installer.utils.zoneinfo import enumerate_timezones
from freeside_installer.tui.widgets import FilterSelect

KEYMAPS = ["us", "uk", "de", "fr", "es", "it", "pt", "dvorak", "colemak"]


class LocalesScreen(Screen):
    """Screen 4: Timezone, keyboard layout, and locale settings."""

    BINDINGS = [
        Binding("escape", "go_back", "← Back"),
        Binding("n", "next_screen", "Next →"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._timezones = enumerate_timezones() or ["UTC", "America/New_York", "Europe/London"]

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static("\n[bold]STEP 4 OF 5 — LOCALES & TIMEZONE[/bold]\n")
        yield Label("Timezone: (type to filter)")
        yield FilterSelect(
            options=self._timezones,
            placeholder="America/New_York",
            id="timezone-select",
        )
        yield Static("")
        yield Label("Keyboard Layout:")
        yield Select(
            [(km, km) for km in KEYMAPS],
            value="us",
            id="keymap-select",
        )
        yield Static("")
        yield Label("Locale: [dim]en_US.UTF-8 (fixed)[/dim]")
        yield Input(value="en_US.UTF-8", id="locale-input", disabled=True)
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
        tz_widget = self.query_one("#timezone-select", FilterSelect)
        tz = tz_widget.selected or "UTC"

        keymap_widget = self.query_one("#keymap-select", Select)
        keymap = str(keymap_widget.value) if keymap_widget.value else "us"

        if not tz:
            error_label.update("⚠ Please select a timezone.")
            return

        self.app.plan.localization = LocaleConfig(
            timezone=tz,
            keymap=keymap,
            locale="en_US.UTF-8",
        )

        from freeside_installer.tui.screens.review import ReviewScreen
        self.app.push_screen(ReviewScreen())
