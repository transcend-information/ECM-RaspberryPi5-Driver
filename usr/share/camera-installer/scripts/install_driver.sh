#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh" "$@"
#此腳本用於安裝指定感測器的驅動和配置

SENSOR="${1:-gc2093}"
SCRIPT_NAME="install_${SENSOR}"

if [[ $EUID -ne 0 ]]; then
  echo "[${SCRIPT_NAME}][ERROR] Please run as root or via sudo" >&2
  exit 1
fi

# 同步把 *.ko.xz 安裝到 /lib 與 /usr/lib（若兩者不是同一路徑）
copy_kmod_to_bases() {
  local src="$1"       # 完整來源路徑，如 /path/to/gc2093.ko.xz
  local rel="$2"       # 相對 modules 路徑，如 kernel/drivers/media/i2c/gc2093.ko.xz
  local kver="$(uname -r)"

  # 判斷 /lib/modules 與 /usr/lib/modules 是否其實同一個實體路徑
  local lib_real usr_real
  lib_real="$(readlink -f /lib/modules 2>/dev/null || echo /lib/modules)"
  usr_real="$(readlink -f /usr/lib/modules 2>/dev/null || echo /usr/lib/modules)"

  local bases=(/lib/modules)
  [[ "$lib_real" != "$usr_real" ]] && bases+=(/usr/lib/modules)

  for base in "${bases[@]}"; do
    # install -D：自動建目錄；0644 權限
    do_cmd "install -D -m 0644 '$src' '$base/$kver/$rel'"
  done
}

# —— 0. 檢查 JSON —— #
# 只檢查 gc2093 和 imx675 的 JSON 文件是否存在
# 如果缺少，則重新構建 libcamera
declare -a JSON_DIRS=(
  "/usr/share/libcamera/ipa/rpi/pisp"
  "/usr/share/libcamera/ipa/rpi/vc4"
  "/usr/local/share/libcamera/ipa/rpi/pisp"
  "/usr/local/share/libcamera/ipa/rpi/vc4"
)
have_json=yes
for d in "${JSON_DIRS[@]}"; do
  if [[ ! -f "$d/gc2093.json" || ! -f "$d/imx675.json" ]]; then
    have_json=no
    break
  fi
done

if [[ "$have_json" != yes ]]; then
  echo "[${SCRIPT_NAME}] IPA JSON 不完整，重新构建 libcamera..."
  bash "$SCRIPTS_DIR/build_libcamera.sh" $([ "$DRY" -eq 1 ] && echo -n "-n")
fi

# —— 1. 編譯並安裝 kernel module —— #
DRIVER_DIR="$PROJECT_ROOT/drivers/sensors/$SENSOR"
KMOD_SRC="$DRIVER_DIR/$SENSOR.ko"
DTBO_SRC="$DRIVER_DIR/$SENSOR.dts"

# do_cmd make -C /lib/modules/$(uname -r)/build M="$DRIVER_DIR" modules
# do_cmd xz -kf "$KMOD_SRC"
# do_cmd cp "$KMOD_SRC.xz" "/lib/modules/$(uname -r)/kernel/drivers/media/i2c/"
# do_cmd depmod
KVER="$(uname -r)"

# 編譯 + 壓縮
do_cmd "make -C '/lib/modules/$KVER/build' M='$DRIVER_DIR' modules"
do_cmd "xz -kf '$KMOD_SRC'"

# 只針對 gc2093：同步安裝到 /lib 與 /usr/lib
if [[ "$SENSOR" == "gc2093" ]]; then
  copy_kmod_to_bases "$KMOD_SRC.xz" "kernel/drivers/media/i2c/$SENSOR.ko.xz"
else
  # 其他感測器仍裝在 /lib 底下
  do_cmd "install -D -m 0644 '$KMOD_SRC.xz' '/lib/modules/$KVER/kernel/drivers/media/i2c/$SENSOR.ko.xz'"
fi

# 更新模組索引（指定 KVER）
do_cmd "depmod '$KVER'"

# —— 2. 生成 DTBO 並安裝 overlay —— #
do_cmd dtc -@ -I dts -O dtb -o "$DRIVER_DIR/${SENSOR}.dtbo" "$DTBO_SRC"
do_cmd cp "$DRIVER_DIR/${SENSOR}.dtbo" "$OVERLAY_DIR/"

# —— 3. 修改 config.txt —— #
if [[ "${SKIP_CONFIG:-0}" -eq 0 ]]; then
  ts=$(date +%Y%m%d_%H%M%S)
  do_cmd cp "$CFG" "$CFG.bak.$ts"
  do_cmd "sed -i -E 's/^[[:space:]]*dtoverlay=(gc2093|imx675)/#&/' '$CFG'"
  if grep -q -E "^[[:space:]]*#?dtoverlay=$SENSOR" "$CFG"; then
    do_cmd "sed -i -E 's/^[[:space:]]*#?(dtoverlay=$SENSOR)/\\1/' '$CFG'"
  else
    do_cmd "sh -c 'echo \"dtoverlay=$SENSOR\" >> \"$CFG\"'"
  fi
else
  echo "[${SCRIPT_NAME}] SKIP config.txt modification"
fi

echo "[${SCRIPT_NAME}] $SENSOR install complete at $(date +'%Y-%m-%d %H:%M:%S')"

# —— 4. 檢查安裝狀態 —— #
echo "[${SCRIPT_NAME}] Checking installation status..."
bash "$SCRIPTS_DIR/check_installation.sh" driver "$SENSOR"
echo "[${SCRIPT_NAME}] Done. Please reboot."
