# Updated one_click.sh
#!/usr/bin/env bash
# 此腳本用於一鍵安裝或卸載相機驅動
# 支持模式：all、gc2093、imx675、uninstall、rollback
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"

# Script name for logs
SCRIPT_NAME="one_click"

usage() {
  echo "Usage: $SCRIPT_NAME [-n|--dry-run] {all|gc2093|imx675|uninstall|rollback}"
  exit 1
}

# parse mode (common.sh already handled -n|--dry-run)
MODE=${1:-all}
case "$MODE" in
  all|gc2093|imx675|uninstall|rollback) ;;
  *) usage ;; 
esac

# kernel version warning
KVER=$(uname -r)
if ! [[ "$KVER" =~ ^6\.12\.|^5\.15\. ]]; then
  echo "[$SCRIPT_NAME][WARN] Kernel version $KVER is not officially supported"
fi

# mutex lock
LOCKFILE="/tmp/camera-installer.lock"
exec 200>"$LOCKFILE"
flock -n 200 || { echo "[$SCRIPT_NAME][ERROR] Another instance is running."; exit 1; }
trap 'flock -u 200' EXIT

# dispatch
case "$MODE" in
  all)
    do_cmd "bash \"$SCRIPTS_DIR/install_all.sh\" $([ $DRY -eq 1 ] && echo '-n')"
    ;;
  gc2093)
    do_cmd "bash \"$SCRIPTS_DIR/install_driver.sh\" gc2093 $([ $DRY -eq 1 ] && echo '-n')"
    ;;
  imx675)
    do_cmd "bash \"$SCRIPTS_DIR/install_driver.sh\" imx675 $([ $DRY -eq 1 ] && echo '-n')"
    ;;
  uninstall)
    do_cmd "bash \"$SCRIPTS_DIR/uninstall_drivers.sh\" $([ $DRY -eq 1 ] && echo '-n')"
    ;;
  rollback)
    do_cmd "bash \"$SCRIPTS_DIR/rollback.sh\" $([ $DRY -eq 1 ] && echo '-n')"
    ;;
esac

# finish
echo "[$SCRIPT_NAME] Completed at $(date +'%Y-%m-%d %H:%M:%S')"
echo "[$SCRIPT_NAME] Please reboot to apply changes."
if [[ "$MODE" == "all" ]]; then
  echo "[$SCRIPT_NAME] To switch sensors, run:"
  echo "  sudo $SCRIPTS_DIR/switch_sensor.sh gc2093   # or imx675"
fi