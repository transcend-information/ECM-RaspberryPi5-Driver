# Camera Installer for Raspberry Pi - Legacy README

This is an English translation of the legacy README. Its version information, package examples, and project layout describe the original installer; they are retained as historical reference. For the current Terminal tool, see [the repository README](../../README.md) and [terminal/README.md](../../terminal/README.md). The original Chinese README remains available in the base branch's Git history.

A **camera driver installation wizard** for Raspberry Pi, supporting one-click installation, removal, and driver switching for **GC2093** and **IMX675**.

- CLI dry-run mode (`-n|--dry-run`) previews actions without executing them.
- Detects `/boot/firmware/config.txt` or `/boot/config.txt` dynamically.
- Automatically removes logs older than seven days.
- Provides a `.deb` package and the `camera-wizard` GUI.
- Uses **`raspberrypi/libcamera` tag `v0.5.2+rpt20250903`** as the fixed base version, checked out by the installation scripts.

## Features

- Graphical installation wizard (`camera-wizard`).
- GC2093 and IMX675 driver installation and switching.
- Automatic Overlay switching.
- CLI dry-run support (`-n|--dry-run`).
- Dynamic configuration path detection.
- Automatic cleanup of logs older than seven days.
- `.deb` packaging with desktop and application menu integration.
- Detailed installation and error logs.

## libcamera Version Policy

The installer obtains source code from `https://github.com/raspberrypi/libcamera.git` and checks out a fixed tag instead of following upstream `main`:

```text
LIBCAMERA_TAG = v0.5.2+rpt20250903
```

Each run of `build_libcamera.sh`:

1. Checks for `libcamera/` and clones it if missing.
2. Updates tags with `git fetch --all --tags`.
3. Uses `git checkout` and `git reset --hard` to select `v0.5.2+rpt20250903`.
4. Applies JSON, cam_helper, and sensor property changes from `drivers/` and `libcamera_patch/`, then builds and installs libcamera.

The installation log includes `git describe --tags --always` so the version actually used can be traced later.

## Installation

The filenames below are historical examples retained from the original README.

### A. Install the `.deb` package

```bash
sudo dpkg -i camera-installer_1.0.0_arm64.deb
```

After installation, launch the tool from the desktop application menu or run:

```bash
camera-wizard
```

### B. Install from the source archive

```bash
tar zxvf camera-installer-1.0.0.tar.gz
cd camera-installer-1.0.0
make wizard
```

## Common Commands

Run these commands from the legacy project's root directory:

```bash
make env-check         # Check the environment
make wizard            # Open the installation wizard
make port-gc2093       # Install the GC2093 driver
make port-imx675       # Install the IMX675 driver
make switch-gc2093     # Switch to the GC2093 Overlay
make switch-imx675     # Switch to the IMX675 Overlay
make rollback          # Roll back libcamera changes
make uninstall         # Remove drivers and restore settings
make release           # Build the tar.gz release
make deb               # Build the .deb package
make clean             # Remove build and log temporary files
```

## Original Project Layout

The following layout is reproduced from the original documentation:

```text
camera-installer/
├── Makefile                  # Entry points: env-check, wizard, port-*, clean, etc.
├── VERSION                   # Version number
├── README.md                 # Project documentation
├── CHANGELOG.md              # Release history
├── scripts/                  # Installation and workflow scripts
│   ├── common.sh             # Shared logging, error handling, dry run, permissions
│   ├── env_check.sh          # Environment checks
│   ├── build_libcamera.sh    # libcamera build
│   ├── install_driver.sh     # Common driver installer
│   ├── install_all.sh        # One-click full installation
│   ├── uninstall_drivers.sh  # Driver removal
│   ├── rollback.sh           # libcamera rollback
│   ├── one_click.sh          # CLI dispatcher
│   ├── switch_sensor.sh      # Overlay switching
│   └── wizard.sh             # whiptail wizard
├── drivers/                  # Sensor driver files: GC2093 and IMX675
├── libcamera_patch/          # libcamera modifications
├── debian/                   # Debian packaging metadata
├── camera-installer_1.0.0_arm64.deb
└── camera-installer-1.0.0.tar.gz
```

## Desktop Integration

Installing the `.deb` adds:

- `/usr/bin/camera-wizard`: launch command.
- `/usr/share/applications/camera-wizard.desktop`: desktop application entry.
- A **Camera Installer** entry in the application menu.

## Release Information

See [CHANGELOG.md](../../CHANGELOG.md) for release details.

- Version recorded in the original README: `1.0.2`.
- Release date: 2025-11-17.
- libcamera base: `v0.5.2+rpt20250903` from `raspberrypi/libcamera`.

## Developer Commands

```bash
make release     # Build the tarball
make deb         # Build the Debian package

# Check the installed libcamera version
pkg-config --modversion libcamera

# Check project version information from the project root,
# if the Makefile provides the info target
make info
```

The `.deb` can be copied to a test environment and installed with `sudo dpkg -i ...` to check its behavior.
