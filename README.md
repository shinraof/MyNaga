# Naga Control

Naga Control is a native Linux control service and Qt application for the
Razer Naga V3 Pro, limited to wired `1532:00E7` and HyperSpeed `1532:00E8`.
It uses direct `hidraw` Protocol 2.5 control (with OpenRazer fallback support)
plus `evdev` and `uinput` for button remapping. It is not a generic Razer
frontend.

A personal project, built for my own Razer Naga V3 Pro on Linux. Bug
reports, feedback, and contributions are welcome.

![Settings tab with DPI stages, polling rate, scroll behavior, and lighting](assets/screenshots/Settings.png)

<details>
<summary>More screenshots</summary>

![Device tab with connection status, profiles, and application controls](assets/screenshots/Device.png)

![Buttons tab with side-plate button mappings](assets/screenshots/Buttons.png)

</details>

## Features

- Button and scroll remapping across the 12-, 6-, and 2-button side plates,
  vendor buttons (`dpi_up`, `dpi_down`, `top_front`, `top_rear`, `ring_finger`,
  `profile_button`), and `scroll_up`/`scroll_down`.
- Hardware magnetic side-plate hot-swap and startup detection with optional
  per-profile `trigger_plate` and Hyprland per-app auto-profile switching
  (plus Pin Profile).
- Dual-layer Hypershift (on-mouse and D-Bus `SetHypershiftActive`), hold/toggle
  Turbo, DPI clutch, Launch, printable-ASCII Text actions, Scroll actions, and
  Switch Lighting device actions.
- DPI stages (with optional X/Y linking), polling rate, scroll modes, power
  settings, per-zone lighting, and host-side sensor rotation (`-44..+44` deg)
  with an interactive drag calibrator.
- Drift-compensated Macros with live `evdev` recording (including coalesced mouse
  movement), manual step authoring and reordering, and standalone TOML
  import/export.
- Synapse 4-inspired 4-tab PySide6 panel (`Device`, `Buttons`, `Macros`,
  `Settings`), desktop OSD notifications, and system tray battery indicator
  backed by a user systemd/D-Bus service that keeps running when the GUI closes.

## Install

Requires Linux x86_64, a user systemd/session D-Bus desktop session, FUSE2
runtime support (`libfuse.so.2` plus `/dev/fuse`), `curl`, and `sudo` for
scoped operations only. See
[installer prerequisites](docs/troubleshooting.md#installer-prerequisites).
The AppImage targets the Ubuntu 22.04/glibc 2.35 floor on x86_64; this is a
build floor, not certification of every distribution.

Hardware use additionally needs a compatible custom OpenRazer kernel module,
daemon, and host Python client installed separately; the bundled runtime does
not include the backend. See
[required OpenRazer](docs/release-notes.md#required-openrazer).

Download the installer to a file, then run it. Do not pipe it into bash:

```bash
curl -fsSL https://raw.githubusercontent.com/Rainexn0b/naga-control/main/install.sh -o install.sh && bash install.sh
```

Rerun the same command to update a published release; it never installs
unreleased `main` source. The ordinary install is app-only by default: on
eligible hosts with an entirely absent backend it offers consented
first-install backend setup, while existing backends are left untouched and
no OS prerequisites are installed silently. For reproducible installation,
updates, and recovery, see the [installation guide](docs/installation.md)
and [upgrades and
recovery](docs/troubleshooting.md#installer-upgrades-and-rollback).

Before upgrading, quit the GUI and release held controls; remapping pauses
briefly during a consented service stop. Never run the installer, GUI, or
service as root. For a managed install leave `APPIMAGE_EXTRACT_AND_RUN`
unset (or `0`).

A successful install runs the service but establishes no physical-button
checks by itself; finish with the snapshot and F13/F14/F17 checks in
[upgrades and recovery](docs/troubleshooting.md#installer-upgrades-and-rollback).

## Run

Start the panel from your app menu or from a terminal:

```bash
~/.local/bin/naga-control
```

`naga-control` alone works when `~/.local/bin` is in `PATH`. Closing the GUI
does not stop mappings; the background service keeps running. Under Device >
Application you can start at login (tray) or restart only the Naga background
service after confirmation; that restart never touches OpenRazer. See
[desktop startup controls](docs/desktop-startup-controls.md).

## Safety and limitations

- Connect only one transport at a time: wired `1532:00E7` or HyperSpeed
  `1532:00E8`. Attaching both causes an OpenRazer/transport identity conflict.
- Magnetic side-plate detection reads the attached 2-, 6-, or 12-button plate
  automatically on startup and hot-swap; the 6- and 2-button plates are unlit by
  design.
- Natural sleep/wake acceptance on the exact pinned backend is still pending;
  see [hardware validation](docs/hardware-validation.md).
- Profiles are software profiles, not onboard slots; onboard binding upload
  is not supported. Desired settings are applied to the hardware through
  `hidraw`/OpenRazer. Firmware/driver mode switching stays gated pending safety
  validation.
- Driver mode `3:0` is required for mapped events. `uinput` and `hidraw` access
  are security-sensitive session permissions. Design details:
  [architecture](docs/architecture.md).

## Documentation

- [Installation guide](docs/installation.md): detailed install, pinning,
  updates, FUSE references, AppImage integration, uninstall.
- [Development](docs/development.md): source setup, checks, builds, and safe
  diagnostics.
- [Troubleshooting](docs/troubleshooting.md): prerequisites, upgrades and
  recovery, service checks.
- [Release notes](docs/release-notes.md): required OpenRazer baseline,
  hardware limits, and history ([changelog](changelog.md)).
- [Architecture](docs/architecture.md) and
  [implementation plan](docs/implementation-plan.md).
- [Hardware validation](docs/hardware-validation.md) and
  [integration findings](docs/integration-findings.md).

## Uninstall

Quit the GUI and release held controls first, then:

```bash
curl -fsSL https://raw.githubusercontent.com/Rainexn0b/naga-control/main/uninstall.sh -o uninstall.sh && bash uninstall.sh
```

Profiles stay unless `--purge-config` is passed; OpenRazer packages, group
membership, and daemon stay. Details: [installation guide](docs/installation.md).

## License

Naga Control is licensed under the [GNU General Public License v2.0 (GPL-2.0-only)](LICENSE),
matching OpenRazer which the project uses for all hardware operations, and is provided
without warranty as described in the license.
