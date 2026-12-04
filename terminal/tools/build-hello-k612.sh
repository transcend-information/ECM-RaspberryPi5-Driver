#!/bin/bash
# Build as a regular user on the Bookworm arm64 libcamera 0.5.2 development image.
# Arguments: v1.7.0 source tarball, new output directory.
set -euo pipefail
source_tar=$(realpath "$1")
patch_dir=$(dirname "$(realpath "$0")")
test "$(uname -m)" = aarch64
test "$(pkg-config --modversion libcamera)" = 0.5.2
test "$(sha256sum "$source_tar" | cut -d' ' -f1)" = 22f54d861be15b6e83ada605a208fee19575cc425069c40e038fce6cdd5ff446
mkdir "$2"
cd "$2"
tar xzf "$source_tar"
cd rpicam-apps-1.7.0
patch -p1 < "$patch_dir/requests-lock.patch"
echo 5a3f5965aca96c2d575261e4e4045f0e0481279b > version.gen
sed -i 's/@VER@/v1.7.0 5a3f5965aca9 ECM requests-lock.1/g' core/version.cpp.in
meson setup local-build --prefix=/usr --buildtype=release --wrap-mode=nodownload \
    -Denable_egl=enabled -Denable_drm=enabled -Denable_qt=enabled -Denable_libav=disabled \
    -Denable_hailo=disabled -Ddownload_hailo_models=false
ninja -j2 -C local-build rpicam_app.so.1.7.0
strip --strip-unneeded -o ../rpicam_app.so.1.7.0 local-build/rpicam_app.so.1.7.0
sha256sum ../rpicam_app.so.1.7.0
