#!/usr/bin/env bash
set -euo pipefail
# common.sh - 通用脚本庫
# 腳本名稱 用於日誌和錯誤處理
SCRIPT_NAME=$(basename "${BASH_SOURCE[0]}")

# 動態獲取腳本目錄和項目根目錄
# 確保腳本在任何目錄下都能正確運行
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
SCRIPTS_DIR="$PROJECT_ROOT/scripts"

# 動態獲取 config.txt 路徑
# 根據不同的系統結構，可能在 /boot/firmware 或 /boot
if [[ -f /boot/firmware/config.txt ]]; then
  CFG=/boot/firmware/config.txt
elif [[ -f /boot/config.txt ]]; then
  CFG=/boot/config.txt
else
  echo "[${SCRIPT_NAME}][ERROR] 找不到 config.txt" >&2
  exit 1
fi

# -- 新增：动态检测 Overlay 目录 --
if   [[ -d /boot/firmware/overlays ]]; then
  OVERLAY_DIR=/boot/firmware/overlays
elif [[ -d /boot/overlays        ]]; then
  OVERLAY_DIR=/boot/overlays
else
  echo "[${SCRIPT_NAME}][ERROR] 找不到 Device Tree overlays 目录" >&2
  exit 1
fi
# -------------------------------

# Log目錄以及清理舊日誌
LOG_DIR="$PROJECT_ROOT/Log"
mkdir -p "$LOG_DIR"
# 清理超過7天的日誌文件
# 使用 -mtime +7 查找並刪除超過7天的日誌
# 使用 || true 確保即使沒有找到文件也不會報錯
find "$LOG_DIR" -type f -name "*.log" -mtime +7 -delete || true

# 日誌文件名格式：<脚本名>_<日期时间>.log
LOG_FILE="$LOG_DIR/${SCRIPT_NAME}_$(date +%Y%m%d_%H%M%S).log"

# 將標準輸出和錯誤輸出重定向到日誌文件
exec > >(tee -a "$LOG_FILE") 2>&1

# 錯誤處理函數
# 在腳本出錯時打印錯誤信息並退出
# 使用 trap 捕獲錯誤並調用 on_error 函數
on_error() {
  local lineno=$1
  echo "[${SCRIPT_NAME}][ERROR] 第 ${lineno} 行出错，退出中..." >&2
  exit 1
}
trap 'on_error $LINENO' ERR

# Dry-run 支持
# 解析命令行參數，支持 -n 或 --dry-run 選項
# 如果設置了 Dry-run，則只打印命令而不執行
# 用法：./script.sh [-n|--dry-run]
DRY=0
for arg in "$@"; do
  case "$arg" in
    -n|--dry-run)
      DRY=1
      shift
      ;;
    -h|--help)
      echo "Usage: $SCRIPT_NAME [-n|--dry-run]"
      exit 0
      ;;
  esac
done

# do_cmd: 包裝函數，用於執行命令
# 如果 DRY 為 1，則只打印命令而不執行
# 如果 DRY 為 0，則使用 eval 執行命令
do_cmd() {
  echo "[${SCRIPT_NAME}] $*"
  [[ "$DRY" -eq 0 ]] && eval "$*"
}

# # 檢查 root 權限，確保需要超級使用者執行的腳本不會被誤用
# if [[ $EUID -ne 0 ]]; then
# echo "[${SCRIPT_NAME}][ERROR] 需要 root 權限" >&2
# exit 1
# fi
