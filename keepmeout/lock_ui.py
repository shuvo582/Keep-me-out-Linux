"""Full-screen lock screen shown by the keepmeout-lock target.

The window has no controls: the only way out is the timer expiring (or a
physical/root-level bypass). It is started by cage, so there is no window
manager, no desktop shortcuts and no second application to switch to.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from typing import Optional

from . import state as state_module

LOG = logging.getLogger("keepmeout-lock-ui")

#: Countdown update interval.
TICK_MS = 1000


def format_remaining(seconds: int) -> str:
    """Format a whole number of seconds as MM:SS or H:MM:SS."""
    remaining = max(0, int(seconds))
    hours, remainder = divmod(remaining, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%02d:%02d" % (minutes, secs)


def deadline_text(deadline: float) -> str:
    """Format the absolute deadline in the local time zone."""
    return time.strftime("%H:%M", time.localtime(deadline))


def status_lines(current, now: Optional[float] = None):
    """Return the headline and detail shown for *current*.

    ``current`` may be ``None`` when the state file has already disappeared.
    """
    if current is None:
        return "Unlocking...", "The timer has ended."
    remaining = current.remaining_seconds(now)
    if remaining <= 0:
        return "Unlocking...", "The timer has ended."
    return (
        "Device locked",
        "%s remaining. Unlocks at %s."
        % (format_remaining(remaining), deadline_text(current.deadline)),
    )


def _build_window(Gtk, windowed: bool):
    window = Gtk.Window(title="Keep Me Out")
    window.set_decorated(False)
    window.set_keep_above(True)
    window.set_skip_taskbar_hint(True)
    window.set_skip_pager_hint(True)
    window.set_border_width(32)
    window.set_default_size(960, 640)

    # There is deliberately no close button or cancel action.
    window.connect("delete-event", lambda *_: True)
    window.connect("key-press-event", lambda *_: True)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    window.add(box)

    icon_name = "system-lock-screen"
    theme = Gtk.IconTheme.get_default()
    if theme is None or not theme.has_icon(icon_name):
        icon_name = "dialog-password"
    icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.DIALOG)
    icon.set_pixel_size(160)
    box.pack_start(icon, True, True, 0)

    headline = Gtk.Label()
    headline.set_markup(
        "<span size='xx-large' weight='bold'>Device locked</span>"
    )
    headline.set_line_wrap(True)
    box.pack_start(headline, False, False, 0)

    detail = Gtk.Label(label="")
    detail.set_line_wrap(True)
    detail.set_max_width_chars(52)
    detail.set_justify(Gtk.Justification.CENTER)
    box.pack_start(detail, False, False, 0)

    note = Gtk.Label(
        label=(
            "Keep Me Out is holding this session. Normal logins, terminals "
            "and shortcuts are disabled until the timer expires."
        )
    )
    note.set_line_wrap(True)
    note.set_max_width_chars(52)
    note.set_justify(Gtk.Justification.CENTER)
    box.pack_start(note, False, False, 18)

    if not windowed:
        window.fullscreen()
    return window, headline, detail


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="keepmeout-lock-ui",
        description="Full-screen Keep Me Out lock screen.",
    )
    parser.add_argument(
        "--windowed",
        action="store_true",
        help="do not go fullscreen (development only)",
    )
    parser.add_argument(
        "--verbose", "-v", action="store_true", help="enable debug logging"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    import gi

    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk  # noqa: E402

    window, headline, detail = _build_window(Gtk, args.windowed)

    def refresh():
        current = state_module.read_state()
        title, text = status_lines(current)
        headline.set_markup(
            "<span size='xx-large' weight='bold'>%s</span>" % title
        )
        detail.set_text(text)
        return True

    refresh()
    GLib.timeout_add(TICK_MS, refresh)
    window.connect("destroy", Gtk.main_quit)
    window.show_all()
    Gtk.main()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
