"""GTK3 front end for Keep Me Out.

The window lets the user pick a preset timer (20 minutes, 1 hour, 4 hours),
shows the remaining time and can cancel an armed timer. The window itself runs
unprivileged: it calls the privileged helper through ``pkexec``, and Polkit
asks the user for their password.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from typing import Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from . import state as state_module  # noqa: E402

LOG = logging.getLogger("keepmeout-ui")

#: Privileged helper used to obtain an authorization from the user.
POLKIT_HELPER = "pkexec"
#: The privileged binary that performs the actual work.
DAEMON_BINARY = "keepmeoutd"

#: Presets offered in the UI, matching :data:`state_module.DURATION_PRESETS`.
PRESETS = state_module.DURATION_PRESETS


def run_privileged(arguments: list) -> subprocess.CompletedProcess:
    """Run the daemon's privileged entry point through Polkit.

    Polkit picks the action by the program path and the first argument, so
    the caller must always pass the same absolute path and either ``--arm``
    or ``--cancel`` first.
    """
    return subprocess.run(
        [POLKIT_HELPER, DAEMON_BINARY] + list(arguments),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def _error_message(result: subprocess.CompletedProcess, fallback: str) -> str:
    detail = result.stderr.decode("utf-8", "replace").strip()
    return detail or fallback


class KeepMeOutWindow(Gtk.Window):
    """Main window of the application."""

    def __init__(self) -> None:
        super().__init__(title="Keep Me Out")
        self.set_border_width(12)
        self.set_default_size(380, 280)
        self.set_position(Gtk.WindowPosition.CENTER)

        self._active_seconds = None

        self._build()
        self._refresh()
        self._start_ticker()

        self.connect("destroy", Gtk.main_quit)

    def _build(self) -> None:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.add(box)

        heading = Gtk.Label()
        heading.set_markup("<span size='x-large' weight='bold'>Keep Me Out</span>")
        box.pack_start(heading, False, False, 0)

        description = Gtk.Label(
            label=(
                "Pick a timer. The machine shuts down immediately and keeps "
                "shutting down on every boot until the timer runs out."
            )
        )
        description.set_line_wrap(True)
        description.set_max_width_chars(44)
        box.pack_start(description, False, False, 0)

        self._status = Gtk.Label(label="No timer armed")
        self._status.set_line_wrap(True)
        box.pack_start(self._status, False, False, 6)

        grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        box.pack_start(grid, False, False, 0)

        for index, (label, seconds) in enumerate(PRESETS):
            button = Gtk.RadioButton.new_with_label(None, label)
            button.connect("toggled", self._on_preset_toggled, seconds)
            grid.attach(button, 0, index, 1, 1)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.pack_start(actions, False, False, 0)

        self._start_button = Gtk.Button(label="Start timer")
        self._start_button.connect("clicked", self._on_start)
        actions.pack_start(self._start_button, True, True, 0)

        self._cancel_button = Gtk.Button(label="Cancel timer")
        self._cancel_button.set_sensitive(False)
        self._cancel_button.connect("clicked", self._on_cancel)
        actions.pack_start(self._cancel_button, True, True, 0)

    def _on_preset_toggled(self, button: Gtk.RadioButton, seconds: int) -> None:
        if button.get_active():
            self._active_seconds = seconds

    def _on_start(self, _button: Gtk.Button) -> None:
        if self._active_seconds is None:
            self._show_error("Pick a timer first.")
            return
        result = run_privileged(["--arm", str(self._active_seconds)])
        if result.returncode != 0:
            self._show_error(_error_message(result, "The timer could not be armed."))
            return
        self._refresh()

    def _on_cancel(self, _button: Gtk.Button) -> None:
        result = run_privileged(["--cancel"])
        if result.returncode != 0:
            self._show_error(
                _error_message(result, "The timer could not be cancelled.")
            )
            return
        self._refresh()

    def _start_ticker(self) -> None:
        def tick():
            self._refresh()
            return True

        GLib.timeout_add(1000, tick)

    def _refresh(self) -> None:
        current = state_module.read_state()
        if current is None:
            self._status.set_text("No timer armed")
            self._start_button.set_sensitive(True)
            self._cancel_button.set_sensitive(False)
            return
        remaining = current.remaining_seconds()
        if remaining <= 0:
            self._status.set_text("Timer finished")
            self._start_button.set_sensitive(True)
            self._cancel_button.set_sensitive(False)
            return
        minutes, seconds = divmod(remaining, 60)
        self._status.set_text(
            "Timer armed, %02d:%02d remaining. The machine shuts down again on "
            "every boot until it runs out." % (minutes, seconds)
        )
        self._start_button.set_sensitive(False)
        self._cancel_button.set_sensitive(True)

    def _show_error(self, message: str) -> None:
        dialog = Gtk.MessageDialog(
            transient_for=self,
            flags=0,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.CLOSE,
            text=message,
        )
        dialog.connect("response", lambda *_: dialog.destroy())
        dialog.show_all()


def main(argv: Optional[list] = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    Gtk.Window.set_default_icon_name("system-shutdown")
    window = KeepMeOutWindow()
    window.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
