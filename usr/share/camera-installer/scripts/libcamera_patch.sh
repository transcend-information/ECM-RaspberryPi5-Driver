#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# 此腳本用于安裝 libcamera 並套用 sensor 補丁

# 腳本名稱
SCRIPT_NAME="libcamera_patch"

LIBCAMERA_REPO="https://github.com/raspberrypi/libcamera.git"
LIBCAMERA_TAG="v0.5.2+rpt20250903"

# 必须 root
if [[ $EUID -ne 0 ]]; then
  echo "[${SCRIPT_NAME}][ERROR] Please run as root or via sudo" >&2
  exit 1
fi

# 目錄
PATCH_SRC="$PROJECT_ROOT/libcamera_patch"
DRIVER_SRC="$PROJECT_ROOT/drivers/sensors"
LIBCAMERA_DIR="$PROJECT_ROOT/libcamera"

### —— 1. 清理舊版 libcamera —— ###
do_cmd "sudo apt-get purge 'libcamera*' -y"
do_cmd "sudo apt-get autoremove --purge -y"

### —— 2. Clone 最新 libcamera —— ###
do_cmd "rm -rf \"$LIBCAMERA_DIR\""
do_cmd "rm -rf \"$LIBCAMERA_DIR\""
do_cmd "git clone \"$LIBCAMERA_REPO\" \"$LIBCAMERA_DIR\""
do_cmd "git -C \"$LIBCAMERA_DIR\" fetch --all --tags"
do_cmd "git -C \"$LIBCAMERA_DIR\" checkout \"$LIBCAMERA_TAG\""
do_cmd "git -C \"$LIBCAMERA_DIR\" reset --hard \"$LIBCAMERA_TAG\""

### —— 3. 套用 sensor 補丁 —— ###
for sensor in gc2093 imx675; do
  SRC_JSON="$DRIVER_SRC/$sensor/${sensor}.json"
  if [[ -f "$SRC_JSON" ]]; then
    do_cmd "cp \"$SRC_JSON\" \"$LIBCAMERA_DIR/src/ipa/rpi/pisp/\""
    do_cmd "cp \"$SRC_JSON\" \"$LIBCAMERA_DIR/src/ipa/rpi/vc4/\""
  else
    echo "[${SCRIPT_NAME}][ERROR] Patch JSON not found: $SRC_JSON" >&2
    exit 1
  fi
done

# cam_helper 
IPA_CAM_HELPER="$PATCH_SRC/ipa/rpi/cam_helper"
if [[ -d "$IPA_CAM_HELPER" ]]; then
  do_cmd "cp \"$IPA_CAM_HELPER\"/*.cpp \"$LIBCAMERA_DIR/src/ipa/rpi/cam_helper/\""
  do_cmd "cp \"$IPA_CAM_HELPER/meson.build\" \"$LIBCAMERA_DIR/src/ipa/rpi/cam_helper/\""
else
  echo "[${SCRIPT_NAME}][ERROR] cam_helper directory missing: $IPA_CAM_HELPER" >&2
  exit 1
fi

# sensor_properties
SENSOR_PROP_SRC="$PATCH_SRC/camera_sensor_properties.cpp"
SENSOR_PROP_DST="$LIBCAMERA_DIR/src/libcamera/sensor/camera_sensor_properties.cpp"
if [[ -f "$SENSOR_PROP_SRC" ]]; then
  do_cmd "cp \"$SENSOR_PROP_SRC\" \"$SENSOR_PROP_DST\""
else
  echo "[${SCRIPT_NAME}][ERROR] sensor_properties.cpp not found" >&2
  exit 1
fi

### —— 4. 安裝或確保 build 依賴內容 —— ###
do_cmd "sudo apt-get update"
do_cmd "sudo apt-get install -y git python3-pip meson ninja-build cmake python3-yaml python3-ply \
  libboost-dev libgnutls28-dev libgnutls28-dev libtiff-dev pybind11-dev libglib2.0-dev \
  libgstreamer-plugins-base1.0-dev qtbase5-dev libqt5core5a libexif-dev libpng-dev device-tree-compiler"

### —— 5. 編譯並安裝 libcamera —— ###
do_cmd "cd \"$LIBCAMERA_DIR\""
do_cmd "meson setup build --wipe -Derror_on_warnings=false"
do_cmd "ninja -C build"
do_cmd "sudo ninja -C build install"
do_cmd "sudo ldconfig"

echo "[${SCRIPT_NAME}] libcamera patch & build done."
echo "[${SCRIPT_NAME}] Completed at $(date +'%Y-%m-%d %H:%M:%S')"
