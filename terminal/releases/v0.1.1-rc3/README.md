# v0.1.1-rc3 Artifacts

This directory contains the existing rc3 `.deb`. Git preparation did not rebuild the package or change the driver, DTBO, or runtime.

| File | Purpose |
|---|---|
| [transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb](transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb) | Tool installer for Pi 5 ARM64 |
| [transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb.sha256](transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb.sha256) | SHA256 integrity verification |

- Size: 883,748 bytes.
- SHA256: `6d380cc3c2a30d9463a735cfe4133bcd094da7fb6e088f2ca19b97270df55971`.
- Package version: `0.1.1~rc3-1`; displayed tool version: `v0.1.1`.
- Environment baseline: Raspberry Pi 5, aarch64, kernel `6.12.25+rpt-rpi-2712`.
- Status: release candidate. Formal delivery requirements remain governed by the manifest and validation summary.

## Installation

Open a terminal in the download directory on the Pi and run:

```bash
sha256sum -c transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb.sha256
sudo apt install ./transcend-ecm-terminal_0.1.1~rc3-1_arm64.deb
ecm-camera --desktop
```

The `.deb` installs the tool; camera deployment is started from its menu. Existing system dependencies and camera applications must still pass the tool's checks.

## Documentation

- [Traditional Chinese Word manual](../../docs/ECM_For_Raspberry_Pi_User_Manual_ZH-TW.docx)
- [English Word manual](../../docs/ECM_For_Raspberry_Pi_User_Manual_EN.docx)
- [Validation summary](../../docs/VALIDATION_SUMMARY.md)

The Word manuals and screenshots are stored in the Git documentation directory and are not embedded in the existing `.deb`. A rebuilt package may have different timestamps, so its complete package SHA256 is not guaranteed to match this existing artifact.
