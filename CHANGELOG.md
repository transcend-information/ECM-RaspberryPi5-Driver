# Changelog

This changelog records the legacy `camera-installer` releases. For the Terminal installer, see [terminal/UPDATE_v0.1.1-rc3.md](terminal/UPDATE_v0.1.1-rc3.md).

## [1.0.2] - 2025-11-17

### Added

- `build_libcamera.sh`: Added `LIBCAMERA_REPO` and `LIBCAMERA_TAG` parameters to explicitly select the libcamera source and version.
- `build_libcamera.sh`: Added `git describe --tags --always` to the installation log to record the libcamera version actually built, making troubleshooting and version comparisons easier.

### Changed

- `build_libcamera.sh`: Replaced tracking of `origin/main` with a fixed checkout of `LIBCAMERA_TAG` (default: `v0.5.2+rpt20250903`) to keep installations consistent and reproducible over time.
- `libcamera_patch.sh`: Uses the same `LIBCAMERA_REPO` and `LIBCAMERA_TAG` settings as `build_libcamera.sh` to avoid version differences between scripts.
- Documentation: Updated `VERSION` to `1.0.2` and documented `v0.5.2+rpt20250903` as the default libcamera dependency in the README and installation instructions.

### Fixed

- Fixed libcamera version drift during reinstallation when following the upstream `main` branch. Running the installer again now retains the selected version instead of unexpectedly upgrading libcamera.

## [1.0.1] - 2025-08-14

### Added

- `install_driver.sh`: Added installation to both module directory bases for **GC2093**. If `/lib/modules` and `/usr/lib/modules` resolve to different locations, the module is installed in both to support different distribution layouts.
- `check_installation.sh`: Checks both `/lib` and `/usr/lib` for `gc2093.ko(.xz)` and logs the result for each path.

### Changed

- `install_driver.sh`: Explicitly passes the kernel version from `uname -r` to `depmod` to avoid inconsistent module indexes across environments.
- `switch_sensor.sh`: Improved `config.txt` switching while preserving existing comments and timestamped backups. An existing `dtoverlay=` line is enabled in place when available; otherwise, a new line is appended.
- Documentation: Updated installer filenames and project layout examples to `1.0.1`, with explanations of the two module directory bases and Overlay switching behavior.

### Fixed

- Standardized all script installation targets to `.../kernel/drivers/media/i2c/` to reduce errors caused by manually copying to the wrong path.
- `install_driver.sh`: The IPA JSON check now succeeds when the file is found in any search base, reducing unnecessary rebuilds.

## [1.0.0] - 2025-06-19

### Added

- Initial release.
- One-click installer for GC2093 and IMX675.
- `make wizard`, `make port-*`, `make rollback`, `make uninstall`.
- Desktop integration with a `.desktop` icon and system menu.
- Fully self-contained `.deb` packaging.

### Changed

- Unified script logs under `Log/`.
- Refactored `scripts/` with dry-run support and a mutex lock.

### Fixed

- Proper Overlay cleanup on uninstall.
- Version checking in `env_check.sh`.

## [Unreleased]

### Added

- Extracted `scripts/common.sh` to provide shared logging, error handling, dry-run support, dynamic path detection, and permission checks.
- Added CLI dry-run support (`-n|--dry-run`).
- Combined `install_gc2093.sh` and `install_imx675.sh` into the common `install_driver.sh` installer.
- Rewrote `install_all.sh` to coordinate dependencies, the libcamera build, driver installation, and prompts.
- Refactored `one_click.sh` to simplify argument parsing and use `install_driver.sh`.
- Refactored `wizard.sh` to integrate the script workflows and improve the GUI experience.
- Refactored `switch_sensor.sh` with timestamped backups, argument validation, and dry-run support.
- Added log rotation to automatically remove logs older than seven days.

### Changed

- Updated README features, project layout, and usage instructions.

### Removed

- Removed the duplicate `install_gc2093.sh` and `install_imx675.sh` scripts, which were replaced by `install_driver.sh`.
