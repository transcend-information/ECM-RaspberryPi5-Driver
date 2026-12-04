# Changelog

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

This branch keeps only the current [Manager release](terminal/releases/v0.2.0-rc5-8+2/). The package still includes selectable drivers and camera runtimes for earlier kernels.

### Known limitations

- On 6.18 with ECM300, the application reported five dropped frames in one short 5 MP preview at 60 FPS. It reported zero in the five-minute run and in each of two follow-up runs. The application counter alone cannot establish whether the sensor lost frames.
- After a driver upgrade for the same camera model, `activation_pending` may still read `false` before reboot. Follow the Manager's restart prompt, then run `ecm-camera verify`.
- Desktop preview was verified. Physical HDMI output remains unverified.

[Installation guide](README.md) · [Preview mode reference](docs/resolutions.md)
