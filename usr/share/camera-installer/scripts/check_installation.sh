#!/usr/bin/env bash
set -euo pipefail

# -----------------------------------------------------------------------------
# check_installation.sh
#
# 用途：檢查 camera-installer 安裝後各組件狀態，支援兩種模式：
# - driver <gc2093|imx675>：只檢查指定感測器的驅動安裝狀況
# - full：依序檢查兩款感測器 + libcamera 安裝狀況
#
# 依賴：common.sh 提供路徑定位、日誌、Dry-run、CFG、OVERLAY_DIR、do_cmd
# -----------------------------------------------------------------------------

# 載入通用庫
source "$(dirname "${BASH_SOURCE[0]}")/common.sh" "$@"

SCRIPT_NAME="check_installation"
MODE="${1:-}"
SENSOR="${2:-}"

# 參數檢查
if [[ "$MODE" != "full" && "$MODE" != "driver" ]]; then
  echo "Usage: $0 {full|driver <gc2093|imx675>}"
  exit 1
fi
if [[ "$MODE" == "driver" ]] && ! [[ "$SENSOR" =~ ^(gc2093|imx675)$ ]]; then
  echo "Usage: $0 driver {gc2093|imx675}"
  exit 1
fi

# 1) Kernel module 目錄
KVER=$(uname -r)
MODDIR="/lib/modules/$KVER/kernel/drivers/media/i2c"

# 2) Overlay 目錄（common.sh 提供）
OVLDIR="$OVERLAY_DIR"

# 3) 固定的 JSON 配置文件目錄
PISP_DIRS=( "/usr/share/libcamera/ipa/rpi/pisp" "/usr/local/share/libcamera/ipa/rpi/pisp" )
VC4_DIRS=(  "/usr/share/libcamera/ipa/rpi/vc4"  "/usr/local/share/libcamera/ipa/rpi/vc4"  )

failures=0
check_and_report(){
  if eval "$1"; then
    echo "[OK]   $2"
  else
    echo "[FAIL] $2"
    echo "       → $3"
    failures=$((failures+1))
  fi
}

if [[ "$MODE" == "driver" ]]; then
  echo "=== [$SCRIPT_NAME] Checking driver for: $SENSOR ==="

  check_and_report \
    "[ -f '$MODDIR/$SENSOR.ko.xz' ]" \
    "Kernel module: $MODDIR/$SENSOR.ko.xz" \
    "請加載: sudo scripts/install_driver.sh $SENSOR"

  check_and_report \
    "[ -f '$OVLDIR/$SENSOR.dtbo' ]" \
    "Overlay: $OVLDIR/$SENSOR.dtbo" \
    "請加載: sudo scripts/install_driver.sh $SENSOR"

  check_and_report \
    "grep -q -E '^[[:space:]]*dtoverlay=$SENSOR' '$CFG'" \
    "config.txt: dtoverlay=$SENSOR" \
    "請使用 switch_sensor.sh 或手动编辑 $CFG"

  check_and_report \
    "grep -q -E '^camera_auto_detect=0' '$CFG'" \
    "config.txt: camera_auto_detect=0" \
    "請使用 switch_sensor.sh 或手动编辑 $CFG"

  # IPA JSON — PISP
  found=false
  for d in "${PISP_DIRS[@]}"; do
    [[ -f "$d/$SENSOR.json" ]] && { found=true; break; }
  done
  check_and_report \
    "$found" \
    "IPA JSON (PISP) exists in one of: ${PISP_DIRS[*]}" \
    "請加載: sudo scripts/build_libcamera.sh 重建 JSON"

  # IPA JSON — VC4
  found=false
  for d in "${VC4_DIRS[@]}"; do
    [[ -f "$d/$SENSOR.json" ]] && { found=true; break; }
  done
  check_and_report \
    "$found" \
    "IPA JSON (VC4) exists in one of: ${VC4_DIRS[*]}" \
    "請加載: sudo scripts/build_libcamera.sh 重建 JSON"

elif [[ "$MODE" == "full" ]]; then
  echo "=== [$SCRIPT_NAME] Full installation check ==="
  for s in gc2093 imx675; do
    bash "$0" driver "$s" "${@:3}"
    echo
  done

  check_and_report \
    "command -v libcamera-hello >/dev/null" \
    "Command available: libcamera-hello" \
    "請加載: sudo scripts/build_libcamera.sh"

  check_and_report \
    "pkg-config --modversion libcamera >/dev/null" \
    "pkg-config libcamera" \
    "請加載: sudo scripts/build_libcamera.sh"
fi

# 总结
if (( failures > 0 )); then
  echo "[$SCRIPT_NAME][ERROR] 發現 $failures 項有問題，請參考上述建議後重試。" >&2
  exit 1
else
  echo "[$SCRIPT_NAME] 檢查完成，所有項目通過。" >&2
  exit 0
fi
