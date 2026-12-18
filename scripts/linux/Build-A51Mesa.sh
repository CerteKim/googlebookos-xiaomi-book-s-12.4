#!/usr/bin/env bash
# Build Mesa 26.2.4 Freedreno GLES/EGL libraries for GooglebookOS Android 17 (API 35, arm64).
#
# Uses the exact pinned Mesa 26.2.4 + libdrm 2.4.133 + expat 2.5.0 + mapper5/UBWC/GMEM/disk-cache
# patches from the pinned googlebookos_surface_pro_x reference repo, plus our local fix:
#   scripts/linux/mesa/0001-freedreno-bo-cache-free-purged-freelist-on-hit.patch
#
# On x86_64 hosts, uses Android NDK r28c's aarch64-linux-android35-clang directly.
# On aarch64 hosts, extracts only the NDK sysroot + compiler-rt/libunwind libraries and
# compiles natively with host clang/lld (fast, no QEMU translation required).
#
# Usage:
#   bash scripts/linux/Build-A51Mesa.sh
#
# Outputs:
#   $WORK/out/mesa/libEGL_freedreno.so
#   $WORK/out/mesa/libGLESv1_CM_freedreno.so
#   $WORK/out/mesa/libGLESv2_freedreno.so
#   $WORK/out/mesa/libgallium_dri.so
#   $WORK/out/mesa/libdrm.so
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
REF="${REF:-$(cd "$PROJ/.." && pwd)/references/googlebookos_surface_pro_x}"
WORK="${WORK:-$HOME/work/a51}"
DL="$WORK/src/mesa"
BLD="$WORK/build/mesa-a51"
OUT="$WORK/out/mesa"
JOBS="${JOBS:-$(nproc)}"
ARCH="$(uname -m)"

mkdir -p "$DL" "$BLD" "$OUT"

fetch_sha256() {
  local name="$1" url="$2" want="$3"
  local dst="$DL/$name"
  if [ ! -f "$dst" ]; then
    echo "Downloading $name..."
    curl -fL --retry 3 -C - -o "$dst" "$url"
  fi
  echo "$want  $dst" | sha256sum -c -
}

fetch_sha1() {
  local name="$1" url="$2" want="$3"
  local dst="$DL/$name"
  if [ ! -f "$dst" ]; then
    echo "Downloading $name..."
    curl -fL --retry 3 -C - -o "$dst" "$url"
  fi
  echo "$want  $dst" | sha1sum -c -
}

echo "== 1. Verify pinned sources =="
fetch_sha256 mesa-26.2.4.tar.xz \
  https://archive.mesa3d.org/mesa-26.2.4.tar.xz \
  bce5f7fbebb934373b86c999a064d52fb5065878dc57f287f95346648ec832e9
fetch_sha256 libdrm-2.4.133.tar.xz \
  https://dri.freedesktop.org/libdrm/libdrm-2.4.133.tar.xz \
  fc68f9d0ba2ea63c9432a299e14fea09fad7a8a66e8039fcd7802ca59f77b4f5
fetch_sha256 expat-2.5.0.tar.bz2 \
  https://github.com/mesonbuild/wrapdb/releases/download/expat_2.5.0-3/expat-2.5.0.tar.bz2 \
  ef2420f0232c087801abf705e89ae65f6257df6b7931d37846a193ef2e8cdcbe
fetch_sha256 expat_2.5.0-3_patch.zip \
  https://wrapdb.mesonbuild.com/v2/expat_2.5.0-3/get_patch \
  e30c8c32f79fd4563a86a5c9cfe419568c35b775077c2d1428170081129406b4
fetch_sha256 mesa-android-mapper5.patch \
  https://raw.githubusercontent.com/skylartaylor/gbos-vm/3b08ed29a73858644c65f24e06ee2a7cfb7e3774/patches/mesa-android-mapper5.patch \
  d9dcfd32debe9ca5c06cdfa8fe51233eb17cb5f04702e2e498831cbbca6b18f4

NDK_DIR="${NDK:-$BLD/android-ndk-r28c}"
LLVM_PREBUILT="$NDK_DIR/toolchains/llvm/prebuilt/linux-x86_64"
if [ ! -d "$LLVM_PREBUILT/sysroot/usr/lib/aarch64-linux-android/35" ]; then
  fetch_sha1 android-ndk-r28c-linux.zip \
    https://dl.google.com/android/repository/android-ndk-r28c-linux.zip \
    a7b54a5de87fecd125a17d54f73c446199e72a64
  echo "== 2. Extract Android NDK r28c (host=$ARCH) =="
  if [ "$ARCH" = "aarch64" ]; then
    unzip -q -o "$DL/android-ndk-r28c-linux.zip" \
      'android-ndk-r28c/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/include/*' \
      'android-ndk-r28c/toolchains/llvm/prebuilt/linux-x86_64/sysroot/usr/lib/aarch64-linux-android/*' \
      'android-ndk-r28c/toolchains/llvm/prebuilt/linux-x86_64/lib/clang/*/lib/linux/*aarch64*' \
      -d "$BLD"
  else
    unzip -q -o "$DL/android-ndk-r28c-linux.zip" -d "$BLD"
  fi
fi

SRC="$BLD/mesa-26.2.4"
STAMP="$BLD/.patched"
if [ ! -f "$STAMP" ]; then
  echo "== 3. Unpack and patch Mesa 26.2.4 =="
  rm -rf "$SRC" "$BLD/expat-meson" "$BLD/build"
  tar -xf "$DL/mesa-26.2.4.tar.xz" -C "$BLD"
  tar -xf "$DL/libdrm-2.4.133.tar.xz" -C "$SRC/subprojects"
  tar -xf "$DL/expat-2.5.0.tar.bz2" -C "$SRC/subprojects"
  mkdir -p "$BLD/expat-meson"
  unzip -q -o "$DL/expat_2.5.0-3_patch.zip" -d "$BLD/expat-meson"
  cp -r "$BLD/expat-meson/." "$SRC/subprojects/"

  python3 - "$DL/mesa-android-mapper5.patch" "$BLD/mapper5.patch" <<'PY'
from pathlib import Path
import sys
Path(sys.argv[2]).write_text(Path(sys.argv[1]).read_text().rstrip() + "\n")
PY
  patch --batch --fuzz=0 -p1 -d "$SRC" -i "$BLD/mapper5.patch"
  python3 "$REF/scripts/patch-mesa-sq2-multiplane.py" \
    "$SRC/src/util/u_gralloc/u_gralloc_vm_mapper5.cpp"
  for p in \
    "$REF/patches/mesa-26.2.4-freedreno-msaa-zsbuf-gmem.patch" \
    "$REF/patches/mesa-26.2.4-android-egl-ubwc.patch" \
    "$REF/patches/mesa-26.2.4-disk-cache-blob-get-two-step.patch" \
    "$SCRIPT_DIR/mesa/0001-freedreno-bo-cache-free-purged-freelist-on-hit.patch"; do
    patch --batch --fuzz=0 -p1 -d "$SRC" -i "$p"
  done
  touch "$STAMP"
fi

echo "== 4. Prepare Meson cross file (host=$ARCH) =="
mkdir -p "$BLD/pkgconfig" "$BLD/wrappers"
CROSS="$BLD/android.cross"
if [ "$ARCH" = "aarch64" ]; then
  HOST_RES="$(clang -print-resource-dir)"
  NDK_RT_LIB="$(echo "$LLVM_PREBUILT"/lib/clang/*/lib/linux | awk '{print $1}')"
  SYSROOT="$LLVM_PREBUILT/sysroot"
  RES="$BLD/resource-dir"
  rm -rf "$RES"
  mkdir -p "$RES/lib"
  ln -s "$HOST_RES/include" "$RES/include"
  ln -s "$NDK_RT_LIB" "$RES/lib/linux"

  cat > "$BLD/wrappers/cc" <<EOF
#!/bin/sh
exec clang --target=aarch64-linux-android35 --sysroot="$SYSROOT" -resource-dir="$RES" --start-no-unused-arguments -fuse-ld=lld -rtlib=compiler-rt -unwindlib=libunwind --end-no-unused-arguments "\$@"
EOF
  cat > "$BLD/wrappers/cxx" <<EOF
#!/bin/sh
exec clang++ --target=aarch64-linux-android35 --sysroot="$SYSROOT" -resource-dir="$RES" --start-no-unused-arguments -fuse-ld=lld -rtlib=compiler-rt -unwindlib=libunwind -stdlib=libc++ -fno-exceptions --end-no-unused-arguments "\$@"
EOF
  chmod +x "$BLD/wrappers/cc" "$BLD/wrappers/cxx"
  cat > "$CROSS" <<EOF
[binaries]
c = '$BLD/wrappers/cc'
cpp = ['$BLD/wrappers/cxx', '--start-no-unused-arguments', '-static-libstdc++', '--end-no-unused-arguments']
ar = 'llvm-ar'
strip = 'llvm-strip'
pkg-config = '/usr/bin/pkg-config'
[host_machine]
system = 'android'
cpu_family = 'aarch64'
cpu = 'armv8'
endian = 'little'
[properties]
needs_exe_wrapper = true
pkg_config_libdir = '$BLD/pkgconfig'
EOF
else
  cat > "$CROSS" <<EOF
[binaries]
c = '$LLVM_PREBUILT/bin/aarch64-linux-android35-clang'
cpp = ['$LLVM_PREBUILT/bin/aarch64-linux-android35-clang++', '-fno-exceptions', '--start-no-unused-arguments', '-static-libstdc++', '--end-no-unused-arguments']
ar = '$LLVM_PREBUILT/bin/llvm-ar'
strip = '$LLVM_PREBUILT/bin/llvm-strip'
pkg-config = '/usr/bin/pkg-config'
[host_machine]
system = 'android'
cpu_family = 'aarch64'
cpu = 'armv8'
endian = 'little'
[properties]
needs_exe_wrapper = true
pkg_config_libdir = '$BLD/pkgconfig'
EOF
fi

if [ ! -f "$BLD/build/build.ninja" ]; then
  echo "== 5. Meson setup =="
  meson setup "$BLD/build" "$SRC" \
    --cross-file "$CROSS" \
    --buildtype=release \
    --wrap-mode=nodownload \
    -Dforce_fallback_for=libdrm,expat \
    -Dallow-fallback-for=libdrm \
    -Dplatforms=android \
    -Dplatform-sdk-version=35 \
    -Dandroid-stub=true \
    -Dandroid-libbacktrace=disabled \
    -Dllvm=disabled \
    -Dglx=disabled \
    -Dgbm=disabled \
    -Dvideo-codecs= \
    -Dgallium-va=disabled \
    -Dzstd=disabled \
    -Dgallium-drivers=freedreno \
    -Dfreedreno-kmds=msm \
    -Dvulkan-drivers= \
    -Degl=enabled \
    -Dgles1=enabled \
    -Dgles2=enabled \
    -Dopengl=true \
    -Degl-lib-suffix=_freedreno \
    -Dgles-lib-suffix=_freedreno
fi

echo "== 6. Ninja build (jobs=$JOBS) =="
ninja -j "$JOBS" -C "$BLD/build"

echo "== 7. Strip and install to $OUT =="
STRIP_BIN="${LLVM_PREBUILT}/bin/llvm-strip"
[ "$ARCH" = "aarch64" ] && STRIP_BIN="llvm-strip"

declare -A OUTPUTS=(
  [libEGL_freedreno.so]=src/egl/libEGL_freedreno.so
  [libGLESv1_CM_freedreno.so]=src/mesa/glapi/es1api/libGLESv1_CM_freedreno.so
  [libGLESv2_freedreno.so]=src/mesa/glapi/es2api/libGLESv2_freedreno.so
  [libgallium_dri.so]=src/gallium/targets/dri/libgallium_dri.so
  [libdrm.so]=subprojects/libdrm-2.4.133/libdrm.so
)
for name in "${!OUTPUTS[@]}"; do
  "$STRIP_BIN" --strip-unneeded -o "$OUT/$name" "$BLD/build/${OUTPUTS[$name]}"
  file "$OUT/$name" | grep -q 'ARM aarch64'
done
(cd "$OUT" && sha256sum "${!OUTPUTS[@]}" | sort)
echo "A51_MESA_BUILD_OK $OUT"
