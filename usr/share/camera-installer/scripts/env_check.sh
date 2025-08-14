#!/usr/bin/env bash
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# 此腳本用於檢查環境和工具是否準備就緒

echo "=== Environment Check ==="
echo -n "Kernel:    "; uname -r
echo -n "libcamera: "
if command -v pkg-config &>/dev/null && pkg-config --modversion libcamera &>/dev/null; then
  pkg-config --modversion libcamera
else
  echo "not installed"
fi

for tool in meson ninja cmake dtc git; do
  if command -v $tool &>/dev/null; then
    echo "$tool:   $( $tool --version 2>&1 | head -n1 )"
  else
    echo "$tool:   not found"
  fi
done

echo "========================="
