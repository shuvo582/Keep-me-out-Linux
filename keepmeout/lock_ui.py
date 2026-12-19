"""Full-screen lock screen shown by the keepmeout-lock target.

The window has no controls: the only way out is the timer expiring (or a
physical/root-level bypass). It is started by cage, so there is no window
manager, no desktop shortcuts and no second application to switch to.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from types import SimpleNamespace
from typing import Optional

from . import state as state_module

LOG = logging.getLogger("keepmeout-lock-ui")

#: Countdown update interval.
TICK_MS = 1000

#: Icon theme that provides the lock-mode padlock. Lock mode reads this from
#: /etc/gtk-3.0/settings.ini; the study kiosk runs as the invoking user, whose
#: theme may not contain ``system-lock-screen`` and then falls back to the
#: key-shaped ``dialog-password`` icon.
LOCK_ICON_THEME = "Yaru"
#: Lock icons tried in order; never fall back to the password/key icon first.
LOCK_ICON_NAMES = ("system-lock-screen", "system-lock-screen-symbolic")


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


def deadline_from_file(path: str):
    """Return a state-like object for a ``--deadline-file`` epoch.

    The study kiosk runs as the invoking user, which cannot read the root-only
    state file; keepmeoutd exports only the absolute deadline instead.
    """
    with open(path, "r", encoding="utf-8") as handle:
        deadline = float(handle.read().split()[0])

    def remaining_seconds(now: Optional[float] = None) -> int:
        current = time.time() if now is None else now
        return max(0, int(deadline - current))

    return SimpleNamespace(deadline=deadline, remaining_seconds=remaining_seconds)


#: Fallback pair when the theme cannot be read (never pure black/white).
FALLBACK_BG = (10, 10, 10)
FALLBACK_FG = (230, 230, 230)


def invert_colour(rgb) -> tuple:
    """Return the inverted RGB triple (255 - each channel)."""
    red, green, blue = rgb[:3]
    return (255 - int(red), 255 - int(green), 255 - int(blue))


def theme_colours(Gtk) -> tuple:
    """Return (background, foreground) for the countdown.

    The lock screen is the visual inverse of the light theme: the theme's
    window background becomes the text colour and vice versa. A theme that is
    already dark is not inverted into a light screen; the fallback dark pair is
    used instead.
    """
    try:
        window = Gtk.Window()
        label = Gtk.Label(label="x")
        background = window.get_style_context().get_background_color(
            Gtk.StateFlags.NORMAL
        )
        foreground = label.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        if background.alpha <= 0.01:
            raise ValueError("transparent background")
        light_bg = tuple(
            round(channel * 255)
            for channel in (background.red, background.green, background.blue)
        )
        light_fg = tuple(
            round(channel * 255)
            for channel in (foreground.red, foreground.green, foreground.blue)
        )
        dark_bg = invert_colour(light_bg)
        dark_fg = invert_colour(light_fg)
        if sum(dark_bg) >= sum(dark_fg):
            raise ValueError("theme is already dark")
        return dark_bg, dark_fg
    except Exception:  # pragma: no cover - theme probing is best effort
        LOG.debug("using fallback countdown colours", exc_info=True)
        return FALLBACK_BG, FALLBACK_FG


def build_css(background, foreground) -> bytes:
    """Return the stylesheet for the inverted pair."""
    return (
        "window, window.background, box { background-color: #%02x%02x%02x; }\n"
        "label { color: #%02x%02x%02x; }\n"
        % (background + foreground)
    ).encode("ascii")


def apply_theme(Gtk, Gdk) -> None:
    """Force the inverted (dark) countdown theme on the default screen."""
    if os.environ.get("KEEPMEOUT_LIGHT") == "1":
        return
    try:
        background, foreground = theme_colours(Gtk)
        provider = Gtk.CssProvider()
        provider.load_from_data(build_css(background, foreground))
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )
    except Exception:  # pragma: no cover - cosmetic only
        LOG.debug("could not apply the countdown theme", exc_info=True)


def force_lock_icon_theme(Gtk) -> None:
    """Use the lock-mode icon theme for the countdown window.

    Lock mode runs as ``keepmeout`` and gets Yaru from
    ``/etc/gtk-3.0/settings.ini``. The study kiosk runs as the invoking user,
    whose GTK theme may be missing ``system-lock-screen``; it then drew the
    key-shaped ``dialog-password`` fallback. Selecting Yaru explicitly keeps
    the same padlock in both modes.
    """
    try:
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-icon-theme-name", LOCK_ICON_THEME)
    except Exception:  # pragma: no cover - theme selection is best effort
        LOG.debug("could not select the lock icon theme", exc_info=True)


def lock_icon_name(theme) -> str:
    """Return the best lock icon name available in *theme*."""
    if theme is not None:
        for name in LOCK_ICON_NAMES:
            if theme.has_icon(name):
                return name
    return "dialog-password"


def _build_window(Gtk, windowed: bool):
    window = Gtk.Window(title="Keep Me Out")
    window.set_decorated(False)
    # Deliberately a normal managed window: the study session runs under
    # xfwm4, and a skip-taskbar/always-on-top window cannot be reached with
    # Alt-Tab. The session clears decorations and forces fullscreen anyway.
    window.set_border_width(32)
    window.set_default_size(960, 640)

    # There is deliberately no close button or cancel action.
    window.connect("delete-event", lambda *_: True)
    window.connect("key-press-event", lambda *_: True)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
    window.add(box)

    icon_name = lock_icon_name(Gtk.IconTheme.get_default())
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
        "--deadline-file",
        metavar="PATH",
        help="read the deadline from PATH instead of the root-only state file",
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
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, Gtk  # noqa: E402

    force_lock_icon_theme(Gtk)
    apply_theme(Gtk, Gdk)
    window, headline, detail = _build_window(Gtk, args.windowed)

    def current_state():
        if args.deadline_file:
            try:
                return deadline_from_file(args.deadline_file)
            except (OSError, ValueError):
                return None
        return state_module.read_state()

    def refresh():
        current = current_state()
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
