# Packaging

The project ships as a Debian package built by GitHub Actions.

## Files

- `debian/control` - source and binary package metadata.
- `debian/rules` - installs the module tree, the entry points and the assets.
- `debian/changelog` - version `0.1.0`, native package.
- `debian/copyright` - GPL-3.0-or-later.
- `debian/keepmeoutd`, `debian/keepmeout-ui` - the entry point scripts.
- `packaging/systemd/keepmeoutd.service` - the unit.
- `packaging/polkit/org.keepmeout.policy` - the Polkit policy.
- `packaging/desktop/keepmeout-ui.desktop` - the desktop entry.
- `.github/workflows/build-deb.yml` - the build workflow.

## Installed layout

| Path | Source |
| --- | --- |
| `/usr/bin/keepmeoutd` | `debian/keepmeoutd` |
| `/usr/bin/keepmeout-ui` | `debian/keepmeout-ui` |
| `/usr/lib/python3/dist-packages/keepmeout/` | `keepmeout/*.py` |
| `/usr/lib/systemd/system/keepmeoutd.service` | `packaging/systemd/` |
| `/usr/share/polkit-1/actions/org.keepmeout.policy` | `packaging/polkit/` |
| `/usr/share/applications/keepmeout-ui.desktop` | `packaging/desktop/` |

## Build

The package is pure Python, so `debian/rules` installs the files directly
instead of pulling in a Python build system. `dh_installsystemd` finds the
unit in the package directory and generates the enable and start hooks, so the
daemon is active from the first boot after installation.

There is nothing to compile, so `strip --strip-unneeded` does not apply.

## CI

`.github/workflows/build-deb.yml` runs on pushes to `main`, on tags and on
pull requests. It installs the build dependencies, runs the unit tests, builds
the package with `dpkg-buildpackage -us -uc -b` and uploads the `.deb` as a
build artifact.
