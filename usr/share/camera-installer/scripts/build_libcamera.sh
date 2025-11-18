#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
#此腳本用於安裝 libcamera 並套用 sensor 補丁

# 腳本名稱
PREFIX="$PROJECT_ROOT"
LIBCAMERA_DIR="$PREFIX/libcamera"
PATCH_DIR="$PREFIX/libcamera_patch"

# libcamera 來源與版本設定
LIBCAMERA_REPO="https://github.com/raspberrypi/libcamera.git"

# 用 RPi 發行版 tag
LIBCAMERA_TAG="v0.5.2+rpt20250903"
# LIBCAMERA_TAG="v0.5.2"

# libcamera 開源中的 IPA JSON 目錄
IPA_PISP_SRC="$LIBCAMERA_DIR/src/ipa/rpi/pisp"
IPA_VC4_SRC="$LIBCAMERA_DIR/src/ipa/rpi/vc4"
CAM_HELPER_DIR="$LIBCAMERA_DIR/src/ipa/rpi/cam_helper"
SENSOR_PROP_SRC="$PATCH_DIR/camera_sensor_properties.cpp"
SENSOR_PROP_DST="$LIBCAMERA_DIR/src/libcamera/sensor/camera_sensor_properties.cpp"

# 1. Clone / update
# --- 取得 / 清理 / 切換到固定版本的 libcamera 原始碼 --- #

if [[ ! -d "$LIBCAMERA_DIR/.git" ]]; then
  echo "[$SCRIPT_NAME] libcamera source not found, cloning..."
  do_cmd "git clone \"$LIBCAMERA_REPO\" \"$LIBCAMERA_DIR\""
fi

# 先抓最新的 tags
do_cmd "git -C \"$LIBCAMERA_DIR\" fetch --all --tags"

# 把之前 build 留下的修改都清掉
do_cmd "git -C \"$LIBCAMERA_DIR\" reset --hard"
do_cmd "git -C \"$LIBCAMERA_DIR\" clean -fdx"

# 再切到指定 tag，並確保工作目錄是乾淨的
do_cmd "git -C \"$LIBCAMERA_DIR\" checkout \"$LIBCAMERA_TAG\""
do_cmd "git -C \"$LIBCAMERA_DIR\" reset --hard \"$LIBCAMERA_TAG\""

# —— 2. 應用補丁 —— #
# 2.1 Copy JSON 到 IPA 目錄
for sensor in gc2093 imx675; do
  SRC_JSON="$PROJECT_ROOT/drivers/sensors/$sensor/$sensor.json"
  if [[ -f "$SRC_JSON" ]]; then
    do_cmd "cp \"$SRC_JSON\" \"$IPA_PISP_SRC/\""
    do_cmd "cp \"$SRC_JSON\" \"$IPA_VC4_SRC/\""
  else
    echo "[${SCRIPT_NAME}][ERROR] 找不到 JSON: $SRC_JSON" >&2
    exit 1
  fi
done

# 2.2 cam_helper 補丁
do_cmd "cp \"$PATCH_DIR/ipa/rpi/cam_helper\"/*.cpp \"$CAM_HELPER_DIR\"/"
do_cmd "cp \"$PATCH_DIR/ipa/rpi/cam_helper/meson.build\" \"$CAM_HELPER_DIR\"/"

# 2.3 sensor properties 補丁
do_cmd "cp \"$SENSOR_PROP_SRC\" \"$SENSOR_PROP_DST\""

# 3. Build with Meson / Ninja
pushd "$LIBCAMERA_DIR" >/dev/null

# 印出實際 build 的 libcamera 版本
do_cmd "git -C \"$LIBCAMERA_DIR\" describe --tags --always"
LIBDIR=$(pkg-config --variable=libdir libcamera 2>/dev/null || echo "/usr/lib/aarch64-linux-gnu")
do_cmd "meson setup build --wipe --prefix=/usr --libdir=\"$LIBDIR\""
do_cmd "ninja -C build"
do_cmd "sudo ninja -C build install"
do_cmd "sudo ldconfig"
do_cmd "sudo depmod"

popd >/dev/null

# —— 4. 強制分發 JSON 到兩組固定目錄下 —— #
# 不再自動搜索，直接分發到兩組目錄
declare -a JSON_TARGETS=(
  "/usr/share/libcamera/ipa/rpi/pisp"
  "/usr/share/libcamera/ipa/rpi/vc4"
  "/usr/local/share/libcamera/ipa/rpi/pisp"
  "/usr/local/share/libcamera/ipa/rpi/vc4"
)

for dst in "${JSON_TARGETS[@]}"; do
  do_cmd "sudo mkdir -p \"$dst\""
  for sensor in gc2093 imx675; do
    src="$PROJECT_ROOT/drivers/sensors/$sensor/$sensor.json"
    do_cmd "sudo install -m644 \"$src\" \"$dst/$sensor.json\""
  done
done

echo "[$SCRIPT_NAME] Complete at $(date +'%Y-%m-%d %H:%M:%S')"
echo "[$SCRIPT_NAME] libcamera patched and built successfully."
