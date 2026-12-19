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

from . import appmode  # noqa: E402
from . import state as state_module  # noqa: E402

LOG = logging.getLogger("keepmeout-ui")

#: Privileged helper used to obtain an authorization from the user.
POLKIT_HELPER = "/usr/bin/pkexec"
#: The privileged binary that performs the actual work.
DAEMON_BINARY = "/usr/bin/keepmeoutd"

#: Presets offered in the UI, matching :data:`state_module.DURATION_PRESETS`.
PRESETS = state_module.DURATION_PRESETS

#: Modes offered in the UI: label and the value the daemon expects.
MODE_OPTIONS = (
    ("Shut down", state_module.MODE_SHUTDOWN),
    ("Lock screen", state_module.MODE_LOCK),
    ("YPT only (offline)", state_module.MODE_APP),
    ("YPT + LiveMCQ (offline)", state_module.MODE_STUDY),
)

MODE_DESCRIPTIONS = {
    state_module.MODE_SHUTDOWN: (
        "Pick a timer. The machine shuts down immediately and keeps shutting "
        "down on every boot until the timer runs out."
    ),
    state_module.MODE_LOCK: (
        "Pick a timer. The machine locks immediately with no login, terminal "
        "or desktop shortcut, and boots straight back into the lock screen "
        "until the timer runs out."
    ),
    state_module.MODE_APP: (
        "Pick a timer. The machine boots into an offline kiosk that runs only "
        "the signed-in Desky/YPT app, with no network, no terminal, no file "
        "access outside the app's own data, and no cancel. This is a "
        "self-discipline tool, not a security boundary."
    ),
    state_module.MODE_STUDY: (
        "Pick a timer. The machine boots into an offline study kiosk with two "
        "windows: Desky/YPT first, Alt-Tab to LiveMCQ in Waydroid. No network, "
        "no terminal, no desktop. Desky stays sandboxed; Waydroid cannot be "
        "sandboxed the same way, and this mode is weaker than Lock screen. "
        "After updating LiveMCQ in Play Store, open it once online in Waydroid "
        "so it can refresh its cached UI and offline data before you arm."
    ),
}

#: Range of the custom timer spin button, in whole minutes. One minute matches
#: :data:`state_module.MIN_DURATION_SECONDS`; 240 minutes matches
#: :data:`state_module.MAX_DURATION_SECONDS`.
CUSTOM_MIN_MINUTES = 1
CUSTOM_MAX_MINUTES = state_module.MAX_DURATION_SECONDS // 60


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

        self._description = Gtk.Label(
            label=MODE_DESCRIPTIONS[state_module.MODE_SHUTDOWN]
        )
        self._description.set_line_wrap(True)
        self._description.set_max_width_chars(44)
        box.pack_start(self._description, False, False, 0)

        self._status = Gtk.Label(label="No timer armed")
        self._status.set_line_wrap(True)
        box.pack_start(self._status, False, False, 6)

        self._selection = Gtk.Label(label="No timer selected")
        self._selection.set_line_wrap(True)
        box.pack_start(self._selection, False, False, 0)

        mode_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        mode_row.pack_start(Gtk.Label(label="Mode:"), False, False, 0)
        self._mode_combo = Gtk.ComboBoxText()
        for label, value in MODE_OPTIONS:
            self._mode_combo.append(value, label)
        self._mode_combo.set_active(0)
        mode_row.pack_start(self._mode_combo, False, False, 0)
        box.pack_start(mode_row, False, False, 0)

        grid = Gtk.Grid(column_spacing=8, row_spacing=4)
        box.pack_start(grid, False, False, 0)

        # A hidden group leader holds the radio group so that no preset is
        # checked on open. Visible buttons share its group and become mutually
        # exclusive; clicking one fires ``toggled`` after our handler is wired.
        self._group = Gtk.RadioButton.new_with_label(None, "")

        for index, (label, seconds) in enumerate(PRESETS):
            button = Gtk.RadioButton.new_with_label_from_widget(self._group, label)
            button.connect("toggled", self._on_preset_toggled, seconds)
            grid.attach(button, 0, index, 1, 1)

        custom_row = len(PRESETS)
        self._custom_radio = Gtk.RadioButton.new_with_label_from_widget(
            self._group, "Custom…"
        )
        self._custom_radio.connect("toggled", self._on_custom_toggled)
        grid.attach(self._custom_radio, 0, custom_row, 1, 1)

        self._custom_spin = Gtk.SpinButton.new_with_range(
            CUSTOM_MIN_MINUTES, CUSTOM_MAX_MINUTES, 1
        )
        self._custom_spin.set_value(30)
        self._custom_spin.set_sensitive(False)
        self._custom_spin.connect("value-changed", self._on_custom_changed)
        grid.attach(self._custom_spin, 1, custom_row, 1, 1)

        custom_unit = Gtk.Label(label="minutes")
        grid.attach(custom_unit, 2, custom_row, 1, 1)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.pack_start(actions, False, False, 0)

        self._start_button = Gtk.Button(label="Start timer")
        self._start_button.connect("clicked", self._on_start)
        actions.pack_start(self._start_button, True, True, 0)

        self._cancel_button = Gtk.Button(label="Cancel timer")
        self._cancel_button.set_sensitive(False)
        self._cancel_button.connect("clicked", self._on_cancel)
        actions.pack_start(self._cancel_button, True, True, 0)

        self._mode_combo.connect("changed", self._on_mode_changed)

    def _selected_mode(self) -> str:
        return self._mode_combo.get_active_id() or state_module.MODE_SHUTDOWN

    def _on_mode_changed(self, _combo: Gtk.ComboBoxText) -> None:
        self._description.set_text(
            MODE_DESCRIPTIONS.get(
                self._selected_mode(),
                MODE_DESCRIPTIONS[state_module.MODE_SHUTDOWN],
            )
        )
        self._update_selection()

    def _on_preset_toggled(self, button: Gtk.RadioButton, seconds: int) -> None:
        if button.get_active():
            self._custom_spin.set_sensitive(False)
            self._active_seconds = seconds
            self._update_selection()

    def _on_custom_toggled(self, button: Gtk.RadioButton) -> None:
        if button.get_active():
            self._custom_spin.set_sensitive(True)
            self._active_seconds = self._custom_minutes() * 60
            self._update_selection()

    def _on_custom_changed(self, _spin: Gtk.SpinButton) -> None:
        if self._custom_radio.get_active():
            self._active_seconds = self._custom_minutes() * 60
            self._update_selection()

    def _custom_minutes(self) -> int:
        return int(self._custom_spin.get_value_as_int())

    def _mode_label(self) -> str:
        for label, value in MODE_OPTIONS:
            if value == self._selected_mode():
                return label
        return "Timer"

    def _update_selection(self) -> None:
        if self._active_seconds is None:
            self._selection.set_text("No timer selected")
            self._start_button.set_label("Start timer")
        else:
            minutes = self._active_seconds // 60
            self._selection.set_text("Selected: %d minutes" % minutes)
            self._start_button.set_label(
                "Start %d min — %s" % (minutes, self._mode_label())
            )
        self._refresh()

    def _on_start(self, _button: Gtk.Button) -> None:
        if self._active_seconds is None:
            self._show_error("Pick a timer first.")
            return
        if self._selected_mode() == state_module.MODE_APP:
            problem = appmode.login_problem()
            if problem:
                self._show_error(problem)
                return
        elif self._selected_mode() == state_module.MODE_STUDY:
            problem = appmode.study_problem()
            if problem:
                self._show_error(problem)
                return
        minutes = self._active_seconds // 60
        dialog = Gtk.MessageDialog(
            transient_for=self,
            modal=True,
            message_type=Gtk.MessageType.WARNING,
            buttons=Gtk.ButtonsType.NONE,
            text="Start %d minutes — %s?"
            % (minutes, self._mode_label().lower()),
        )
        dialog.format_secondary_text(
            "This cannot be cancelled. The only way out is the timer "
            "ending. The machine switches to the kiosk as soon as you "
            "continue, and it returns to that kiosk on every boot until "
            "the %d minutes are over." % minutes
        )
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dialog.add_button("Start for %d min" % minutes, Gtk.ResponseType.OK)
        response = dialog.run()
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return
        result = run_privileged(
            [
                "--arm",
                str(self._active_seconds),
                "--mode",
                self._selected_mode(),
            ]
        )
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

    def _update_start_sensitivity(self, armed: bool) -> None:
        self._start_button.set_sensitive((not armed) and self._active_seconds is not None)

    def _refresh(self) -> None:
        current = state_module.read_state()
        if current is None:
            self._status.set_text("No timer armed")
            self._cancel_button.set_sensitive(False)
            self._update_start_sensitivity(False)
            return
        remaining = current.remaining_seconds()
        if remaining <= 0:
            self._status.set_text("Timer finished")
            self._cancel_button.set_sensitive(False)
            self._update_start_sensitivity(False)
            return
        minutes, seconds = divmod(remaining, 60)
        if current.mode == state_module.MODE_APP:
            self._status.set_text(
                "YPT-only timer armed, %02d:%02d remaining. The device boots "
                "back into the offline YPT kiosk until it runs out. Cancel is "
                "disabled." % (minutes, seconds)
            )
            self._cancel_button.set_sensitive(False)
        elif current.mode == state_module.MODE_LOCK:
            self._status.set_text(
                "Lock timer armed, %02d:%02d remaining. The device boots back "
                "into the lock screen until it runs out. Cancel is disabled."
                % (minutes, seconds)
            )
            self._cancel_button.set_sensitive(False)
        else:
            self._status.set_text(
                "Shut-down timer armed, %02d:%02d remaining. The machine shuts "
                "down again on every boot until it runs out."
                % (minutes, seconds)
            )
            self._cancel_button.set_sensitive(True)
        self._update_start_sensitivity(True)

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
