#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# 此腳本用于切換攝像頭傳感器配置
SCRIPT_NAME="switch_sensor"

usage() {
  echo "Usage: $SCRIPT_NAME [-n|--dry-run] {gc2093|imx675}"
  exit 1
}

# Dry-run handle by common.sh
# Parse dry-run flag
if [[ "${1:-}" =~ ^(-n|--dry-run)$ ]]; then
  shift
fi
SENSOR=${1:-}
if ! [[ "$SENSOR" =~ ^(gc2093|imx675)$ ]]; then
  usage
fi

# 備份 config.txt
DATESTAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_FILE="$CFG.bak.$DATESTAMP"

# 1. 備份 config.txt
do_cmd "sudo cp '$CFG' '$BACKUP_FILE'"

# 1.1 偵測 camera_auto_detect=0
if grep -q -E '^#?\s*camera_auto_detect=' "$CFG"; then
  # Replace existing setting
  do_cmd "sudo sed -i -E 's|^#?\s*camera_auto_detect=.*|camera_auto_detect=0|' '$CFG'"
else
  # Append new setting
  do_cmd "sudo sh -c 'echo camera_auto_detect=0 >> \"$CFG\"'"
fi

# 2. 註解掉其他傳感器的 overlay
do_cmd "sudo sed -i -E 's/^[[:space:]]*dtoverlay=(gc2093|imx675)/#&/' '$CFG'"

# 3. 解除註解或新增當前傳感器的 overlay
if grep -q -E "^[[:space:]]*#?dtoverlay=$SENSOR" "$CFG"; then
  # 解除註解
  do_cmd "sudo sed -i -E 's/^[[:space:]]*#?(dtoverlay=$SENSOR)/\\1/' '$CFG'"
else
  # 新增 overlay
  # 使用 sudo sh -c 來確保 echo 命令有權限寫入
  # 避免因為權限問題導致 echo 失敗
  do_cmd "sudo sh -c 'echo dtoverlay=$SENSOR >> \"$CFG\"'"
fi

# 4. Done
echo "[$SCRIPT_NAME] Overlay switched to $SENSOR. Backup: $BACKUP_FILE"
echo "Please reboot to apply changes."
