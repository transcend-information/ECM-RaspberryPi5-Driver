# Changelog

## `0.2.0~rc6-5`

- ECM100 previews now work with Raspberry Pi OS libcamera 0.8.0 and rpicam-apps 1.15.x on `6.18.60+rpt-rpi-2712`. The camera installation deploys GC2093 tuning and a private PiSP IPA. Manager and the interactive Bash launcher select that IPA for the bound GC2093. A backup restore and repeat installation were verified on the board.
- After ordinary reboots, bare `rpicam-hello` in a new Bash and Enter in Manager both opened mode00. Bookworm / ECM300 delivered 2592 × 1944 at about 60 FPS. Trixie / ECM100 delivered 1920 × 1080 at 59.98 FPS. All measured previews exited normally and released the camera.

The [rc6-5 release directory](terminal/releases/v0.2.0-rc6-5/) contains the arm64 Debian package and its SHA-256 checksum.

## `0.2.0~rc6-4`

### Changed

- Installation now follows **camera model → target environment → install**. The selector shows the detected kernel and libcamera build. Choosing an environment starts the transaction and records differences from the running system.
- A target selected for another kernel is recorded on the same root filesystem. When that exact kernel boots, a systemd service applies and verifies the selection. A further boot into that kernel may be required to load a newly installed module or firmware overlay.
- Home, camera selection, environment selection and preview now separate status information from the available actions. Environment selection shows both complete kernel releases.

### Added

- ECM300 on `6.18.60+rpt-rpi-2712` supports the Raspberry Pi OS libcamera 0.8.0 and rpicam-apps 1.15.x stack. The installer backs up and deploys the IMX675 PiSP tuning file in the same transaction as the driver and overlay. The Manager and interactive Bash integration use full-field mode00 and align the CSI-2 metadata format when needed.

### Verification and known limitations

- **Bookworm / ECM100** — On 6.12.25, upgrading the Manager over an existing matching camera configuration preserved the active driver and passed all five verification checks.
- **Trixie / ECM300** — On 6.18.60, a first installation on the distribution camera stack followed by an ordinary reboot produced `0x7615 MATCH`. Manager mode00 displayed 2592 × 1944 at 59.6 FPS (143 displayed, 2 dropped). After a separate ordinary reboot, `rpicam-hello` as the first camera command in Bash displayed the same resolution at 60.0 FPS, then exited normally.
- The Trixie terminal preview segfaulted on one of two manual window-close attempts. The repeat manual close and previews left to finish at the default timeout exited with status 0.
- A physical transition between the two supported kernels on the same root filesystem remains unverified for this release.

## `0.2.0~rc5-8+2` · Internal engineering candidate

### Added

- ECM300 on kernel 6.18.60 now has IMX675 driver `1.0.2-ecm3001` with the dedicated device tree identifier `transcend,ecm300-imx675`. The system Sony driver remains available to other devices.
- For ECM300 on the matching kernel, Auto prefers the new six-mode driver when the installed shared libcamera 0.8 components pass the compatibility checks. Press `9` to choose another package. Installation requires confirmation with `Y`.
- Failed operations have a separate log retention limit so repeated successful previews do not displace earlier error reports.

### Fixed

- On 6.18 with ECM300, the Manager and both `hello` commands check the CSI-2 metadata format before capture. If the device is idle and the formats show the known mismatch, they align the formats and read them back. This resolves a failure to deliver the first frame.
- On 6.12 with ECM100, a matching runtime uses a patched private preview library to prevent intermittent crashes when the window closes. Sensor timing is unchanged.
- `ecm-camera verify` selects the package to check using the loaded driver's identity. It checks the files on disk, device binding and runtime separately.
- On 6.12, the generic UIO module no longer triggers a false camera driver conflict. A genuine conflict still stops installation and displays an error.

### Release contents

The [Manager release for rc5-8+2](terminal/releases/v0.2.0-rc5-8+2/) includes the Debian package and checksum. The package includes selectable drivers and camera runtimes for earlier kernels.

### Known limitations

- On 6.18 with ECM300, the application reported five dropped frames in one short 5 MP preview at 60 FPS. It reported zero in the five-minute run and in each of two follow-up runs. The application counter alone cannot establish whether the sensor lost frames.
- After a driver upgrade for the same camera model, `activation_pending` may still read `false` before reboot. Follow the Manager's restart prompt, then run `ecm-camera verify`.
- Desktop preview was verified. Physical HDMI output remains unverified.

[Installation guide](README.md) · [Preview mode reference](docs/resolutions.md)
