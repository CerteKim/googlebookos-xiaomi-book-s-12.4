#!/usr/bin/env bash
# Build the Xiaomi Book S (a51) GooglebookOS 6.18.60 kernel.
#
#   base config : GooglebookOS kernel-6.18-baseline.config (pinned reference copy)
#   device tree : linux-a51 sc8180x-xiaomi-book-12.4.dts + Book S sc8180x.dtsi
#   toolchain   : LLVM=1 (clang/lld from the distro), cross aarch64
#
# Usage:
#   bash scripts/linux/Build-A51Kernel.sh [--clean-config]
#
# Outputs (all on the D: drive through the WSL ext4.vhdx):
#   $OUT/Image                                 arm64 kernel image
#   $OUT/sc8180x-xiaomi-book-12.4.dtb          Book S device tree blob
#   $OUT/build.log                             full build log
#   $OUT/config-a51                           effective config for review
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$HOME/work/a51}"
KDIR="${KDIR:-$WORK/kernel/linux-6.18.60}"
OUT="${OUT:-$WORK/out/kernel}"
REPO="${REPO:-$(cd "$SCRIPT_DIR/../../.." && pwd)}"
BASE_CONFIG="$REPO/references/googlebookos_surface_pro_x/configs/kernel-6.18-hybrid.config"
DTB_NAME="sc8180x-xiaomi-book-12.4.dtb"
JOBS="${JOBS:-$(nproc)}"

mkdir -p "$OUT" "$WORK/out"

cd "$KDIR"

echo "== 0a. Book S DSI PHY + single-slice DSC + board patches + QTI DPU/A680 =="
bash "$SCRIPT_DIR/Port-A51DsiPhyFix.sh" | tail -4 || exit 1
bash "$SCRIPT_DIR/Port-A51DscFix.sh" | tail -4 || exit 1
bash "$SCRIPT_DIR/Port-A51BoardPatches.sh" | tail -4 || exit 1
python3 "$SCRIPT_DIR/Port-A51QtiDisplayAndGpu.py" | tail -4 || exit 1

echo "== 0b. sync Book S device tree into the kernel tree =="
REFDTS="${REFDTS:-$WORK/ref/linux-a51/arch/arm64/boot/dts/qcom}"
REFDTSTREE="${REFDTSTREE:-$WORK/ref/linux-a51-tree/arch/arm64/boot/dts/qcom}"
KDTS=arch/arm64/boot/dts/qcom
for f in sc8180x.dtsi sc8180x-pmics.dtsi sc8180x-xiaomi-book-12.4.dts; do
  if [ -f "$REFDTS/$f" ]; then src="$REFDTS/$f"; else src="$REFDTSTREE/$f"; fi
  if [ ! -f "$src" ]; then echo "ERROR: missing DT source $f ($src)"; exit 1; fi
  cmp -s "$src" "$KDTS/$f" || cp -v "$src" "$KDTS/$f"
done
# Add safe pwm-backlight brightness-levels floor so Android's logarithmic slider
# does not drop below the panel LED driver turn-on threshold (~18-20% duty cycle).
python3 - "$KDTS/sc8180x-xiaomi-book-12.4.dts" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
old = "\tbacklight: backlight {\n\t\tcompatible = \"pwm-backlight\";\n\n\t\tpwms = <&pmc8180c_lpg 4 53230>;\n\t};"
new = (
    "\tbacklight: backlight {\n"
    "\t\tcompatible = \"pwm-backlight\";\n\n"
    "\t\tpwms = <&pmc8180c_lpg 4 53230>;\n"
    "\t\tbrightness-levels = <0 650 850 1100 1400 1750 2150 2550 2950 3326>;\n"
    "\t\tnum-interpolated-steps = <32>;\n"
    "\t\tdefault-brightness-level = <160>;\n"
    "\t};"
)
if new not in s:
    assert old in s, "backlight node anchor not found in sc8180x-xiaomi-book-12.4.dts"
    p.write_text(s.replace(old, new, 1))
# Replace certe diagnostic-only &venus stub with upstream SC8180X IRIS/Venus node
# backed by Book S signed qcvss8180.mbn firmware and reserved video_mem.
s = p.read_text()
old_venus = (
    "&venus {\n"
    "\tcompatible = \"certe,sc8180x-vpu-diag\";\n"
    "\tclocks = <&rpmhcc RPMH_CXO_CLK>,\n"
    "\t\t <&gcc GCC_VIDEO_AXIC_CLK>,\n"
    "\t\t <&gcc GCC_VIDEO_AXI0_CLK>,\n"
    "\t\t <&gcc GCC_VIDEO_AXI1_CLK>,\n"
    "\t\t <&videocc VIDEO_CC_MVSC_CORE_CLK>,\n"
    "\t\t <&videocc VIDEO_CC_MVS0_CORE_CLK>,\n"
    "\t\t <&videocc VIDEO_CC_MVS1_CORE_CLK>,\n"
    "\t\t <&videocc VIDEO_CC_IRIS_AHB_CLK>;\n"
    "\tclock-names = \"video_xo\", \"axic\", \"iface\", \"axi1\",\n"
    "\t\t      \"core\", \"vcodec0_core\", \"cvp_core\", \"ahb\";\n"
    "\tpower-domains = <&rpmhpd SC8180X_MMCX>,\n"
    "\t\t\t<&videocc VENUS_GDSC>,\n"
    "\t\t\t<&videocc VCODEC0_GDSC>,\n"
    "\t\t\t<&videocc VCODEC1_GDSC>;\n"
    "\tpower-domain-names = \"mmcx\", \"venus\", \"vcodec0\", \"cvp\";\n"
    "\tiommus = <&apps_smmu 0x2300 0x60>;\n"
    "\tmemory-region = <&video_mem>, <&video_iova>;\n"
    "\tcerte,queue-dma;\n"
    "\tcerte,windows-video-sid;\n"
    "\tstatus = \"okay\";\n"
    "};"
)
new_venus = (
    "&venus {\n"
    "\tmemory-region = <&video_mem>;\n"
    "\tfirmware-name = \"qcom/XIAOMI/BOOK124/qcvss8180.mbn\";\n"
    "\tstatus = \"okay\";\n"
    "};"
)
if new_venus not in s and old_venus in s:
    p.write_text(s.replace(old_venus, new_venus, 1))
# Enable Type-C DisplayPort Alt-Mode on primary USB-C port (&mdss_dp0 <-> &usb_prim_qmpphy)
s = p.read_text()
dp_block = (
    "\n&mdss_dp0 {\n\tstatus = \"okay\";\n};\n\n"
    "&mdss_dp0_out {\n\tdata-lanes = <0 1>;\n\tremote-endpoint = <&usb_prim_qmpphy_dp_in>;\n};\n\n"
    "&usb_prim_qmpphy_dp_in {\n\tremote-endpoint = <&mdss_dp0_out>;\n};\n"
)
if "&mdss_dp0 {" not in s:
    p.write_text(s + dp_block)
s = p.read_text()
old_mbhc = "\t\t\t\tqcom,micbias4-microvolt = <1800000>;\n\t\t\t\tqcom,mbhc-buttons-vthreshold-microvolt ="
new_mbhc = "\t\t\t\tqcom,micbias4-microvolt = <1800000>;\n\t\t\t\tqcom,hphl-jack-type-normally-closed;\n\t\t\t\tqcom,ground-jack-type-normally-closed;\n\t\t\t\tqcom,mbhc-buttons-vthreshold-microvolt ="
if "qcom,hphl-jack-type-normally-closed;" not in s and old_mbhc in s:
    p.write_text(s.replace(old_mbhc, new_mbhc, 1))
# Fix swapped usb_prim_qmpphy regulator rails (0.88V phy / 1.2V pll) and enable
# USB dual-role (OTG + usb-role-switch, defaulting to host) on usb_prim_dwc3 so
# Type-C supports wired ADB/MTP peripheral mode when connected to a host PC
# while remaining host by default for USB boot media and hubs.
s = p.read_text()
old_qmp = (
    "&usb_prim_qmpphy {\n"
    "\tvdda-phy-supply = <&vreg_l3c_1p2>;\n"
    "\tvdda-pll-supply = <&vreg_l5e_0p88>;"
)
new_qmp = (
    "&usb_prim_qmpphy {\n"
    "\tvdda-phy-supply = <&vreg_l5e_0p88>;\n"
    "\tvdda-pll-supply = <&vreg_l3c_1p2>;"
)
if old_qmp in s:
    s = s.replace(old_qmp, new_qmp, 1)
old_dwc3 = "&usb_prim_dwc3 {\n\tdr_mode = \"host\";\n};"
new_dwc3 = (
    "&usb_prim_dwc3 {\n"
    "\tdr_mode = \"otg\";\n"
    "\tusb-role-switch;\n"
    "\trole-switch-default-mode = \"host\";\n"
    "};"
)
if old_dwc3 in s:
    s = s.replace(old_dwc3, new_dwc3, 1)
p.write_text(s)
PY
if ! grep -q "sc8180x-xiaomi-book-12.4" "$KDTS/Makefile"; then
  echo "adding DTB to qcom Makefile"
  sed -i "s|^dtb-\$(CONFIG_ARCH_QCOM) += sc8180x-primus.dtb$|dtb-\$(CONFIG_ARCH_QCOM) += sc8180x-primus.dtb\ndtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4.dtb|" "$KDTS/Makefile"
fi

# Second DTB variant with the GPU node disabled: display-only bring-up for
# the case where the Adreno firmware (zap/SQE/GMU) is not available yet but
# DPU/DSI/panel should still come up.
VARIANT="$KDTS/sc8180x-xiaomi-book-12.4-nogpu.dts"
cat > "$VARIANT" <<'DTS'
// Xiaomi Book S 12.4 (a51): display-only variant.
// Same board as sc8180x-xiaomi-book-12.4.dts but with the Adreno GPU left
// disabled, so msm can bind DPU + DSI + panel without the Adreno firmware
// (zap shader / SQE / GMU) that only exists in the vendor payload.
#include "sc8180x-xiaomi-book-12.4.dts"

&gpu {
	status = "disabled";
};
DTS
if ! grep -q "sc8180x-xiaomi-book-12.4-nogpu" "$KDTS/Makefile"; then
  sed -i "s|^dtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4.dtb$|dtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4.dtb\ndtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4-nogpu.dtb|" "$KDTS/Makefile"
fi

echo "== 1. base config =="
if [ ! -f .config ] || [ "${1:-}" = "--clean-config" ]; then
  cp -v "$BASE_CONFIG" .config
else
  echo "keeping existing .config (pass --clean-config to reset)"
fi

echo "== 2. a51 config overrides =="
SC=scripts/config
# --- identity: keep a stable release string so DTS/msm-only changes do not
# --- force a full rebuild of every external module ---
$SC --file .config --set-str LOCALVERSION "-a51-android1"
$SC --file .config --disable LOCALVERSION_AUTO
# --- core platform must be built in for bring-up ---
# KernelSU-Next needs the private "manual hook" kernel integration that is not
# part of the public GooglebookOS baseline patch and not needed for hardware
# bring-up; leaving it on aborts drivers/kernelsu with "No hooks were defined".
$SC --file .config --disable KSU
$SC --file .config --disable KSU_MANUAL_HOOK
# Surface-only SPI-HID driver (Book S uses I2C-HID) fails clang-21 -Wint-conversion
$SC --file .config --disable SPI_HID
$SC --file .config --enable ARCH_QCOM
$SC --file .config --enable PINCTRL_SC8180X
$SC --file .config --enable QCOM_RPMH
$SC --file .config --enable QCOM_RPMHPD
$SC --file .config --enable QCOM_SMD_RPM
# --- thermal (required by Android vendor.thermal-hal / ThermalManagerService) ---
$SC --file .config --enable NVMEM_QCOM_QFPROM
$SC --file .config --enable QCOM_TSENS
$SC --file .config --enable QCOM_SPMI_TEMP_ALARM
# --- Book S built-in Himax HIMX1234 I2C-HID touchscreen ---
$SC --file .config --module I2C_HID_OF
# --- Book S battery (pmic-glink / battmgr), PM8xxx RTC, SLPI FastRPC, and Type-C DP Alt-Mode ---
$SC --file .config --enable QCOM_PMIC_GLINK
$SC --file .config --enable BATTERY_QCOM_BATTMGR
$SC --file .config --enable UCSI_PMIC_GLINK
$SC --file .config --enable TYPEC_MUX_GPIO_SBU
$SC --file .config --enable RTC_DRV_PM8XXX
$SC --file .config --enable QCOM_FASTRPC
# --- storage: internal NVMe + eMMC/SD + pure-RAM zstd ZRAM (no disk writeback) ---
$SC --file .config --enable NVME_CORE
$SC --file .config --enable BLK_DEV_NVME
$SC --file .config --enable MMC
$SC --file .config --enable MMC_BLOCK
$SC --file .config --enable MMC_SDHCI
$SC --file .config --enable MMC_SDHCI_PLTFM
$SC --file .config --enable MMC_CQHCI
$SC --file .config --enable MMC_SDHCI_MSM
$SC --file .config --enable ZRAM
$SC --file .config --enable ZRAM_BACKEND_ZSTD
$SC --file .config --enable ZRAM_DEF_COMP_ZSTD
$SC --file .config --disable ZRAM_DEF_COMP_LZ4
$SC --file .config --disable ZRAM_DEF_COMP_LZO
$SC --file .config --set-str ZRAM_DEF_COMP "zstd"
$SC --file .config --disable ZRAM_WRITEBACK
# --- MGLRU (from SPX v1.1.0 kernel-6.18-hybrid.config) ---
$SC --file .config --enable LRU_GEN
$SC --file .config --enable LRU_GEN_ENABLED
$SC --file .config --enable LRU_GEN_WALKS_MMU
# --- USB: keyboard, storage, adb transport later ---
$SC --file .config --enable USB_SUPPORT
$SC --file .config --enable USB
$SC --file .config --enable USB_XHCI_HCD
$SC --file .config --enable USB_XHCI_PCI
$SC --file .config --enable USB_XHCI_PLATFORM
$SC --file .config --enable USB_DWC3
$SC --file .config --enable USB_DWC3_DUAL_ROLE
$SC --file .config --enable USB_DWC3_QCOM
$SC --file .config --enable USB_ROLE_SWITCH
$SC --file .config --enable USB_GADGET
$SC --file .config --enable USB_CONFIGFS
$SC --file .config --enable USB_CONFIGFS_F_FS
$SC --file .config --enable TYPEC
$SC --file .config --enable PHY_QCOM_QMP_COMBO
$SC --file .config --enable PHY_QCOM_USB_SNPS_FEMTO_V2
$SC --file .config --enable REGULATOR_QCOM_REFGEN
$SC --file .config --enable USB_STORAGE
$SC --file .config --enable SCSI
$SC --file .config --enable USB_HID
$SC --file .config --enable HID_GENERIC
# --- display: DRM_MSM resolves to =m via olddefconfig (loaded by initramfs) ---
$SC --file .config --enable DRM
$SC --file .config --enable DRM_MSM
$SC --file .config --enable DRM_MSM_KMS
$SC --file .config --enable DRM_MSM_MDSS
$SC --file .config --enable DRM_MSM_DSI
$SC --file .config --enable DRM_MSM_DSI_7NM_PHY
$SC --file .config --module DRM_PANEL_HIMAX_HX83121A
$SC --file .config --enable DRM_DSC
$SC --file .config --enable BACKLIGHT_CLASS_DEVICE
$SC --file .config --enable BACKLIGHT_PWM
$SC --file .config --enable PWM
$SC --file .config --enable FB
$SC --file .config --enable FRAMEBUFFER_CONSOLE
$SC --file .config --enable SYSFB
$SC --file .config --enable SYSFB_SIMPLEFB
# Keep DRM_SIMPLEDRM off so msm owns /dev/dri/card0 for QTI HWC / SurfaceFlinger
$SC --file .config --disable DRM_SIMPLEDRM
$SC --file .config --enable EFI
$SC --file .config --enable EFI_STUB
# --- touch / input ---
$SC --file .config --enable INPUT
$SC --file .config --enable INPUT_EVDEV
$SC --file .config --enable I2C_HID
# --- audio plumbing (WCD9340 over SLIMbus) ---
$SC --file .config --enable SLIMBUS
$SC --file .config --enable SLIM_QCOM_NGD_CTRL
$SC --file .config --enable SND_SOC_WCD934X
$SC --file .config --enable SND_SOC_QCOM
$SC --file .config --enable SOUND

echo "== 3. resolve config =="
make ARCH=arm64 LLVM=1 olddefconfig >/dev/null || { echo "olddefconfig failed"; exit 1; }
cp .config "$OUT/config-a51"
grep -E 'CONFIG_LOCALVERSION=|CONFIG_DRM_MSM=|CONFIG_MMC_SDHCI_MSM=|CONFIG_BLK_DEV_NVME=|CONFIG_DRM_PANEL_HIMAX_HX83121A=|CONFIG_DRM_SIMPLEDRM=|CONFIG_SYSFB_SIMPLEFB=|CONFIG_FRAMEBUFFER_CONSOLE=' .config

echo "== 4. build Image + DTBs (jobs=$JOBS) =="
make ARCH=arm64 LLVM=1 -j"$JOBS" Image "qcom/$DTB_NAME" "qcom/${DTB_NAME%.dtb}-nogpu.dtb" 2>&1 | tee "$OUT/build.log" | tail -25
st=${PIPESTATUS[0]}
echo "make_status=$st"

if [ "$st" -eq 0 ]; then
  cp -v arch/arm64/boot/Image "$OUT/Image"
  cp -v "arch/arm64/boot/dts/qcom/$DTB_NAME" "$OUT/$DTB_NAME"
  cp -v "arch/arm64/boot/dts/qcom/${DTB_NAME%.dtb}-nogpu.dtb" "$OUT/${DTB_NAME%.dtb}-nogpu.dtb"
  echo "kernel release: $(make -s ARCH=arm64 LLVM=1 kernelrelease)"
else
  echo "BUILD FAILED - see $OUT/build.log"
  grep -nE "error:|Error [0-9]" "$OUT/build.log" | head -40
  exit "$st"
fi

if [ "${BUILD_MODULES:-1}" = "1" ]; then
  echo "== 5. build + install modules =="
  make ARCH=arm64 LLVM=1 -j"$JOBS" modules 2>&1 | tee "$OUT/modules.log" | tail -5
  mst=${PIPESTATUS[0]}
  echo "modules_status=$mst"
  if [ "$mst" -ne 0 ]; then
    echo "MODULE BUILD FAILED - see $OUT/modules.log"
    grep -nE "error:|Error [0-9]" "$OUT/modules.log" | head -30
    exit "$mst"
  fi
  KREL="$(make -s ARCH=arm64 LLVM=1 kernelrelease)"
  echo "$KREL" > "$OUT/kernelrelease"
  rm -rf "$OUT/modules"
  make ARCH=arm64 LLVM=1 modules_install INSTALL_MOD_PATH="$OUT/modules" >/dev/null 2>&1
  depmod -b "$OUT/modules" "$KREL" 2>/dev/null || true
  echo "modules installed: $OUT/modules/lib/modules/$KREL"
  echo "module count: $(find "$OUT/modules/lib/modules/$KREL" -name '*.ko*' | wc -l)"
  du -sh "$OUT/modules"
fi
