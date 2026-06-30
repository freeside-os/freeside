"""Reusable TUI widgets for the Freeside installer."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.widgets import DataTable, Input, OptionList, Static
from textual.widget import Widget
from textual.reactive import reactive

from freeside_installer.utils.block_devices import BlockDevice


class BlockDeviceTable(Widget):
    """A DataTable widget pre-loaded with block device information."""

    DEFAULT_CSS = """
    BlockDeviceTable {
        height: auto;
        max-height: 12;
    }
    """

    def compose(self) -> ComposeResult:
        yield DataTable(id="device-table", cursor_type="row")

    def on_mount(self) -> None:
        table = self.query_one(DataTable)
        table.add_columns("Device", "Size", "Type", "FS", "UUID", "Part Type")

    def load_devices(self, devices: list[BlockDevice]) -> None:
        """Populate the table with block devices."""
        table = self.query_one(DataTable)
        table.clear()
        for dev in devices:
            table.add_row(
                dev.path,
                dev.size,
                dev.device_type,
                dev.fstype or "—",
                (dev.uuid or "—")[:16],
                dev.parttypename or "—",
                key=dev.path,
            )


class FilterSelect(Widget):
    """A searchable dropdown — Input field + filtered OptionList."""

    DEFAULT_CSS = """
    FilterSelect {
        height: auto;
    }
    FilterSelect Input {
        margin-bottom: 0;
    }
    FilterSelect OptionList {
        max-height: 8;
    }
    """

    selected: reactive[str] = reactive("")

    def __init__(self, options: list[str], placeholder: str = "Type to filter...", **kwargs) -> None:
        super().__init__(**kwargs)
        self._all_options = options
        self._placeholder = placeholder

    def compose(self) -> ComposeResult:
        yield Input(placeholder=self._placeholder, id="filter-input")
        opt_list = OptionList(*self._all_options[:50], id="filter-options")
        yield opt_list

    def on_input_changed(self, event: Input.Changed) -> None:
        query = event.value.lower()
        opt_list = self.query_one("#filter-options", OptionList)
        opt_list.clear_options()
        filtered = [o for o in self._all_options if query in o.lower()]
        for opt in filtered[:50]:
            opt_list.add_option(opt)

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.selected = str(event.option.prompt)
        inp = self.query_one("#filter-input", Input)
        inp.value = self.selected
