# Repository and package structure

## Directory layout

```text
install-package/
├── README.md
├── CHANGELOG.md
├── docs/
│   ├── images/
│   ├── resolutions.md
│   └── structure.md
└── terminal/
    ├── launcher.py
    ├── install.sh
    ├── manifest.json
    ├── ecm/
    ├── payload/
    ├── runtime/
    ├── packaging/
    ├── licenses/
    ├── tools/
    └── releases/
        ├── v0.2.0-rc5-8+2/
        ├── v0.2.0-rc6-4/
        └── v0.2.0-rc6-5/
```

| Path | Contents |
|---|---|
| [README.md](../README.md), [CHANGELOG.md](../CHANGELOG.md) | Supported platforms, installation steps, release changes and known limitations |
| `docs/` | [Preview mode reference](resolutions.md), repository guide and README screenshots |
| `terminal/launcher.py`, `terminal/install.sh` | Entry points for the Manager and installer |
| [terminal/manifest.json](../terminal/manifest.json) | Camera models, target kernels, drivers, overlays, libcamera runtimes, preview modes and file checksums |
| `terminal/ecm/` | Manager, CLI, environment checks, package selection, installation, preview, Sensor Info, logging and recovery |
| `terminal/payload/` | Prebuilt `.ko.xz` modules and `.dtbo` overlays by kernel and driver version |
| `terminal/runtime/` | Compatibility libraries and the private preview library for 6.12. `official-0.8/` contains PiSP tuning for both sensors and the private ECM100 IPA for Raspberry Pi OS libcamera 0.8.0 |
| `terminal/packaging/` | Debian package metadata, `ecm-camera`, Bash integration, desktop entry, icon and the systemd generator and service that apply a selected target at boot |
| `terminal/licenses/` | Third-party licenses and notices |
| `terminal/tools/` | Package builder, driver import tools and preview library patch |
| `terminal/releases/` | Debian packages and SHA-256 checksums by version, including [rc6-5](../terminal/releases/v0.2.0-rc6-5/) and [rc6-4](../terminal/releases/v0.2.0-rc6-4/) |

## How a target package takes effect

1. The manifest lists the driver, overlay and runtime combinations for each model.
2. Choose the camera model, then select one of the two target environments. Entering its number starts the installation. The Manager records the detected and selected environments.
3. On the target kernel, the installer backs up affected files and applies the changes. For another kernel, it records the selection, prepares the files and waits for that exact kernel on the same root filesystem. At boot, `ecm-selected-target.service` applies and verifies the selection. If activation changes the overlay or module, restart once more into the target kernel.
4. After any required restart, run `ecm-camera verify` to compare the loaded driver and the files on disk.
5. **Sensor Info** reports the chip ID for the currently bound device. **Preview** uses the loaded driver to determine the available modes.

For ECM100 on the Raspberry Pi OS 0.8.0 stack, the camera transaction installs tuning at `/usr/share/libcamera/ipa/rpi/pisp/gc2093.json` and the private IPA at `/usr/lib/transcend-ecm-camera/gc2093-0.8/ipa/ipa_rpi_pisp.so`. Manager and the interactive Bash launcher set `LIBCAMERA_IPA_MODULE_PATH` for the bound GC2093 preview process. The distribution worker loads the private IPA for that preview.

## Build from source and verify the archived package

Use Ubuntu 22.04 with Python 3, `dpkg-deb` (1.21.1ubuntu2.6), `desktop-file-utils`, `kmod` and `device-tree-compiler`. From the repository root, build in a temporary directory.

```sh
cd terminal
umask 022
out=$(mktemp -d)
SOURCE_DATE_EPOCH=1796796598 python3 -B tools/build_deb.py --engineering --output-dir "$out"
```

To verify the archived package, run `sha256sum -c *.deb.sha256` in its release directory. The rc6-5 SHA-256 is `70d128d3bb059c9aefdad0f230ec7d68ffa51548692da035565cb293b0b18185`. [Release package and checksum](../terminal/releases/v0.2.0-rc6-5/)

## Documentation and licensing

The root documents and `docs/` are for readers of the Git repository. The package includes the English and Traditional Chinese README files and Debian package instructions from `terminal/`. The separate Quick Start guides were removed.

Before external distribution, check the package version and documentation. Review the [third-party notices](../terminal/licenses/NOTICE.txt), licenses and obligations to provide corresponding source code for the included components.
