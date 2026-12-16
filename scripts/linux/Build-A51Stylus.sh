#!/usr/bin/env bash
# Build Xiaomi Book S 12.4 (a51) magnetic stylus wireless charger driver:
#   - ra9530-charger.ko : Renesas RA9530 TX / Hall dock driver for pen_charger (i2c8 @ 0x3b)
#
# Upstream driver: https://github.com/CerteKim/ra9530-mainline (GPL-2.0)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$HOME/work/a51}"
KDIR="${KDIR:-$WORK/kernel/linux-6.18.60}"
OUT="${OUT:-$WORK/out/stylus}"

mkdir -p "$OUT" "$WORK/build/stylus-mod"
cp -f "$SCRIPT_DIR/stylus/ra9530-charger.c" "$SCRIPT_DIR/stylus/Makefile" "$WORK/build/stylus-mod/"

echo "== 1. Build ra9530-charger.ko against $KDIR =="
make -C "$KDIR" ARCH=arm64 LLVM=1 M="$WORK/build/stylus-mod" modules
llvm-strip --strip-unneeded "$WORK/build/stylus-mod/ra9530-charger.ko"
cp -v "$WORK/build/stylus-mod/ra9530-charger.ko" "$OUT/ra9530-charger.ko"
file "$OUT/ra9530-charger.ko"
ls -lh "$OUT/ra9530-charger.ko"
