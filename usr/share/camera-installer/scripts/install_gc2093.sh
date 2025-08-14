# install_gc2093.sh
#!/usr/bin/env bash
# 此脚本用於安裝 GC2093 驅動
source common.sh
SKIP_CONFIG="${SKIP_CONFIG:-0}" SENSOR=gc2093 install_driver.sh

if [[ $? -ne 0 ]]; then
  echo "[install_gc2093] Failed to install GC2093 driver."
  exit 1
fi
echo "[install_gc2093] GC2093 driver installed successfully."