# Preview mode reference

The loaded driver determines which preview modes are available. The FPS values below are requested frame rates. The Manager operation log records the measured rate for your preview.

## ECM100 · GC2093 r2

| Mode | Sensor RAW10 | Preview output | FPS | Field of view |
|---|---:|---:|---:|---|
| **mode00 · default** | 1920 × 1080 | 1920 × 1080 | 60 | Full field |
| mode01 | 1920 × 1080 | 1920 × 1080 | 30 | Full field |
| mode02 | 1280 × 720 | 1280 × 720 | 60 | Center crop |
| mode03 | 1280 × 720 | 1280 × 720 | 30 | Center crop |

720p uses the center of the 1080p image, giving a narrower field of view. Switching between 60 and 30 FPS at the same resolution leaves the framing unchanged.

## ECM300 · Six-mode IMX675 drivers

| Mode | Sensor RAW10 | Preview output | FPS | Field of view |
|---|---:|---:|---:|---|
| **mode00 · default** | 2608 × 1964 | 2592 × 1944 | 60 | Full frame, 5 MP |
| mode01 | 2608 × 1964 | 2592 × 1944 | 30 | Full frame, 5 MP |
| mode02 | 2560 × 1440 | 2560 × 1440 | 60 | Nearly centered crop, QHD |
| mode03 | 2560 × 1440 | 2560 × 1440 | 30 | Nearly centered crop, QHD |
| mode04 | 1920 × 1080 | 1920 × 1080 | 60 | Nearly centered crop, 1080p |
| mode05 | 1920 × 1080 | 1920 × 1080 | 30 | Nearly centered crop, 1080p |

**Why do 5 MP and QHD look similar?** At 5 MP the sensor transmits 2608 × 1964 pixels, with an active image of 2592 × 1944. QHD retains about 99% of that active width and 74% of the height. Most of the crop is at the top and bottom.

The six Raspberry Pi settings pair each of three RAW sizes with 60 or 30 FPS. The highest setting in this release is **5 MP at 60 FPS**.

## Previously installed drivers

These entries describe Preview when an earlier driver is already loaded. See the [environment table](../README.md#selectable-environments) for the choices available during installation.

| Loaded driver | Preview behavior |
|---|---|
| Earlier GC2093 | Press `S` for system defaults. Enter attempts mode00 and can fail if the driver does not match. |
| IMX675 `F2AF92DA…` on 6.12 | Enter and `S` both use system defaults. |
| IMX675 `F2AF92DA…` on 6.18 | mode00 uses the full frame. The system selects the frame rate. |
| Company release of IMX675 `1.0.0` | Full frame, QHD and 1080p are available. The system selects the frame rate. |
| IMX675 `1.0.1-sensorinfo1` on 6.18 | Six settings are available. A conflict with the Sony driver occurred during installation of this earlier package. Check the installation result before use. |

Pressing `S` lets the system choose the resolution and frame rate. To request the highest resolution, confirm that the corresponding newer driver is loaded, then select mode00.

[Installation guide](../README.md) · [Changelog](../CHANGELOG.md)
