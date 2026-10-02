# ECM For Raspberry Pi Installer Project

This repository contains the Raspberry Pi camera installation tools. The new **Transcend | ECM For Raspberry Pi** tool uses a terminal menu to deploy prebuilt binaries. The current candidate is **v0.1.1 / Debian package 0.1.1~rc3-1**.

## Start Here

| Task | Location |
|---|---|
| Review the new tool's features, code, and build process | [Terminal project overview](terminal/README.md) |
| Get the current `.deb` and SHA256 checksum | [rc3 release files](terminal/releases/v0.1.1-rc3/README.md) |
| Read the Traditional Chinese Word manual | [Traditional Chinese manual](terminal/docs/ECM_For_Raspberry_Pi_User_Manual_ZH-TW.docx) |
| Read the English Word manual | [English manual](terminal/docs/ECM_For_Raspberry_Pi_User_Manual_EN.docx) |
| Review the scope of hardware and software validation | [Validation summary](terminal/docs/VALIDATION_SUMMARY.md) |
| Use VS Code to prepare and push a single commit | [Git workflow](docs/GIT_WORKFLOW.md) |
| Review the legacy installer | [Legacy README (English translation)](docs/legacy/README_camera-installer.md) |

## Repository Structure

```text
install-package/
├── README.md                       Repository overview (this file)
├── ECM-Install-Package.code-workspace
├── docs/
│   ├── GIT_WORKFLOW.md             Source Control, single commit, and push instructions
│   └── legacy/                     English translation of the legacy README
├── terminal/                       New terminal-based project
│   ├── ecm/                        Installer Python code
│   ├── packaging/                  Shell/desktop entry points and Debian metadata
│   ├── payload/                    Pinned driver .ko.xz and overlay .dtbo files
│   ├── runtime/                    Pinned libcamera, IPA, and tuning components
│   ├── manifest.json               Environment baseline, artifact versions, and SHA256
│   ├── tools/                      Debian package and archive build tools
│   ├── tests/                      Regression tests
│   ├── licenses/                   Component licenses and source information
│   ├── docs/                       Bilingual Word manuals, screenshots, quick starts, and validation summary
│   └── releases/v0.1.1-rc3/        Existing .deb, SHA256, and release notes
├── usr/                            Legacy camera-installer
├── debian/                         Legacy Debian packaging configuration
├── Makefile                        Legacy build entry point
└── VERSION / CHANGELOG.md           Legacy version and history
```

The root `Makefile`, `VERSION`, and `debian/` still belong to the legacy installer. For the new tool, start in `terminal/` and use its `tools/build_deb.py`. Use the Terminal project's documentation, manifest, and Debian control file as the version references.

## Current Scope

- Baseline environment: Raspberry Pi 5, aarch64, kernel `6.12.25+rpt-rpi-2712`.
- The interactive menu focuses on ECM100 / GC2093 and uses the validated 660 MHz stack.
- ECM300 / IMX675 CLI support, detection, and prebuilt components are retained; its interactive menu entry is currently hidden.
- English is the default on first use. Traditional Chinese is available, and existing language preferences are preserved.
- The `.deb` installs the tool and bundled artifacts. Camera deployment is performed after opening the tool.
- The internal Git repository stores installer code, Word manuals, screenshots, and release artifacts. Word and PNG files are not embedded in the existing `.deb`.
- This update organizes the project and documentation while retaining the existing rc3 `.deb`. Drivers have not been rebuilt, and the validated binaries have not been changed.

## Install and Open on the Pi

Copy the `.deb` and `.sha256` from `terminal/releases/v0.1.1-rc3/` into the same directory on the Pi, then run the following commands from that directory:

```bash
sha256sum -c transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb.sha256
sudo apt install ./transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb
ecm-camera --desktop
```

You can also open **ECM For Raspberry Pi** from the Pi's application menu. If dependencies are missing, `apt` may require network access. This version still requires ABI-compatible camera applications. See the Word manuals for the complete operating instructions.

## Release Status

Image output from the GC2093 660 MHz stack has been confirmed on hardware. The existing rc3 Linux test record contains 180 passing tests. Preparing this Git repository does not mean that all deployment and restore tests have been repeated. Release readiness remains governed by `terminal/manifest.json` and the validation summary.

## Git Workflow

The new branch `Bert_feature/ecm-terminal-installer` is based on `Bert_release/camera-installer_1.0.1`.
Open the repository root or the included `.code-workspace` file to use the existing `origin` through VS Code Source Control.
The changes are planned as **one commit**. After reviewing the documentation and changes, the user will commit and push manually.
