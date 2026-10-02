# Debian Packaging and Installation

This document describes the behavior of the current **`transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb`** package. The package uses the tool code and precompiled artifacts from `terminal/`. After installing the `.deb`, the operator opens the menu to deploy the camera stack.

## Package Layout

| Path inside the package | Purpose |
|---|---|
| `/usr/lib/transcend-ecm-terminal/` | `launcher.py`, `ecm/`, the manifest, and allowlisted artifacts, documentation, and license files |
| `/usr/bin/ecm-camera` | Command-line and desktop entry point |
| `/usr/share/applications/transcend-ecm-terminal.desktop` | Entry in the desktop applications menu |
| `/usr/share/doc/transcend-ecm-terminal/` | Debian usage instructions, English and Traditional Chinese QUICK_START text files, and license index |

The Word manuals and screenshots in `docs/images/` are maintained with the Git project and **are not embedded in the current `.deb`**. The builder uses an explicit allowlist; it does not copy the entire repository into the package.

## Desktop Entry

The key Desktop Entry settings are:

```ini
Name=ECM For Raspberry Pi
Exec=/usr/bin/ecm-camera --desktop
Terminal=false
Categories=Utility;
```

`Terminal=false` is required by the current implementation: `ecm-camera --desktop` opens the dedicated ECM terminal itself, preventing the desktop from wrapping it in another terminal.

The launcher prefers LXTerminal, retaining the user's existing font family and setting the dedicated ECM configuration to 12 pt. General terminal settings are not modified. If the dedicated configuration cannot be used, it falls back to `x-terminal-emulator` and warns that the font settings may not apply. If no desktop terminal is available, run `ecm-camera` in an existing terminal.

The desktop entry and CLI use the same language preference. English is the default on first use; saved Traditional Chinese or English preferences are retained. Administrative operations and checks that need additional privileges request a password individually. The entire main menu and preview are not run as root.

This is an applications-menu entry; it does not automatically copy a desktop shortcut for every user. It is usually listed under Utilities or Accessories, but the actual category depends on the desktop environment.

## Package Identity and Dependencies

- Package: `transcend-ecm-terminal`.
- Version: `0.1.1~rc3-1`, matching `VERSION` in `tools/build_deb.py`.
- Architecture: `arm64`.
- The current `Maintainer` address using `example.invalid` is an engineering placeholder. An approved maintenance contact must be confirmed before formal delivery.
- This candidate does not replace the legacy `camera-installer` package. The builder prohibits the corresponding `Conflicts`, `Replaces`, and `Breaks` settings.

| Type | Package | Purpose |
|---|---|---|
| Depends | `bash` | Shell entry point |
| Depends | `python3 (>= 3.9)` | Python tool and standard library |
| Depends | `sudo` | Privilege elevation after an explicit action |
| Depends | `kmod` | Module information, resolution, and `depmod` |
| Depends | `libc-bin` | ABI/library checks and cache updates |
| Depends | `coreutils` | Basic system commands |
| Depends | `procps` | Check for camera processes in use |
| Depends | `util-linux` | `dmesg` diagnostics |
| Depends | `initramfs-tools-core` | Check for module conflicts in an existing initramfs |
| Recommends | `v4l-utils` | Camera topology diagnostics; collection is marked as partial if unavailable |
| Suggests | `x-terminal-emulator` | Desktop terminal launcher |

Partner deployment does not require GCC, Git, Meson, kernel headers, or `dtc`. `vcgencmd` is optional for diagnostics; its data is marked as unavailable if the tool is missing.

Working, ABI-compatible camera applications and the system libraries needed by the runtime are still required. This package does not provide a complete offline installation of rpicam-apps and OS dependencies for a fresh system.

## Installation and Use

Run from the directory containing the `.deb`:

```bash
sha256sum -c transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb.sha256
sudo apt install ./transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb
ecm-camera --desktop
```

From an existing terminal or SSH session, run:

```bash
ecm-camera
ecm-camera check --sensor gc2093 --details
```

IMX675 CLI support and automatic detection remain available, but ECM300 is temporarily hidden from the rc3 interactive menu. Whether `apt` needs network access depends on whether the declared dependencies are already installed or cached.

## Installation, Upgrade, and Removal Effects

- The package has no maintainer scripts that perform sensor operations.
- Installing or upgrading the `.deb` updates only the tool, bundled candidate artifacts, and launchers. It does not automatically deploy drivers, switch overlays, update the libcamera stack currently in use, start the camera, or reboot.
- Camera artifacts are backed up and deployed according to the check results only after the user runs the corresponding tool operation.
- Files deployed to `/lib/modules/.../updates/transcend/`, `/boot/firmware/overlays/`, and `/usr/local/` are not directly managed as files owned by this `.deb`.
- The package does not include `/var/lib/transcend-ecm`, `/var/backups/ecm-terminal`, runtime logs, or user photos. Removing the tool does not delete these results or automatically restore the camera configuration.
- Restore is not currently in the main menu. The `ecm-camera restore` CLI remains available. If restoration is needed, use the corresponding backup workflow while the tool is still available. Detailed hardware restore validation remains pending.

## Engineering Builds

From the repository's `terminal/` directory, run on Linux with Python 3, `dpkg-deb`, and `desktop-file-validate` available:

```bash
python3 -B tools/build_deb.py --output-dir artifacts/local-build --engineering
```

Use a new output directory for each build. The builder validates the artifact SHA256 values in the manifest, package identity, and Desktop Entry, then extracts the package to check the file list, contents, and permissions. It does not recompile sensors or libcamera.

The formal release gates in `manifest.json` are not all complete, so `--engineering` is required. Repackaging is not guaranteed to produce the same whole-package SHA256 as the existing artifact because timestamps are not yet fixed.

## Validation and Remaining Work

The existing rc3 record includes 180 passing Linux tests, package extraction and permission checks, an APT upgrade simulation, and diagnostic checks. The summary is in `docs/VALIDATION_SUMMARY.md`.

The latest package still needs a complete hardware workflow after installation or upgrade, restore testing, and formal delivery records. Updating this documentation and adding the existing artifacts to Git did not rebuild or install the package, operate the Pi, or mark any release gates complete.
