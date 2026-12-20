# Lock mode

A second enforcement mode selected in the UI. Instead of powering the machine
off, it boots into a full-screen lock target with no normal login path until
the timer expires.

## Files

- `keepmeout/state.py` - `MODE_LOCK`, stored in the state file.
- `keepmeout/daemon.py` - arms, enforces and expires the lock target.
- `keepmeout/lock_ui.py` - the GTK3 countdown.
- `packaging/systemd/keepmeout-lock.target` - the boot target.
- `packaging/systemd/keepmeout-lock-enforce.service` - terminates logins.
- `packaging/systemd/keepmeout-lock-ui.service` - runs `cage` plus the UI.
- `packaging/keepmeout/lock-enforce` - stops getty, the DM, SSH and sessions.
- `packaging/pam.d/keepmeout-lock` - PAM stack for the kiosk user.

## Arming

`pkexec keepmeoutd --arm SECONDS --mode lock` writes the state, saves the
current systemd default target in `/var/lib/keepmeout/previous-target`, sets
the default to `keepmeout-lock.target`, and starts the target. If the target cannot start, the helper and the daemon power the
machine off instead. The target conflicts with `getty.target`,
`display-manager.service`, `ssh.service`/`sshd.service` and
`ssh.socket`/`sshd.socket`; the enforce script also terminates existing
sessions and stops serial gettys and user managers.

## Boot

`keepmeoutd.service` runs `keepmeoutd --once` as `ExecStartPre` before getty,
the display manager and sshd. The gate starts the lock target if it is not
already active, so a stale default target cannot open a login window first.
The daemon is `WantedBy` the lock target as well as `multi-user.target`.

## UI

`keepmeout-lock-ui.service` runs as the unprivileged `keepmeout` user under
`cage` on `tty1` after `wait-for-drm` confirms the GPU card is registered with
logind. `cage` is a single-application kiosk compositor: there is no
window manager, no Alt+Tab and no second application. The GTK window has no
buttons, ignores close requests and consumes key presses. The UI is only a
display; the target and the missing login services are the enforcement.

## Expiry and recovery

When the deadline passes, the daemon clears the state and calls
`restore_default_target()`. That restores the saved default target, isolates
it, and only then deletes `previous-target`; a failed switch is retried every
poll. If the state file is missing but `previous-target` exists, the daemon
restores the normal target as a recovery path. The package postrm also
restores `graphical.target` if the lock target is the default target when the
package is removed.

## Limits

This is self-discipline, not a security boundary. An administrator can stop,
mask or remove the service; GRUB editing, rescue mode, a live USB, disk
removal, a hard power cut or a BIOS clock change bypass it. The timer uses
wall-clock time. There is no firmware/bootloader password.

App mode (`docs/arch/app.md`) has its own target but shares the login sweep
and expiry pattern, and runs Desky inside `bubblewrap`. It is weaker than the lock screen
because it has an application input surface; the sandbox only closes the
app's own file, browser and updater paths.
