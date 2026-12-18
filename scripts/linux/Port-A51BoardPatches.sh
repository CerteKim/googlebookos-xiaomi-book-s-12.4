#!/usr/bin/env bash
# Port the remaining 5 Xiaomi Book S 12.4 (a51) board-specific patches from
# linux-a51 (61e80c87ac36) into the GooglebookOS 6.18.60 kernel tree:
#   1. i2c-hid: Himax HIMX1234 touchscreen NO_SLEEP_ON_SUSPEND quirk
#   2. soc/qcom/ubwc_config: xiaomi,book-12.4 LPDDR4X HBB=15 override
#   3. remoteproc/qcom_q6v5_pas: qcom,sc8180x-slpi-pas match
#   4. clk/qcom/videocc-sm8150: qcom,sc8180x-videocc match
#   5. sound/soc/qcom/sdm845: xiaomi,book-12.4-sndcard (WCD934x SLIMbus,
#      0 dB volume cap, S16_LE FE constraint)
#
# Usage: bash scripts/linux/Port-A51BoardPatches.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORK="${WORK:-$HOME/work/a51}"
K="${KDIR:-$WORK/kernel/linux-6.18.60}"

cd "$K"

echo "== patch 5 Book S board fixes =="
python3 - "$K" <<'PY'
import os, sys

K = sys.argv[1]

def patch_file(rel, replacements):
    path = os.path.join(K, rel)
    src = open(path).read()
    changed = False
    for name, old, new in replacements:
        if new in src:
            print(f"  already applied: {rel} ({name})")
            continue
        cnt = src.count(old)
        if cnt != 1:
            raise SystemExit(f"ERROR: {rel} ({name}): expected 1 match, found {cnt}")
        src = src.replace(old, new)
        print(f"  patched: {rel} ({name})")
        changed = True
    if changed:
        open(path, "w").write(src)

# 1a. hid-ids.h: Himax HIMX1234 IDs
patch_file("drivers/hid/hid-ids.h", [
    (
        "himax_ids",
        "#define I2C_VENDOR_ID_GOODIX\t\t0x27c6\n",
        "#define I2C_VENDOR_ID_GOODIX\t\t0x27c6\n"
        "#define I2C_VENDOR_ID_HIMAX\t\t0x4858\n"
        "#define I2C_DEVICE_ID_HIMAX_HIMX1234\t0x121a\n",
    ),
])

# 1b. i2c-hid-core.c: Himax HIMX1234 NO_SLEEP_ON_SUSPEND quirk
patch_file("drivers/hid/i2c-hid/i2c-hid-core.c", [
    (
        "himax_no_sleep_quirk",
        "\t{ I2C_VENDOR_ID_GOODIX, I2C_DEVICE_ID_GOODIX_0D42,\n"
        "\t\t I2C_HID_QUIRK_DELAY_WAKEUP_AFTER_RESUME },\n"
        "\t{ 0, 0 }\n",
        "\t{ I2C_VENDOR_ID_GOODIX, I2C_DEVICE_ID_GOODIX_0D42,\n"
        "\t\t I2C_HID_QUIRK_DELAY_WAKEUP_AFTER_RESUME },\n"
        "\t/* Himax HIMX1234 in Xiaomi Book S 12.4 NAKs SET_POWER(SLEEP). */\n"
        "\t{ I2C_VENDOR_ID_HIMAX, I2C_DEVICE_ID_HIMAX_HIMX1234,\n"
        "\t\tI2C_HID_QUIRK_NO_SLEEP_ON_SUSPEND },\n"
        "\t{ 0, 0 }\n",
    ),
])

# 2. ubwc_config.c: xiaomi,book-12.4 LPDDR4X HBB=15
patch_file("drivers/soc/qcom/ubwc_config.c", [
    (
        "sc8180x_hbb15_struct",
        "static const struct qcom_ubwc_cfg_data sc8180x_data = {\n"
        "\t.ubwc_enc_version = UBWC_3_0,\n"
        "\t.ubwc_dec_version = UBWC_3_0,\n"
        "\t.ubwc_swizzle = UBWC_SWIZZLE_ENABLE_LVL2 |\n"
        "\t\t\tUBWC_SWIZZLE_ENABLE_LVL3,\n"
        "\t.highest_bank_bit = 16,\n"
        "\t.macrotile_mode = true,\n"
        "};\n",
        "static const struct qcom_ubwc_cfg_data sc8180x_data = {\n"
        "\t.ubwc_enc_version = UBWC_3_0,\n"
        "\t.ubwc_dec_version = UBWC_3_0,\n"
        "\t.ubwc_swizzle = UBWC_SWIZZLE_ENABLE_LVL2 |\n"
        "\t\t\tUBWC_SWIZZLE_ENABLE_LVL3,\n"
        "\t.highest_bank_bit = 16,\n"
        "\t.macrotile_mode = true,\n"
        "};\n"
        "\n"
        "/* Xiaomi Book S 12.4 uses LPDDR4X (hbb 15), not LPDDR5 (hbb 16). */\n"
        "static const struct qcom_ubwc_cfg_data sc8180x_hbb15_data = {\n"
        "\t.ubwc_enc_version = UBWC_3_0,\n"
        "\t.ubwc_dec_version = UBWC_3_0,\n"
        "\t.ubwc_swizzle = UBWC_SWIZZLE_ENABLE_LVL2 |\n"
        "\t\t\tUBWC_SWIZZLE_ENABLE_LVL3,\n"
        "\t.highest_bank_bit = 15,\n"
        "\t.macrotile_mode = true,\n"
        "};\n",
    ),
    (
        "xiaomi_book_12_4_match",
        '\t{ .compatible = "qcom,sc8180x", .data = &sc8180x_data, },\n',
        '\t{ .compatible = "xiaomi,book-12.4", .data = &sc8180x_hbb15_data, },\n'
        '\t{ .compatible = "qcom,sc8180x", .data = &sc8180x_data, },\n',
    ),
])

# 3. qcom_q6v5_pas.c: qcom,sc8180x-slpi-pas
patch_file("drivers/remoteproc/qcom_q6v5_pas.c", [
    (
        "sc8180x_slpi_pas",
        '\t{ .compatible = "qcom,sc8180x-mpss-pas", .data = &sc8180x_mpss_resource},\n',
        '\t{ .compatible = "qcom,sc8180x-mpss-pas", .data = &sc8180x_mpss_resource},\n'
        '\t{ .compatible = "qcom,sc8180x-slpi-pas", .data = &sdm845_slpi_resource_init},\n',
    ),
])

# 4. videocc-sm8150.c: qcom,sc8180x-videocc
patch_file("drivers/clk/qcom/videocc-sm8150.c", [
    (
        "sc8180x_videocc",
        '\t{ .compatible = "qcom,sm8150-videocc" },\n'
        '\t{ }\n',
        '\t{ .compatible = "qcom,sm8150-videocc" },\n'
        '\t{ .compatible = "qcom,sc8180x-videocc" },\n'
        '\t{ }\n',
    ),
])

# 5. sound/soc/qcom/sdm845.c: xiaomi,book-12.4-sndcard
patch_file("sound/soc/qcom/sdm845.c", [
    (
        "includes",
        "#include <dt-bindings/sound/qcom,q6afe.h>\n"
        "#include <linux/module.h>\n",
        "#include <dt-bindings/sound/qcom,q6afe.h>\n"
        "#include <dt-bindings/sound/qcom,q6asm.h>\n"
        "#include <linux/module.h>\n"
        "#include <linux/of.h>\n",
    ),
    (
        "struct_and_slim_ch",
        "struct sdm845_snd_data {\n"
        "\tstruct snd_soc_jack jack;\n"
        "\tbool jack_setup;\n"
        "\tbool slim_port_setup;\n",
        "struct sdm845_snd_data {\n"
        "\tstruct snd_soc_jack jack;\n"
        "\tbool jack_setup;\n"
        "\tbool xiaomi_book_12_4;\n"
        "\tbool slim_port_setup;\n",
    ),
    (
        "wcd934x_ch_arrays",
        "static struct snd_soc_jack_pin sdm845_jack_pins[] = {\n",
        "static const unsigned int sdm845_wcd934x_rx_ch[SLIM_MAX_RX_PORTS] = {\n"
        "\t144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156\n"
        "};\n\n"
        "static const unsigned int sdm845_wcd934x_tx_ch[SLIM_MAX_TX_PORTS] = {\n"
        "\t128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139,\n"
        "\t140, 141, 142, 143\n"
        "};\n\n"
        "static struct snd_soc_jack_pin sdm845_jack_pins[] = {\n",
    ),
    (
        "slim_ch_fallback",
        "\t\tif (substream->stream == SNDRV_PCM_STREAM_PLAYBACK)\n"
        "\t\t\tret = snd_soc_dai_set_channel_map(cpu_dai, 0, NULL,\n"
        "\t\t\t\t\t\t\t  rx_ch_cnt, rx_ch);\n",
        "\t\tif (pdata->xiaomi_book_12_4) {\n"
        "\t\t\tu32 channels = params_channels(params);\n"
        "\t\t\tif (substream->stream == SNDRV_PCM_STREAM_PLAYBACK && !rx_ch_cnt) {\n"
        "\t\t\t\trx_ch_cnt = min_t(u32, channels, ARRAY_SIZE(sdm845_wcd934x_rx_ch));\n"
        "\t\t\t\tmemcpy(rx_ch, sdm845_wcd934x_rx_ch, rx_ch_cnt * sizeof(*rx_ch));\n"
        "\t\t\t} else if (substream->stream == SNDRV_PCM_STREAM_CAPTURE && !tx_ch_cnt) {\n"
        "\t\t\t\ttx_ch_cnt = min_t(u32, channels, ARRAY_SIZE(sdm845_wcd934x_tx_ch));\n"
        "\t\t\t\tmemcpy(tx_ch, sdm845_wcd934x_tx_ch, tx_ch_cnt * sizeof(*tx_ch));\n"
        "\t\t\t}\n"
        "\t\t}\n\n"
        "\t\tif (substream->stream == SNDRV_PCM_STREAM_PLAYBACK)\n"
        "\t\t\tret = snd_soc_dai_set_channel_map(cpu_dai, 0, NULL,\n"
        "\t\t\t\t\t\t\t  rx_ch_cnt, rx_ch);\n",
    ),
    (
        "volume_cap",
        "\tcase SLIMBUS_0_RX...SLIMBUS_6_TX:\n"
        "\t\t/* setting up wcd multiple times for slim port is redundant */\n"
        "\t\tif (pdata->slim_port_setup || !link->no_pcm)\n"
        "\t\t\treturn 0;\n",
        "\tcase SLIMBUS_0_RX...SLIMBUS_6_TX:\n"
        "\t\t/* setting up wcd multiple times for slim port is redundant */\n"
        "\t\tif (pdata->slim_port_setup || !link->no_pcm)\n"
        "\t\t\treturn 0;\n\n"
        "\t\tif (pdata->xiaomi_book_12_4) {\n"
        "\t\t\tsnd_soc_limit_volume(card, \"RX1 Digital Volume\", 84);\n"
        "\t\t\tsnd_soc_limit_volume(card, \"RX2 Digital Volume\", 84);\n"
        "\t\t\tsnd_soc_limit_volume(card, \"RX7 Digital Volume\", 84);\n"
        "\t\t\tsnd_soc_limit_volume(card, \"RX8 Digital Volume\", 84);\n"
        "\t\t\tsnd_soc_limit_volume(card, \"DEC0 Volume\", 84);\n"
        "\t\t}\n",
    ),
    (
        "fe_ops_s16",
        "static const struct snd_soc_ops sdm845_be_ops = {\n",
        "static int sdm845_fe_startup(struct snd_pcm_substream *substream)\n"
        "{\n"
        "\tstruct snd_soc_pcm_runtime *rtd = snd_soc_substream_to_rtd(substream);\n"
        "\tstruct sdm845_snd_data *data = snd_soc_card_get_drvdata(rtd->card);\n"
        "\tstruct snd_soc_dai *cpu_dai = snd_soc_rtd_to_cpu(rtd, 0);\n\n"
        "\tif (!data->xiaomi_book_12_4)\n"
        "\t\treturn 0;\n\n"
        "\tswitch (cpu_dai->id) {\n"
        "\tcase MSM_FRONTEND_DAI_MULTIMEDIA1 ... MSM_FRONTEND_DAI_MULTIMEDIA8:\n"
        "\t\tbreak;\n"
        "\tdefault:\n"
        "\t\treturn 0;\n"
        "\t}\n\n"
        "\treturn snd_pcm_hw_constraint_mask64(substream->runtime,\n"
        "\t\t\t\t\t    SNDRV_PCM_HW_PARAM_FORMAT,\n"
        "\t\t\t\t\t    1ULL << SNDRV_PCM_FORMAT_S16_LE);\n"
        "}\n\n"
        "static const struct snd_soc_ops sdm845_fe_ops = {\n"
        "\t.startup = sdm845_fe_startup,\n"
        "};\n\n"
        "static const struct snd_soc_ops sdm845_be_ops = {\n",
    ),
    (
        "wire_fe_ops",
        "\t\tif (link->no_pcm == 1) {\n"
        "\t\t\tlink->ops = &sdm845_be_ops;\n"
        "\t\t\tlink->be_hw_params_fixup = sdm845_be_hw_params_fixup;\n"
        "\t\t}\n",
        "\t\tif (link->no_pcm == 1) {\n"
        "\t\t\tlink->ops = &sdm845_be_ops;\n"
        "\t\t\tlink->be_hw_params_fixup = sdm845_be_hw_params_fixup;\n"
        "\t\t} else {\n"
        "\t\t\tlink->ops = &sdm845_fe_ops;\n"
        "\t\t}\n",
    ),
    (
        "probe_and_match",
        "\t/* Allocate the private data */\n"
        "\tdata = devm_kzalloc(dev, sizeof(*data), GFP_KERNEL);\n"
        "\tif (!data)\n"
        "\t\treturn -ENOMEM;\n",
        "\t/* Allocate the private data */\n"
        "\tdata = devm_kzalloc(dev, sizeof(*data), GFP_KERNEL);\n"
        "\tif (!data)\n"
        "\t\treturn -ENOMEM;\n\n"
        "\tdata->xiaomi_book_12_4 = of_device_is_compatible(dev->of_node,\n"
        "\t\t\t\t\t\t\t \"xiaomi,book-12.4-sndcard\");\n",
    ),
    (
        "of_match_sndcard",
        "static const struct of_device_id sdm845_snd_device_id[]  = {\n"
        "\t{ .compatible = \"qcom,sdm845-sndcard\" },\n",
        "static const struct of_device_id sdm845_snd_device_id[]  = {\n"
        "\t{ .compatible = \"xiaomi,book-12.4-sndcard\" },\n"
        "\t{ .compatible = \"qcom,sdm845-sndcard\" },\n",
    ),
])

# 6. aux-hpd-bridge.c: cache last HPD status and replay on .hpd_enable so
#    boot-time DP notifications from built-in pmic_glink_altmode are not lost
#    before msm.ko loads and attaches the bridge.
patch_file("drivers/gpu/drm/bridge/aux-hpd-bridge.c", [
    (
        "hpd_cache_field",
        "struct drm_aux_hpd_bridge_data {\n"
        "\tstruct drm_bridge bridge;\n"
        "\tstruct device *dev;\n"
        "};\n",
        "struct drm_aux_hpd_bridge_data {\n"
        "\tstruct drm_bridge bridge;\n"
        "\tstruct device *dev;\n"
        "\tenum drm_connector_status last_status;\n"
        "};\n",
    ),
    (
        "hpd_cache_store",
        "\tif (!data)\n"
        "\t\treturn;\n\n"
        "\tdrm_bridge_hpd_notify(&data->bridge, status);\n",
        "\tif (!data)\n"
        "\t\treturn;\n\n"
        "\tdata->last_status = status;\n"
        "\tdrm_bridge_hpd_notify(&data->bridge, status);\n",
    ),
    (
        "hpd_replay_on_enable",
        "static const struct drm_bridge_funcs drm_aux_hpd_bridge_funcs = {\n"
        "\t.attach\t= drm_aux_hpd_bridge_attach,\n"
        "};\n",
        "static void drm_aux_hpd_bridge_hpd_enable(struct drm_bridge *bridge)\n"
        "{\n"
        "\tstruct drm_aux_hpd_bridge_data *data =\n"
        "\t\tcontainer_of(bridge, struct drm_aux_hpd_bridge_data, bridge);\n\n"
        "\tif (data->last_status == connector_status_connected)\n"
        "\t\tdrm_bridge_hpd_notify(bridge, data->last_status);\n"
        "}\n\n"
        "static const struct drm_bridge_funcs drm_aux_hpd_bridge_funcs = {\n"
        "\t.attach\t= drm_aux_hpd_bridge_attach,\n"
        "\t.hpd_enable = drm_aux_hpd_bridge_hpd_enable,\n"
        "};\n",
    ),
])

# 7. pmic_glink_altmode.c: accept mux==3 (USB3 + 2-lane DP combo, Pin Assignment D)
#    in addition to mux==2 (4-lane DP-only) on SC8180X, and log port 0/1 notifications.
patch_file("drivers/soc/qcom/pmic_glink_altmode.c", [
    (
        "sc8180x_mux3_combo_dp",
        "\tsvid = mux == 2 ? USB_TYPEC_DP_SID : 0;\n",
        "\tsvid = (mux == 2 || mux == 3) ? USB_TYPEC_DP_SID : 0;\n"
        "\tif (port < ARRAY_SIZE(altmode->ports))\n"
        "\t\tdev_info(altmode->dev, \"sc8180x altmode notify: raw=%#x port=%u orient=%u mux=%u mode=%u hpd=%u irq=%u svid=%#x\\n\",\n"
        "\t\t\t notification, port, orientation, mux, mode, hpd_state, hpd_irq, svid);\n",
    ),
    (
        "log_enable_worker",
        "\tret = pmic_glink_altmode_request(altmode, ALTMODE_PAN_EN, 0);\n"
        "\tif (ret)\n"
        "\t\tdev_err(altmode->dev, \"failed to request altmode notifications: %d\\n\", ret);\n",
        "\tret = pmic_glink_altmode_request(altmode, ALTMODE_PAN_EN, 0);\n"
        "\tif (ret)\n"
        "\t\tdev_err(altmode->dev, \"failed to request altmode notifications: %d\\n\", ret);\n"
        "\telse\n"
        "\t\tdev_info(altmode->dev, \"sc8180x altmode notifications enabled (owner=%#x)\\n\", altmode->owner_id);\n",
    ),
])

# 9. qcom_q6v5_pas.c & remoteproc_sysfs.c: allow Book S EL2 attach to qebspil-started DSPs
patch_file("drivers/remoteproc/qcom_q6v5_pas.c", [
    (
        "a51_el2_qebspil_attach",
        "\tif (!of_property_read_bool(np, \"microsoft,el2-preboot\"))\n"
        "\t\treturn 0;\n",
        "\tif (is_kernel_in_hyp_mode() &&\n"
        "\t    of_machine_is_compatible(\"xiaomi,book-12.4\") &&\n"
        "\t    of_property_read_bool(np, \"qcom,broken-reset\") &&\n"
        "\t    (of_device_is_compatible(np, \"qcom,sc8180x-adsp-pas\") ||\n"
        "\t     of_device_is_compatible(np, \"qcom,sc8180x-cdsp-pas\") ||\n"
        "\t     of_device_is_compatible(np, \"qcom,sc8180x-slpi-pas\") ||\n"
        "\t     of_device_is_compatible(np, \"qcom,sc8180x-mpss-pas\")))\n"
        "\t\treturn 1;\n"
        "\tif (!of_property_read_bool(np, \"microsoft,el2-preboot\"))\n"
        "\t\treturn 0;\n",
    ),
])
patch_file("drivers/remoteproc/remoteproc_sysfs.c", [
    (
        "a51_el2_qebspil_fw_known",
        "\treturn np && is_kernel_in_hyp_mode() &&\n"
        "\t\tof_machine_is_compatible(\"microsoft,surface-pro-x\") &&",
        "\tif (np && is_kernel_in_hyp_mode() &&\n"
        "\t    of_machine_is_compatible(\"xiaomi,book-12.4\") &&\n"
        "\t    of_property_read_bool(np, \"qcom,broken-reset\") &&\n"
        "\t    !of_property_read_string(np, \"firmware-name\", &name) &&\n"
        "\t    !strcmp(name, rproc->firmware))\n"
        "\t\treturn true;\n\n"
        "\treturn np && is_kernel_in_hyp_mode() &&\n"
        "\t\tof_machine_is_compatible(\"microsoft,surface-pro-x\") &&",
    ),
])
patch_file("drivers/soc/qcom/rmtfs_mem.c", [
    (
        "a51_el2_qebspil_rmtfs",
        "\t/* SQ2_EL2_PREBOOT_HANDOFF: preserve the actual EL1 assignment. */\n"
        "\tif (of_property_read_bool(node, \"microsoft,el2-preboot-rmtfs\")) {",
        "\t/* Book S (a51) EL2: rmtfs_mem is pre-assigned by a51-qebspil.efi at EL1. */\n"
        "\tif (is_kernel_in_hyp_mode() &&\n"
        "\t    of_machine_is_compatible(\"xiaomi,book-12.4\") &&\n"
        "\t    rmem->base == 0x85500000 && rmem->size == 0x200000)\n"
        "\t\tpreboot = true;\n\n"
        "\t/* SQ2_EL2_PREBOOT_HANDOFF: preserve the actual EL1 assignment. */\n"
        "\tif (of_property_read_bool(node, \"microsoft,el2-preboot-rmtfs\")) {",
    ),
])

# 9. qcom_battmgr.c: expose current_now (uA), charge_counter, and mWh->uAh capacity for Android healthd
patch_file("drivers/power/supply/qcom_battmgr.c", [
    (
        "math64_include",
        "#include <linux/auxiliary_bus.h>\n",
        "#include <linux/auxiliary_bus.h>\n#include <linux/math64.h>\n",
    ),
    (
        "uwh_to_uah_helper",
        "static int qcom_battmgr_bat_get_property(struct power_supply *psy,\n",
        "static int qcom_battmgr_uwh_to_uah(struct qcom_battmgr *battmgr, unsigned int uwh)\n"
        "{\n"
        "\tu64 vnom = battmgr->info.voltage_max_design;\n"
        "\tif (vnom > 6000000)\n"
        "\t\tvnom = 7700000;\n"
        "\telse if (vnom > 3000000)\n"
        "\t\tvnom = 3850000;\n"
        "\telse if (battmgr->status.voltage_now > 5500000)\n"
        "\t\tvnom = 7700000;\n"
        "\telse if (battmgr->status.voltage_now > 2500000)\n"
        "\t\tvnom = 3850000;\n"
        "\telse\n"
        "\t\tvnom = 7700000;\n"
        "\treturn (int)div64_u64((u64)uwh * 1000000ULL, vnom);\n"
        "}\n\n"
        "static int qcom_battmgr_bat_get_property(struct power_supply *psy,\n",
    ),
    (
        "current_and_charge_props",
        "\tcase POWER_SUPPLY_PROP_CURRENT_NOW:\n"
        "\t\tval->intval = battmgr->status.current_now;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_POWER_NOW:\n"
        "\t\tval->intval = battmgr->status.power_now;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN:\n"
        "\t\tif (unit != QCOM_BATTMGR_UNIT_mAh)\n"
        "\t\t\treturn -ENODATA;\n"
        "\t\tval->intval = battmgr->info.design_capacity;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_FULL:\n"
        "\t\tif (unit != QCOM_BATTMGR_UNIT_mAh)\n"
        "\t\t\treturn -ENODATA;\n"
        "\t\tval->intval = battmgr->info.last_full_capacity;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_EMPTY:\n"
        "\t\tif (unit != QCOM_BATTMGR_UNIT_mAh)\n"
        "\t\t\treturn -ENODATA;\n"
        "\t\tval->intval = battmgr->info.capacity_low;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_NOW:\n"
        "\t\tif (unit != QCOM_BATTMGR_UNIT_mAh)\n"
        "\t\t\treturn -ENODATA;\n"
        "\t\tval->intval = battmgr->status.capacity;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_COUNTER:\n"
        "\t\tval->intval = battmgr->info.charge_count;\n"
        "\t\tbreak;\n",
        "\tcase POWER_SUPPLY_PROP_CURRENT_NOW:\n"
        "\t\tif (battmgr->variant == QCOM_BATTMGR_SC8280XP ||\n"
        "\t\t    battmgr->variant == QCOM_BATTMGR_X1E80100) {\n"
        "\t\t\tif (battmgr->status.voltage_now > 1000000) {\n"
        "\t\t\t\ts64 curr = div_s64((s64)battmgr->status.power_now * 1000000LL,\n"
        "\t\t\t\t\t\t   (s32)battmgr->status.voltage_now);\n"
        "\t\t\t\tif (battmgr->status.status == POWER_SUPPLY_STATUS_DISCHARGING && curr > 0)\n"
        "\t\t\t\t\tcurr = -curr;\n"
        "\t\t\t\telse if (battmgr->status.status == POWER_SUPPLY_STATUS_CHARGING && curr < 0)\n"
        "\t\t\t\t\tcurr = -curr;\n"
        "\t\t\t\tval->intval = (int)curr;\n"
        "\t\t\t} else {\n"
        "\t\t\t\tval->intval = 0;\n"
        "\t\t\t}\n"
        "\t\t} else {\n"
        "\t\t\tval->intval = battmgr->status.current_now;\n"
        "\t\t}\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_POWER_NOW:\n"
        "\t\tval->intval = battmgr->status.power_now;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN:\n"
        "\t\tval->intval = (unit == QCOM_BATTMGR_UNIT_mWh)\n"
        "\t\t\t? qcom_battmgr_uwh_to_uah(battmgr, battmgr->info.design_capacity)\n"
        "\t\t\t: battmgr->info.design_capacity;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_FULL:\n"
        "\t\tval->intval = (unit == QCOM_BATTMGR_UNIT_mWh)\n"
        "\t\t\t? qcom_battmgr_uwh_to_uah(battmgr, battmgr->info.last_full_capacity)\n"
        "\t\t\t: battmgr->info.last_full_capacity;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_EMPTY:\n"
        "\t\tval->intval = (unit == QCOM_BATTMGR_UNIT_mWh)\n"
        "\t\t\t? qcom_battmgr_uwh_to_uah(battmgr, battmgr->info.capacity_low)\n"
        "\t\t\t: battmgr->info.capacity_low;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_NOW:\n"
        "\t\tval->intval = (unit == QCOM_BATTMGR_UNIT_mWh)\n"
        "\t\t\t? qcom_battmgr_uwh_to_uah(battmgr, battmgr->status.capacity)\n"
        "\t\t\t: battmgr->status.capacity;\n"
        "\t\tbreak;\n"
        "\tcase POWER_SUPPLY_PROP_CHARGE_COUNTER:\n"
        "\t\tif (battmgr->variant == QCOM_BATTMGR_SC8280XP ||\n"
        "\t\t    battmgr->variant == QCOM_BATTMGR_X1E80100)\n"
        "\t\t\tval->intval = (unit == QCOM_BATTMGR_UNIT_mWh)\n"
        "\t\t\t\t? qcom_battmgr_uwh_to_uah(battmgr, battmgr->status.capacity)\n"
        "\t\t\t\t: battmgr->status.capacity;\n"
        "\t\telse\n"
        "\t\t\tval->intval = battmgr->info.charge_count;\n"
        "\t\tbreak;\n",
    ),
    (
        "sc8280xp_add_current_and_counter",
        "\tPOWER_SUPPLY_PROP_CAPACITY,\n"
        "\tPOWER_SUPPLY_PROP_CYCLE_COUNT,\n"
        "\tPOWER_SUPPLY_PROP_VOLTAGE_MAX_DESIGN,\n"
        "\tPOWER_SUPPLY_PROP_VOLTAGE_NOW,\n"
        "\tPOWER_SUPPLY_PROP_POWER_NOW,\n"
        "\tPOWER_SUPPLY_PROP_CHARGE_FULL_DESIGN,\n",
        "\tPOWER_SUPPLY_PROP_CAPACITY,\n"
        "\tPOWER_SUPPLY_PROP_CYCLE_COUNT,\n"
        "\tPOWER_SUPPLY_PROP_VOLTAGE_MAX_DESIGN,\n"
        "\tPOWER_SUPPLY_PROP_VOLTAGE_NOW,\n"
        "\tPOWER_SUPPLY_PROP_CURRENT_NOW,\n"
        "\tPOWER_SUPPLY_PROP_POWER_NOW,\n"
        "\tPOWER_SUPPLY_PROP_CHARGE_COUNTER,\n"
        "\tPOWER_SUPPLY_PROP_CHARGE_FULL_DESIGN,\n",
    ),
])

# pinctrl-sc8180x.c: PDC dual-edge errata (from linux-a51 223eaa7aef79)
# SC8180X PDC hardware drops falling edges under PDC_EDGE_DUAL, breaking
# SW_LID (GPIO 121 / PDC 89) and stylus pen-detect (GPIO 97 / 189).
patch_file("drivers/pinctrl/qcom/pinctrl-sc8180x.c", [
    (
        "sc8180x_wakeirq_dual_edge_errata",
        "\t.wakeirq_map = sc8180x_pdc_map,\n"
        "\t.nwakeirq_map = ARRAY_SIZE(sc8180x_pdc_map),\n"
        "};\n",
        "\t.wakeirq_map = sc8180x_pdc_map,\n"
        "\t.nwakeirq_map = ARRAY_SIZE(sc8180x_pdc_map),\n"
        "\t.wakeirq_dual_edge_errata = true,\n"
        "};\n",
    ),
])
PY

# 8. phy-qcom-qmp-combo.c: apply GooglebookOS QMP combo USB3+DP lifecycle patch
REPO_ROOT="$(cd "$SCRIPT_DIR/../../.." && pwd)"
QMP_PATCH="$REPO_ROOT/references/googlebookos_surface_pro_x/patches/spx-qmp-lifecycle.patch"
if [ -f "$QMP_PATCH" ]; then
  if grep -q "bool usb_powered_on;" drivers/phy/qualcomm/phy-qcom-qmp-combo.c; then
    echo "  already applied: drivers/phy/qualcomm/phy-qcom-qmp-combo.c (spx-qmp-lifecycle)"
  else
    patch --batch --fuzz=0 -p1 -i "$QMP_PATCH"
    echo "  patched: drivers/phy/qualcomm/phy-qcom-qmp-combo.c (spx-qmp-lifecycle)"
  fi
fi

echo "== commit =="
git add \
  drivers/hid/hid-ids.h \
  drivers/hid/i2c-hid/i2c-hid-core.c \
  drivers/soc/qcom/ubwc_config.c \
  drivers/remoteproc/qcom_q6v5_pas.c \
  drivers/clk/qcom/videocc-sm8150.c \
  sound/soc/qcom/sdm845.c \
  drivers/gpu/drm/bridge/aux-hpd-bridge.c \
  drivers/soc/qcom/pmic_glink_altmode.c \
  drivers/phy/qualcomm/phy-qcom-qmp-combo.c \
  drivers/remoteproc/remoteproc_sysfs.c \
  drivers/soc/qcom/rmtfs_mem.c \
  drivers/power/supply/qcom_battmgr.c \
  drivers/pinctrl/qcom/pinctrl-sc8180x.c

if git diff --cached --quiet; then
  echo "nothing to commit"
else
  git commit -q -m "a51: port Book S board, DP HPD cache, and QMP combo PHY patches" \
    -m "Ported from linux-a51 61e80c87ac36 + GooglebookOS:" \
    -m "  - i2c-hid: Himax HIMX1234 NO_SLEEP_ON_SUSPEND quirk" \
    -m "  - soc/qcom/ubwc_config: xiaomi,book-12.4 LPDDR4X HBB=15" \
    -m "  - remoteproc/qcom_q6v5_pas: qcom,sc8180x-slpi-pas" \
    -m "  - clk/qcom/videocc-sm8150: qcom,sc8180x-videocc" \
    -m "  - sound/soc/qcom/sdm845: xiaomi,book-12.4-sndcard" \
    -m "  - drm/bridge/aux-hpd-bridge: cache and replay boot-time HPD on hpd_enable" \
    -m "  - soc/qcom/pmic_glink_altmode: log SC8180X altmode enable/notify" \
    -m "  - phy/qcom/phy-qcom-qmp-combo: spx-qmp-lifecycle USB3+DP concurrency fix" \
    -m "  - pinctrl/qcom/sc8180x: set wakeirq_dual_edge_errata for lid/pen PDC IRQs"
fi
git log --oneline -4
