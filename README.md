# Transcend ECM Camera Installer for Raspberry Pi 5

ECM Camera Manager installs and switches drivers for Transcend ECM100 and ECM300 camera modules on Raspberry Pi 5. It provides live preview, sensor identification, installation logs and backup recovery. The arm64 Debian package includes precompiled kernel modules and device tree overlays.

- **First installation or camera change** — From Home, choose `[1] Install / Switch Camera`, then select the camera model and installation environment.
- **Driver already active** — From Home, choose `[2] Preview` and press **Enter** to open the default mode.

## 1. Supported platforms

ECM Camera Manager supports Raspberry Pi 5 running 64-bit Raspberry Pi OS (arm64). Live preview requires a graphical desktop.

### Verified system and camera configurations

Both configurations below completed installation with `0.2.0~rc6-5`, an ordinary reboot and a live preview test.

| Platform and operating system | Kernel release | Camera model | Image sensor | libcamera build |
|---|---|---|---|---|
| Raspberry Pi 5 · Bookworm (arm64) | `6.12.25+rpt-rpi-2712` | ECM300 | IMX675 | `v0.5.2+99-bfd68f78-dirty` |
| Raspberry Pi 5 · Trixie (arm64) | `6.18.60+rpt-rpi-2712` | ECM100 | GC2093 | `v0.8.0+rpt20261104` |

Run these commands in a terminal on the Pi. The architecture should be `aarch64`. To use the selected driver, the full running kernel release must match its target release.

```bash
uname -m
uname -r
```

## 2. Camera models and preview modes

| Camera model | Image sensor | Interface | Maximum preview resolution | Frame rates at that resolution |
|---|---|---|---|---|
| ECM100 | GC2093 | MIPI CSI-2 (2 data lanes) | 1080p · 1920 × 1080 | 60 / 30 FPS |
| ECM300 | IMX675 | MIPI CSI-2 (4 data lanes) | 5 MP · 2592 × 1944 | 60 / 30 FPS |

ECM100 offers four preview modes across 1080p and 720p. ECM300 offers six across 5 MP, QHD and 1080p. For the output dimensions, frame rate and field of view of each mode, see the [preview mode reference](docs/resolutions.md).

### Camera connection

Shut down the Pi and disconnect power before changing the camera or ribbon cable. Connect the camera to the Pi 5 port labeled **CAM/DISP 1**.

## 3. Installation and preview

### Step 1. Install the Debian package

Download the [arm64 Debian package](terminal/releases/v0.2.0-rc6-5/transcend-ecm-terminal_0.2.0~rc6-5_arm64.deb) and its [SHA-256 checksum](terminal/releases/v0.2.0-rc6-5/transcend-ecm-terminal_0.2.0~rc6-5_arm64.deb.sha256). If you received a `.tar.gz` archive, right-click it, select **Extract Here** and open the extracted folder.

Right-click the `.deb` file, select **Package Install** and follow the prompts. Some desktops list **Package Install** under **Open With**.

<details>
<summary><strong>Verify and install from a terminal</strong></summary>

Place the `.deb` and its matching `.deb.sha256` file in the same folder. Open a terminal there and run the commands below. Installation starts when the checksum check passes.

```bash
sha256sum -c transcend-ecm-terminal_0.2.0~rc6-5_arm64.deb.sha256 &&
sudo apt install ./transcend-ecm-terminal_0.2.0~rc6-5_arm64.deb
```

</details>

### Step 2. Open ECM Camera Manager

Choose **Accessories → ECM For Raspberry Pi** from the Raspberry Pi menu, open the **ECM For Raspberry Pi** desktop shortcut, or run `ecm-camera` in a terminal.

![ECM For Raspberry Pi in the Accessories menu](docs/images/00-open-manager-k612.png)

Home shows the detected camera, running kernel, libcamera build and **System Check** result. The Home, camera selection, environment selection and installation result screenshots show rc6-4 with ECM100 on Bookworm.

![Manager Home showing ECM100 and the system status](docs/images/01-home.png)

### Step 3. Select the camera model

From Home, choose `[1] Install / Switch Camera`. **Detected camera** shows which camera the system currently recognizes. Enter `1` to select ECM100 or `2` to select ECM300.

![Camera model menu with ECM100 and ECM300](docs/images/02-select-camera.png)

### Step 4. Select the installation environment

After you select the camera, the Manager shows **Running kernel** and **Active libcamera**, followed by the installation environments available for that model.

```text
Home → [1] Install / Switch Camera → Select camera model → Select environment
```

**Enter the target environment number and press Enter to start installation.** Pressing Enter on an empty line keeps the menu open. Press `B` to return to camera selection. Authorize the installation if prompted.

![ECM100 installation environment menu with the running kernel and available choices](docs/images/03-select-environment.png)

The Manager records differences between the current environment and the selected target in the installation log. It backs up existing files before replacing them.

### Step 5. Check the installation result

Follow the action for the result shown. Keep the **Report ID** to look up the operation and the **Backup ID** to restore the backup.

| Installation result | Next step |
|---|---|
| `Installed` · `Restart required` | Restart the Pi into the selected kernel, then run `ecm-camera verify`. |
| `Already installed` · `Restart not required` · `Runtime verified` | The installed configuration passed verification. Open Preview. |
| `Runtime pending` | Read the reason in the installation report and check which components the selected camera and environment require. |
| `waiting_for_kernel` | Boot the selected kernel on the same system. The boot service applies the prepared configuration automatically. If it reports `restart_target_kernel`, restart into that kernel once more. |

In this example, the existing ECM100 driver already matches the selected environment.

![ECM100 installation result showing that the driver passed verification and no restart is required](docs/images/06-install-result.png)

If you select an environment for a different kernel, install that kernel separately if needed and confirm that the next ordinary boot will use its full release. After reboot, run `uname -r` and `ecm-camera verify`.

To check the sensor identity, open **[3] Troubleshoot → [5] Sensor Info**. **Chip ID** shows the value the driver read during initialization. `MATCH` means that reading matches the expected ID.

### Step 6. Start a preview

From Home, choose **[2] Preview**. Press **Enter** to open the default mode, `mode00`, or enter another mode number. Closing the preview window returns you to the mode list.

```text
Home → [2] Preview → Select mode → Live preview
```

![ECM300 Preview menu showing the six available modes](docs/images/04-preview-modes.png)

You can also start a preview from a new interactive Bash terminal.

```bash
rpicam-hello
```

Both entry points default to `mode00`. **ECM100 opens at 1920 × 1080 at 60 FPS. ECM300 opens at 2592 × 1944 at 60 FPS.**

## 4. Troubleshooting

| Symptom | What to do |
|---|---|
| Camera not detected | Check the camera model, ribbon cable and **CAM/DISP 1** connection. Open **Troubleshoot → Sensor Info** to check the bound driver and chip ID. |
| Home shows `record_access_restricted` | The installation record requires elevated access. **System Check** and **Camera Device** show the system and camera status available to the current account. |
| Installation shows `Busy` | Let the current installation finish, then select the camera and target environment again. |
| Home reports an unfinished update | Select `[R] Recheck` and follow the prompts to resume recovery or restore the original backup. |
| Camera busy or preview blank | Close other previews using the camera, check that the graphical desktop is available, then retry from the mode list. |
| The previous driver is still active | Check the running kernel with `uname -r`, follow the restart prompt and run `ecm-camera verify`. |
| Bash reports `Segmentation fault` after closing the ECM300 preview window on Trixie | During rc6-4 testing, one manual close exited with status `139`. A repeat manual close and the default timeout both exited successfully. |
| You need to restore a previous configuration | Open **Troubleshoot → Restore backup** and select the matching Backup ID. If a cross-kernel installation has already taken effect on the target kernel, restore the target-side activation backup first, then the original preparation backup. |

To look up an operation, open **[3] Troubleshoot → [2] Installation Logs** and enter its Report ID.

[Preview mode reference](docs/resolutions.md) · [Repository and package structure](docs/structure.md) · [Changelog](CHANGELOG.md)
