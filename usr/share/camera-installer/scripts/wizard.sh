#!/usr/bin/env bash
set -euo pipefail
IFS=$'\n\t'

source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
SCRIPT_NAME="wizard"

# 確保 whiptail 可用
if ! command -v whiptail &>/dev/null; then
  do_cmd sudo apt-get update
  do_cmd sudo apt-get install -y whiptail
fi

# 工具檢查函數（僅在第 4–7 項時執行，檢查失敗只警告不終止）
check_install() {
  local tool="$1" pkg="$tool"
  [[ "$tool" == "dtc" ]] && pkg="device-tree-compiler"
  if ! command -v "$tool" &>/dev/null; then
    if whiptail --title "$SCRIPT_NAME" --yesno \
        "$tool not found. Install now?" 10 60; then
      do_cmd sudo apt-get update
      do_cmd sudo apt-get install -y "$pkg"
    else
      whiptail --msgbox "Warning: $tool missing, some features may not work." 8 60
    fi
  fi
}

# 主菜單迴圈
while true; do
  ACTION=$(whiptail --title "Camera Installer Wizard" \
    --menu "Select action:" 20 70 8 \
      1 "Install all (ECM100 + ECM300)" \
      2 "Install ECM100 (GC2093)" \
      3 "Install ECM300 (IMX675)" \
      4 "Uninstall drivers" \
      5 "Rollback libcamera" \
      6 "Switch sensor overlay" \
      7 "Check installation status" \
      8 "Exit" 3>&1 1>&2 2>&3)
  [[ $? -ne 0 ]] && break

  # 只有第 4–7 項需要做環境與工具檢查
  if [[ "$ACTION" -ge 4 && "$ACTION" -le 7 ]]; then
    echo "[${SCRIPT_NAME}] Performing environment check..."
    # 暫時允許錯誤，不中斷流程
    set +e
    bash "$SCRIPTS_DIR/env_check.sh"
    env_ret=$?
    set -e
    if [[ $env_ret -ne 0 ]]; then
      whiptail --title "$SCRIPT_NAME" --msgbox \
        "Environment check returned code $env_ret. Please verify dependencies.\nContinuing..." \
        10 60
    fi
    for tool in meson ninja cmake dtc git; do
      check_install "$tool"
    done
  fi

  case "$ACTION" in
    1)
      sudo bash "$SCRIPTS_DIR/install_all.sh" \
        $([ "${DRY:-0}" -eq 1 ] && echo "-n")
      whiptail --msgbox "Install all complete. Please reboot." 8 50
      ;;
    2)
      sudo bash "$SCRIPTS_DIR/install_driver.sh" gc2093 \
        $([ "${DRY:-0}" -eq 1 ] && echo "-n")
      whiptail --msgbox "ECM100 (GC2093) install complete. Please reboot." 8 50
      ;;
    3)
      sudo bash "$SCRIPTS_DIR/install_driver.sh" imx675 \
        $([ "${DRY:-0}" -eq 1 ] && echo "-n")
      whiptail --msgbox "ECM300 (IMX675) install complete. Please reboot." 8 50
      ;;
    4)
      sudo bash "$SCRIPTS_DIR/uninstall_drivers.sh" \
        $([ "${DRY:-0}" -eq 1 ] && echo "-n")
      whiptail --msgbox "Drivers uninstalled. Please reboot." 8 50
      ;;
    5)
      sudo bash "$SCRIPTS_DIR/rollback.sh" \
        $([ "${DRY:-0}" -eq 1 ] && echo "-n")
      whiptail --msgbox "Rollback complete. Please reboot." 8 50
      ;;
    6)
      SENSOR=$(whiptail --title "$SCRIPT_NAME" --menu "Choose sensor:" \
        15 60 2 \
        gc2093 "ECM100 (GC2093)" \
        imx675 "ECM300 (IMX675)" 3>&1 1>&2 2>&3)
      if [[ "$SENSOR" =~ ^(gc2093|imx675)$ ]]; then
        sudo bash "$SCRIPTS_DIR/switch_sensor.sh" "$SENSOR" \
          $([ "${DRY:-0}" -eq 1 ] && echo "-n")
        whiptail --msgbox "$SENSOR overlay switched. Please reboot." 8 50
      else
        whiptail --msgbox "Unknown sensor tag: $SENSOR" 8 60
      fi
      ;;
    7)
      STATUS=$(bash "$SCRIPTS_DIR/check_installation.sh" full || true)
      whiptail --title "Installation Status" --msgbox "$STATUS" 20 70
      ;;
    8)
      break
      ;;
    *)
      echo "[${SCRIPT_NAME}][ERROR] Unsupported option: $ACTION"
      exit 1
      ;;
  esac

done

echo "[${SCRIPT_NAME}] Wizard exited at $(date +'%Y-%m-%d %H:%M:%S')"
exit 0
