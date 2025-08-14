# install_imx675.sh
#!/usr/bin/env bash
# 此腳本用於安裝 IMX675 驅動
source common.sh
SKIP_CONFIG="${SKIP_CONFIG:-0}" SENSOR=imx675 install_driver.sh

if [[ $? -ne 0 ]]; then
  echo "[install_imx675] Failed to install IMX675 driver."
  exit 1
fi
echo "[install_imx675] IMX675 driver installed successfully."