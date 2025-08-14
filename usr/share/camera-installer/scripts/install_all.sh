#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
SCRIPT_NAME="install_all"

# 只有 root 才能執行
if [[ $EUID -ne 0 ]]; then
  echo "[${SCRIPT_NAME}][ERROR] 請使用 root 權限執行 (sudo)." >&2
  exit 1
fi

# 互斥鎖
LOCKFILE="/tmp/camera-installer.lock"
exec 200>"$LOCKFILE"
flock -n 200 || { echo "[${SCRIPT_NAME}][ERROR] 另一個執行緒正在運行。"; exit 1; }

# —— 1. 安裝所有相依套件 —— 
do_cmd "apt-get update"
do_cmd "apt-get install -y \
  git meson ninja-build device-tree-compiler cmake python3-pip \
  libboost-all-dev libgnutls28-dev openssl libtiff-dev pybind11-dev \
  qtbase5-dev python3-yaml python3-ply \
  libglib2.0-dev libgstreamer-plugins-base1.0-dev \
  libexif-dev libpng-dev"

# —— 2. 重建 libcamera —— 
do_cmd "bash \"$SCRIPTS_DIR/build_libcamera.sh\" $([ $DRY -eq 1 ] && echo '-n')"

# —— 3. 安裝驅動（跳過 config.txt 驗證） —— 
# 傳入 SKIP_CONFIG=1 環境變數，讓 install_driver.sh 不檢查也不修改 config.txt
do_cmd "SKIP_CONFIG=1 bash \"$SCRIPTS_DIR/install_driver.sh\" gc2093 $([ $DRY -eq 1 ] && echo '-n')"
do_cmd "SKIP_CONFIG=1 bash \"$SCRIPTS_DIR/install_driver.sh\" imx675 $([ $DRY -eq 1 ] && echo '-n')"

# —— 4. 安裝完成提示 —— 
echo "[${SCRIPT_NAME}] 全量安裝完成：$(date +'%Y-%m-%d %H:%M:%S')"
echo "[${SCRIPT_NAME}] 請使用以下指令切換感測器並重啟："
echo "  sudo $SCRIPTS_DIR/switch_sensor.sh gc2093   # 或 imx675"
echo "  sudo reboot"

exit 0
