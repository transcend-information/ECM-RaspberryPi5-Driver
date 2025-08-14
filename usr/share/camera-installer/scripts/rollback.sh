#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# 此腳本用于回滾 IMX675 和 GC2093 驅動的安裝

if [[ $EUID -ne 0 ]]; then
  echo "[${SCRIPT_NAME}][ERROR] Please run as root or via sudo" >&2
  exit 1
fi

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
KMOD_DIR="/lib/modules/$(uname -r)/kernel/drivers/media/i2c"
OVERLAY_DIR="/boot/firmware/overlays"
CFG="/boot/firmware/config.txt"
LIBCAMERA_DIR="$PROJECT_ROOT/libcamera"
BACKUP_DIR="$PROJECT_ROOT/libcamera-upstream.bak"

### —— 1. 卸載內核模組 —— ###
do_cmd "sudo modprobe -r imx675 gc2093 || true"

### —— 2. 刪除 .ko.xz 文件 —— ###
do_cmd "sudo rm -f \"$KMOD_DIR/imx675.ko.xz\" \"$KMOD_DIR/gc2093.ko.xz\""

### —— 3. 更新模組依賴 —— ###
do_cmd "sudo depmod"

### —— 4. 刪除 DTBO overlays —— ###
do_cmd "sudo rm -f \"$OVERLAY_DIR/imx675.dtbo\" \"$OVERLAY_DIR/gc2093.dtbo\""

### —— 5. 恢復或註解 config.txt —— ###
if [ -f "${CFG}.bak" ]; then
  do_cmd "sudo mv \"${CFG}.bak\" \"$CFG\""
  echo "[$SCRIPT_NAME] Restored original config.txt from backup."
else
  do_cmd "sudo sed -i -E 's/^(dtoverlay=(gc2093|imx675))/#\1/' \"$CFG\""
  echo "[$SCRIPT_NAME] No backup found; commented out overlay lines in config.txt."
fi

### —— 6. 恢復 libcamera  —— ###
if [ -d "$BACKUP_DIR" ]; then
  do_cmd "sudo rm -rf \"$LIBCAMERA_DIR\""
  do_cmd "sudo mv \"$BACKUP_DIR\" \"$LIBCAMERA_DIR\""
  echo "[$SCRIPT_NAME] Restored libcamera from backup."
else
  echo "[$SCRIPT_NAME] No libcamera backup found; skipped."
fi

echo "[$SCRIPT_NAME] Complete at $(date +'%Y-%m-%d %H:%M:%S')"
echo "[$SCRIPT_NAME] Rollback completed. Please reboot to apply changes."
