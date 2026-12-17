#!/usr/bin/env bash
# Build Xiaomi Book S 12.4 (a51) lid switch + magnetic keyboard backlight daemon:
#   - a51-lid-kbd-watch : static ARM64 daemon handling SW_LID -> KEY_SLEEP/KEY_WAKEUP
#                         and suspending USB 2717:5032 cover keyboard backlight on sleep.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$HOME/work/a51}"
OUT="${OUT:-$WORK/out/power}"

mkdir -p "$OUT"
CC="${CC:-$(command -v aarch64-linux-gnu-gcc || command -v gcc)}"
STRIP="${STRIP:-$(command -v aarch64-linux-gnu-strip || command -v strip || command -v llvm-strip)}"
"$CC" -O2 -Wall -Wextra -static \
  "$SCRIPT_DIR/power/a51_lid_kbd_watch.c" \
  -o "$OUT/a51-lid-kbd-watch"
"$STRIP" "$OUT/a51-lid-kbd-watch"
file "$OUT/a51-lid-kbd-watch"
ls -lh "$OUT/a51-lid-kbd-watch"
