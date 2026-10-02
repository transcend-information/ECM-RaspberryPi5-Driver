Transcend | ECM For Raspberry Pi
Version: ecm-terminal-0.1.1-rc3
Status: ENGINEERING CANDIDATE. NOT FOR PARTNER DISTRIBUTION.

Start
-----
On the Raspberry Pi desktop, open a terminal in this directory:
    bash install.sh
The numbered menu provides independent installation, switching, runtime update,
environment checks, reboot verification, preview/capture and diagnostics.
Restore remains available by CLI and is hidden from the menu.
English is the default for new users. Select 9 to choose Traditional Chinese or
English. Explicitly saved language preferences are retained on upgrade.
Changes show a plan and require Start; sudo may request administrator credentials.
The tool does not reboot automatically, unload an active driver, or start a
camera during an environment check.

Scope
-----
ECM100 / GC2093 uses the 660 MHz reference artifacts that captured successfully
on the reference Pi. Supported driver target: Raspberry Pi 5, aarch64,
Kernel 6.12.25+rpt-rpi-2712, one camera on CSI1.
Validated package mode: 1928 x 1088 / RAW10. Current image needs its own test.
ECM300 / IMX675 is hidden from the interactive sensor selector in rc3. Its CLI
installation, switching, original Pi driver, DTBO and tuning remain available. The user confirmed capture on 2026-10-01; original artifact hashes were
matched to the Pi. This module has no version string and is identified using
SHA256, srcversion and kernel information.
No 396 MHz stack is included.
This new installer, Transcend path selection and restore still require hardware
validation. Debug sections were removed from the candidate libcamera library;
capture must be checked again. The IPA and its original signature stay paired.

Steps
-----
1. Run bash install.sh check to inspect the environment.
2. Run bash install.sh plan to view proposed changes without deployment.
3. Choose one-click installation: recheck, validate, back up, deploy and verify.
4. Deployed files do not prove capture; reboot when instructed, then verify.
5. Run preview or capture and visually check image, colour, brightness/stability.
6. Power off and disconnect power before changing the physical camera module.

Differences and existing files
------------------------------
Matching artifacts may be retained. Changed or unknown artifacts are listed and
scheduled for backup and replacement. Matching bytes without an installation
receipt are reported as an unknown installation origin.
Ordinary version differences are warnings. An unsuitable architecture/kernel,
missing files, incompatible ABI, busy camera, unsupported boot conflict or
checksum failure blocks the affected installation step. Diagnostics remain usable.
Switching changes boot configuration only when the target stack is complete.
The independent libcamera update uses the same paired runtime and validation.
This candidate requires an existing ABI-compatible libcamera/rpicam application.
A full offline rpicam-apps and operating-system dependency installer for a clean
system is not yet included.

Locations
---------
Driver: /lib/modules/<kernel>/updates/transcend/gc2093.ko.xz
Overlay: /boot/firmware/overlays/gc2093_transcend.dtbo
Boot: /boot/firmware/config.txt and managed include settings
Runtime: /usr/local/lib, libexec and share targets listed in manifest.json
Backups: /var/backups/ecm-terminal/<backup ID>
Receipts: /var/lib/transcend-ecm/receipts
System logs: /var/lib/transcend-ecm/logs
User logs: ~/.local/state/transcend-ecm/logs
Default diagnostic output: ~/ECM-Reports
Default photo output: ~/Pictures/ECM

Diagnostics and restore
-----------------------
    bash install.sh diagnose
For access to system-managed records:
    sudo bash install.sh diagnose --output /home/<user>/ECM-Reports
Routine logs retain the latest 20 operations within 20 MiB. Diagnostic collection
has time and size limits, with explicit partial/missing/permission status.
The ZIP contains comparisons, identities, boot information and redacted errors.
Photos, project source, private keys, full home directories, full environment
variables and backup contents are excluded by default.
Restore accepts an ID produced by this tool; reboot when instructed.
Later external file modifications stop restore for review.

Commands
--------
    bash install.sh check --lang en
    bash install.sh check --details
    bash install.sh plan --sensor gc2093
    bash install.sh verify
    bash install.sh test --kind preview
    bash install.sh test --kind capture
    sudo bash install.sh install --sensor gc2093 --yes
    sudo bash install.sh update-runtime --sensor gc2093 --yes
    sudo bash install.sh restore --backup <backup-ID> --yes
--yes skips the operator prompt only; checks and blockers still apply.

Distribution and licensing
--------------------------
The ZIP excludes sensor C/C++, DTS and libcamera engineering source. Installer
scripts remain readable. Binary distribution is not protection from reverse
engineering, and DTBO files can be decompiled.
The licenses directory contains retrieved license texts. Component licensing,
corresponding-source arrangements and internal approval must be completed before
external distribution; this candidate does not claim an exemption.
Engineering and partner release gates are separate in manifest.json.
