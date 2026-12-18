#!/usr/bin/env bash
# Build Xiaomi Book S 12.4 (a51) experimental EL2 + Venus/IRIS1 hardware video decode:
#   1. external/venus (venus-core.ko, venus-dec.ko, venus-enc.ko) patched for xiaomi,book-12.4
#   2. sc8180x-xiaomi-book-12.4-el2.dtb (zap-shader disabled + venus-sq2@aa00000 + video-firmware)
#   3. a51-el2launch.efi (slbounce EL2 launcher for \A51\Image + \A51\sc8180x-xiaomi-book-12.4-el2.dtb)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/../../.." && pwd)"
WORK="${WORK:-$HOME/work/a51}"
KDIR="${KDIR:-$WORK/kernel/linux-6.18.60}"
KOUT="${KOUT:-$WORK/out/kernel}"
TAR="$REPO/references/googlebookos_surface_pro_x/source-dependencies/kernel-6.18/external-sources.tar.gz"

VDIR="$WORK/build/venus-a51"
VOUT="$WORK/out/venus"
EWORK="$WORK/build/slbounce-a51"
EOUT="$WORK/out/el2"
mkdir -p "$VOUT" "$EOUT"

echo "== 1. Build Book S external/venus modules =="
rm -rf "$VDIR"
mkdir -p "$VDIR"
tar -xzf "$TAR" -C "$VDIR" external/venus
python3 - "$VDIR/external/venus" <<'PY'
import sys
from pathlib import Path
v = Path(sys.argv[1])
for name in ("sq2_pil_mem_query.c", "sq2-venus-fw.c"):
    p = v / name
    s = p.read_text()
    old = '!of_machine_is_compatible("microsoft,surface-pro-x")'
    new = '(!of_machine_is_compatible("microsoft,surface-pro-x") && !of_machine_is_compatible("xiaomi,book-12.4"))'
    assert old in s, f"anchor not found in {name}"
    p.write_text(s.replace(old, new, 1))
    print(f"  patched {name} for xiaomi,book-12.4")

# On Book S EL2 (sq2_no_tz=1), bypass sq2_pil_get_bounds() kprobe (qcom_scm_call is
# not exported) and map the dedicated 6 MiB no-map venus_lab_mem @ 0x8c400000.
fwc = v / "sq2-venus-fw.c"
fws = fwc.read_text()
old_gap = " ret = sq2_pil_get_bounds(&start, &end);\n"
new_gap = (
    " if (fw->no_tz_base && of_machine_is_compatible(\"xiaomi,book-12.4\")) {\n"
    "  fw->cpu = memremap(0x8c400000, SQ2_FW_LIMIT, MEMREMAP_WC);\n"
    "  if (!fw->cpu) return -ENOMEM;\n"
    "  fw->phys = 0x8c400000;\n"
    "  pr_info(\"SQ2_VENUS_FW a51_el2_mem phys=%pa bytes=%u\\n\", &fw->phys, SQ2_FW_LIMIT);\n"
    "  return 0;\n"
    " }\n"
    " ret = sq2_pil_get_bounds(&start, &end);\n"
)
assert old_gap in fws, "sq2_pil_get_bounds anchor not found in sq2-venus-fw.c"
fws = fws.replace(old_gap, new_gap, 1)
old_unmap = "static void sq2_fw_unmap_gap(struct sq2_venus_fw *fw)\n{\n memunmap(fw->cpu);\n remove_resource(&fw->region);\n fw->cpu = NULL;\n}\n"
new_unmap = "static void sq2_fw_unmap_gap(struct sq2_venus_fw *fw)\n{\n memunmap(fw->cpu);\n if (fw->region.parent) remove_resource(&fw->region);\n fw->cpu = NULL;\n}\n"
assert old_unmap in fws, "sq2_fw_unmap_gap anchor not found in sq2-venus-fw.c"
fws = fws.replace(old_unmap, new_unmap, 1)
fwc.write_text(fws)
print("  patched sq2-venus-fw.c for Book S EL2 0x8c400000 no-map region")

# Venus 5.4 (HFI 4xx) returns -ENOTSUPP for HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE in
# mainline hfi_cmds.c, causing the encoder firmware to fall back to QP 1..51 (heavy
# macroblocking). Translate SESSION_QP_RANGE to SESSION_QP_RANGE_V2 (0x2005009).
hfic = v / "hfi_cmds.c"
hfis = hfic.read_text()
old_qp = (
    "\tcase HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE:\n"
    "\tcase HFI_PROPERTY_CONFIG_VENC_MAX_BITRATE:\n"
)
new_qp = (
    "\tcase HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE: {\n"
    "\t\tstruct hfi_quantization_range *in = pdata;\n"
    "\t\tstruct {\n"
    "\t\t\tstruct {\n"
    "\t\t\t\tu32 qp_packed;\n"
    "\t\t\t\tu32 layer_id;\n"
    "\t\t\t\tu32 enable;\n"
    "\t\t\t\tu32 reserved[3];\n"
    "\t\t\t} min_qp, max_qp;\n"
    "\t\t\tu32 reserved[4];\n"
    "\t\t} *range = prop_data;\n"
    "\t\tu32 min_qp = in->min_qp;\n"
    "\t\tu32 max_qp = in->max_qp;\n"
    "\n"
    "\t\tif (min_qp > 0xff || max_qp > 0xff)\n"
    "\t\t\treturn -ERANGE;\n"
    "\n"
    "\t\tpkt->data[0] = 0x2005009; /* HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE_V2 */\n"
    "\t\tmemset(range, 0, sizeof(*range));\n"
    "\t\trange->min_qp.layer_id = 0xff;\n"
    "\t\trange->max_qp.layer_id = 0xff;\n"
    "\t\trange->min_qp.qp_packed = (min_qp & 0xff) | ((min_qp & 0xff) << 8) |\n"
    "\t\t\t\t\t  ((min_qp & 0xff) << 16);\n"
    "\t\trange->max_qp.qp_packed = (max_qp & 0xff) | ((max_qp & 0xff) << 8) |\n"
    "\t\t\t\t\t  ((max_qp & 0xff) << 16);\n"
    "\t\trange->min_qp.enable = 7;\n"
    "\t\trange->max_qp.enable = 7;\n"
    "\t\tpkt->shdr.hdr.size += sizeof(u32) + sizeof(*range);\n"
    "\t\tbreak;\n"
    "\t}\n"
    "\tcase HFI_PROPERTY_CONFIG_VENC_MAX_BITRATE:\n"
)
assert old_qp in hfis, "HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE anchor not found in hfi_cmds.c"
hfic.write_text(hfis.replace(old_qp, new_qp, 1))
print("  patched hfi_cmds.c for HFI_PROPERTY_PARAM_VENC_SESSION_QP_RANGE_V2 (0x2005009)")
PY
python3 "$REPO/references/googlebookos_surface_pro_x/scripts/full_image_video.py" --ensure-venus-hooks "$VDIR/external/venus"
if [ -f "$REPO/references/googlebookos_surface_pro_x/scripts/patch-sq2-venus-enc.py" ]; then
  python3 "$REPO/references/googlebookos_surface_pro_x/scripts/patch-sq2-venus-enc.py" "$VDIR/external/venus/venc.c"
fi
# Raise video-mem interconnect vote from the bring-up stub (avg=0, peak=304 MB/s)
# to mainline sdm845_bw_table_dec 4K60 (avg=3929 MB/s, peak=5551 MB/s) while Venus
# is powered on (zeroed again on power_off/system_quiet). Without this, Venus
# starves the shared mmss_noc -> mc_virt bus and causes DPU video-mode DSC underrun
# flicker strips along the right edge (native portrait bottom) of the Book S panel.
python3 - "$VDIR/external/venus/sq2-venus-power.c" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
old = 'p->icc[1]=(struct icc_bulk_data){.name="video-mem",.peak_bw=304000};'
new = 'p->icc[1]=(struct icc_bulk_data){.name="video-mem",.avg_bw=3929000,.peak_bw=5551000};'
if new not in s:
    assert old in s, "sq2-venus-power.c video-mem ICC anchor not found"
    p.write_text(s.replace(old, new, 1))
    print("  patched sq2-venus-power.c video-mem ICC vote to 3929/5551 MB/s (4K60)")
PY
make -C "$KDIR" ARCH=arm64 LLVM=1 CONFIG_VIDEO_QCOM_VENUS=m M="$VDIR/external/venus" -j"$(nproc)" modules
python3 - "$VDIR/external/venus/venus-core.ko" <<'PY'
import sys
from pathlib import Path
body = Path(sys.argv[1]).read_bytes()
for sym in (b'__param_str_sq2_avc_caps\0', b'__param_str_sq2_hevc_caps\0',
            b'__param_str_sq2_vp8_caps\0', b'__param_str_sq2_vp9_caps\0',
            b'__param_str_sq2_mpeg2_caps\0'):
    assert sym in body, f"Missing Venus capability export: {sym!r}"
print("  verified venus-core.ko exports all 5 SQ2 HFI codec capability parameters")
PY
for ko in venus-core.ko venus-dec.ko venus-enc.ko; do
  llvm-strip --strip-unneeded "$VDIR/external/venus/$ko"
  cp -v "$VDIR/external/venus/$ko" "$VOUT/$ko"
done

echo "== 2. Build sc8180x-xiaomi-book-12.4-el2.dtb =="
KDTS="$KDIR/arch/arm64/boot/dts/qcom"
cat > "$KDTS/sc8180x-xiaomi-book-12.4-el2.dts" <<'DTS'
// SPDX-License-Identifier: GPL-2.0-only
// Xiaomi Book S 12.4 (a51) EL2 + Venus/IRIS1 hardware decode variant.
#include "sc8180x-xiaomi-book-12.4.dts"

&gpu {
	zap-shader {
		status = "disabled";
	};
};

&venus {
	status = "disabled";
};

/* Linux 6.18 of_map_id() requires 4-cell iommu-map entries (not 5-cell from 6.19+).
 * Restore 4-cell mapping for pcie2 (internal NVMe) so SMMU maps SIDs 0x1d00/0x1d01 in EL2. */
&pcie2 {
	iommu-map = <0x0   &apps_smmu 0x1d00 0x1>,
		    <0x100 &apps_smmu 0x1d01 0x1>;
};

&remoteproc_adsp {
	qcom,broken-reset;
};

&remoteproc_cdsp {
	qcom,broken-reset;
};

&remoteproc_slpi {
	qcom,broken-reset;
};

&remoteproc_mpss {
	qcom,broken-reset;
};

/ {
	reserved-memory {
		venus_lab_mem: memory@8c400000 {
			reg = <0x0 0x8c400000 0x0 0x600000>;
			no-map;
		};
	};
};

&wifi {
	qcom,msa-fixed-perm;
};

&soc {
	venus-sq2@aa00000 {
		compatible = "microsoft,sq2-venus-lab";
		reg = <0 0x0aa00000 0 0x100000>;
		interrupts = <GIC_SPI 174 IRQ_TYPE_LEVEL_HIGH>;
		iommus = <&apps_smmu 0x2300 0>,
			 <&apps_smmu 0x2320 0>,
			 <&apps_smmu 0x2340 0>;
		microsoft,windows-hfi-reference;
		power-domains = <&videocc VENUS_GDSC>,
				<&videocc VCODEC0_GDSC>,
				<&videocc VCODEC1_GDSC>;
		clocks = <&gcc GCC_VIDEO_AXIC_CLK>,
			 <&gcc GCC_VIDEO_AXI0_CLK>,
			 <&gcc GCC_VIDEO_AXI1_CLK>,
			 <&videocc VIDEO_CC_MVSC_CORE_CLK>,
			 <&videocc VIDEO_CC_MVS0_CORE_CLK>,
			 <&videocc VIDEO_CC_MVS1_CORE_CLK>,
			 <&videocc VIDEO_CC_IRIS_AHB_CLK>;
		clock-names = "axic", "axi0", "axi1",
			      "core", "vcodec", "cvp", "ahb";
		resets = <&gcc GCC_VIDEO_AXIC_CLK_BCR>,
			 <&videocc VIDEO_CC_MVSC_CORE_CLK_BCR>,
			 <&gcc GCC_VIDEO_AXI0_CLK_BCR>,
			 <&gcc GCC_VIDEO_AXI1_CLK_BCR>;
		reset-names = "axi", "core", "axi0", "axi1";
		interconnects = <&gem_noc MASTER_AMPSS_M0 0 &config_noc SLAVE_VENUS_CFG 0>,
				<&mmss_noc MASTER_VIDEO_P0 0 &mc_virt SLAVE_EBI_CH0 0>,
				<&mmss_noc MASTER_VIDEO_PROC 0 &mc_virt SLAVE_EBI_CH0 0>;
		interconnect-names = "cpu-cfg", "video-mem", "firmware-mem";
		status = "okay";

		video-decoder {
			compatible = "venus-decoder";
		};

		video-encoder {
			compatible = "venus-encoder";
		};

		video-firmware {
			iommus = <&apps_smmu 0x2342 0>;
		};
	};

	cci0: cci@ac4a000 {
		compatible = "qcom,sc8180x-cci", "qcom,msm8996-cci";
		reg = <0 0x0ac4a000 0 0x1000>;
		interrupts = <GIC_SPI 460 IRQ_TYPE_EDGE_RISING>;
		power-domains = <&camcc 7>;
		clocks = <&camcc 5>,
			 <&camcc 125>,
			 <&camcc 17>,
			 <&camcc 8>,
			 <&camcc 9>;
		clock-names = "camnoc_axi", "slow_ahb_src", "cpas_ahb", "cci", "cci_src";
		assigned-clocks = <&camcc 9>;
		assigned-clock-rates = <37500000>;
		pinctrl-names = "default";
		pinctrl-0 = <&a51_cam_cci0_pins>;
		#address-cells = <1>;
		#size-cells = <0>;
		status = "okay";

		i2c-bus@0 {
			reg = <0>;
			clock-frequency = <100000>;
			#address-cells = <1>;
			#size-cells = <0>;

			/* Rear camera: Samsung S5K3L6 13MP (ACPI \_SB.CAMS / QCOM0429) */
			camera@10 {
				compatible = "samsung,s5k3l6";
				reg = <0x10>;
				power-domains = <&camcc 7>;
				clocks = <&camcc 99>;
				clock-names = "xvclk";
				assigned-clocks = <&camcc 99>;
				assigned-clock-rates = <24000000>;
				pinctrl-names = "default";
				pinctrl-0 = <&a51_cam_rear_mclk_pins>;
				reset-gpios = <&tlmm 22 GPIO_ACTIVE_HIGH>;
				power-gpios = <&tlmm 125 GPIO_ACTIVE_HIGH>;
				avdd-supply = <&a51_cam_l2a>;
				iovdd-supply = <&a51_cam_l14a>;
				dvdd-supply = <&a51_cam_l17a>;
				orientation = <1>;

				port {
					a51_rear_out: endpoint {
						bus-type = <4>;
						clock-lanes = <0>;
						data-lanes = <1 2 3 4>;
						link-frequencies = /bits/ 64 <600000000 284000000>;
						remote-endpoint = <&a51_rear_in>;
					};
				};
			};
		};

		i2c-bus@1 {
			reg = <1>;
			clock-frequency = <100000>;
			#address-cells = <1>;
			#size-cells = <0>;

			/* Front camera: GalaxyCore GC5035 5MP (ACPI \_SB.CAMF / QCOM0406) */
			camera@37 {
				compatible = "galaxycore,gc5035";
				reg = <0x37>;
				power-domains = <&camcc 7>;
				clocks = <&camcc 103>;
				clock-names = "xvclk";
				assigned-clocks = <&camcc 103>;
				assigned-clock-rates = <24000000>;
				pinctrl-names = "default";
				pinctrl-0 = <&a51_cam_front_mclk_pins>;
				pwdn-gpios = <&tlmm 131 GPIO_ACTIVE_HIGH>;
				reset-gpios = <&tlmm 12 GPIO_ACTIVE_HIGH>;
				iovdd-supply = <&a51_cam_l14a>;
				dvdd-supply = <&a51_cam_l1a>;
				avdd-supply = <&a51_cam_l10a>;
				orientation = <0>;

				port {
					a51_front_out: endpoint {
						bus-type = <4>;
						clock-lanes = <0>;
						data-lanes = <1 2>;
						link-frequencies = /bits/ 64 <438000000>;
						remote-endpoint = <&a51_front_in>;
					};
				};
			};
		};
	};

	isp@acb3000 {
		compatible = "qcom,sc8180x-camss";
		reg = <0 0x0acb3000 0 0x1000>, <0 0x0acba000 0 0x1000>,
		      <0 0x0acc8000 0 0x1000>, <0 0x0accf000 0 0x1000>,
		      <0 0x0ac65000 0 0x1000>, <0 0x0ac66000 0 0x1000>,
		      <0 0x0ac67000 0 0x1000>, <0 0x0ac68000 0 0x1000>,
		      <0 0x0acaf000 0 0x4000>, <0 0x0acb6000 0 0x4000>,
		      <0 0x0acc4000 0 0x4000>, <0 0x0accb000 0 0x4000>;
		reg-names = "csid0", "csid1", "csid_lite0", "csid_lite1",
			    "csiphy0", "csiphy1", "csiphy2", "csiphy3",
			    "vfe0", "vfe1", "vfe_lite0", "vfe_lite1";
		interrupts = <GIC_SPI 464 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 466 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 468 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 359 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 477 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 478 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 479 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 448 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 465 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 467 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 469 IRQ_TYPE_EDGE_RISING>,
			     <GIC_SPI 360 IRQ_TYPE_EDGE_RISING>;
		interrupt-names = "csid0", "csid1", "csid_lite0", "csid_lite1",
				  "csiphy0", "csiphy1", "csiphy2", "csiphy3",
				  "vfe0", "vfe1", "vfe_lite0", "vfe_lite1";
		clocks = <&gcc 242>, <&gcc 9>, <&gcc 10>,
			 <&camcc 5>, <&camcc 7>, <&camcc 17>, <&camcc 125>,
			 <&camcc 27>, <&camcc 28>, <&camcc 29>, <&camcc 30>,
			 <&camcc 19>, <&camcc 21>, <&camcc 23>, <&camcc 25>,
			 <&camcc 39>, <&camcc 38>, <&camcc 41>, <&camcc 42>, <&camcc 44>,
			 <&camcc 46>, <&camcc 45>, <&camcc 48>, <&camcc 49>, <&camcc 51>,
			 <&camcc 66>, <&camcc 68>, <&camcc 69>,
			 <&camcc 71>, <&camcc 73>, <&camcc 74>;
		clock-names = "gcc_ahb", "gcc_axi_hf", "gcc_axi_sf",
			      "camnoc_axi", "camnoc_dcd_xo", "cpas_ahb", "slow_ahb_src",
			      "csiphy0", "csiphy1", "csiphy2", "csiphy3",
			      "csiphy0_timer", "csiphy1_timer", "csiphy2_timer", "csiphy3_timer",
			      "vfe0", "vfe0_axi", "vfe0_cphy_rx", "vfe0_csid", "vfe0_dsp",
			      "vfe1", "vfe1_axi", "vfe1_cphy_rx", "vfe1_csid", "vfe1_dsp",
			      "vfe_lite0", "vfe_lite0_cphy_rx", "vfe_lite0_csid",
			      "vfe_lite1", "vfe_lite1_cphy_rx", "vfe_lite1_csid";
		power-domains = <&camcc 1>, <&camcc 2>, <&camcc 7>;
		power-domain-names = "ife0", "ife1", "top";
		interconnects = <&gem_noc 0 0 &config_noc 9 0>,
				<&mmss_noc 1 0 &mc_virt 1 0>,
				<&mmss_noc 3 0 &mc_virt 1 0>,
				<&mmss_noc 2 0 &mc_virt 1 0>;
		interconnect-names = "ahb", "hf_0", "sf_0", "hf_1";
		iommus = <&apps_smmu 0xa00 0>, <&apps_smmu 0xa20 0>,
			 <&apps_smmu 0xa40 0>, <&apps_smmu 0xa60 0>,
			 <&apps_smmu 0xa80 0>, <&apps_smmu 0xaa0 0>,
			 <&apps_smmu 0xac0 0>, <&apps_smmu 0xae0 0>,
			 <&apps_smmu 0xe00 0>, <&apps_smmu 0xe20 0>,
			 <&apps_smmu 0xe40 0>, <&apps_smmu 0xe60 0>,
			 <&apps_smmu 0xe80 0>, <&apps_smmu 0xea0 0>,
			 <&apps_smmu 0xec0 0>, <&apps_smmu 0xee0 0>;
		status = "okay";

		ports {
			#address-cells = <1>;
			#size-cells = <0>;

			/* Qualcomm SC8180X Poipu native mapping: MCLK0 -> CSIPHY0 (Rear), MCLK2 -> CSIPHY2 (Front) */
			port@0 {
				reg = <0>;
				a51_rear_in: endpoint {
					remote-endpoint = <&a51_rear_out>;
					clock-lanes = <7>;
					data-lanes = <0 1 2 3>;
				};
			};

			port@2 {
				reg = <2>;
				a51_front_in: endpoint {
					remote-endpoint = <&a51_front_out>;
					clock-lanes = <7>;
					data-lanes = <0 1>;
				};
			};
		};
	};
};

&spmi_bus {
	pmic@1 {
		camera-regulators {
			compatible = "xiaomi,a51-camera-spmi-regulators";
			vdd_l1-supply = <&vreg_s6c_1p35>;
			vdd_l2-supply = <&vreg_bob>;
			vdd_l10-supply = <&vreg_bob>;
			vdd_l14-supply = <&vreg_s5a_2p0>;
			vdd_l17-supply = <&vreg_bob>;

			a51_cam_l1a: l1 {
				regulator-name = "a51-camera-ldo1a";
				regulator-min-microvolt = <1200000>;
				regulator-max-microvolt = <1200000>;
			};

			a51_cam_l2a: l2 {
				regulator-name = "a51-camera-ldo2a";
				regulator-min-microvolt = <2800000>;
				regulator-max-microvolt = <2800000>;
			};

			a51_cam_l10a: l10 {
				regulator-name = "a51-camera-ldo10a";
				regulator-min-microvolt = <2850000>;
				regulator-max-microvolt = <2856000>;
			};

			a51_cam_l14a: l14 {
				regulator-name = "a51-camera-ldo14a";
				regulator-min-microvolt = <1800000>;
				regulator-max-microvolt = <1800000>;
			};

			a51_cam_l17a: l17 {
				regulator-name = "a51-camera-ldo17a";
				regulator-min-microvolt = <2800000>;
				regulator-max-microvolt = <2800000>;
			};
		};
	};
};

&tlmm {
	a51_cam_cci0_pins: camera-cci0-state {
		pins = "gpio17", "gpio18", "gpio19", "gpio20";
		function = "cci_i2c";
		drive-strength = <2>;
		bias-pull-up;
	};

	a51_cam_rear_mclk_pins: camera-rear-mclk-state {
		pins = "gpio13";
		function = "cam_mclk";
		drive-strength = <2>;
		bias-disable;
	};

	a51_cam_front_mclk_pins: camera-front-mclk-state {
		pins = "gpio15";
		function = "cam_mclk";
		drive-strength = <2>;
		bias-disable;
	};
};
DTS
if ! grep -q "sc8180x-xiaomi-book-12.4-el2.dtb" "$KDTS/Makefile"; then
  sed -i "s|^dtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4.dtb$|dtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4.dtb\ndtb-\$(CONFIG_ARCH_QCOM) += sc8180x-xiaomi-book-12.4-el2.dtb|" "$KDTS/Makefile"
fi
make -C "$KDIR" ARCH=arm64 LLVM=1 "qcom/sc8180x-xiaomi-book-12.4-el2.dtb"
cp -v "$KDTS/sc8180x-xiaomi-book-12.4-el2.dtb" "$KOUT/sc8180x-xiaomi-book-12.4-el2.dtb"

echo "== 3. Build a51-el2launch.efi =="
SL_SRC="$WORK/ref/slbounce"
rm -rf "$EWORK"
cp -a "$SL_SRC" "$EWORK"
python3 - "$EWORK/src/bounce_main.c" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
s = p.read_text()
# Rename original efi_main in bounce_main.c to slbounce_driver_main so we can append our launcher efi_main
assert "EFI_STATUS\nefi_main(" in s or "EFI_STATUS efi_main(" in s, "efi_main not found in bounce_main.c"
s = s.replace("EFI_STATUS\nefi_main(", "static EFI_STATUS\nslbounce_driver_main(", 1)
s = s.replace("EFI_STATUS efi_main(", "static EFI_STATUS slbounce_driver_main(", 1)
s += r'''

static EFI_STATUS a51_stage_error(CHAR16 *stage, EFI_STATUS status)
{
	Print(L"A51 EL2 ERROR [%s]: %r (0x%lx)\n", stage, status, status);
	Print(L"Returning to GRUB in 10 seconds...\n");
	uefi_call_wrapper(BS->Stall, 1, 10000000);
	return status;
}

EFI_STATUS efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
	EFI_STATUS ret;
	EFI_FILE_HANDLE volume, file;
	EFI_LOADED_IMAGE *loaded;
	EFI_HANDLE kernel;
	EFI_GUID loaded_guid = EFI_LOADED_IMAGE_PROTOCOL_GUID;
	EFI_DEVICE_PATH *path;
	EFI_GUID dt_guid = EFI_DTB_TABLE_GUID;
	EFI_PHYSICAL_ADDRESS dt = 0;
	UINT64 size;
	static CHAR16 options_usb[] =
		L"console=tty0 loglevel=6 acpi=off efi=novamap "
		L"clk_ignore_unused pd_ignore_unused nohibernate panic=0 "
		L"nvme_core.default_ps_max_latency_us=0 nvme_core.io_timeout=5 "
		L"initcall_blacklist=nvme_init modprobe.blacklist=nvme "
		L"gbos.device=a51 gbos.storage=usb gbos.payload=a51 "
		L"sq2.native=ssd sq2.storage=usb sq2.el2=1 "
		L"sq2.video.c2=experimental sq2.video.autostart=1 "
		L"sq2.audio=1 sq2.vulkan=mesa lsm=selinux enforcing=0 "
		L"printk.devkmsg=on initrd=\\A51\\initramfs.cpio.gz";
	static CHAR16 options_nvme[] =
		L"console=tty0 loglevel=6 acpi=off efi=novamap "
		L"clk_ignore_unused pd_ignore_unused nohibernate panic=0 "
		L"nvme_core.default_ps_max_latency_us=25000 nvme_core.io_timeout=10 "
		L"pcie_aspm.policy=powersupersave "
		L"gbos.device=a51 gbos.storage=nvme gbos.payload=a51 "
		L"sq2.native=ssd sq2.storage=nvme sq2.el2=1 "
		L"sq2.video.c2=experimental sq2.video.autostart=1 "
		L"sq2.audio=1 sq2.vulkan=mesa lsm=selinux enforcing=0 "
		L"printk.devkmsg=on initrd=\\A51\\initramfs.cpio.gz";
	static CHAR16 options_mmc[] =
		L"console=tty0 loglevel=6 acpi=off efi=novamap "
		L"clk_ignore_unused pd_ignore_unused nohibernate panic=0 "
		L"nvme_core.default_ps_max_latency_us=25000 nvme_core.io_timeout=10 "
		L"pcie_aspm.policy=powersupersave "
		L"gbos.device=a51 gbos.storage=mmc gbos.payload=a51 "
		L"sq2.native=ssd sq2.storage=mmc sq2.el2=1 "
		L"sq2.video.c2=experimental sq2.video.autostart=1 "
		L"sq2.audio=1 sq2.vulkan=mesa lsm=selinux enforcing=0 "
		L"printk.devkmsg=on initrd=\\A51\\initramfs.cpio.gz";
	CHAR16 *chosen_opts = options_usb;
	UINT32 chosen_opts_size = sizeof(options_usb);

	InitializeLib(image, st);
	Print(L"Xiaomi Book S 12.4 (a51) EL2 + Venus Launcher\n");
	Print(L"CurrentEL=%d\n", read_currentel().el);
	if (read_currentel().el != 1)
		return a51_stage_error(L"entry EL", EFI_UNSUPPORTED);

	volume = GetVolume(image);
	if (!volume)
		return a51_stage_error(L"filesystem", EFI_NOT_FOUND);

	file = FileOpen(volume, L"\\A51\\NVME-BOOT.txt");
	if (file) {
		chosen_opts = options_nvme;
		chosen_opts_size = sizeof(options_nvme);
		FileClose(file);
		Print(L"Storage mode: internal NVMe (dual-boot)\n");
	} else {
		file = FileOpen(volume, L"\\A51\\MMC-BOOT.txt");
		if (file) {
			chosen_opts = options_mmc;
			chosen_opts_size = sizeof(options_mmc);
			FileClose(file);
			Print(L"Storage mode: microSD (mmcblk0)\n");
		} else {
			Print(L"Storage mode: external USB\n");
		}
	}

	file = FileOpen(volume, L"\\A51\\sc8180x-xiaomi-book-12.4-el2.dtb");
	if (!file)
		return a51_stage_error(L"open EL2 DTB", EFI_NOT_FOUND);
	size = FileSize(file);
	if (size < 40 || size > 4 * 1024 * 1024)
		return a51_stage_error(L"DTB size", EFI_INVALID_PARAMETER);
	ret = uefi_call_wrapper(BS->AllocatePages, 4, AllocateAnyPages, EfiLoaderData,
				(size + 4095) / 4096, &dt);
	if (EFI_ERROR(ret))
		return a51_stage_error(L"DTB alloc", ret);
	if (FileRead(file, (UINT8 *)dt, size) != size || fdt_check_header((void *)dt))
		return a51_stage_error(L"DTB read", EFI_INVALID_PARAMETER);
	FileClose(file);

	ret = uefi_call_wrapper(BS->InstallConfigurationTable, 2, &dt_guid, (void *)dt);
	if (EFI_ERROR(ret))
		return a51_stage_error(L"install DTB", ret);
	if (sl_is_allowed_by_fdt() != EFI_SUCCESS)
		return a51_stage_error(L"DTB EL2 gate", EFI_UNSUPPORTED);

	ret = uefi_call_wrapper(BS->HandleProtocol, 3, image, &loaded_guid, (void **)&loaded);
	if (EFI_ERROR(ret))
		return a51_stage_error(L"launcher handle", ret);

	/* Start a51-qebspil.efi before slbounce so ADSP/CDSP/SLPI/MPSS boot in EL1 at EBS */
	path = FileDevicePath(loaded->DeviceHandle, L"\\A51\\a51-qebspil.efi");
	if (path) {
		EFI_HANDLE qebspil_img = NULL;
		ret = uefi_call_wrapper(BS->LoadImage, 6, FALSE, image, path, NULL, 0, &qebspil_img);
		FreePool(path);
		if (!EFI_ERROR(ret) && qebspil_img) {
			ret = uefi_call_wrapper(BS->StartImage, 3, qebspil_img, NULL, NULL);
			Print(L"a51-qebspil.efi StartImage: %r\n", ret);
		} else {
			Print(L"a51-qebspil.efi LoadImage skipped/failed: %r\n", ret);
		}
	}

	path = FileDevicePath(loaded->DeviceHandle, L"\\A51\\Image");
	if (!path)
		return a51_stage_error(L"kernel path", EFI_OUT_OF_RESOURCES);
	ret = uefi_call_wrapper(BS->LoadImage, 6, FALSE, image, path, NULL, 0, &kernel);
	FreePool(path);
	if (EFI_ERROR(ret))
		return a51_stage_error(L"kernel LoadImage", ret);

	ret = uefi_call_wrapper(BS->HandleProtocol, 3, kernel, &loaded_guid, (void **)&loaded);
	if (EFI_ERROR(ret))
		return a51_stage_error(L"kernel handle", ret);
	loaded->LoadOptions = chosen_opts;
	loaded->LoadOptionsSize = chosen_opts_size;

	volume = GetVolume(image);
	if (!volume)
		return a51_stage_error(L"TCB filesystem", EFI_NOT_FOUND);
	file = FileOpen(volume, L"\\tcblaunch.exe");
	if (!file)
		return a51_stage_error(L"open tcblaunch.exe", EFI_NOT_FOUND);
	ret = sl_install(file);
	if (EFI_ERROR(ret))
		return a51_stage_error(L"sl_install", ret);

	Print(L"Launching a51 Linux 6.18.60 in EL2...\n");
	ret = uefi_call_wrapper(BS->StartImage, 3, kernel, NULL, NULL);
	return a51_stage_error(L"StartImage returned", ret);
}
'''
p.write_text(s)
print("Patched bounce_main.c with a51 EL2 launcher")
PY
rm -f "$EWORK/out/slbounce.efi" "$EWORK/out/slbounce.so" "$EWORK/out/src/bounce_main.o"
make -C "$EWORK" -j"$(nproc)"
cp -v "$EWORK/out/slbounce.efi" "$EOUT/a51-el2launch.efi"

echo "== 4. Build a51-qebspil.efi (Book S EL2 DSP + RPMh mss.lvl/cx.lvl/xo.lvl + rmtfs_mem) =="
Q_SRC="$WORK/ref/qebspil"
Q_WORK="$WORK/build/qebspil-a51"
if [ -d "$Q_SRC" ]; then
  rm -rf "$Q_WORK"
  cp -a "$Q_SRC" "$Q_WORK"
  python3 - "$Q_WORK" <<'PY'
import sys
from pathlib import Path

q = Path(sys.argv[1])

# Ensure qcom,sc8180x-mpss-pas (PAS ID 4) is registered in pil-types.c
pt = q / "src/pil-types.c"
pts = pt.read_text()
if "qcom,sc8180x-mpss-pas" not in pts:
    pts = pts.replace(
        '\t{\n\t\t.compatible = "qcom,sc8180x-cdsp-pas",',
        '\t{\n\t\t.compatible = "qcom,sc8180x-mpss-pas",\n\t\t.id[PIL_MAIN].full = 4,\n\t},\n\t{\n\t\t.compatible = "qcom,sc8180x-cdsp-pas",',
        1,
    )
    pt.write_text(pts)

# Ensure qebspil.h declares pre-EBS rmtfs_mem assign and RPMh MPSS power voter
hdr = q / "src/qebspil.h"
hs = hdr.read_text()
if "scm_a51_assign_el2_mem" not in hs:
    hs = hs.replace(
        "EFI_STATUS scm_pil_stop(UINT8 pas_id);",
        "EFI_STATUS scm_pil_stop(UINT8 pas_id);\nvoid scm_a51_assign_el2_mem(void);\nvoid scm_a51_rpmh_vote_mpss(void);",
        1,
    )
    hdr.write_text(hs)

# Ensure scm.c includes QcomScmProtocol rmtfs_mem assign + SC8180X cmd-db/apps_rsc RPMh voter
scm = q / "src/scm.c"
ss = scm.read_text()
if "scm_a51_rpmh_vote_mpss" not in ss:
    ss = ss.replace(
        '#include "external/pil-proxy-protocol.h"\n',
        '#include "external/pil-proxy-protocol.h"\n'
        '#include "external/EFIScm.h"\n'
        '#include "external/scm_sip_interface.h"\n'
        '#include "external/CacheMaintenanceLib.h"\n',
        1,
    )
    extra = r'''
struct a51_vmperm {
	UINT32 vmid, perm;
	UINT64 ctx;
	UINT32 ctx_size, unused;
};
struct a51_assign_buf {
	UINT32 src[16];
	UINT64 region[8];
	struct a51_vmperm dest[4];
};
struct a51_cmddb_entry {
	UINT8 id[8];
	UINT32 priority[2];
	UINT32 addr;
	UINT16 len;
	UINT16 offset;
} __attribute__((packed));
struct a51_cmddb_rsc {
	UINT16 slv_id, header_offset, data_offset, cnt, version, reserved[3];
} __attribute__((packed));
struct a51_cmddb_hdr {
	UINT32 version;
	UINT8 magic[4];
	struct a51_cmddb_rsc header[8];
	UINT32 checksum, reserved;
	UINT8 data[];
} __attribute__((packed));

static EFI_GUID a51_qcom_scm_guid = {
	0x77ed108d, 0x8524, 0x4b8b,
	{ 0x9d, 0x2e, 0x34, 0x98, 0x7a, 0xec, 0xb9, 0xc1 }
};
static QCOM_SCM_PROTOCOL *a51_scm_proto;
static EFI_PHYSICAL_ADDRESS a51_assign_page;

static inline UINT32 a51_mmio_r32(UINT64 addr) {
	UINT32 v = *(volatile UINT32 *)(UINTN)addr;
	__asm__ volatile("dsb sy" ::: "memory");
	return v;
}
static inline void a51_mmio_w32(UINT64 addr, UINT32 val) {
	__asm__ volatile("dsb sy" ::: "memory");
	*(volatile UINT32 *)(UINTN)addr = val;
	__asm__ volatile("dsb sy" ::: "memory");
}
static BOOLEAN a51_cmddb_find(const char *name, UINT32 *out_addr, UINT32 *out_corner) {
	const struct a51_cmddb_hdr *hdr = (const struct a51_cmddb_hdr *)(UINTN)0x85f20000ULL;
	UINT8 key[8] = { 0 };
	for (UINTN k = 0; name[k] && k < 8; k++) key[k] = (UINT8)name[k];
	if (hdr->magic[0] != 0xdb || hdr->magic[1] != 0x30 || hdr->magic[2] != 0x03 || hdr->magic[3] != 0x0c)
		return FALSE;
	for (UINTN i = 0; i < 8; i++) {
		const struct a51_cmddb_rsc *rsc = &hdr->header[i];
		const struct a51_cmddb_entry *ent;
		if (!rsc->slv_id) break;
		ent = (const struct a51_cmddb_entry *)(hdr->data + rsc->header_offset);
		for (UINTN j = 0; j < rsc->cnt; j++, ent++) {
			BOOLEAN ok = TRUE;
			for (UINTN k = 0; k < 8; k++) if (ent->id[k] != key[k]) { ok = FALSE; break; }
			if (!ok) continue;
			*out_addr = ent->addr;
			if (out_corner) {
				const UINT16 *vlv = (const UINT16 *)(hdr->data + rsc->data_offset + ent->offset);
				UINT32 best = 0;
				for (UINT32 idx = 0; idx < (UINT32)(ent->len / 2); idx++) if (vlv[idx]) best = idx;
				*out_corner = best;
			}
			return TRUE;
		}
	}
	return FALSE;
}
static void a51_rpmh_write_amc(const char *name, UINT32 addr, UINT32 data) {
	const UINT64 tcs = 0x18220d00ULL;
	UINT32 ctrl, st = 0;
	for (UINTN w = 0; w < 10000; w++) { st = a51_mmio_r32(tcs + 0x18); if (st & 1) break; BS->Stall(1); }
	if (!(st & 1)) return;
	a51_mmio_w32(tcs + 0x30, 0x10108U);
	a51_mmio_w32(tcs + 0x34, addr);
	a51_mmio_w32(tcs + 0x38, data);
	a51_mmio_w32(tcs + 0x10, 1U);
	a51_mmio_w32(tcs + 0x1c, 1U);
	ctrl = a51_mmio_r32(tcs + 0x14);
	ctrl &= ~((1U << 16) | (1U << 24));
	a51_mmio_w32(tcs + 0x14, ctrl); (void)a51_mmio_r32(tcs + 0x14);
	ctrl |= (1U << 16);
	a51_mmio_w32(tcs + 0x14, ctrl); (void)a51_mmio_r32(tcs + 0x14);
	ctrl |= (1U << 24);
	a51_mmio_w32(tcs + 0x14, ctrl);
	for (UINTN w = 0; w < 20000; w++) { st = a51_mmio_r32(tcs + 0x18); if (st & 1) break; BS->Stall(1); }
	a51_mmio_w32(tcs + 0x08, 1U);
	qlog("qebspil: rpmh %a addr=0x%x data=%u -> %a (cmdst=0x%x)\n",
	     name, addr, data, (st & 1) ? "OK" : "TIMEOUT", a51_mmio_r32(tcs + 0x3c));
}
void scm_a51_rpmh_vote_mpss(void) {
	UINT32 addr = 0, corner = 0;
	if (a51_cmddb_find("cx.lvl", &addr, &corner)) a51_rpmh_write_amc("cx.lvl", addr, corner);
	if (a51_cmddb_find("mss.lvl", &addr, &corner)) a51_rpmh_write_amc("mss.lvl", addr, corner);
	if (a51_cmddb_find("xo.lvl", &addr, NULL)) a51_rpmh_write_amc("xo.lvl", addr, 1);
}
void scm_a51_assign_el2_mem(void) {
	struct a51_assign_buf *a = (void *)a51_assign_page;
	UINT64 args[SCM_MAX_NUM_PARAMETERS] = { 0 };
	UINT64 result[SCM_MAX_NUM_RESULTS] = { 0 };
	if (!a51_scm_proto || !a) return;
	ZeroMem(a, EFI_PAGE_SIZE);
	a->src[0] = 3;
	a->region[0] = 0x85500000ULL; a->region[1] = 0x200000ULL;
	a->dest[0].vmid = 3; a->dest[0].perm = 6;
	a->dest[1].vmid = 15; a->dest[1].perm = 6;
	WriteBackInvalidateDataCacheRange(a, EFI_PAGE_SIZE);
	args[0] = (UINT64)(UINTN)a->region; args[1] = 16;
	args[2] = (UINT64)(UINTN)a->src; args[3] = 4;
	args[4] = (UINT64)(UINTN)a->dest; args[5] = 2 * sizeof(struct a51_vmperm);
	EFI_STATUS st = a51_scm_proto->ScmSipSysCall(a51_scm_proto, HYP_MEM_PROTECT_ASSIGN,
		HYP_MEM_PROTECT_ASSIGN_PARAM_ID, args, result);
	qlog("qebspil: rmtfs_mem assign -> %r res=0x%lx/0x%lx/0x%lx\n", st, result[0], result[1], result[2]);
}
'''
    ss = ss.replace("EFI_STATUS scm_init(void)", extra + "\nEFI_STATUS scm_init(void)", 1)
    ss = ss.replace(
        '\tqlog("qebspil: using the standard QCOM_SCM_SVC_PIL backend at EL%u\\n",\n\t     current_el());\n',
        '\tqlog("qebspil: using the standard QCOM_SCM_SVC_PIL backend at EL%u\\n",\n\t     current_el());\n'
        '\tLibLocateProtocol(&a51_qcom_scm_guid, (VOID **)&a51_scm_proto);\n'
        '\tBS->AllocatePages(AllocateAnyPages, EfiBootServicesData, 1, &a51_assign_page);\n',
        1,
    )
    scm.write_text(ss)

# Wire scm_a51_assign_el2_mem() (pre-EBS) and scm_a51_rpmh_vote_mpss() (late EBS) into main.c
mc = q / "src/main.c"
ms = mc.read_text()
if "scm_a51_rpmh_vote_mpss" not in ms:
    ms = ms.replace("\tstatus = pil_finish_all();", "\tscm_a51_rpmh_vote_mpss();\n\tstatus = pil_finish_all();", 1)
if "scm_a51_assign_el2_mem" not in ms:
    ms = ms.replace(
        '\tqlog("qebspil: dtb_enumerate_rprocs -> %r\\n", status);\n',
        '\tqlog("qebspil: dtb_enumerate_rprocs -> %r\\n", status);\n\tif (!EFI_ERROR(status)) scm_a51_assign_el2_mem();\n',
        1,
    )
mc.write_text(ms)
PY
  rm -rf "$Q_WORK/out/src" "$Q_WORK/out"/*.efi "$Q_WORK/out"/*.so
  make -C "$Q_WORK" CROSS_COMPILE=aarch64-linux-gnu- SCM_BACKEND=std QEBSPIL_WAIT_SMP2P=0 QEBSPIL_SETTLE_MS=5000 -j"$(nproc)"
  cp -v "$Q_WORK/out/qebspilaa64-stdpas.efi" "$EOUT/a51-qebspil.efi"
fi
ls -lh "$VOUT" "$KOUT/sc8180x-xiaomi-book-12.4-el2.dtb" "$EOUT"
