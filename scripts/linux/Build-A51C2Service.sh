#!/usr/bin/env bash
# Build the unified SQ2 Codec2 AIDL hardware video service (encoders + decoders)
# from $WORK/c2-build into $WORK/out/venus/sq2-c2-enc-service.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJ="$(cd "$SCRIPT_DIR/../.." && pwd)"
REF="${REF:-$(cd "$PROJ/.." && pwd)/references/googlebookos_surface_pro_x}"
WORK="${WORK:-$HOME/work/a51}"
C2="$WORK/c2-build"
OUT="$WORK/out/venus/sq2-c2-enc-service"

NDK="$C2/ndk/android-ndk-r28c/toolchains/llvm/prebuilt/linux-x86_64"
SYSROOT="$NDK/sysroot"
HOST_RES="$(clang -print-resource-dir)"
NDK_RT="$(echo "$NDK"/lib/clang/*/lib/linux | awk '{print $1}')"
if [ ! -f "$NDK_RT/libclang_rt.builtins-aarch64-android.a" ] && [ -d "$WORK/build/mesa-a51/android-ndk-r28c" ]; then
  NDK_RT="$(echo "$WORK"/build/mesa-a51/android-ndk-r28c/toolchains/llvm/prebuilt/linux-x86_64/lib/clang/*/lib/linux | awk '{print $1}')"
fi
RES="$C2/out/resource-dir"
rm -rf "$RES"
mkdir -p "$RES/lib/aarch64-unknown-linux-android35" "$C2/out" "$WORK/out/venus"
ln -s "$HOST_RES/include" "$RES/include"
ln -s "$NDK_RT" "$RES/lib/linux"
ln -s "$NDK_RT/libclang_rt.builtins-aarch64-android.a" "$RES/lib/aarch64-unknown-linux-android35/libclang_rt.builtins.a"
if [ -f "$NDK_RT/aarch64/libunwind.a" ]; then
  ln -s "$NDK_RT/aarch64/libunwind.a" "$RES/lib/aarch64-unknown-linux-android35/libunwind.a"
fi

STUB_INC="$C2/out/stub-inc"
mkdir -p "$STUB_INC"
cat > "$STUB_INC/libyuv.h" <<'EOF'
#pragma once
#include <cstdint>
#define LIBYUV_VERSION 1900
namespace libyuv {
struct YuvConstants { int unused; };
inline constexpr YuvConstants kYuvV2020Constants{0};
template <typename... Args> inline int I410ToAB30Matrix(Args...) { return -1; }
template <typename... Args> inline int I210ToAB30Matrix(Args...) { return -1; }
template <typename... Args> inline int I410ToI010(Args...) { return -1; }
template <typename... Args> inline int I210ToI010(Args...) { return -1; }
template <typename... Args> inline int I010ToP010(Args...) { return -1; }
template <typename... Args> inline int I010ToI420(Args...) { return -1; }
template <typename... Args> inline int I210ToI420(Args...) { return -1; }
template <typename... Args> inline int I444ToI420(Args...) { return -1; }
template <typename... Args> inline int I422ToI420(Args...) { return -1; }
}
EOF
cat > "$STUB_INC/Codec2BufferUtils.h" <<'EOF'
#pragma once
#include <C2Buffer.h>
#include <utils/Errors.h>
namespace android {
template <typename... Args> inline status_t ImageCopy(Args&&...) { return INVALID_OPERATION; }
inline bool IsI420(const C2GraphicView&) { return false; }
inline bool IsNV12(const C2GraphicView&) { return false; }
inline bool IsNV21(const C2GraphicView&) { return false; }
inline bool IsYUV420(const C2GraphicView&) { return false; }
inline bool IsP010(const C2GraphicView&) { return false; }
inline bool IsP210(const C2GraphicView&) { return false; }
inline bool IsRGB(const C2GraphicView&) { return false; }
}
EOF
cat > "$STUB_INC/Codec2CommonUtils.h" <<'EOF'
#pragma once
namespace android {
inline bool isAtLeastT() { return true; }
inline bool isHalPixelFormatSupported(int32_t) { return true; }
}
EOF

AOSP="$C2/aosp"
LIBS="$C2/libs"

FLAGS=(
  --target=aarch64-linux-android35
  --sysroot="$SYSROOT"
  -resource-dir="$RES"
  --start-no-unused-arguments
  -fuse-ld=lld
  -rtlib=compiler-rt
  -unwindlib=libunwind
  --end-no-unused-arguments
  -std=c++17 -fno-exceptions -fno-rtti -nostdinc++ -nostdlib++
  -O2 -ffunction-sections -fdata-sections -Wall -Wextra -Wno-deprecated-copy -Wno-unused-parameter -Wno-missing-field-initializers
  -isystem "$C2/libcxx"
  -I "$STUB_INC"
  -I "$C2/src/probe/video"
  -I "$REF/probe/video"
  -I "$C2/out/aidl-gen/include"
  -I "$AOSP/av/media/codec2/hal/aidl/include"
  -I "$AOSP/av/media/codec2/hal/common/include"
  -I "$AOSP/av/media/codec2/core/include"
  -I "$AOSP/av/media/codec2/vndk/include"
  -I "$AOSP/av/media/codec2/components/base/include"
  -I "$AOSP/av/media/module/foundation/include"
  -I "$AOSP/av/media/libstagefright/include"
  -I "$AOSP/libbase/include"
  -I "$AOSP/libhardware/include"
  -I "$AOSP/libhardware"
  -I "$AOSP/core/libcutils/include"
  -I "$AOSP/core/libutils/include"
  -I "$AOSP/core/libsystem/include"
  -I "$AOSP/logging/liblog/include"
  -I "$AOSP/libhidl/base/include"
  -I "$AOSP/libhidl/transport/include"
  -I "$AOSP/libhwbinder/include"
  -I "$AOSP/fmq/include"
  -I "$AOSP/native_ref/libs/binder/ndk/include_platform"
  -I "$AOSP/native_ref/libs/binder/ndk/include_cpp"
  -I "$AOSP/native_ref/libs/nativewindow/include"
  -I "$AOSP/native_ref/libs/ui/include"
)

if [ ! -f "$C2/out/SimpleC2Interface.o" ]; then
  echo "== compile SimpleC2Interface.cpp =="
  clang++ "${FLAGS[@]}" -c "$AOSP/av/media/codec2/components/base/SimpleC2Interface.cpp" \
    -o "$C2/out/SimpleC2Interface.o"
fi

if [ ! -f "$C2/out/SimpleC2Component.o" ]; then
  echo "== compile SimpleC2Component.cpp =="
  clang++ "${FLAGS[@]}" -c "$AOSP/av/media/codec2/components/base/SimpleC2Component.cpp" \
    -o "$C2/out/SimpleC2Component.o"
fi

echo "== compile & link sq2-c2-enc-service (unified enc+dec) =="
if [ -f "$OUT" ] && [ ! -f "${OUT}.enc-only" ]; then
  cp -p "$OUT" "${OUT}.enc-only"
fi

if [ ! -f "$C2/out/sq2-c2-enc-aidl-service.o" ] || \
   [ "$C2/src/probe/video/sq2-c2-enc-aidl-service.cpp" -nt "$C2/out/sq2-c2-enc-aidl-service.o" ] || \
   [ "$C2/src/probe/video/sq2-c2-v4l2-component.h" -nt "$C2/out/sq2-c2-enc-aidl-service.o" ] || \
   [ "$C2/src/probe/video/sq2-v4l2-session.h" -nt "$C2/out/sq2-c2-enc-aidl-service.o" ] || \
   [ "$C2/src/probe/video/sq2-c2-interface.h" -nt "$C2/out/sq2-c2-enc-aidl-service.o" ]; then
  clang++ "${FLAGS[@]}" -c "$C2/src/probe/video/sq2-c2-enc-aidl-service.cpp" \
    -o "$C2/out/sq2-c2-enc-aidl-service.o"
fi

clang++ "${FLAGS[@]}" \
  "$C2/out/sq2-c2-enc-aidl-service.o" \
  "$C2/out/SimpleC2Interface.o" \
  "$C2/out/SimpleC2Component.o" \
  "$LIBS/libcodec2_aidl.so" \
  "$LIBS/android.hardware.media.c2-V2-ndk.so" \
  "$LIBS/libbinder_ndk.so" \
  "$LIBS/libcodec2_vndk.so" \
  "$LIBS/libcodec2.so" \
  "$LIBS/vendor_libstagefright_foundation.so" \
  "$LIBS/libbase.so" \
  "$LIBS/libcutils.so" \
  "$LIBS/libutils.so" \
  "$LIBS/libnativewindow.so" \
  "$LIBS/libc++.so" \
  -Wl,--gc-sections -Wl,--allow-shlib-undefined -llog \
  -o "$C2/out/sq2-c2-enc-service"

llvm-strip --strip-unneeded -o "$OUT" "$C2/out/sq2-c2-enc-service"
chmod 755 "$OUT"
ls -lh "$OUT"
sha256sum "$OUT"
echo "A51_C2_SERVICE_BUILD_OK $OUT"
