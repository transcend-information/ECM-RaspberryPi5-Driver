# v0.1.1-rc3 Release Notes

- Displayed tool version: `v0.1.1`.
- Debian candidate version: `0.1.1~rc3-1`.
- Status: candidate package. Formal delivery gates remain defined by `manifest.json`.

## User-Visible Changes in rc3

- English is the default for new users and invalid language preferences. Saved Traditional Chinese and English preferences are retained. Select `9 → 1` for Traditional Chinese or `9 → 2` for English.
- Desktop font notices and error-window close prompts follow the same language preference and command-line override.
- Selection screens for installation, switching, and cases where automatic detection is unavailable list only **ECM100 / GC2093**. An invalid option prompts the user to choose again.
- IMX675 automatic detection, actual status reporting, CLI functions, driver, DTBO, and libcamera stack remain available.
- The dedicated ECM window retains the system font family and the 12 pt setting. A notice is shown when a fallback terminal cannot apply the font settings.
- English and Traditional Chinese plain-text quick starts were added and are installed under `/usr/share/doc/transcend-ecm-terminal/`.

## Retained Features

- Simplified main menu: install or switch camera, preview/capture, checks and maintenance, change language, and exit.
- Deployment using precompiled `.ko.xz`, `.dtbo`, and matching libcamera artifacts. GC2093 uses the verified 660 MHz stack; 396 MHz experimental artifacts are excluded.
- Continuous preview until Ctrl+C, and capture after approximately 5 seconds of preview. The default photo directory is `~/Pictures/ECM`.
- Environment comparison, verification after reboot, independent libcamera updates, backup records, and diagnostic ZIP export.
- Interactive checks that need privileges explain why and prompt for a password, preventing unreadable records from being misreported as missing data.

## Main Code Changes

| Location | Purpose |
|---|---|
| `ecm/preferences.py` | English default and saved preferences |
| `ecm/cli.py` | Sensors visible in interactive selection, language menu, and function menus |
| `packaging/ecm-camera` | Language used by desktop launcher prompts |
| `tools/build_deb.py`, `packaging/debian/control` | rc3 package version and plain-text manual allowlist |
| `manifest.json` | Updated release_id; existing profiles and runtime artifacts retained |
| `tests/test_preferences.py`, `tests/test_ui_workflow.py` | Regression checks for language handling and hidden options |

## Documentation and Git Preparation on 2026/10/02

This section records documentation and archival work after the rc3 build. It did not change the driver, DTBO, or libcamera, or rebuild the package.

- Initial English and Traditional Chinese Word manuals were completed and subsequently edited by the user. The current files are synchronized in `docs/`:
  - `ECM_For_Raspberry_Pi_User_Manual_EN.docx`
  - `ECM_For_Raspberry_Pi_User_Manual_ZH-TW.docx`
- Original operation screenshots are organized in `docs/images/`. Word files and PNGs are maintained in Git and are not embedded in the existing `.deb`.
- `docs/QUICK_START_en.txt` and `docs/QUICK_START_zh-TW.txt` are retained as inputs for the existing rc3 build.
- The Traditional Chinese engineering overview and Debian instructions were updated to correct the earlier rc1 version number, `Terminal=true` setting, and description of restore in the main menu. English translations of the project documentation were subsequently provided.
- The existing candidate `.deb` and `.deb.sha256` are stored in `releases/v0.1.1-rc3/` for inclusion in Git.
- The new tool remains under `terminal/` in the repository; the legacy installer's original structure is retained.
- The current plan combines the tool, precompiled artifacts, Word files, PNGs, documentation, and candidate `.deb` into a single commit. Committing and pushing are subsequent operations; this document does not indicate that either has been completed.

## Existing rc3 Validation Record

rc3 tests and packaging were previously completed in a separate directory on the Pi. The Linux automated test result was **180 passed, 0 failures, and 0 skips**. Coverage included:

- Environment reports as a regular user and as root.
- Passive checks of the GC2093 module, binding, Device Tree, and runtime stack.
- Diagnostic ZIP integrity and ownership by the original user.
- Debian package extraction, content and permission checks, and an APT upgrade simulation.
- English defaults after extraction, GC2093-only interactive selection, and retention of IMX675 CLI support and artifacts.

See [docs/VALIDATION_SUMMARY.md](docs/VALIDATION_SUMMARY.md) for the summary. Historical evidence in the full local engineering project is stored separately in `records/ui011rc3-pi/` and `records/ui011rc3-release.json`. The full raw hardware records are not included in the Git candidate contents.

Image verification of the original camera stack and these automated tests are separate validation activities. The rc3 tests above did not redeploy a sensor, reboot the Pi, or run an image preview. This Git and documentation preparation also added no new hardware operations. The user subsequently edited the Word files; synchronizing them does not mean their revised layouts were visually validated again.

## Remaining Work

- Complete the evidence for deployment, verification after reboot, and image operations using the latest Terminal package.
- Complete hardware backup and restore validation.
- Confirm the licensing, source-offer, and maintenance-contact records required for formal delivery.
- Retain the incomplete gates in `manifest.json`: `terminal_hardware_deployment`, `restore_on_hardware`, and `licenses_and_source_offer_review`. This documentation work does not change those statuses.
