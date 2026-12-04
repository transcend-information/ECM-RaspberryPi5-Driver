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
    ├── docs/
    ├── licenses/
    ├── tools/
    └── releases/
        └── v0.2.0-rc5-8+2/
```

| Path | Contents |
|---|---|
| [README.md](../README.md), [CHANGELOG.md](../CHANGELOG.md) | Supported platforms, installation steps, release changes and known limitations |
| `docs/` | [Preview mode reference](resolutions.md), repository guide and screenshots for the README |
| `terminal/launcher.py`, `terminal/install.sh` | Entry points for the Manager and installer |
| [terminal/manifest.json](../terminal/manifest.json) | Camera models, target kernels, drivers, overlays, libcamera runtimes, preview modes and file checksums |
| `terminal/ecm/` | Manager, CLI, environment checks, package selection, installation, preview, Sensor Info, logging and recovery |
| `terminal/payload/` | Prebuilt `.ko.xz` modules and `.dtbo` overlays by kernel and driver version |
| `terminal/runtime/` | Compatibility libraries, image processing components, tuning files and the private preview library for 6.12 |
| `terminal/packaging/` | Debian package metadata, `ecm-camera`, Bash integration, desktop entry and icon |
| `terminal/docs/` | Offline quick-start guides in English and Traditional Chinese installed with the package |
| `terminal/licenses/` | Third-party licenses and notices |
| `terminal/tools/` | Package builder, driver import tools and preview library patch |
| [terminal/releases/](../terminal/releases/v0.2.0-rc5-8+2/) | Current Debian package and SHA-256 checksum |

## How a target package takes effect

1. The manifest lists the driver, overlay and runtime combinations for each model.
2. The Manager recommends a combination based on the current environment. Press `9` on Review to change it.
3. After you press `Y`, the installer rechecks the plan, backs up the original files and applies the changes. For a different kernel, it only prepares files. Boot the target kernel and run Install again to activate that package.
4. After any required restart, run `ecm-camera verify` to compare the loaded driver and the files on disk.
5. **Sensor Info** reports the chip ID for the currently bound device. **Preview** uses the loaded driver to determine the available modes.

## Rebuild and verify the engineering candidate

Use Ubuntu 22.04 with Python 3, `dpkg-deb`, `desktop-file-utils`, `kmod` and `device-tree-compiler`. From the repository root, build in a temporary directory and compare the result byte for byte with the release package.

```sh
cd terminal
umask 022
out=$(mktemp -d)
SOURCE_DATE_EPOCH=1796295015 python3 -B tools/build_deb.py --engineering --output-dir "$out"
cmp "$out/transcend-ecm-terminal_0.2.0~rc5-8+2_arm64.deb" releases/v0.2.0-rc5-8+2/*.deb
```

The SHA-256 of the [release package](../terminal/releases/v0.2.0-rc5-8+2/transcend-ecm-terminal_0.2.0~rc5-8+2_arm64.deb) is `565e3ee59a4b27ef27e9a695f9a5f3a580a1f74517417c56aeef1fc9911b0eea`.

## Documentation and licensing

The root documents and `docs/` are for readers of the Git repository. The package installs the English and Traditional Chinese README and Quick Start files and the Debian package instructions from `terminal/`.

Before external distribution, check the package version and documentation. Review the [third-party notices](../terminal/licenses/NOTICE.txt), licenses and obligations to provide corresponding source code for the included components.
