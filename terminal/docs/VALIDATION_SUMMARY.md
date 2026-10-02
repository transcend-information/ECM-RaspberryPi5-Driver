# rc3 Validation Summary

Package: `transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb`

Existing artifact SHA256: `6d380cc3c2a30d9463a735cfe4133bcd094da7fb6e088f2ca19b97270df55971`

## Existing Validation Records

The previous rc3 Linux test run on the Pi completed with 180 tests passed, 0 failures, and 0 skipped tests. Coverage included:

- Environment checks as a regular user and as an administrator.
- Passive verification of the GC2093 module, Device Tree, runtime identity, and driver binding status.
- Diagnostic ZIP integrity and ownership of the exported file.
- Debian package extraction, contents, file modes, and an apt upgrade simulation.
- The extracted tool's English default for new users, a GC2093-only interactive selector, and retention of the IMX675 CLI and artifacts.

The GC2093 660 MHz stack has an existing user confirmation of continuous video with acceptable color and brightness. Passing passive checks and automated tests does not constitute a new image-quality validation.

## Scope of This Git Preparation

This work retains the previously validated program and binary artifacts. The initial preparation organized Traditional Chinese READMEs and Git workflow documentation, bilingual Word manuals, screenshots, and the existing `.deb`. English translations of the Markdown documentation are now provided for review.
This work did not rebuild the driver, recreate the `.deb`, install anything on the Pi, or capture new images.

The Word manuals were revised by the user after the previous translation and layout review. Their original bytes are preserved here; this does not imply that the subsequent edits have undergone another page-layout review.

## Outstanding Release Requirements

The following gates remain pending in `manifest.json`:

- `terminal_hardware_deployment`
- `restore_on_hardware`
- `licenses_and_source_offer_review`

The current setting is `partner_release_ready=false`, and builds still use `--engineering`. Updating documentation, adding files to Git, or completing a commit does not automatically satisfy these requirements.

## Manual Identity

- EN SHA256: `95a30c0cb4f4ddcc753e028d2653e45fda13ce8257ec888410ecaf208ceaa330`
- ZH-TW SHA256: `86389468cd767a22dcb70cfcbd244f30ecbfc6211ee735eea610bdb884d14962`
