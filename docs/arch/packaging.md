# Packaging

The project ships as a Debian package built by GitHub Actions.

## Files

- `debian/control` - metadata and dependencies (`cage`, PAM, systemd).
- `debian/rules` - installs the modules, entry points and assets.
- `debian/keepmeout.postinst` - creates the `keepmeout` system user.
- `debian/keepmeout.postrm` - restores the default target on removal/purge
  and removes the user on purge.
- `debian/keepmeoutd`, `debian/keepmeout-ui`, `debian/keepmeout-lock-ui` -
  entry points.
- `packaging/systemd/keepmeoutd.service` - the main unit.
- `packaging/systemd/keepmeout-lock.target` - the lock target.
- `packaging/systemd/keepmeout-lock-enforce.service` - terminates logins.
- `packaging/systemd/keepmeout-lock-ui.service` - runs `cage` + lock UI.
- `packaging/keepmeout/lock-enforce` - the login-termination script.
- `packaging/pam.d/keepmeout-lock` - PAM session for the kiosk user.
- `packaging/polkit/org.keepmeout.policy` - arm/cancel actions.
- `.github/workflows/build-deb.yml` - the build workflow.

## Installed layout

| Path | Source |
| --- | --- |
| `/usr/bin/keepmeoutd` | `debian/keepmeoutd` |
| `/usr/bin/keepmeout-ui` | `debian/keepmeout-ui` |
| `/usr/bin/keepmeout-lock-ui` | `debian/keepmeout-lock-ui` |
| `/usr/lib/python3/dist-packages/keepmeout/` | `keepmeout/*.py` |
| `/usr/lib/systemd/system/keepmeoutd.service` | `packaging/systemd/` |
| `/usr/lib/systemd/system/keepmeout-lock.target` | `packaging/systemd/` |
| `/usr/lib/systemd/system/keepmeout-lock-*.service` | `packaging/systemd/` |
| `/usr/lib/keepmeout/lock-enforce` | `packaging/keepmeout/` |
| `/etc/pam.d/keepmeout-lock` | `packaging/pam.d/` |
| `/usr/share/polkit-1/actions/org.keepmeout.policy` | `packaging/polkit/` |
| `/usr/share/applications/keepmeout-ui.desktop` | `packaging/desktop/` |

## Boot selection

`keepmeout-lock.target` is not enabled. The privileged helper selects it with
`systemctl set-default` when a lock timer is armed, and stores the previous
target in `/var/lib/keepmeout/previous-target`. The daemon restores that file
when the timer expires or the package is removed.

## Build

The package is pure Python, so `debian/rules` installs the files directly
instead of pulling in a Python build system. `dh_installsystemd` finds
`keepmeoutd.service` in the package directory and generates the enable and
start hooks. The lock units have no `[Install]` section and are started by the
lock target.

## CI

`.github/workflows/build-deb.yml` runs the unit tests and builds the package
on pushes, tags and pull requests; it uploads the `.deb` as an artifact.
