# Transcend ECM Camera Installer for Raspberry Pi 5

Use ECM Camera Manager to install or switch drivers for Transcend ECM100 and ECM300 camera modules on Raspberry Pi 5. From the Manager, you can preview live video, check the sensor ID and restore a previous camera configuration. The Debian package includes precompiled drivers and device tree overlays.

- **First installation or camera change** — From Home, select `[1] Install / Switch Camera`, choose your camera model and review the recommended package.
- **Driver already active** — From Home, select `[2] Preview`. Press **Enter** for the default mode or enter a mode number to start the preview.

## 1. Supported platforms

ECM Camera Manager runs on Raspberry Pi 5 with a **64-bit ARM operating system (arm64)**. Live preview requires a graphical desktop. The package includes precompiled drivers for the two kernel releases listed below.

### System and camera configurations verified with this release

| Platform and operating system | Kernel release | Camera model | Image sensor | libcamera build |
|---|---|---|---|---|
| Raspberry Pi 5 · Bookworm (arm64) | `6.12.25+rpt-rpi-2712` | ECM100 | GC2093 | `v0.5.2+99-bfd68f78-dirty` |
| Raspberry Pi 5 · Trixie (arm64) | `6.18.60+rpt-rpi-2712` | ECM300 | IMX675 | `v0.8.0+rpt20261104+dirty` |

The Bookworm configuration uses the **compatibility runtime**. The package includes libcamera libraries and tuning files and uses compatible camera applications installed on the Pi. The Trixie configuration uses the **shared system runtime**, which relies on matching libcamera components already installed on the Pi.

Check the architecture and running kernel in a terminal on the Pi.

```bash
uname -m
uname -r
```

`uname -m` should return `aarch64`. To load a precompiled driver, the full release string from `uname -r` must match the driver's target kernel.

## 2. Camera models, packages and preview modes

### Choose a package by camera model

From Home, select `[1] Install / Switch Camera`, then select the camera model you want to install.

```text
[1] ECM100 (GC2093)
[2] ECM300 (IMX675)
[B] Back
```

The Manager recommends a package for the selected model, running kernel and libcamera environment. On the **Review** page, select `[9] Change target package` to view the available packages and choose one manually. Press `Y` to apply the displayed plan.

### Camera specifications and preview settings

| Camera model | Image sensor | Interface | Maximum preview resolution | Target FPS at that resolution |
|---|---|---|---|---|
| ECM100 | GC2093 | MIPI CSI-2 (2 data lanes) | 1080p · 1920 × 1080 | 60 / 30 |
| ECM300 | IMX675 | MIPI CSI-2 (4 data lanes) | 5 MP · 2592 × 1944 | 60 / 30 |

The **ECM100 four-mode driver** offers 1080p and 720p. The **ECM300 six-mode driver** offers 5 MP, QHD and 1080p. Each resolution is available at 60 or 30 FPS. Both drivers default to **mode00**, which requests the camera's highest preview resolution at 60 FPS. See the [preview mode reference](docs/resolutions.md) for mode numbers, fields of view and settings available with earlier drivers.

### Camera connection

Shut down the Raspberry Pi and disconnect power before changing the camera or ribbon cable. Connect either camera to the port labeled **CAM/DISP 1** on the Raspberry Pi 5.

## 3. Installation and preview

### Step 1. Install the Debian package

If you received a `.tar.gz` archive, right-click it, select **Extract Here** and open the extracted folder.

Right-click the `.deb` file, select **Package Install** and follow the prompts. On some desktops, **Package Install** appears under **Open With**.

<details>
<summary><strong>Verify and install from a terminal</strong></summary>

Place the `.deb` and its matching `.deb.sha256` file in the same folder. Open a terminal there and run the following commands. Installation starts only if the SHA-256 check passes.

```bash
sha256sum -c transcend-ecm-terminal_0.2.0~rc5-8+2_arm64.deb.sha256 &&
sudo apt install ./transcend-ecm-terminal_0.2.0~rc5-8+2_arm64.deb
```

</details>

### Step 2. Open ECM Camera Manager

Select **Accessories → ECM For Raspberry Pi** from the Raspberry Pi menu. You can also open the desktop shortcut of the same name or run `ecm-camera` in a terminal.

![The Raspberry Pi Accessories menu highlights ECM For Raspberry Pi.](docs/images/00-open-manager-k612.png)

*Figure 1. Opening ECM For Raspberry Pi from the Raspberry Pi menu on kernel 6.12.25.*

The Manager checks the environment each time it starts. Home shows the camera model, MIPI connection, running kernel, libcamera version and **System Check** result.

![The Manager home screen shows an ECM300 on CAM1 and the running kernel and libcamera versions.](docs/images/01-home.png)

*Figure 2. The Manager home screen. The following steps use ECM300 on kernel 6.18.60.*

### Step 3. Select the camera model

From Home, select `[1] Install / Switch Camera`. **Detected camera** shows the camera the Manager currently detects. Enter `1` for ECM100 or `2` for ECM300 to open the Review page.

![The camera selection page lists ECM100 (GC2093) and ECM300 (IMX675).](docs/images/02-select-camera.png)

*Figure 3. Selecting the camera model to install.*

### Step 4. Review and apply the camera package

On the **Review** page, check the camera model, target kernel, driver, device tree overlay and libcamera runtime. **What happens next** lists the planned changes and indicates whether you need to restart the Pi.

![The Review page shows the target package for ECM300.](docs/images/03-review-installed.png)

*Figure 4. Review the ECM300 package and press `Y` to apply it.*

| Key | Action |
|---|---|
| `9` | Open the package list and select a package manually. |
| `B` | Return to camera selection. |
| `Y` | Apply the current installation plan. |
| `N` or Enter | Cancel this installation. |

If the target kernel differs from the running kernel, the Manager prepares the files for that target. Boot the target kernel, then run **Install / Switch Camera** again to complete installation.

### Step 5. Check the installation result

The Manager checks the environment again after installation. Follow the on-screen result and keep the **Report ID** to look up the operation. If the installation creates a backup, keep the **Backup ID** for recovery.

| On-screen message | Next step |
|---|---|
| `Installed` · `Restart required` | Restart the Pi, then reopen the Manager. |
| `Already installed` · `Restart not required` | Open Preview. |

Run `ecm-camera verify` in a terminal to check that the loaded driver matches the installed package.

To check the sensor ID, open `[3] Troubleshoot → [5] Sensor Info`. **Chip ID** shows the value read by the driver during device initialization. `MATCH` means the reading matches the expected ID. `Not read` means there is no confirmed reading.

### Step 6. Start a preview

From Home, select `[2] Preview`. Enter a mode number to open the preview window, or press **Enter** for the default **mode00**.

![The ECM300 preview menu lists six combinations of resolution and frame rate.](docs/images/04-preview-modes.png)

*Figure 5. In the ECM300 preview menu, press Enter for mode00 at 2592 × 1944 and 60 FPS.*

Click **×** to close the preview. The Manager checks that the camera has been released and returns to the mode list.

| Key | Action |
|---|---|
| Enter | Open mode00. |
| Mode number | Preview at the selected resolution and frame rate. |
| `S` | Use the system preview defaults. |
| `B` | Return to Home. |

#### Preview from a terminal

With Bash integration enabled, open a new interactive Bash terminal. Run `rpicam-hello` or `libcamera-hello` to use mode00 for the active camera. Explicit mode arguments take precedence.

Add `-t 0` to keep the preview running. Press **Ctrl+C** to stop.

```bash
rpicam-hello -t 0
```

## 4. Troubleshooting

| Symptom | What to do |
|---|---|
| Camera not detected | Check the camera model, ribbon cable and **CAM/DISP 1** connection. Open **Troubleshoot → Sensor Info** to check the driver and chip ID. |
| Home shows `record_access_restricted` | The installation record requires elevated access. Check **System Check** and **Camera Device** on Home for the current environment and camera status. |
| Preview options differ from the mode reference | Check the loaded driver version. With an earlier GC2093 driver, press `S` to use the system preview defaults. |
| Installation shows `Busy` | Wait for the active installation to finish, then return to Review and apply the package. |
| Home reports an unfinished update | Select `[R] Recheck` and follow the prompts to resume installation or restore the original backup. |
| Camera busy or preview blank | Close the application using the camera, check that the graphical desktop is available, then retry from the mode list. |
| The previous driver is still active | If the installation result shows **Restart required**, restart the Pi and run `ecm-camera verify`. |
| You need to restore a previous camera configuration | Open **Troubleshoot → Restore backup** and select the matching Backup ID. |

To look up an operation, open `[3] Troubleshoot → [2] Installation Logs` and enter its Report ID.

[Preview mode reference](docs/resolutions.md) · [Repository and package structure](docs/structure.md) · [Changelog](CHANGELOG.md)
