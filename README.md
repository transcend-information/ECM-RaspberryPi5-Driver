# ECM Camera Manager for Raspberry Pi 5

**Multi-model edition · `0.2.0~rc5-8+2` · Internal engineering candidate**

ECM Camera Manager supports the ECM100 (GC2093) and ECM300 (IMX675) MIPI cameras on Raspberry Pi 5. Use it to install or switch camera drivers, preview live video, check the sensor ID and restore a backup. The package includes prebuilt kernel modules and device tree overlays, so you do not need to compile a driver on the Pi.

- **First installation or camera change** — Open `[1] Install / Switch Camera`, select the model and review the recommended package.
- **Driver already active** — Open `[2] Preview`. Press Enter for the default mode or type a mode number.

[Download the Debian package and checksum](terminal/releases/v0.2.0-rc5-8+2/) · [Changelog](CHANGELOG.md)

## 1. Supported platforms

Use a **Raspberry Pi 5 running a 64-bit ARM operating system (arm64)**. Live preview requires a graphical desktop.

Check the architecture and running kernel in a terminal on the Pi.

```bash
uname -m
uname -r
```

`uname -m` should return `aarch64`. To load a prebuilt driver, the entire kernel release string from `uname -r` must match the driver's target kernel.

### Hardware configurations verified for this build

| Kernel | Camera | Driver | libcamera | Highest preview setting |
|---|---|---|---|---|
| `6.12.25+rpt-rpi-2712` | ECM100 | GC2093 r2 | Compatibility 0.5.2 | 1920 × 1080 at 60 FPS |
| `6.18.60+rpt-rpi-2712` | ECM300 | IMX675 `1.0.2-ecm3001` | Shared system 0.8 | 2592 × 1944 at 60 FPS |

Shared system libcamera 0.8 requires matching camera components already installed on the Pi. The compatibility runtimes include libraries and tuning files. The Pi must still provide compatible camera applications.

## 2. Camera models, wiring and preview modes

**Shut down the Pi and disconnect power before changing the camera or ribbon cable.** Connect the camera to the **CAM/DISP 1** port on the Raspberry Pi 5.

| Camera | Sensor | MIPI CSI-2 data lanes | Default preview output |
|---|---|---|---|
| ECM100 | GC2093 | 2 lanes | 1080p · 1920 × 1080 at 60 FPS |
| ECM300 | IMX675 | 4 lanes | 5 MP · 2592 × 1944 at 60 FPS |

### Preview modes

The **Preview** menu shows the output resolution and requested frame rate. With the four-mode ECM100 and six-mode ECM300 drivers, **mode00** is the default for both cameras.

Each cell lists the mode numbers for **60 FPS / 30 FPS**, in that order.

| Camera | 5 MP · 2592 × 1944 | QHD · 2560 × 1440 | 1080p · 1920 × 1080 | 720p · 1280 × 720 |
|---|---|---|---|---|
| ECM100 | — | — | **00** / 01 | 02 / 03 |
| ECM300 | **00** / 01 | 02 / 03 | 04 / 05 | — |

For QHD on ECM300, enter `2` for 60 FPS or `3` for 30 FPS. See the [preview mode reference](docs/resolutions.md) for fields of view and older driver options.

## 3. Installation and preview

### Step 1. Install the Debian package

If you received a `.tar.gz` archive, right-click it, select **Extract Here** and open the extracted folder.

Right-click the `.deb` file, select **Package Install** and follow the prompts. On some desktops, **Package Install** appears under **Open With**.

<details>
<summary>Verify and install from a terminal</summary>

Place the `.deb` and its matching `.deb.sha256` file in the same folder. Open a terminal there and run the following commands. Installation starts only if the SHA-256 check passes.

```bash
sha256sum -c transcend-ecm-terminal_0.2.0~rc5-8+2_arm64.deb.sha256 &&
sudo apt install ./transcend-ecm-terminal_0.2.0~rc5-8+2_arm64.deb
```

</details>

### Step 2. Open the Manager

Choose **Accessories → ECM For Raspberry Pi** from the Raspberry Pi menu. You can also open the desktop shortcut of the same name or run `ecm-camera` in a terminal.

![The Accessories menu highlights ECM For Raspberry Pi beside a red T icon.](docs/images/00-open-manager-k612.png)

*Figure 1. ECM For Raspberry Pi in the Raspberry Pi 5 menu on kernel 6.12.25.*

The Manager checks the environment each time it starts. Home shows the camera model, MIPI connection, running kernel and libcamera version.

![Home shows ECM300 on CAM1 with four MIPI lanes, kernel 6.18.60 and libcamera 0.8.](docs/images/01-home.png)

*Figure 2. System Check shows Ready with ECM300 on CAM1. The following steps use ECM300 on kernel 6.18.60.*

### Step 3. Select the camera model

On Home, choose **`[1] Install / Switch Camera`**. **Detected camera** identifies the camera currently connected. Enter `1` or `2` to choose the model you want to install.

![The camera selection page lists ECM100 (GC2093) and ECM300 (IMX675).](docs/images/02-select-camera.png)

*Figure 3. Select `[2] ECM300 (IMX675)` to open Review.*

### Step 4. Review the target package

The Manager recommends a package based on the selected model, running kernel and camera runtime. Choose **`[9] Change target package`** to select one manually.

On **Review**, check the camera, target kernel, driver, overlay and libcamera version. **What happens next** lists the planned file changes, the camera to use at the next boot and whether you need to restart.

![Review shows the recommended IMX675 driver and libcamera runtime for ECM300.](docs/images/03-review-installed.png)

*Figure 4. Check the recommended ECM300 package and press `Y` to apply it.*

| Key on Review | Action |
|---|---|
| `9` | Open the target package list |
| `B` | Return to camera selection |
| `Y` | Apply the installation plan |
| `N` or Enter | Cancel installation |

**If the target kernel differs from the running kernel, the Manager only prepares files for the target.** The active driver and boot configuration stay unchanged. Boot the target kernel and run **Install / Switch Camera** again.

### Step 5. Check the result

The Manager rechecks the environment and displays the result on Home. Keep the Report ID for the installation log and the backup ID for recovery.

| Message | Next step |
|---|---|
| `Installed` · `Restart required` | Restart the Pi, then reopen the Manager. |
| `Already installed` · `Restart not required` | Open Preview. |

Run `ecm-camera verify` to check the loaded driver against the installed package.

Open **`[3] Troubleshoot → [5] Sensor Info`** to see the chip ID read when the driver probed the device. `MATCH` means the reading matches the expected ID. `Not read` means there is no confirmed reading.

### Step 6. Start a preview

Open **`[2] Preview`** on Home. Enter a mode number to start live preview immediately, or press **Enter** for mode00.

![The ECM300 menu offers 5 MP, QHD and 1080p at 60 or 30 FPS.](docs/images/04-preview-modes.png)

*Figure 5. ECM300 offers six settings. Mode00 requests a full-frame 2592 × 1944 preview at 60 FPS.*

Click **×** to close the preview window. After checking that the camera has been released, the Manager returns to the mode list.

- Press **Enter** to reopen mode00.
- Enter a mode number to select a resolution and frame rate.
- Press **`S`** to use the system preview defaults.
- Press **`B`** to return to Home.

#### Preview from a terminal

With Bash integration enabled, open a new interactive Bash terminal. Run `rpicam-hello` or `libcamera-hello` to use mode00 for the active camera. Explicit mode arguments take precedence.

Add `-t 0` to keep the preview running. Press Ctrl+C to stop.

```bash
rpicam-hello -t 0
```

## 4. Troubleshooting

| Symptom | What to do |
|---|---|
| Camera not detected | Check the camera model, ribbon cable and port. Open **Troubleshoot → Sensor Info** to check the driver and chip ID. |
| Home shows `record_access_restricted` | Your account cannot read the protected installation record. Check **System Check** and **Camera Device** for the current environment and device status. |
| Preview modes differ from the reference | Check the loaded driver version. With an older GC2093 driver, press `S` for system defaults. |
| Installation shows `Busy` | Wait for the other installation to finish, then confirm your plan again. |
| Home reports an unfinished update | Select `[R] Recheck` and follow the prompts to resume or restore the original backup. |
| Camera busy or preview blank | Close the application using the camera, check that the graphical desktop is available and retry from the mode list. |
| The previous driver is still active | Follow the **Restart required** prompt, then run `ecm-camera verify`. |
| Camera settings need to be restored | Open **Troubleshoot → Restore backup** and select the matching backup ID. |

To look up an operation, open **`[3] Troubleshoot → [2] Installation Logs`** and enter the Report ID.

[Preview mode reference](docs/resolutions.md) · [Repository and package structure](docs/structure.md) · [Changelog](CHANGELOG.md)
