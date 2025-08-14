#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# 此腳本用于卸載攝像頭驅動

if [[ $EUID -ne 0 ]]; then
  echo "[${SCRIPT_NAME}][ERROR] Please run as root or via sudo" >&2
  exit 1
fi

### —— 互斥鎖 —— ###
SCRIPT_NAME="uninstall_drivers"
LOCKFILE="/tmp/camera-installer-uninstall.lock"
exec 200>"$LOCKFILE"
flock -n 200 || { echo "[$SCRIPT_NAME][ERROR] Another uninstall process is running."; exit 1; }

### —— 參數解析（Dry-run） —— ###
DRY=0
if [[ "${1:-}" =~ ^(-n|--dry-run)$ ]]; then
  DRY=1
  shift
fi
do_cmd(){
  echo "[$SCRIPT_NAME] $*"
  (( DRY == 0 )) && eval "$*"
}

### —— 常量定義 —— ###
CFG="/boot/firmware/config.txt"
KMOD_DIR="/lib/modules/$(uname -r)/kernel/drivers/media/i2c"
OVERLAY_DIR="/boot/firmware/overlays"

### —— 1. 卸載模組 —— ###
do_cmd "sudo modprobe -r imx675 gc2093 || true"

### —— 2. 刪除模組文件 —— ###
do_cmd "sudo rm -f \"$KMOD_DIR/imx675.ko.xz\" \"$KMOD_DIR/gc2093.ko.xz\""

### —— 3. 更新模組 —— ###
do_cmd "sudo depmod"

### —— 4. 刪除 Overlays —— ###
do_cmd "sudo rm -f \"$OVERLAY_DIR/imx675.dtbo\" \"$OVERLAY_DIR/gc2093.dtbo\""

### —— 5. 備份並註解 config.txt —— ###
do_cmd "sudo cp \"$CFG\" \"${CFG}.bak\""
do_cmd "sudo sed -i -E 's/^(dtoverlay=(gc2093|imx675))/#\1/' \"$CFG\""

echo "[$SCRIPT_NAME] Completed at $(date +'%Y-%m-%d %H:%M:%S')"
echo "[$SCRIPT_NAME] Drivers uninstalled. Please reboot to apply changes."
