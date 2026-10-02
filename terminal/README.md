# Transcend ECM For Raspberry Pi: Terminal Installation Tool

This camera installation and diagnostics tool runs on the Raspberry Pi desktop or in a terminal. Its numbered menus let operators install a camera stack, switch between installed cameras, check images, and export diagnostic data.

The displayed tool version is **v0.1.1**, and the Debian candidate package version is **0.1.1~rc3-1**. Release readiness is defined in [manifest.json](manifest.json). It currently has `partner_release_ready=false`; hardware deployment, restore testing, and licensing/source-offer records still need to be completed.

## Where to Start

- Operator instructions: [Traditional Chinese Word manual](docs/ECM_For_Raspberry_Pi_User_Manual_ZH-TW.docx) and [English Word manual](docs/ECM_For_Raspberry_Pi_User_Manual_EN.docx).
- Changes in this version: [v0.1.1-rc3 release notes](UPDATE_v0.1.1-rc3.md).
- Packaging workflow: [Debian packaging and installation](packaging/debian/README.md).
- Validation scope: [Existing rc3 validation summary](docs/VALIDATION_SUMMARY.md).
- Existing installation artifacts: the `.deb` and `.deb.sha256` files in `releases/v0.1.1-rc3/`.

## Target Environment and Sensors

| Item | Current baseline |
|---|---|
| Board | Raspberry Pi 5 |
| Architecture | aarch64 / arm64, 64-bit |
| Kernel | `6.12.25+rpt-rpi-2712` |
| Recorded OS environment | Debian 12, glibc 2.36 |
| Camera configuration | Single camera, CSI1 |
| Interactive menu | ECM100 / GC2093 |
| GC2093 stack | 660 MHz, 2 lanes, 1928 × 1088 / RAW10 |
| IMX675 stack | Driver, DTBO, runtime, CLI, and automatic detection retained; temporarily hidden from the interactive menu |

The GC2093 396 MHz experimental stack is not included in this project's delivery artifacts. The engineering parameters above are for maintainer verification; the everyday menus focus on product names and status.

The kernel, architecture, and camera software actually loaded must be compatible. The tool records ordinary differences as warnings. Major issues, such as missing required files, failed integrity checks, or incompatible modules, block the affected deployment operation. This is not a universal driver package for arbitrary kernel versions.

## Project Structure

This directory is located under `terminal/` in the existing `install-package` repository. The legacy installer's `usr/`, `debian/`, and root-level build entry points are retained.

```text
terminal/
├─ README.md                    Engineering overview and scope
├─ UPDATE_v0.1.1-rc3.md          Changes and validation scope for this version
├─ launcher.py                  Python command entry point
├─ install.sh                   Shell command entry point
├─ manifest.json                Stacks, target paths, SHA256, and release gates
├─ ecm/                         Menus, deployment, checks, imaging, diagnostics, backups
├─ payload/                     Precompiled sensor modules and overlays
├─ runtime/                     Matching libcamera, IPA, proxy, and tuning files
├─ packaging/                   ecm-camera entry point and Debian package settings
├─ tools/                       Debian and archive packaging tools
├─ tests/                       Automated tests
├─ docs/                        Bilingual Word manuals, quick starts, validation summary
│  └─ images/                   PNG screenshots for the manuals
├─ licenses/                    License information for bundled components
└─ releases/
   └─ v0.1.1-rc3/               Existing candidate .deb and SHA256 file
```

### Main Source Files

| Location | Purpose |
|---|---|
| `ecm/cli.py` | Numbered menus, command parsing, action dispatch, and privilege prompts |
| `ecm/environment.py` | Environment and camera stack checks, differences, and blockers |
| `ecm/deploy.py` | Installation, switching, and update planning and execution |
| `ecm/transaction.py` | Transactions, backups, overlay configuration, and restore |
| `ecm/camera.py` | Preview and capture |
| `ecm/diagnostics.py` | Diagnostic data collection and ZIP export |
| `ecm/preferences.py` | Default language and user preferences |
| `ecm/desktop.py` | Dedicated ECM terminal launcher and 12 pt font settings |
| `tools/build_deb.py` | Debian package builder and content allowlist |

## Installation and Launch

On a Raspberry Pi that meets the target requirements, change to the directory containing the `.deb` and run:

```bash
sha256sum -c transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb.sha256
sudo apt install ./transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb
ecm-camera --desktop
```

You can also open **ECM For Raspberry Pi** from the desktop applications menu. If you are already working in a terminal or over SSH, run `ecm-camera` to open the menu.

Installing the `.deb` sets up the tool, desktop entry, and bundled artifacts. Camera deployment, overlay switching, and libcamera updates must be explicitly run within the tool. Package installation itself does not load modules, start the camera, or reboot the system.

`apt` may need to download dependencies that are not installed. This package does not provide a complete offline installation of rpicam-apps and OS dependencies for a fresh system. Working, ABI-compatible camera applications and system libraries are still required.

## Menu Functions

| Main menu | Functions |
|---|---|
| 1. Install or switch camera | One-click camera installation/update; switch installed camera |
| 2. Preview / capture | Continuous preview; capture after approximately 5 seconds of preview |
| 3. Checks and maintenance | Environment check; verification after reboot; libcamera update; diagnostic export |
| 9. Change language | Traditional Chinese; English |
| 0. Exit | Close the tool |

- English is the default on first use or when the saved language preference is invalid. Previously selected Traditional Chinese or English preferences are retained. Select `9 → 1` for Traditional Chinese or `9 → 2` for English.
- Preview runs until Ctrl+C is pressed. Captured photos are saved to `~/Pictures/ECM` by default.
- Diagnostic ZIP files are saved to `~/ECM-Reports` by default. Operators provide them to maintainers themselves.
- The desktop entry prefers LXTerminal. It retains the existing font family and sets the size to 12 pt in the dedicated ECM configuration. When a fallback terminal is used, a message explains that the font settings may not apply.
- The terminal menu works over SSH. A preview window still requires an available desktop display environment.
- Restore is not currently listed in the main menu. The `ecm-camera restore` CLI remains available for subsequent validation and maintenance.

## Artifact Deployment and Source Code Scope

The tool deploys the precompiled `.ko.xz`, `.dtbo`, and libcamera runtime artifacts specified in the manifest. It does not compile sensor source code on the partner's system.

Modules are deployed to `/lib/modules/<kernel>/updates/transcend/`, and overlay names use the `_transcend` suffix. libcamera is checked against the matching files and installation records. The decision to retain or update libcamera is independent of driver deployment.

The installation tool's Python and Shell source code is readable in both the repository and the package. Sensor C/C++, DTS, and libcamera engineering source are maintained separately and are not delivered through the current Terminal package allowlist. The legacy installer in the existing repository may contain other source code, so distributing the `.deb` and granting access to the entire repository have different delivery scopes.

## Engineering Tests and Repackaging

On Linux or the reference Pi, run from `terminal/`:

```bash
python3 -B -m unittest discover -s tests -v
python3 -B tools/build_deb.py --output-dir artifacts/local-build --engineering
```

The build environment also requires `dpkg-deb` and `desktop-file-validate`. Use a new output directory for each build; the builder does not overwrite existing artifacts with the same names.

The builder checks the fixed artifact SHA256 values, package file list, contents, and permissions. This step repackages the tool and artifacts; it does not compile sensors or libcamera. Word files and PNGs are stored in Git for maintenance. The current `.deb` includes only the allowlisted plain-text quick starts, not the Word files or PNGs.

Package timestamps are not fixed, so a rebuilt `.deb` is not guaranteed to have the same SHA256 as the existing artifact. Use the new output and build report. Do not regenerate the rc3 manifest with the historical `assemble_reference.py` script.

## Validation Status

The existing rc3 Linux record reports **180 tests passed, 0 failures, and 0 skips**, along with environment checks, passive camera status checks, diagnostic ZIP checks, and Debian package content checks. See the [validation summary](docs/VALIDATION_SUMMARY.md).

The user previously confirmed continuous images and acceptable color and brightness with the GC2093 660 MHz stack. Organizing the repository structure, Traditional Chinese documentation, Word files, PNGs, and existing `.deb` did not constitute another Pi installation or image test, and did not rebuild the package. English translations of the project documentation were subsequently provided.

The remaining gates in `manifest.json` are `terminal_hardware_deployment`, `restore_on_hardware`, and `licenses_and_source_offer_review`. The engineering build flag remains required until the corresponding evidence is complete. Documentation updates or Git commits alone do not establish formal release readiness.
