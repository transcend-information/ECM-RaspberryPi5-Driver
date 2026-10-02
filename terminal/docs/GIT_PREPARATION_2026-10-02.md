# Git Working Directory Preparation Record (2026-10-02)

## Repository and Base

- Repository: `git@10.16.2.48:firmware/embedded-camera-module/raspberry-pi/install-package.git`
- Base: `Bert_release/camera-installer_1.0.1`, commit `d6867fca2ec4154be7682e986ae85ad06734cd49`.
- New branch: `Bert_feature/ecm-terminal-installer`.
- Commit plan: combine the program, precompiled artifacts, Word manuals, screenshots, `.deb`, and documentation into one commit.

## Preparation Work

1. Retained the legacy installer at the repository root and its Git history, and added `terminal/`.
2. Replaced the root README with a Traditional Chinese project index during the initial preparation, and initially preserved the original README unchanged under `docs/legacy/`. The current project documentation, including the legacy README, is now translated into English for review. The original legacy README remains available in the base commit's Git history.
3. Updated the Terminal README, Debian documentation, documentation index, validation summary, and rc3 release notes. Corrected outdated references to rc1, `Terminal=true`, the restore menu, and the English manual still being in preparation.
4. Stored the Word manuals in `terminal/docs/` and 16 valid screenshots in `terminal/docs/images/`.
5. Added `terminal/releases/v0.1.1-rc3/` to retain the existing `.deb`, SHA256 file, and release notes. The package was not rebuilt.
6. Configured Git ignore rules to allow the designated rc3 artifact while continuing to exclude other temporary `.deb` files, logs, backups, and caches.
7. Applied binary attributes to the driver, DTBO, runtime, Word manuals, images, and `.deb` to prevent Git line-ending conversion from changing their bytes. Regular source files use LF line endings.
8. Created a VS Code workspace at the repository root and instructions for creating a single commit.

## Preserved Scope

The Terminal tool on this branch uses the existing program and artifacts. The latest changes translate documentation only; they did not change camera behavior or deploy anything to the Pi.
The existing remote history already contains the legacy installer source code and older artifacts, which are retained. External delivery should use the artifacts and manuals for the selected version.

The user will review the documentation before creating the local commit and pushing manually. Branch preparation does not constitute a formal release.
