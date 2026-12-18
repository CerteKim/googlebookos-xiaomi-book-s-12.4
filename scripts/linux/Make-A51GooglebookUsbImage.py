#!/usr/bin/env python3
"""Repack GooglebookOS v1.0.2 generic 8 GiB Android 17 image for Xiaomi Book S 12.4 (a51).

Strictly external-USB bring-up image:
  - Keeps stock Android 17 mica 286.R2 partitions (super, metadata, misc, userdata) verbatim.
  - Renames GPT partition 4 to A51ESP and installs our Book S GRUB 2.12,
    v7 6.18.60-a51-android1+ kernel, sc8180x-xiaomi-book-12.4.dtb, stripped
    6.18.60-a51 modules, and Book S vendor firmware (qcdxkmsuc8180.mbn,
    a680_sqe.fw, a680_gmu.bin, ADSP/CDSP/SLPI/MPSS/WLAN/Venus).
  - Adapts init / prepare-native-ssd / prepare-native-gpu / touch-services for
    Book S (USB PHY preload, DSI + LPG backlight + Adreno 680, i2c-hid touch,
    strict USB-only partition matching so internal NVMe is never touched).
"""
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import uuid
import zlib

WORK = Path(os.environ.get("WORK", os.path.expanduser("~/work/a51")))
PROJ = Path(os.environ.get("PROJ", str(Path(__file__).resolve().parents[2])))
DONOR_IMG = WORK / "donor-generic/generic.img"
DONOR_ESP = WORK / "donor-generic/esp"
KERNEL_OUT = WORK / "out/kernel"
GRUB_BLD = WORK / "out/grub"
FW_DROPIN = PROJ / "artifacts/firmware-dropin/qcom"
OUT_DIR = WORK / "out/googlebookos"
OUT_IMG = OUT_DIR / "a51-googlebookos-usb.img"
STAGE_INITRAMFS = WORK / "build/a51-android-initramfs"
STAGE_MODS = WORK / "build/a51-stripped-mods"

A51_PREPARE_SSD = r"""#!/bin/busybox sh
# Xiaomi Book S 12.4 (a51) external-USB image discovery.
# Strictly matches external USB media carrying A51ESP + A51-IMAGE.txt.
# Never opens or mounts internal NVMe when gbos.storage=usb.
echo "A51: loading USB host PHY modules..."
for m in typec phy-qcom-qmp-combo phy-qcom-snps-femto-v2 qcom-refgen-regulator; do
    modprobe "$m" >> /logs/module-load.txt 2>&1 || true
done
sleep 2

ssd_disk=
probe=/run/a51-image-probe
mkdir -p "$probe" /media/esp /dev/block/by-name /dev/mapper
for attempt in $(seq 1 45); do
    matches=
    for p in /sys/class/block/*; do
        [ -f "$p/partition" ] || continue
        resolved=$(readlink -f "$p")
        if grep -q 'gbos.storage=nvme' /proc/cmdline; then
            case "$resolved" in
                */nvme/*) ;;
                *) continue ;;
            esac
        elif grep -q 'gbos.storage=mmc' /proc/cmdline; then
            case "$resolved" in
                */mmc_host/*) ;;
                *) continue ;;
            esac
        else
            case "$resolved" in
                */usb[0-9]*/*) ;;
                *) continue ;;
            esac
        fi
        partname=
        while IFS= read -r line; do
            case "$line" in PARTNAME=*) partname=${line#PARTNAME=} ;; esac
        done < "$p/uevent"
        [ "$partname" = A51ESP ] || continue
        dev=/dev/${p##*/}
        mount -t vfat -o ro "$dev" "$probe" 2>/dev/null || continue
        valid=0
        if grep -qx 'A51_GOOGLEBOOK_IMAGE=1' "$probe/A51-IMAGE.txt" 2>/dev/null; then
            valid=1
        fi
        umount "$probe" 2>/dev/null || fail image-probe-unmount
        [ "$valid" = 1 ] || continue
        parent=${resolved%/*}; parent=${parent##*/}
        matches="$matches $parent:${p##*/}"
    done
    set -- $matches
    [ "$#" -le 1 ] || fail ambiguous-boot-source
    if [ "$#" = 1 ]; then
        parent=${1%%:*}
        espdev=/dev/${1#*:}
        ssd_disk=/dev/$parent
        break
    fi
    sleep 1
done
[ -n "$ssd_disk" ] || fail boot-source-disk-not-found
ssd_part=$ssd_disk
case "$ssd_disk" in *[0-9]) ssd_part=${ssd_disk}p ;; esac

for p in /sys/class/block/*; do
    [ -f "$p/partition" ] || continue
    resolved=$(readlink -f "$p")
    owner=${resolved%/*}; owner=${owner##*/}
    [ "$owner" = "$parent" ] || continue
    partname=
    while IFS= read -r line; do
        case "$line" in PARTNAME=*) partname=${line#PARTNAME=} ;; esac
    done < "$p/uevent"
    [ -n "$partname" ] || continue
    ln -sf "/dev/${p##*/}" "/dev/block/by-name/$partname"
    if [ "$partname" = A51ESP ]; then
        ln -sf "/dev/${p##*/}" "/dev/block/by-name/SQ2PROBE"
    fi
done
for req in super metadata misc userdata A51ESP; do
    [ -e "/dev/block/by-name/$req" ] || fail "missing-partition-$req"
done
mount -t vfat -o rw,noatime "$espdev" /media/esp || fail image-ESP-mount
echo "$ssd_disk" > /run/sq2-ssd-device
mkdir -p /media/esp/a51-logs 2>/dev/null || true
echo "A51_BOOT_SOURCE_SELECTED disk=$ssd_disk esp=$espdev" > /media/esp/a51-logs/01-ssd-ok.txt 2>/dev/null || true
"""

A51_PREPARE_GPU = r"""#!/bin/busybox sh
# Preserve Book S (a51) firmware and bring up DSI + LPG backlight + Adreno 680.
set -eu
target=${1:-/newroot}
case "$target" in /newroot|/android) ;; *) exit 2 ;; esac
test -d "$target/debug_ramdisk"
dest=$target/debug_ramdisk/sq2-firmware
mkdir -p "$dest"
cp -a /lib/firmware/. "$dest/"
for name in a680_sqe.fw a680_gmu.bin XIAOMI/BOOK124/qcdxkmsuc8180.mbn; do
    test -f "$dest/qcom/$name"
done
printf %s /debug_ramdisk/sq2-firmware > /sys/module/firmware_class/parameters/path
for module in dispcc-sm8250 leds-qcom-lpg panel-himax-hx83121a msm; do
    timeout 25 modprobe "$module" || true
done
for attempt in $(seq 1 15); do
    [ -c /dev/dri/renderD128 ] && break
    sleep 1
done
ls -l /dev/dri || true
for connector in /sys/class/drm/card*-DSI-* /sys/class/drm/card*-eDP-*; do
    [ -f "$connector/status" ] || continue
    echo "CONNECTOR=$connector"
    cat "$connector/status" "$connector/modes" 2>/dev/null || true
done
test -c /dev/dri/renderD128
# Trigger Book S I2C-HID touchscreen AFTER display_panel is registered (panel follower).
/bin/touch-services || true
echo 'A51_GPU_DRIVER_READY'
"""

A51_TOUCH_SERVICES = r"""#!/bin/busybox sh
# Xiaomi Book S 12.4 uses I2C-HID (Himax HIMX1234 on &i2c1 / i2c-qcom-geni),
# PM8941 pwrkey/resin (power + volume down), and gpio-keys (volume up + lid).
mkdir -p /logs
for m in qcom-geni-se i2c-qcom-geni i2c-hid i2c-hid-of hid-multitouch pm8941-pwrkey gpio_keys; do
    modprobe "$m" >> /logs/touch-service.txt 2>&1 || true
done
echo "A51_I2C_HID_TOUCH_AND_KEYS_LOADED" >> /logs/touch-service.txt
exit 0
"""


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


def parse_all_cpio_into_dir(gz_path, dst_dir):
    """Extract ALL concatenated cpio newc archives inside a .cpio.gz file."""
    dst = Path(dst_dir)
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    with gzip.open(gz_path, "rb") as f:
        data = f.read()
    off = 0
    count = 0
    while off + 110 <= len(data):
        if data[off:off+6] == b"\x00\x00\x00\x00\x00\x00":
            off = (off + 4) & ~3
            continue
        if data[off:off+6] not in (b"070701", b"070702"):
            nxt = data.find(b"070701", off + 1)
            if nxt < 0:
                break
            off = nxt
            continue
        mode = int(data[off+14:off+22], 16)
        filesize = int(data[off+54:off+62], 16)
        namesize = int(data[off+94:off+102], 16)
        name = data[off+110:off+110+namesize-1].decode("utf-8", "surrogateescape")
        body_off = (off + 110 + namesize + 3) & ~3
        body = data[body_off:body_off+filesize]
        off = (body_off + filesize + 3) & ~3
        if name == "TRAILER!!!" or name in (".", ""):
            continue
        name = name.lstrip("/")
        target = dst / name
        ftype = mode & 0o170000
        perm = mode & 0o7777
        if ftype == 0o040000:
            target.mkdir(parents=True, exist_ok=True)
            os.chmod(target, perm or 0o755)
        elif ftype == 0o120000:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            link_target = body.split(b"\x00", 1)[0].decode("utf-8", "surrogateescape")
            os.symlink(link_target, target)
        elif ftype == 0o100000:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() or target.is_symlink():
                target.unlink()
            target.write_bytes(body)
            os.chmod(target, perm)
        # Skip device nodes (mknod needs root; init creates them or devtmpfs provides them)
        count += 1
    print(f"Extracted {count} entries from {gz_path} into {dst}")


def stage_stripped_modules():
    krel = (KERNEL_OUT / "kernelrelease").read_text().strip()
    src = KERNEL_OUT / "modules/lib/modules" / krel
    if STAGE_MODS.exists():
        shutil.rmtree(STAGE_MODS)
    dst = STAGE_MODS / "lib/modules" / krel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dst, symlinks=True)
    # Strip debug symbols from .ko files so initramfs stays compact (<200 MiB)
    kos = list(dst.rglob("*.ko"))
    print(f"Stripping {len(kos)} kernel modules for {krel}...")
    strip_bin = shutil.which("llvm-strip") or shutil.which("aarch64-linux-gnu-strip")
    assert strip_bin, "No strip binary found"
    for i in range(0, len(kos), 200):
        subprocess.run([strip_bin, "--strip-unneeded", *[str(p) for p in kos[i:i+200]]], check=True)
    # Replace upstream venus modules with GooglebookOS SC8180X/a51 IRIS1 no-TZ modules if built
    venus_out = WORK / "out/venus"
    venus_dst = dst / "kernel/drivers/media/platform/qcom/venus"
    if venus_out.is_dir() and venus_dst.is_dir():
        for ko_name in ("venus-core.ko", "venus-dec.ko", "venus-enc.ko"):
            src_ko = venus_out / ko_name
            if src_ko.is_file():
                shutil.copy2(src_ko, venus_dst / ko_name)
        print("Installed Book S IRIS1/Venus modules (sq2_no_tz=1) into staged modules")
    subprocess.run(["depmod", "-b", str(STAGE_MODS), krel], check=False)
    total = sum(p.stat().st_size for p in kos)
    print(f"Stripped modules size: {total / 1048576:.1f} MiB")
    return krel, dst


def patch_initramfs(root: Path, krel: str, mods_src: Path):
    # 1. Replace kernel modules
    old_mods = root / "lib/modules"
    if old_mods.exists():
        shutil.rmtree(old_mods)
    old_mods.mkdir(parents=True)
    shutil.copytree(mods_src, old_mods / krel, symlinks=True)

    # 2. Inject Book S vendor firmware + donor Venus firmware
    fw_qcom = root / "lib/firmware/qcom"
    fw_qcom.mkdir(parents=True, exist_ok=True)
    for item in FW_DROPIN.rglob("*"):
        rel = item.relative_to(FW_DROPIN)
        dest = fw_qcom / rel
        if item.is_dir():
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dest)
    donor_venus = DONOR_ESP / "firmware/qcom/venus-5.2/venus.mbn"
    if donor_venus.is_file():
        (fw_qcom / "venus-5.2").mkdir(parents=True, exist_ok=True)
        shutil.copy2(donor_venus, fw_qcom / "venus-5.2/venus.mbn")
    # Book S Wi-Fi (ath10k_snoc / WCN3990 + pd-mapper):
    # 1) Provide lowercase wlanmdsp.mbn alongside Windows uppercase WLANMDSP.MBN
    # 2) Provide SC8180X PD-mapper *.jsn descriptors in qcom/XIAOMI/BOOK124/
    book124_fw = fw_qcom / "XIAOMI/BOOK124"
    wlan_upper = book124_fw / "WLANMDSP.MBN"
    if wlan_upper.is_file():
        shutil.copy2(wlan_upper, book124_fw / "wlanmdsp.mbn")
        wcn_dir = root / "lib/firmware/ath10k/WCN3990/hw1.0"
        wcn_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(wlan_upper, wcn_dir / "wlanmdsp.mbn")
    sq2_fw = fw_qcom / "msft/surface/pro-x-sq2"
    if sq2_fw.is_dir():
        for jsn in sq2_fw.glob("*.jsn"):
            dst_jsn = book124_fw / jsn.name
            if not dst_jsn.exists():
                shutil.copy2(jsn, dst_jsn)
    # Book S signed Venus firmware (qcvss8180.mbn) -> also mirror to venus-5.4/venus.mbn
    qcvss = book124_fw / "qcvss8180.mbn"
    if qcvss.is_file():
        (fw_qcom / "venus-5.4").mkdir(parents=True, exist_ok=True)
        shutil.copy2(qcvss, fw_qcom / "venus-5.4/venus.mbn")
    # Book S SLPI sensor registry configs (ICM4x6xx / LSM6DSO IMU + STK3A5X ALS + socinfo)
    sens_dropin = PROJ / "artifacts/firmware-dropin/sensors-a51"
    sens_cfg_dst = root / "etc/spx-sensors/rpc-root/sensors/config"
    sens_soc_dst = root / "etc/spx-sensors/rpc-root/socinfo"
    if sens_dropin.is_dir() and sens_cfg_dst.is_dir():
        shutil.rmtree(sens_cfg_dst)
        shutil.copytree(sens_dropin, sens_cfg_dst)
        if sens_soc_dst.is_symlink() or sens_soc_dst.exists():
            if sens_soc_dst.is_dir() and not sens_soc_dst.is_symlink():
                shutil.rmtree(sens_soc_dst)
            else:
                sens_soc_dst.unlink()
        sens_soc_dst.mkdir(parents=True, exist_ok=True)
        for sf in ("hw_platform", "platform_subtype", "platform_subtype_id", "platform_version", "soc_id", "revision"):
            src_sf = sens_dropin / sf
            if src_sf.is_file():
                shutil.copy2(src_sf, sens_soc_dst / sf)
        # Rotate accelerometer axes to match ORIENTATION_90 landscape display:
        # verified on Book S 12.4 hardware (flipped 180 deg from initial 90-deg pass).
        import json as _json
        for jname, mapping in (
            ("8180_icm4x6xx_0.json", {"x": "+y", "y": "-x", "z": "+z"}),
            ("8180_cls_lsm6dso_display.json", {"x": "-y", "y": "-x", "z": "-z"}),
        ):
            jp = sens_cfg_dst / jname
            if jp.is_file():
                jdata = _json.loads(jp.read_text())
                for k, v in jdata.items():
                    if isinstance(v, dict) and ".orient" in v:
                        for ax, val in mapping.items():
                            if ax in v[".orient"] and isinstance(v[".orient"][ax], dict):
                                v[".orient"][ax]["data"] = val
                jp.write_text(_json.dumps(jdata, indent=2) + "\n")
        print(f"Installed Book S SLPI sensor configs + socinfo + 90-deg orient fix into {sens_cfg_dst}")

    # 3. Replace Book S boot helpers
    (root / "bin/prepare-native-ssd").write_text(A51_PREPARE_SSD)
    os.chmod(root / "bin/prepare-native-ssd", 0o755)
    (root / "bin/prepare-native-gpu").write_text(A51_PREPARE_GPU)
    os.chmod(root / "bin/prepare-native-gpu", 0o755)
    (root / "bin/touch-services").write_text(A51_TOUCH_SERVICES)
    os.chmod(root / "bin/touch-services", 0o755)

    # 3b. Patch libsdedrm.so DRMConnector::GetInfo() so mainline DSI (16) is treated
    # as primary video-mode panel just like Surface Pro X eDP (14).
    sdedrm_so = root / "etc/sq2-qti-system/root/lib64/sq2-qti-display/libsdedrm.so"
    assert sdedrm_so.is_file(), f"Missing {sdedrm_so}"
    so_bytes = sdedrm_so.read_bytes()
    # 29744: cmp w8, #0xe (eDP=14); str q0, [x19]; b.ne +0x10; mov w8, #1; str wzr, [x19, #0x40]; strb w8, [x19, #0x44]
    old_seq = bytes.fromhex("1f3900716002803d81000054280080527f4200b968120139")
    new_seq = bytes.fromhex("1f4100716002803d81000054280080527f4200b968120139")
    assert so_bytes.count(old_seq) == 1, f"Unexpected DRMConnector::GetInfo eDP check count: {so_bytes.count(old_seq)}"
    sdedrm_so.write_bytes(so_bytes.replace(old_seq, new_seq, 1))
    print("Patched libsdedrm.so: DRMConnector::GetInfo primary check eDP(14) -> DSI(16)")

    # 3b1. Patch libsdmcore.so Strategy::GetDpuOverlayIndices() so DPU hardware video
    # underlay (kCompositionSDE) is only selected for bottom-most/fullscreen video (index == 0).
    # In Android 17 desktop mode, windowed videos sit at index > 0 above wallpaper/other windows;
    # forcing them to the bottom DPU underlay causes ClearClientTarget Z-order flicker.
    # (Users who still hit overlay glitches on a specific workload can toggle
    # "Disable HW overlays" in Developer Options.)
    sdmcore_so = root / "etc/sq2-qti-system/root/lib64/sq2-qti-display/libsdmcore.so"
    assert sdmcore_so.is_file(), f"Missing {sdmcore_so}"
    sdm_bytes = sdmcore_so.read_bytes()
    # 6b568..6b57c: ldr w9,[sp,#0x3c]; ldr w10,[x8,#8]; add w8,w9,#1; str w8,[sp,#0x3c]; cmp w8,w10; b.hs 0x6ba48
    # Patch b.hs 0x6ba48 (54002662) -> b 0x6ba48 (14000133) so only index==0 is considered.
    old_sdm = bytes.fromhex("e93f40b90a0940b928050011e83f00b91f010a6b62260054")
    new_sdm = bytes.fromhex("e93f40b90a0940b928050011e83f00b91f010a6b33010014")
    assert sdm_bytes.count(old_sdm) == 1, f"Unexpected GetDpuOverlayIndices loop anchor count: {sdm_bytes.count(old_sdm)}"
    sdmcore_so.write_bytes(sdm_bytes.replace(old_sdm, new_sdm, 1))
    print("Patched libsdmcore.so: restrict DPU video underlay to bottom-most/fullscreen layer (index == 0)")

    # 3b1b. Optional locally rebuilt Mesa 26.2.4 Freedreno GLES/EGL libraries (from Build-A51Mesa.sh),
    # carrying the fd_bo_cache_alloc purged-freelist leak fix.
    mesa_out = WORK / "out/mesa"
    gb_lib64 = root / "etc/googlebook-security/lib64"
    if mesa_out.is_dir() and gb_lib64.is_dir():
        mesa_map = {
            "libgallium_dri.so": (gb_lib64 / "libgallium_dri.so", 0o644),
            "libdrm.so": (gb_lib64 / "libdrm.so", 0o644),
            "libEGL_freedreno.so": (gb_lib64 / "egl/libEGL_freedreno.so", 0o755),
            "libGLESv1_CM_freedreno.so": (gb_lib64 / "egl/libGLESv1_CM_freedreno.so", 0o644),
            "libGLESv2_freedreno.so": (gb_lib64 / "egl/libGLESv2_freedreno.so", 0o644),
        }
        if all((mesa_out / k).is_file() for k in mesa_map):
            for name, (dst, mode) in mesa_map.items():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(mesa_out / name, dst)
                os.chmod(dst, mode)
            print("Installed rebuilt Mesa 26.2.4 Freedreno GLES/EGL libraries from out/mesa/")

    # 3b2. Patch vendor.qti.hardware.display.allocator-service QuestAllocator::supports():
    # Allow RGBA_8888 + VIDEO_ENCODER (0x10000) combined with GPU_RENDER_TARGET|GPU_TEXTURE|CPU_READ (0x10303)
    # for Android VirtualDisplay screen recording (instead of rejecting anything other than 0x10033).
    alloc_bin = root / "etc/sq2-qti-system/root/bin/hw/vendor.qti.hardware.display.allocator-service"
    assert alloc_bin.is_file(), f"Missing {alloc_bin}"
    alloc_bytes = alloc_bin.read_bytes()
    old_alloc = bytes.fromhex("130180363f050071e8031f2a21ffff546a0680522a00a0727f020aeba1feff54")
    new_alloc = bytes.fromhex("130180363f050071e8031f2a21ffff546a0680522a00a0727f020aeb1f2003d5")
    assert alloc_bytes.count(old_alloc) == 1, f"Unexpected QuestAllocator::supports VIDEO_ENCODER check count: {alloc_bytes.count(old_alloc)}"
    alloc_bin.write_bytes(alloc_bytes.replace(old_alloc, new_alloc, 1))
    os.chmod(alloc_bin, 0o755)
    print("Patched vendor.qti.hardware.display.allocator-service: allow RGBA_8888 + VIDEO_ENCODER + GPU (0x10303) for screen recording")

    # 3b3. Pre-populate etc/sq2-hidl/media_codecs_quest2_omx.xml with all 5 verified
    # Book S Venus hardware decoders (avc, hevc, mpeg2, vp8, vp9) so MediaCodecListGenerator
    # never races with --print-capabilities-xml and caches only the 1-codec avc stub.
    omx_xml = root / "etc/sq2-hidl/media_codecs_quest2_omx.xml"
    if omx_xml.is_file():
        omx_xml.write_text(
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<MediaCodecs><Decoders>\n'
            ' <MediaCodec name="OMX.qcom.video.decoder.avc" type="video/avc" rank="256">\n'
            '  <Quirk name="requires-allocate-on-input-ports" />\n'
            '  <Quirk name="requires-allocate-on-output-ports" />\n'
            '  <Limit name="size" min="96x96" max="8192x8192" />\n'
            '  <Limit name="alignment" value="2x2" />\n'
            '  <Limit name="block-size" value="16x16" />\n'
            '  <Limit name="block-count" range="1-138240" />\n'
            '  <Limit name="blocks-per-second" range="1-3888000" />\n'
            '  <Limit name="frame-rate" range="1-480" />\n'
            '  <Limit name="bitrate" range="1-220000000" />\n'
            '  <Limit name="concurrent-instances" max="16" />\n'
            ' </MediaCodec>\n'
            ' <MediaCodec name="OMX.qcom.video.decoder.hevc" type="video/hevc" rank="256">\n'
            '  <Quirk name="requires-allocate-on-input-ports" />\n'
            '  <Quirk name="requires-allocate-on-output-ports" />\n'
            '  <Limit name="size" min="96x96" max="8192x8192" />\n'
            '  <Limit name="alignment" value="2x2" />\n'
            '  <Limit name="block-size" value="16x16" />\n'
            '  <Limit name="block-count" range="1-138240" />\n'
            '  <Limit name="blocks-per-second" range="1-3888000" />\n'
            '  <Limit name="frame-rate" range="1-480" />\n'
            '  <Limit name="bitrate" range="1-220000000" />\n'
            '  <Limit name="concurrent-instances" max="16" />\n'
            ' </MediaCodec>\n'
            ' <MediaCodec name="OMX.qcom.video.decoder.mpeg2" type="video/mpeg2" rank="256">\n'
            '  <Quirk name="requires-allocate-on-input-ports" />\n'
            '  <Quirk name="requires-allocate-on-output-ports" />\n'
            '  <Limit name="size" min="96x96" max="1920x1920" />\n'
            '  <Limit name="alignment" value="2x2" />\n'
            '  <Limit name="block-size" value="16x16" />\n'
            '  <Limit name="block-count" range="1-8160" />\n'
            '  <Limit name="blocks-per-second" range="1-244800" />\n'
            '  <Limit name="frame-rate" range="1-30" />\n'
            '  <Limit name="bitrate" range="1-40000000" />\n'
            '  <Limit name="concurrent-instances" max="16" />\n'
            ' </MediaCodec>\n'
            ' <MediaCodec name="OMX.qcom.video.decoder.vp8" type="video/x-vnd.on2.vp8" rank="256">\n'
            '  <Quirk name="requires-allocate-on-input-ports" />\n'
            '  <Quirk name="requires-allocate-on-output-ports" />\n'
            '  <Limit name="size" min="96x96" max="4096x4096" />\n'
            '  <Limit name="alignment" value="2x2" />\n'
            '  <Limit name="block-size" value="16x16" />\n'
            '  <Limit name="block-count" range="1-36864" />\n'
            '  <Limit name="blocks-per-second" range="1-1036800" />\n'
            '  <Limit name="frame-rate" range="1-240" />\n'
            '  <Limit name="bitrate" range="1-100000000" />\n'
            '  <Limit name="concurrent-instances" max="16" />\n'
            ' </MediaCodec>\n'
            ' <MediaCodec name="OMX.qcom.video.decoder.vp9" type="video/x-vnd.on2.vp9" rank="256">\n'
            '  <Quirk name="requires-allocate-on-input-ports" />\n'
            '  <Quirk name="requires-allocate-on-output-ports" />\n'
            '  <Limit name="size" min="96x96" max="8192x8192" />\n'
            '  <Limit name="alignment" value="2x2" />\n'
            '  <Limit name="block-size" value="16x16" />\n'
            '  <Limit name="block-count" range="1-138240" />\n'
            '  <Limit name="blocks-per-second" range="1-3888000" />\n'
            '  <Limit name="frame-rate" range="1-480" />\n'
            '  <Limit name="bitrate" range="1-220000000" />\n'
            '  <Limit name="concurrent-instances" max="16" />\n'
            ' </MediaCodec>\n'
            '</Decoders></MediaCodecs>\n'
        )
        print("Pre-populated etc/sq2-hidl/media_codecs_quest2_omx.xml with all 5 Venus decoders (avc/hevc/mpeg2/vp8/vp9)")

    # 3c. Patch bin/apply-device-info for Xiaomi Book S 12.4 landscape default + branding
    dev_info = root / "bin/apply-device-info"
    if dev_info.is_file():
        di = dev_info.read_text()
        di = di.replace("=Surface Pro X", "=Xiaomi Book S 12.4")
        di = di.replace("ro.product.product.model=Surface Pro X", "ro.product.product.model=Xiaomi Book S 12.4")
        di = di.replace("=Microsoft", "=Xiaomi")
        di = di.replace("ro.soc.model=Microsoft SQ2", "ro.soc.model=Snapdragon 8cx Gen 2")
        di = di.replace("Microsoft Surface Pro X (poipu) / Microsoft SQ2", "Xiaomi Book S 12.4 (a51) / Snapdragon 8cx Gen 2")
        density_line = "        printf '\\n# Default UI density; per-user display settings can override it.\\nro.sf.lcd_density=%s\\n' \"$density\" >> \"$target\""
        assert density_line in di, "missing lcd_density anchor in apply-device-info"
        di = di.replace(
            density_line,
            density_line
            + "\n        printf '\\n# Book S 12.4 panel is physically 1600x2560 portrait; default to landscape.\\nro.surface_flinger.primary_display_orientation=ORIENTATION_90\\n' >> \"$target\""
            + "\n        printf '\\n# Book S 12.4 primary USB-C controller (usb_prim @ 0xa600000) for wired ADB/MTP.\\nsys.usb.controller=a600000.usb\\nsys.usb.configfs=1\\n' >> \"$target\""
            + "\n        printf '\\n# Pure-RAM 100%% zstd ZRAM managed at boot; disable mmd disk writeback (loop50).\\nmmd.zram.enabled=false\\nmmd.zram.writeback.enabled=false\\n' >> \"$target\"",
        )
        dev_info.write_text(di)
        os.chmod(dev_info, 0o755)
        print("Patched bin/apply-device-info: Xiaomi Book S 12.4 + ORIENTATION_90 landscape")

    # 3d. Install Himax HIMX1234 (4858:121a) IDC so touch axes align with ORIENTATION_90 landscape
    qti_root = root / "etc/sq2-qti-system/root"
    qti_list = root / "etc/sq2-qti-system/INSTALL_FILES"
    if qti_root.is_dir() and qti_list.is_file():
        idc_rel = "usr/idc/Vendor_4858_Product_121a.idc"
        idc_dst = qti_root / idc_rel
        idc_dst.parent.mkdir(parents=True, exist_ok=True)
        idc_dst.write_text(
            "# Xiaomi Book S 12.4 (a51) Himax HIMX1234 I2C-HID touchscreen\n"
            "# Physical panel is 1600x2560 portrait; display installOrientation=ROTATION_90.\n"
            "device.internal = 1\n"
            "touch.deviceType = touchScreen\n"
            "touch.orientationAware = 1\n"
            "touch.orientation = ORIENTATION_90\n"
        )
        os.chmod(idc_dst, 0o644)
        files_txt = qti_list.read_text()
        if idc_rel not in files_txt.splitlines():
            qti_list.write_text(files_txt.rstrip("\n") + "\n" + idc_rel + "\n")
        print(f"Installed {idc_rel} into vendor overlay")

    # 3e. Adapt audio-speaker-route (with 3.5mm HPHL/HPHR support) and audio-microphone-route for Book S 12.4
    for audio_bin in ("bin/audio-speaker-route", "bin/audio-microphone-route"):
        ap = root / audio_bin
        if ap.is_file():
            txt = ap.read_text()
            if "Surface-Pro-X" in txt:
                txt = txt.replace("Surface-Pro-X", "Xiaomi Book 12.4")
            if audio_bin == "bin/audio-speaker-route":
                txt = """#!/bin/busybox sh
# Xiaomi Book S 12.4 (a51): WCD9340 -> WSA881x speakers OR 3.5mm HPHL/HPHR headphone jack.
# Note: Never tear down WSA881x DAC/BOOST/COMP or RX INT7_1/8_1 mid-stream (causes SLIMbus
# RX port 0 overflow and breaks WSA881x re-enable). Mute speakers cleanly via RX7/RX8 Digital
# Volume 0 instead, and keep COMP1/COMP2 off so HPHL/HPHR uses register gain directly.
set -eu
export PATH=/bin:/sbin
grep -q 'Xiaomi Book 12.4' /proc/asound/cards
mix() {
    if ! tinymix -D 0 set "$@" 2>/dev/null; then
        echo "a51-audio-route: tinymix failed: $*" > /dev/kmsg 2>/dev/null || true
    fi
}
case "${1:-enable}" in
enable)
    mix 'RX1 Digital Volume' 0
    mix 'RX2 Digital Volume' 0
    mix 'COMP1 Switch' 0
    mix 'COMP2 Switch' 0
    mix 'RX INT1_1 INTERP' ZERO
    mix 'RX INT2_1 INTERP' ZERO
    mix 'RX INT1_1 MIX1 INP0' ZERO
    mix 'RX INT2_1 MIX1 INP0' ZERO
    mix 'SLIMBUS_0_RX Audio Mixer MultiMedia1' 1
    mix 'SLIM RX0 MUX' AIF1_PB
    mix 'SLIM RX1 MUX' AIF1_PB
    mix 'RX INT7_1 MIX1 INP0' RX0
    mix 'RX INT8_1 MIX1 INP0' RX1
    mix 'RX INT7_1 INTERP' 'RX INT7_1 MIX1'
    mix 'RX INT8_1 INTERP' 'RX INT8_1 MIX1'
    for side in SpkrLeft SpkrRight; do
        mix "$side VISENSE Switch" 0
        mix "$side COMP Switch" 1
        mix "$side BOOST Switch" 1
        mix "$side DAC Switch" 1
    done
    mix 'RX7 Digital Volume' 84
    mix 'RX8 Digital Volume' 84
    ;;
headphone)
    mix 'RX7 Digital Volume' 0
    mix 'RX8 Digital Volume' 0
    mix 'COMP1 Switch' 0
    mix 'COMP2 Switch' 0
    mix 'HPHL Volume' 20
    mix 'HPHR Volume' 20
    mix 'RX1 Digital Volume' 84
    mix 'RX2 Digital Volume' 84
    mix 'SLIMBUS_0_RX Audio Mixer MultiMedia1' 1
    mix 'SLIM RX0 MUX' AIF1_PB
    mix 'SLIM RX1 MUX' AIF1_PB
    mix 'RX INT1 DEM MUX' CLSH_DSM_OUT
    mix 'RX INT2 DEM MUX' CLSH_DSM_OUT
    mix 'RX INT1_1 MIX1 INP0' RX0
    mix 'RX INT2_1 MIX1 INP0' RX1
    mix 'RX INT1_1 INTERP' 'RX INT1_1 MIX1'
    mix 'RX INT2_1 INTERP' 'RX INT2_1 MIX1'
    ;;
disable)
    mix 'RX1 Digital Volume' 0
    mix 'RX2 Digital Volume' 0
    mix 'COMP1 Switch' 0
    mix 'COMP2 Switch' 0
    mix 'RX INT1_1 INTERP' ZERO
    mix 'RX INT2_1 INTERP' ZERO
    mix 'RX INT1_1 MIX1 INP0' ZERO
    mix 'RX INT2_1 MIX1 INP0' ZERO
    mix 'RX7 Digital Volume' 0
    mix 'RX8 Digital Volume' 0
    for side in SpkrLeft SpkrRight; do
        mix "$side DAC Switch" 0
        mix "$side BOOST Switch" 0
        mix "$side COMP Switch" 0
    done
    mix 'SLIMBUS_0_RX Audio Mixer MultiMedia1' 0
    ;;
*) exit 2;;
esac
"""
            elif audio_bin == "bin/audio-microphone-route":
                # Keep both SLIM TX0 and SLIM TX1 enabled so Android's 2-channel AudioIn_1E
                # stays clock-locked at 48 kHz (rate=1.00001), and feed the louder DMIC1
                # into both DEC0 and DEC1 at +4 dB (88).
                txt = """#!/bin/busybox sh
# Xiaomi Book S 12.4 (a51): WCD9340 DMIC1 -> DEC0/1 -> SLIM TX0/1 -> MultiMedia2 (card0/dev1).
set -eu
export PATH=/bin:/sbin
grep -q 'Xiaomi Book 12.4' /proc/asound/cards
mix() { tinymix -D 0 set "$@"; }
case "${1:-enable}" in
enable)
    mix 'MultiMedia2 Mixer SLIMBUS_0_TX' 1
    mix 'AIF1_CAP Mixer SLIM TX0' 1
    mix 'AIF1_CAP Mixer SLIM TX1' 1
    mix 'CDC_IF TX0 MUX' DEC0
    mix 'CDC_IF TX1 MUX' DEC1
    mix 'ADC MUX0' DMIC
    mix 'ADC MUX1' DMIC
    mix 'DMIC MUX0' DMIC1
    mix 'DMIC MUX1' DMIC1
    mix 'DEC0 Volume' 112
    mix 'DEC1 Volume' 112
    ;;
disable)
    mix 'DMIC MUX0' ZERO
    mix 'DMIC MUX1' ZERO
    mix 'CDC_IF TX0 MUX' ZERO
    mix 'CDC_IF TX1 MUX' ZERO
    mix 'AIF1_CAP Mixer SLIM TX0' 0
    mix 'AIF1_CAP Mixer SLIM TX1' 0
    mix 'MultiMedia2 Mixer SLIMBUS_0_TX' 0
    ;;
*) exit 2;;
esac
"""
            ap.write_text(txt)
            os.chmod(ap, 0o755)
            print(f"Patched {audio_bin}: Xiaomi Book 12.4")

    # 3e1. Install 3.5mm Headset Jack watcher + lid/keyboard-backlight watcher + add TF card (sdhc_2) to vold storage.fstab
    jack_bin = WORK / "out/audio/a51-jack-watch"
    if jack_bin.is_file():
        shutil.copy2(jack_bin, root / "bin/a51-jack-watch")
        os.chmod(root / "bin/a51-jack-watch", 0o755)
        print("Installed bin/a51-jack-watch (3.5mm headset jack auto-router)")

    lid_kbd_bin = WORK / "out/power/a51-lid-kbd-watch"
    if lid_kbd_bin.is_file():
        shutil.copy2(lid_kbd_bin, root / "bin/a51-lid-kbd-watch")
        os.chmod(root / "bin/a51-lid-kbd-watch", 0o755)
        print("Installed bin/a51-lid-kbd-watch (zero-polling SW_LID + kbd backlight + Type-C OTG daemon)")

    sfstab = root / "etc/sq2-usb/storage.fstab"
    if sfstab.is_file():
        stxt = sfstab.read_text()
        sd_line = "/devices/platform/soc@0/8804000.mmc/mmc_host* auto auto defaults voldmanaged=sdcard1:auto"
        if sd_line not in stxt:
            sfstab.write_text(stxt.rstrip("\n") + "\n" + sd_line + "\n")
            print("Patched etc/sq2-usb/storage.fstab: added Book S microSD (sdhc_2 / 8804000.mmc) voldmanaged=sdcard1:auto")

    # 3e2. Patch etc/sq2-audio/audio-hal so StreamPrimary capture also uses synchronous
    # StreamAlsa::start/transfer (proxy_read_with_retries) instead of StreamAlsaMonoPipe,
    # eliminating periodic 4096-frame (85 ms) silence insertions every ~680 ms.
    audio_hal = root / "etc/sq2-audio/audio-hal"
    if audio_hal.is_file():
        ah = audio_hal.read_bytes()
        # 0xd1a7c..0xd1a88: mov x0,x19; ldrb w8,[x19,#0x84]; cbz w8,+0x70 -> b +0x70
        old_start = bytes.fromhex("e00313aa6812423988030034060b0094")
        new_start = bytes.fromhex("e00313aa681242391c000014060b0094")
        # 0xd1bc8..0xd1bd8: mov x0,x19; mov x3,x20; ldrb w8,[x19,#0x84]; cbz w8,+0x330 -> b +0x330
        old_xfer = bytes.fromhex("e00313aae30314aa6812423988190034")
        new_xfer = bytes.fromhex("e00313aae30314aa68124239cc000014")
        assert ah.count(old_start) == 1, f"Unexpected audio-hal start match count: {ah.count(old_start)}"
        assert ah.count(old_xfer) == 1, f"Unexpected audio-hal transfer match count: {ah.count(old_xfer)}"
        ah = ah.replace(old_start, new_start, 1).replace(old_xfer, new_xfer, 1)
        audio_hal.write_bytes(ah)
        os.chmod(audio_hal, 0o755)
        print("Patched etc/sq2-audio/audio-hal: synchronous ALSA capture (bypass MonoPipe)")

    # 3f. Adapt spx-sensors-boot and spx-sensors-stage for Book S SLPI + built-in QCOM_FASTRPC
    #     and install Book S SLPI STK3A5X -> virtual spx-tcs3430 IIO ALS bridge for Auto-Brightness.
    als_out = WORK / "out/als"
    als_ko = als_out / "a51_als_bridge.ko"
    als_bin = als_out / "a51-als-feeder"
    if als_ko.is_file():
        als_ko_dst = root / "etc/spx-sensors/modules/a51_als_bridge.ko"
        als_ko_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(als_ko, als_ko_dst)
        print("Installed etc/spx-sensors/modules/a51_als_bridge.ko")
    if als_bin.is_file():
        als_bin_dst = root / "bin/a51-als-feeder"
        shutil.copy2(als_bin, als_bin_dst)
        os.chmod(als_bin_dst, 0o755)
        print("Installed bin/a51-als-feeder")

    stylus_ko = WORK / "out/stylus/ra9530-charger.ko"
    if stylus_ko.is_file():
        stylus_ko_dst = root / "etc/spx-sensors/modules/ra9530-charger.ko"
        stylus_ko_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(stylus_ko, stylus_ko_dst)
        print("Installed etc/spx-sensors/modules/ra9530-charger.ko")

    sb = root / "bin/spx-sensors-boot"
    if sb.is_file():
        sb.write_text(
            "#!/bin/busybox sh\n"
            "set -eu\n"
            "export PATH=/bin:/sbin\n"
            "case \" $(cat /proc/cmdline) \" in *' spx.sensors=0 '*|*' sq2.rescue=1 '*) exit 0;; esac\n"
            "grep -q 'xiaomi,book-12.4' /sys/firmware/devicetree/base/compatible || exit 0\n"
            "for m in i2c-qcom-geni industrialio qcom_common qcom_q6v5 mdt_loader qcom_pil_info qcom_q6v5_pas; do\n"
            "    modprobe \"$m\" 2>/dev/null || true\n"
            "done\n"
            "if [ -f /etc/spx-sensors/modules/a51_als_bridge.ko ]; then\n"
            "    insmod /etc/spx-sensors/modules/a51_als_bridge.ko 2>/dev/null || true\n"
            "fi\n"
            "if [ -f /etc/spx-sensors/modules/ra9530-charger.ko ]; then\n"
            "    insmod /etc/spx-sensors/modules/ra9530-charger.ko 2>/dev/null || true\n"
            "fi\n"
            "if [ -x /bin/a51-als-feeder ]; then\n"
            "    /bin/a51-als-feeder > /logs/a51-als-feeder.txt 2>&1 &\n"
            "fi\n"
            "echo A51_SENSORS_BOOT_OK\n"
        )
        os.chmod(sb, 0o755)
        print("Patched bin/spx-sensors-boot for Book S SLPI + QCOM_FASTRPC + ALS bridge")
    lid_overlay = WORK / "out/power/a51-lid-overlay.apk"
    if lid_overlay.is_file():
        lid_overlay_dst = root / "etc/spx-sensors/userspace/a51-lid-overlay.apk"
        lid_overlay_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(lid_overlay, lid_overlay_dst)
        print("Installed etc/spx-sensors/userspace/a51-lid-overlay.apk (config_lidControlsSleep=true)")

    ss = root / "bin/spx-sensors-stage"
    if ss.is_file():
        sst = ss.read_text().replace("microsoft,surface-pro-x", "xiaomi,book-12.4")
        sst = sst.replace('    ln -s /sys/devices/soc0 "$source/rpc-root/socinfo"\n', "")
        ovl_anchor = 'chmod 644 "$vendor/overlay/spx-sensors-overlay.apk"'
        if lid_overlay.is_file() and ovl_anchor in sst and "a51-lid-overlay.apk" not in sst:
            sst = sst.replace(
                ovl_anchor,
                ovl_anchor
                + '\nif [ -f "$source/userspace/a51-lid-overlay.apk" ]; then\n'
                + '    cp "$source/userspace/a51-lid-overlay.apk" "$vendor/overlay/a51-lid-overlay.apk"\n'
                + '    chmod 644 "$vendor/overlay/a51-lid-overlay.apk"\n'
                + 'fi',
                1,
            )
        ss.write_text(sst)
        os.chmod(ss, 0o755)
        print("Patched bin/spx-sensors-stage for Book S (with real socinfo dir + a51-lid-overlay.apk)")

    # 3g. Adapt bin/video-decoder-lab-start for Book S EL2 + native venus-sq2 DT node
    vds = root / "bin/video-decoder-lab-start"
    if vds.is_file():
        vt = vds.read_text()
        vt = vt.replace('test "$(uname -r)" = 6.18.60-sq2-android1', f'test "$(uname -r)" = {krel}')
        vt = vt.replace(
            'modprobe sq2_hfi_overlay allow=1\nmodprobe sq2_fw_overlay allow=1',
            'if [ ! -d /sys/firmware/devicetree/base/soc@0/venus-sq2@aa00000 ]; then\n'
            '    modprobe sq2_hfi_overlay allow=1\n'
            '    modprobe sq2_fw_overlay allow=1\n'
            'fi',
        )
        vt = vt.replace(
            'modprobe venus-dec\n',
            'modprobe venus-dec\nmodprobe venus-enc || true\n',
        )
        vds.write_text(vt)
        os.chmod(vds, 0o755)
        subprocess.run(["sh", "-n", str(vds)], check=True)
        print(f"Patched bin/video-decoder-lab-start for Book S EL2 ({krel})")

    # 3g1. Stage Codec2 AIDL hardware video encoder (sq2-c2-enc-service) if built
    c2_enc_bin = WORK / "out/venus/sq2-c2-enc-service"
    if c2_enc_bin.is_file():
        import xml.etree.ElementTree as _ET

        def _rewrite_sha256sums(sums_path: Path, updates: dict[str, bytes]) -> None:
            if not sums_path.is_file():
                return
            lines = []
            seen = set()
            for line in sums_path.read_text().splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[1] in updates:
                    lines.append(f"{hashlib.sha256(updates[parts[1]]).hexdigest()}  {parts[1]}")
                    seen.add(parts[1])
                elif line.strip():
                    lines.append(line)
            for name in sorted(updates):
                if name not in seen:
                    lines.append(f"{hashlib.sha256(updates[name]).hexdigest()}  {name}")
            sums_path.write_text("\n".join(lines) + "\n")

        venus_enc_ko = WORK / "out/venus/venus-enc.ko"
        vid_nat_dir = root / "etc/sq2-video-native"
        if venus_enc_ko.is_file() and vid_nat_dir.is_dir():
            shutil.copy2(venus_enc_ko, vid_nat_dir / "venus-enc.ko")
            _rewrite_sha256sums(vid_nat_dir / "SHA256SUMS", {"venus-enc.ko": venus_enc_ko.read_bytes()})

        c2_enc_dir = root / "etc/sq2-c2-enc"
        c2_enc_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(c2_enc_bin, c2_enc_dir / "sq2-c2-enc-service")
        os.chmod(c2_enc_dir / "sq2-c2-enc-service", 0o755)
        default_c2_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<MediaCodecs>\n"
            "    <Encoders>\n"
            '        <MediaCodec name="c2.sq2.avc.encoder" type="video/avc" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="frame-rate" range="1-120" />\n'
            '            <Limit name="bitrate" range="32000-160000000" />\n'
            '            <Limit name="concurrent-instances" max="16" />\n'
            '            <Feature name="bitrate-modes" value="CBR" />\n'
            "        </MediaCodec>\n"
            '        <MediaCodec name="c2.sq2.hevc.encoder" type="video/hevc" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="frame-rate" range="1-120" />\n'
            '            <Limit name="bitrate" range="32000-160000000" />\n'
            '            <Limit name="concurrent-instances" max="16" />\n'
            '            <Feature name="bitrate-modes" value="CBR" />\n'
            "        </MediaCodec>\n"
            '        <MediaCodec name="c2.sq2.vp8.encoder" type="video/x-vnd.on2.vp8" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="frame-rate" range="1-120" />\n'
            '            <Limit name="bitrate" range="32000-100000000" />\n'
            '            <Limit name="concurrent-instances" max="16" />\n'
            '            <Feature name="bitrate-modes" value="CBR" />\n'
            "        </MediaCodec>\n"
            "    </Encoders>\n"
            "    <Decoders>\n"
            '        <MediaCodec name="c2.sq2.avc.decoder" type="video/avc" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="block-count" range="1-65536" />\n'
            '            <Limit name="blocks-per-second" range="1-1944000" />\n'
            '            <Limit name="frame-rate" range="1-240" />\n'
            '            <Limit name="bitrate" range="1-220000000" />\n'
            '            <Limit name="concurrent-instances" max="8" />\n'
            '            <Feature name="adaptive-playback" />\n'
            "        </MediaCodec>\n"
            '        <MediaCodec name="c2.sq2.hevc.decoder" type="video/hevc" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="block-count" range="1-65536" />\n'
            '            <Limit name="blocks-per-second" range="1-1944000" />\n'
            '            <Limit name="frame-rate" range="1-240" />\n'
            '            <Limit name="bitrate" range="1-160000000" />\n'
            '            <Limit name="concurrent-instances" max="8" />\n'
            '            <Feature name="adaptive-playback" />\n'
            "        </MediaCodec>\n"
            '        <MediaCodec name="c2.sq2.vp8.decoder" type="video/x-vnd.on2.vp8" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="block-count" range="1-65536" />\n'
            '            <Limit name="blocks-per-second" range="1-1944000" />\n'
            '            <Limit name="frame-rate" range="1-120" />\n'
            '            <Limit name="bitrate" range="1-100000000" />\n'
            '            <Limit name="concurrent-instances" max="8" />\n'
            '            <Feature name="adaptive-playback" />\n'
            "        </MediaCodec>\n"
            '        <MediaCodec name="c2.sq2.vp9.decoder" type="video/x-vnd.on2.vp9" rank="100">\n'
            '            <Limit name="size" min="96x96" max="4096x4096" />\n'
            '            <Limit name="alignment" value="2x2" />\n'
            '            <Limit name="block-size" value="16x16" />\n'
            '            <Limit name="block-count" range="1-65536" />\n'
            '            <Limit name="blocks-per-second" range="1-1944000" />\n'
            '            <Limit name="frame-rate" range="1-120" />\n'
            '            <Limit name="bitrate" range="1-100000000" />\n'
            '            <Limit name="concurrent-instances" max="8" />\n'
            '            <Feature name="adaptive-playback" />\n'
            "        </MediaCodec>\n"
            "    </Decoders>\n"
            "</MediaCodecs>\n"
        )
        (c2_enc_dir / "media_codecs_sq2_c2_enc.xml").write_text(default_c2_xml)
        os.chmod(c2_enc_dir / "media_codecs_sq2_c2_enc.xml", 0o644)

        hamoa_xml = root / "etc/sq2-hidl/media_codecs_hamoa.xml"
        if hamoa_xml.is_file():
            xml_root = _ET.fromstring(hamoa_xml.read_bytes())
            if not any(n.get("href") == "media_codecs_sq2_c2_enc.xml" for n in xml_root.findall("./Include")):
                _ET.SubElement(xml_root, "Include", href="media_codecs_sq2_c2_enc.xml")
            hamoa_bytes = _ET.tostring(xml_root, encoding="utf-8", xml_declaration=True)
            hamoa_xml.write_bytes(hamoa_bytes)
            _rewrite_sha256sums(root / "etc/sq2-hidl/SHA256SUMS", {"media_codecs_hamoa.xml": hamoa_bytes})

        # Android's Codec2InfoBuilder filters out non-AVC vendor C2 codecs (HEVC/VP8)
        # when debug.stagefright.ccodec=1; set =4 so all c2.sq2.* encoders are exposed.
        # Also keep Bluetooth ACL connections alive and HID wakeup enabled on screen-off
        # (from googlebook-nabu v1.0.8; desktop AdapterSuspend disconnects audio/HID by default).
        gb_prop = root / "etc/googlebook-security/build.prop"
        if gb_prop.is_file():
            ptxt = gb_prop.read_text()
            if "debug.stagefright.ccodec=1" in ptxt:
                ptxt = ptxt.replace("debug.stagefright.ccodec=1", "debug.stagefright.ccodec=4")
                print("Patched etc/googlebook-security/build.prop: debug.stagefright.ccodec=1 -> 4 (enable HEVC/VP8 C2 encoders)")
            bt_lines = [
                "bluetooth.power.suspend.disconnect_acl.enabled=false",
                "bluetooth.power.suspend.hid_wake_up.enabled=true",
            ]
            bt_added = [ln for ln in bt_lines if ln.split("=")[0] + "=" not in ptxt]
            if bt_added:
                ptxt = ptxt.rstrip("\n") + "\n" + "\n".join(bt_added) + "\n"
                print("Patched etc/googlebook-security/build.prop: keep Bluetooth ACL alive & HID wakeup on suspend")
            # Lower touch-to-photon latency on the 60 Hz rotated panel:
            # tighten SurfaceFlinger App/SF work durations, disable GL backpressure stall,
            # and bypass Android's 5 ms touch resampling buffer.
            if "debug.sf.enable_gl_backpressure=1" in ptxt:
                ptxt = ptxt.replace("debug.sf.enable_gl_backpressure=1", "debug.sf.enable_gl_backpressure=0")
            sf_lines = [
                "debug.sf.use_phase_offsets_as_durations=1",
                "debug.sf.late.sf.duration=8000000",
                "debug.sf.late.app.duration=12000000",
                "debug.sf.early.sf.duration=16600000",
                "debug.sf.early.app.duration=16600000",
                "debug.sf.earlyGl.sf.duration=16600000",
                "debug.sf.earlyGl.app.duration=16600000",
                "ro.input.resampling=0",
            ]
            sf_added = [ln for ln in sf_lines if ln.split("=")[0] + "=" not in ptxt]
            if sf_added:
                ptxt = ptxt.rstrip("\n") + "\n" + "\n".join(sf_added) + "\n"
                print("Patched etc/googlebook-security/build.prop: low-latency 60 Hz SF phase durations & ro.input.resampling=0")
            gb_prop.write_text(ptxt)

        # SPX service hygiene already disables udsattestation, timberslide, and suspend_diagnostics;
        # also disable touchpad-inhibitor because a51-lid-kbd-watch handles SW_LID directly.
        hygiene = root / "bin/spx-service-hygiene-stage"
        if hygiene.is_file():
            hyt = hygiene.read_text()
            old_ti = (
                "if ! has_lid_switch; then\n"
                "    disable_service_rc vendor/etc/init/touchpad-inhibitor-service.rc no_lid_switch\n"
                "fi"
            )
            new_ti = "disable_service_rc vendor/etc/init/touchpad-inhibitor-service.rc a51_lid_kbd_watch"
            if old_ti in hyt:
                hygiene.write_text(hyt.replace(old_ti, new_ti, 1))
                os.chmod(hygiene, 0o755)
                subprocess.run(["sh", "-n", str(hygiene)], check=True)
                print("Patched bin/spx-service-hygiene-stage: disable touchpad-inhibitor (handled by a51-lid-kbd-watch)")

        # Stop Surface-only background crash-loops & vermagic-mismatched module waits on Book S:
        # 1) spx-speaker-dynamics spawns an ART app_process (org.surface.audio.DefaultDynamics)
        #    and crash-loops ~19 times during boot on Book S.
        spk_dyn_rc = root / "etc/googlebook-security/etc/init/spx-speaker-dynamics.rc"
        if spk_dyn_rc.is_file():
            sdt = spk_dyn_rc.read_text()
            if "restart vendor.spx-speaker-dynamics" in sdt:
                sdt = sdt.replace(
                    "on property:sys.boot_completed=1 && property:init.svc.audioserver=running\n    restart vendor.spx-speaker-dynamics",
                    "# Disabled on Xiaomi Book S 12.4 (Surface-only DefaultDynamics crash-loops)",
                )
                spk_dyn_rc.write_text(sdt)
                print("Patched spx-speaker-dynamics.rc: disabled Surface-only crash-loop")

        # 2) resource-monitor-start sleeps up to 10s waiting for Surface's BAT1 and tries to
        #    insmod the sq2-vermagic sq2_battery_compat.ko. Keep thermal-info.json bind mount.
        rm_start = root / "bin/resource-monitor-start"
        if rm_start.is_file():
            rmt = rm_start.read_text()
            old_rm = (
                "for n in $(seq 1 10); do\n"
                "    [ ! -f /sys/class/power_supply/BAT1/energy_full_design ] || break\n"
                "    sleep 1\n"
                "done\n"
                "if [ ! -d /sys/module/sq2_battery_compat ]; then\n"
                "    insmod /etc/sq2-monitor/sq2_battery_compat.ko\n"
                "fi\n"
                "test -f /sys/class/power_supply/BAT1/charge_now\n"
                "test -f /sys/class/power_supply/BAT1/state_of_health"
            )
            if old_rm in rmt:
                rm_start.write_text(rmt.replace(old_rm, "# Book S uses qcom-battmgr-bat (no Surface BAT1 / sq2_battery_compat.ko)", 1))
                os.chmod(rm_start, 0o755)
                subprocess.run(["sh", "-n", str(rm_start)], check=True)
                print("Patched bin/resource-monitor-start: skip 10s Surface BAT1 wait & sq2_battery_compat.ko")

        # 3) power-input-boot spawns Surface's 0.5s touch-resume-watch (for eDP/iptsd) and
        #    tries to insmod sq2-vermagic /etc/sq2-power/*.ko (always failed and exited early
        #    on Book S; Book S has built-in/a51 gpio_keys & pm8941-pwrkey and uses
        #    i2c-hid-of + a51-lid-kbd-watch instead of iptsd/cover-input-watch).
        pi_boot = root / "bin/power-input-boot"
        if pi_boot.is_file():
            pit = pi_boot.read_text()
            old_trw = (
                "if [ -x /bin/touch-resume-watch ]; then\n"
                "    /bin/touch-resume-watch > /logs/touch-resume.txt 2>&1 &\n"
                "fi\n"
            )
            if old_trw in pit:
                pit = pit.replace(old_trw, "", 1)
            old_pi = (
                "for module in surface_aggregator_tabletsw gpio_keys pm8941-pwrkey; do\n"
                '    insmod "/etc/sq2-power/$module.ko"\n'
                "done"
            )
            if old_pi in pit:
                pit = pit.replace(old_pi, "exit 0 # Book S uses a51 kernel keys & a51-lid-kbd-watch", 1)
            pi_boot.write_text(pit)
            os.chmod(pi_boot, 0o755)
            subprocess.run(["sh", "-n", str(pi_boot)], check=True)
            print("Patched bin/power-input-boot: disable idle touch-resume-watch & sq2-vermagic /etc/sq2-power/*.ko")

        hidl_stage = root / "bin/quest2-hidl-stage"
        if hidl_stage.is_file():
            hst = hidl_stage.read_text()
            if "/etc/sq2-c2-enc/sq2-c2-enc-service" not in hst:
                c2_anchor = "echo QUEST2_HIDL_STAGED"
                assert hst.count(c2_anchor) == 1, "Unexpected quest2-hidl-stage anchor"
                c2_stage_block = (
                    "cp /etc/sq2-c2-enc/sq2-c2-enc-service /newroot/vendor/bin/hw/vendor.qti.media.c2@1.0-service\n"
                    "chmod 755 /newroot/vendor/bin/hw/vendor.qti.media.c2@1.0-service\n"
                    "cp /etc/sq2-c2-enc/media_codecs_sq2_c2_enc.xml /newroot/vendor/etc/media_codecs_sq2_c2_enc.xml\n"
                    "cat > /newroot/vendor/etc/init/sq2-c2-enc-labels.rc <<'RC'\n"
                    "on post-fs\n"
                    "    restorecon /vendor/bin/hw/vendor.qti.media.c2@1.0-service\n"
                    "    restorecon /vendor/bin/hw/vendor.qti.hardware.display.allocator-service\n"
                    "    restorecon /vendor/etc/media_codecs_sq2_c2_enc.xml\n"
                    "RC\n"
                    "echo QUEST2_HIDL_STAGED"
                )
                hst = hst.replace(c2_anchor, c2_stage_block, 1)
                hidl_stage.write_text(hst)
                os.chmod(hidl_stage, 0o755)
                subprocess.run(["sh", "-n", str(hidl_stage)], check=True)

        vrfb = root / "bin/video-runtime-framework-boot"
        if vrfb.is_file():
            vbt = vrfb.read_text()
            if "media_codecs_sq2_c2_enc.xml.next" not in vbt:
                omx_anchor = "setprop ctl.start sq2-omx\nANDROID"
                assert vbt.count(omx_anchor) == 1, "Unexpected video-runtime-framework-boot anchor"
                enc_cmds = (
                    "/vendor/bin/hw/vendor.qti.media.c2@1.0-service --print-capabilities-xml > /vendor/etc/media_codecs_sq2_c2_enc.xml.next\n"
                    "mv /vendor/etc/media_codecs_sq2_c2_enc.xml.next /vendor/etc/media_codecs_sq2_c2_enc.xml\n"
                    "restorecon /vendor/etc/media_codecs_sq2_c2_enc.xml || true\n"
                    "echo '=== SQ2_C2_ENC_XML ==='\n"
                    "cat /vendor/etc/media_codecs_sq2_c2_enc.xml || true\n"
                    "setprop ctl.stop vendor-qti-media-c2-hal-1-0\n"
                    "for _i in 1 2 3 4 5 6 7 8 9 10; do\n"
                    '  [ "$(getprop init.svc.vendor-qti-media-c2-hal-1-0)" = stopped ] && break\n'
                    "  sleep 1\n"
                    "done\n"
                    "setprop ctl.start vendor-qti-media-c2-hal-1-0\n"
                    "setprop ctl.start sq2-omx\nANDROID"
                )
                vbt = vbt.replace(omx_anchor, enc_cmds, 1)
                restart_anchor = "timeout 5 nsenter -t 1 -m -r -- /system/bin/setprop ctl.restart media"
                if restart_anchor in vbt:
                    wait_c2 = (
                        "for n in $(seq 1 30); do\n"
                        ' [ "$(timeout 3 nsenter -t 1 -m -r -- /system/bin/getprop init.svc.vendor-qti-media-c2-hal-1-0)" = running ] || { sleep 1; continue; }\n'
                        ' timeout 3 nsenter -t 1 -m -r -- /system/bin/service check android.hardware.media.c2.IComponentStore/default 2>/dev/null | grep -vq "not found" && break\n'
                        " sleep 1\n"
                        "done\n"
                        "timeout 5 nsenter -t 1 -m -r -- /system/bin/setprop ctl.stop media.codeclist.generator || true\n"
                        "for n in $(seq 1 10); do\n"
                        ' [ "$(timeout 3 nsenter -t 1 -m -r -- /system/bin/getprop init.svc.media.codeclist.generator)" != running ] && break\n'
                        " sleep 1\n"
                        "done\n"
                        + restart_anchor
                        + "\nsleep 3\n"
                        + "if ! timeout 5 nsenter -t 1 -m -r -- /system/bin/dumpsys media.player 2>/dev/null | grep -q 'c2\\.sq2\\.avc\\.encoder'; then\n"
                        + " timeout 5 nsenter -t 1 -m -r -- /system/bin/setprop ctl.stop media.codeclist.generator || true\n"
                        + " sleep 1\n"
                        + " " + restart_anchor + "\n"
                        + " sleep 3\n"
                        + "fi\n"
                        + "echo '=== DUMPSYS_MEDIA_CODECS ==='\n"
                        + "timeout 5 nsenter -t 1 -m -r -- /system/bin/dumpsys media.player 2>/dev/null | grep -iE 'c2\\.sq2|OMX\\.qcom' || true"
                    )
                    vbt = vbt.replace(restart_anchor, wait_c2, 1)
                vrfb.write_text(vbt)
                os.chmod(vrfb, 0o755)
                subprocess.run(["sh", "-n", str(vrfb)], check=True)
        print("Installed Codec2 AIDL hardware video encoder (sq2-c2-enc-service) + XML + boot hooks")

    # 3h. Adapt bin/el2-rmtfs-start so Book S modem firmware name (qcmpss8180_nm.mbn) is accepted
    ers = root / "bin/el2-rmtfs-start"
    if ers.is_file():
        et = ers.read_text()
        if "qcmpss8180_nm.mbn" not in et:
            et = et.replace("*/qcmpss8180.mbn)", "*/qcmpss8180.mbn|*/qcmpss8180_nm.mbn)")
            ers.write_text(et)
            os.chmod(ers, 0o755)
            print("Patched bin/el2-rmtfs-start for Book S qcmpss8180_nm.mbn")

    # 3i. Install Book S 12.4 camera modules (GC5035 front + S5K3L6 rear + SC8180X CAMSS)
    cam_out = WORK / "out/camera"
    cam_dst = root / "etc/spx-camera/modules"
    if cam_out.is_dir():
        cam_mods = [
            "qcom_spmi-regulator.ko",
            "camcc-sc8180x.ko",
            "i2c-qcom-cci.ko",
            "v4l2-cci.ko",
            "a51_gc5035.ko",
            "a51_s5k3l6.ko",
            "videobuf2-dma-sg.ko",
            "qcom-camss.ko",
        ]
        if all((cam_out / m).is_file() for m in cam_mods):
            if cam_dst.is_dir():
                for old_ko in cam_dst.glob("*.ko"):
                    old_ko.unlink()
            else:
                cam_dst.mkdir(parents=True, exist_ok=True)
            for m in cam_mods:
                shutil.copy2(cam_out / m, cam_dst / m)
            cb = root / "bin/spx-camera-boot"
            cb.write_text(
                "#!/bin/busybox sh\n"
                "# Xiaomi Book S 12.4 (a51): bring up GC5035 (front) + S5K3L6 (rear) + SC8180X CAMSS.\n"
                "set -eu\n"
                "export PATH=/bin:/sbin\n"
                "case \" $(cat /proc/cmdline) \" in *' sq2.camera=0 '*|*' sq2.rescue=1 '*) exit 0;; esac\n"
                "node=/sys/firmware/devicetree/base/soc@0/isp@acb3000/compatible\n"
                "[ -r \"$node\" ] || exit 0\n"
                "grep -q 'qcom,sc8180x-camss' \"$node\" || exit 0\n"
                "for m in videodev videobuf2-common videobuf2-memops videobuf2-v4l2 v4l2-async v4l2-fwnode; do\n"
                "    modprobe \"$m\" || true\n"
                "done\n"
                "for m in qcom_spmi-regulator camcc-sc8180x i2c-qcom-cci v4l2-cci a51_gc5035 a51_s5k3l6 videobuf2-dma-sg qcom-camss; do\n"
                "    name=$(echo \"$m\" | tr '-' '_')\n"
                "    [ -d \"/sys/module/$name\" ] || insmod \"/etc/spx-camera/modules/$m.ko\" || echo \"A51_CAM_INSMOD_FAIL $m\"\n"
                "done\n"
                "echo A51_CAMERA_BOOT_DONE\n"
            )
            os.chmod(cb, 0o755)
            cs = root / "bin/spx-camera-stage"
            if cs.is_file():
                cst = cs.read_text()
                old_check = (
                    'for sensor in ov5693 ov13858; do\n'
                    '    set -- /sys/bus/i2c/drivers/"$sensor"/*-*\n'
                    '    [ -e "$1/name" ] || exit 0\n'
                    'done'
                )
                new_check = (
                    'found_any=0\n'
                    'for sensor in ov5693 ov13858; do\n'
                    '    set -- /sys/bus/i2c/drivers/"$sensor"/*-*\n'
                    '    if [ -e "$1/name" ]; then\n'
                    '        echo "A51_CAM_BOUND $sensor=$1"\n'
                    '        found_any=1\n'
                    '    else\n'
                    '        echo "A51_CAM_MISSING $sensor"\n'
                    '    fi\n'
                    'done\n'
                    '[ "$found_any" = 1 ] || exit 0'
                )
                if old_check in cst:
                    cst = cst.replace(old_check, new_check, 1)
                    cs.write_text(cst)
                    os.chmod(cs, 0o755)
            # Patch spx-camera-provider characteristics(bool front):
            # Set ANDROID_SENSOR_ORIENTATION = front ? 180 : 0 (Book S rear S5K3L6 is mounted at 0 deg).
            cam_prov = root / "etc/spx-camera/userspace/provider"
            if cam_prov.is_file():
                pb = bytearray(cam_prov.read_bytes())
                # 0x60678 (file 0x5c678): mov w8, #0xb4; str w8, [sp, #0x60]
                old_ori = bytes.fromhex("88168052e86300b9")
                assert pb[0x5c678:0x5c680] == old_ori, "Unexpected provider orientation bytes at 0x5c678"
                assert pb[0xf0130:0xf0140] == b"\x00" * 16, "Expected 16-byte zero padding at 0xf0130"
                # Jump 0x60678 -> 0xf4130 (b +0x93ab8 = 0x14024eae)
                pb[0x5c678:0x5c67c] = bytes.fromhex("ae4e0214")
                # 0xf4130: mov w8, #0xb4; mul w8, w8, w20; str w8, [sp, #0x60]; b 0x60680
                pb[0xf0130:0xf0140] = bytes.fromhex("88168052087d141be86300b951b1fd17")
                # Extend RX LOAD segment (phdr[3] at offset 0x40 + 3*56 = 0xe8) filesz & memsz by 0x10
                import struct as _struct
                p_filesz, p_memsz = _struct.unpack_from("<QQ", pb, 0xe8 + 32)
                assert p_filesz == 0x9b160 and p_memsz == 0x9b160, f"Unexpected RX LOAD size {hex(p_filesz)}"
                _struct.pack_into("<QQ", pb, 0xe8 + 32, 0x9b170, 0x9b170)
                cam_prov.write_bytes(bytes(pb))
                os.chmod(cam_prov, 0o755)
                print("Patched etc/spx-camera/userspace/provider: rear SENSOR_ORIENTATION 180 -> 0 (front stays 180)")
            print("Installed Book S camera modules (GC5035 + S5K3L6 + CAMSS) and patched bin/spx-camera-boot/stage")

    # 4. Patch /init for Book S (fail-safe logging, bypass NVMe-exists fail on USB boot, drop Surface modules)
    init_p = root / "init"
    init_s = init_p.read_text()
    old_fail = 'fail() { echo "SQ2_NATIVE_PREP_FAILED: $*"; sync; while true; do setsid cttyhack /bin/sh; sleep 1; done; }'
    new_fail = (
        'fail() { '
        'echo "SQ2_NATIVE_PREP_FAILED: $*"; '
        'mkdir -p /tmp/esp_fail 2>/dev/null || true; '
        'if [ ! -f /media/esp/A51-IMAGE.txt ]; then '
        'for d in /dev/sd[a-z]4 /dev/sd[a-z]1; do [ -b "$d" ] && mount -t vfat -o rw "$d" /tmp/esp_fail 2>/dev/null && [ -f /tmp/esp_fail/A51-IMAGE.txt ] && break; umount /tmp/esp_fail 2>/dev/null || true; done; '
        'fi; '
        'for t in /media/esp /tmp/esp_fail; do '
        'if [ -f "$t/A51-IMAGE.txt" ]; then '
        'mkdir -p "$t/a51-logs" 2>/dev/null || true; '
        'echo "FAIL: $*" > "$t/a51-logs/FAIL.txt" 2>/dev/null || true; '
        'cp -a /logs/. "$t/a51-logs/" 2>/dev/null || true; '
        'dmesg > "$t/a51-logs/dmesg-fail.txt" 2>&1 || true; '
        'ls -la /dev/sd* /sys/class/block > "$t/a51-logs/block-fail.txt" 2>&1 || true; '
        'sync; '
        'fi; done; '
        'while true; do setsid cttyhack /bin/sh; sleep 1; done; }\n'
        'a51_early_log() { '
        'mkdir -p /tmp/esp_early 2>/dev/null || true; '
        'for i in 1 2 3 4 5; do '
        'for d in /dev/sd[a-z]4 /dev/sd[a-z]1; do '
        '[ -b "$d" ] || continue; '
        'mount -t vfat -o rw "$d" /tmp/esp_early 2>/dev/null || continue; '
        'if [ -f /tmp/esp_early/A51-IMAGE.txt ]; then '
        'mkdir -p /tmp/esp_early/a51-logs 2>/dev/null || true; '
        'dmesg > /tmp/esp_early/a51-logs/00-early-dmesg.txt 2>&1 || true; '
        'ls -la /dev/sd* /sys/class/block > /tmp/esp_early/a51-logs/00-early-block.txt 2>&1 || true; '
        'sync; umount /tmp/esp_early 2>/dev/null || true; return 0; '
        'fi; umount /tmp/esp_early 2>/dev/null || true; '
        'done; sleep 1; done; }\n'
        'a51_early_log || true'
    )
    if old_fail in init_s:
        init_s = init_s.replace(old_fail, new_fail)
    spx_typec_early_candidates = (
        "    insmod /etc/spx-typec/phy-spx-qmp-combo.ko >> /logs/spx-typec.txt 2>&1 || fail image-usb-phy\n"
        "    /bin/spx-typec-early >> /logs/spx-typec.txt 2>&1 || fail typec-early",
        "    insmod /etc/spx-typec/phy-spx-qmp-combo.ko >> /logs/spx-typec.txt 2>&1 || fail image-usb-phy\n"
        "    /bin/spx-typec-early >> /logs/spx-typec.txt 2>&1 || echo SPX_TYPEC_EARLY_FAILED_NONFATAL",
    )
    matched_typec = next((c for c in spx_typec_early_candidates if c in init_s), None)
    assert matched_typec is not None, "missing spx-typec-early block in /init"
    init_s = init_s.replace(
        matched_typec,
        "    for m in typec phy-qcom-qmp-combo phy-qcom-snps-femto-v2 qcom-refgen-regulator; do\n"
        "        modprobe \"$m\" >> /logs/module-load.txt 2>&1 || true\n"
        "    done",
    )
    nvme_guard = (
        "if ! grep -q 'sq2.storage=nvme' /proc/cmdline; then\n"
        "    ls /sys/class/block/nvme* >/dev/null 2>&1 && fail 'Internal NVMe was enumerated without authorization'\n"
        "fi"
    )
    if nvme_guard in init_s:
        init_s = init_s.replace(
            nvme_guard,
            "# Book S kernel has built-in NVMe; prepare-native-ssd restricts USB boot to USB disks only.\n"
            "true",
        )
    for surf_mods in (
        "for m in hid_multitouch surface_aggregator surface_aggregator_registry "
        "surface_aggregator_hub surface_hid_core surface_hid spi-geni-qcom spi-hid "
        "surface_battery surface_charger rtc-surface tun dummy; do",
        "for m in hid_multitouch surface_hid spi-geni-qcom spi-hid "
        "surface_battery surface_charger rtc-surface tun dummy; do",
    ):
        if surf_mods in init_s:
            init_s = init_s.replace(
                surf_mods,
                "for m in hid_multitouch i2c-hid i2c-hid-of tun dummy; do",
            )
    # Defer prepare-native-ssd until line 99 (AFTER wifi-services boots ADSP/modem,
    # which causes a one-time USB-C pmic-glink hub reset sda -> sdb on Book S).
    early_ssd = (
        '    if [ "$ssd" = 1 ]; then\n'
        '        . /bin/prepare-native-ssd\n'
        '    fi'
    )
    assert early_ssd in init_s, "missing early prepare-native-ssd block in /init"
    init_s = init_s.replace(early_ssd, "    # deferred to line 99 after wifi-services USB reset")
    # Add trace markers to A51ESP/a51-logs/trace.txt at key stages
    for anchor, tag in (
        ("modprobe af_key >> /logs/module-load.txt 2>&1 || fail af-key-module", "01-pre-af-key"),
        ("qti-system-display-stage > /logs/qti-system-display.txt 2>&1 || fail qti-system-display", "02-pre-qti-display"),
        ("if prepare-native-gpu > /logs/gpu-native-startup.txt 2>&1; then", "03-pre-gpu"),
    ):
        if anchor in init_s:
            init_s = init_s.replace(
                anchor,
                f"[ -d /media/esp/a51-logs ] && echo '{tag}' >> /media/esp/a51-logs/trace.txt 2>/dev/null || true\n{anchor}",
            )
    # Disable Surface-only lower USB / touch calibration popups for first a51 bring-up
    for surf_line in (
        "/bin/spx-lower-usb-boot > /logs/spx-lower-usb.txt 2>&1 &",
        "touch-calibration-boot > /logs/touch-calibration-boot.txt 2>&1 &",
    ):
        init_s = init_s.replace(surf_line, "true # disabled on a51: " + surf_line)
    # Ensure a51 boot logs are also mirrored to /media/esp/a51-android-boot.log before handoff
    handoff_line = "exec native-handoff /newroot"
    assert handoff_line in init_s, "missing native-handoff in /init"
    init_s = init_s.replace(
        handoff_line,
        "mkdir -p /media/esp/a51-logs 2>/dev/null || true\n"
        "if [ -b /dev/block/zram0 ] || [ -b /dev/zram0 ]; then\n"
        "  ZDEV=/dev/zram0; [ -b /dev/block/zram0 ] && ZDEV=/dev/block/zram0\n"
        "  if ! grep -q zram0 /proc/swaps 2>/dev/null; then\n"
        "    echo 1 > /sys/block/zram0/reset 2>/dev/null || true\n"
        "    echo zstd > /sys/block/zram0/comp_algorithm 2>/dev/null || true\n"
        "    MEM_KB=$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || echo 0)\n"
        "    if [ \"${MEM_KB:-0}\" -gt 0 ] 2>/dev/null; then\n"
        "      echo $((MEM_KB * 1024)) > /sys/block/zram0/disksize 2>/dev/null || true\n"
        "      mkswap \"$ZDEV\" >/dev/null 2>&1 && swapon -p 100 \"$ZDEV\" 2>/dev/null || true\n"
        "    fi\n"
        "  fi\n"
        "fi\n"
        "( dmesg > /tmp/dmesg-pre-android.txt 2>&1 || true; "
        "cp -a /logs/. /tmp/dmesg-pre-android.txt /media/esp/a51-logs/ 2>/dev/null || true; "
        "rm -f /tmp/dmesg-pre-android.txt ) &\n"
        "( for _i in $(seq 1 60); do "
        "if [ \"$(nsenter -t 1 -m -r -- /system/bin/getprop sys.boot_completed 2>/dev/null)\" = 1 ]; then "
        "nsenter -t 1 -m -r -- /system/bin/settings put global device_name 'Xiaomi Book S 12.4' >/dev/null 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/settings put secure bluetooth_name 'Xiaomi Book S 12.4' >/dev/null 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/settings put global captive_portal_https_url https://connect.rom.miui.com/generate_204 >/dev/null 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/settings put global captive_portal_http_url http://connect.rom.miui.com/generate_204 >/dev/null 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/settings put global captive_portal_fallback_url http://connect.rom.miui.com/generate_204 >/dev/null 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/settings put global captive_portal_use_https 1 >/dev/null 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/settings put global disable_window_blurs 1 >/dev/null 2>&1 || true; "
        "echo 10 > /sys/class/devfreq/2c00000.gpu/polling_interval 2>/dev/null || true; "
        "for _p in /sys/devices/system/cpu/cpufreq/policy*; do echo 2000 > \"$_p/schedutil/rate_limit_us\" 2>/dev/null || true; done; "
        "for _d in /sys/bus/platform/devices/*.usb /sys/bus/platform/devices/xhci-hcd.*.auto /sys/bus/platform/devices/88e*.phy; do "
        "[ -w \"$_d/power/control\" ] && echo auto > \"$_d/power/control\" 2>/dev/null || true; done; "
        "[ -x /bin/a51-jack-watch ] && /bin/a51-jack-watch >/logs/a51-jack-watch.txt 2>&1 & "
        "[ -x /bin/a51-lid-kbd-watch ] && /bin/a51-lid-kbd-watch >/logs/a51-lid-kbd-watch.txt 2>&1 & "
        "if [ -b /dev/block/by-name/A51SHARE ]; then "
        "SHARE_DEV=$(readlink -f /dev/block/by-name/A51SHARE); "
        "nsenter -t 1 -m -- /system/bin/mkdir -p /data/media/0/SharedWithWindows 2>/dev/null || true; "
        "nsenter -t 1 -m -- /system/bin/mount -t exfat -o rw,uid=1023,gid=1023,fmask=0002,dmask=0002,iocharset=utf8 \"$SHARE_DEV\" /data/media/0/SharedWithWindows 2>/dev/null || "
        "nsenter -t 1 -m -- /system/bin/mount -t vfat -o rw,uid=1023,gid=1023,fmask=0002,dmask=0002,utf8 \"$SHARE_DEV\" /data/media/0/SharedWithWindows 2>/dev/null || true; "
        "fi; "
        "break; fi; sleep 2; done ) &\n"
        "( for t in 45 90 180; do "
        "sleep 45; D=/tmp/a51-dump; rm -rf \"$D\"; mkdir -p \"$D\" /media/esp/a51-logs 2>/dev/null || true; "
        "dmesg > \"$D/dmesg-post-${t}s.txt\" 2>&1 || true; "
        "cp -a /logs/video-runtime-boot.txt /logs/rmtfs.txt /logs/pd-mapper.txt \"$D/\" 2>/dev/null || true; "
        "{ ls -la /dev/video* /dev/qcom_rmtfs* 2>&1; ip link 2>&1; } > \"$D/el2-net-video-${t}s.txt\" 2>&1 || true; "
        "ps > \"$D/ps-post-${t}s.txt\" 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/getprop > \"$D/getprop-post-${t}s.txt\" 2>&1 || true; "
        "if [ -f /media/esp/A51-DEBUG-LOGS ]; then "
        "nsenter -t 1 -m -r -- /system/bin/logcat -d -b all -t 2000 > \"$D/logcat-post-${t}s.txt\" 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/dumpsys SurfaceFlinger --list > \"$D/sf-layers-${t}s.txt\" 2>&1 || true; "
        "nsenter -t 1 -m -r -- /system/bin/dumpsys activity top > \"$D/act-top-${t}s.txt\" 2>&1 || true; "
        "else "
        "nsenter -t 1 -m -r -- /system/bin/logcat -d -b all -t 500 > \"$D/logcat-post-${t}s.txt\" 2>&1 || true; "
        "fi; "
        "cp -f \"$D\"/* /media/esp/a51-logs/ 2>/dev/null || true; "
        "rm -rf \"$D\" 2>/dev/null || true; "
        "done ) &\n"
        + handoff_line,
    )
    init_p.write_text(init_s)
    os.chmod(init_p, 0o755)


def pack_initramfs(root: Path, out_gz: Path):
    out_gz.parent.mkdir(parents=True, exist_ok=True)
    cmd = f"cd '{root}' && find . -print0 | cpio --null -o -H newc --owner=0:0 2>/dev/null | gzip -6 > '{out_gz}'"
    run(["bash", "-lc", cmd])
    print(f"Packed initramfs: {out_gz} ({out_gz.stat().st_size / 1048576:.1f} MiB)")


def patch_gpt_part4_name(img_path: Path, new_name: str = "A51ESP"):
    """Rename GPT partition 4 (index 3) to A51ESP and recompute primary + backup GPT CRCs."""
    size = img_path.stat().st_size
    total_lba = size // 512
    with img_path.open("r+b") as f:
        f.seek(512)
        hdr = bytearray(f.read(512))
        assert hdr[:8] == b"EFI PART", "invalid GPT header"
        entries_lba, num_entries, entry_size = struct.unpack_from("<QII", hdr, 72)
        table_bytes = num_entries * entry_size
        f.seek(entries_lba * 512)
        table = bytearray(f.read(table_bytes))
        pos = 3 * entry_size
        table[pos+56:pos+128] = new_name.encode("utf-16le").ljust(72, b"\x00")
        table_crc = zlib.crc32(table) & 0xFFFFFFFF

        # Write primary table + header
        f.seek(entries_lba * 512)
        f.write(table)
        struct.pack_into("<I", hdr, 88, table_crc)
        struct.pack_into("<I", hdr, 16, 0)
        struct.pack_into("<I", hdr, 16, zlib.crc32(hdr[:92]) & 0xFFFFFFFF)
        f.seek(512)
        f.write(hdr)

        # Write backup table + header
        f.seek((total_lba - 1) * 512)
        bhdr = bytearray(f.read(512))
        assert bhdr[:8] == b"EFI PART", "invalid backup GPT header"
        b_entries_lba = struct.unpack_from("<Q", bhdr, 72)[0]
        f.seek(b_entries_lba * 512)
        f.write(table)
        struct.pack_into("<I", bhdr, 88, table_crc)
        struct.pack_into("<I", bhdr, 16, 0)
        struct.pack_into("<I", bhdr, 16, zlib.crc32(bhdr[:92]) & 0xFFFFFFFF)
        f.seek((total_lba - 1) * 512)
        f.write(bhdr)


def main():
    if "--esp-only" not in sys.argv:
        assert DONOR_IMG.is_file(), f"Missing {DONOR_IMG}"
    assert (KERNEL_OUT / "Image").is_file(), "Missing built a51 kernel Image"
    assert (KERNEL_OUT / "sc8180x-xiaomi-book-12.4.dtb").is_file(), "Missing a51 DTB"
    assert (GRUB_BLD / "grub-mkimage").is_file(), "Missing GRUB build"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    print("== 1. Extract donor generic initramfs (all cpio members) ==")
    parse_all_cpio_into_dir(DONOR_ESP / "EFI/SQ2Nat/initramfs.cpio.gz", STAGE_INITRAMFS)

    print("== 2. Stage stripped 6.18.60-a51 modules ==")
    krel, mods_src = stage_stripped_modules()

    print("== 3. Patch initramfs for Xiaomi Book S 12.4 (a51) ==")
    patch_initramfs(STAGE_INITRAMFS, krel, mods_src)

    initramfs_gz = OUT_DIR / "initramfs.cpio.gz"
    pack_initramfs(STAGE_INITRAMFS, initramfs_gz)

    print("== 4. Assemble 1024 MiB A51ESP FAT32 image ==")
    esp_dir = OUT_DIR / "esp"
    if esp_dir.exists():
        shutil.rmtree(esp_dir)
    (esp_dir / "EFI/BOOT").mkdir(parents=True)
    (esp_dir / "A51").mkdir(parents=True)

    shutil.copy2(KERNEL_OUT / "Image", esp_dir / "A51/Image")
    shutil.copy2(KERNEL_OUT / "sc8180x-xiaomi-book-12.4.dtb", esp_dir / "A51/sc8180x-xiaomi-book-12.4.dtb")
    if (KERNEL_OUT / "sc8180x-xiaomi-book-12.4-el2.dtb").is_file():
        shutil.copy2(KERNEL_OUT / "sc8180x-xiaomi-book-12.4-el2.dtb", esp_dir / "A51/sc8180x-xiaomi-book-12.4-el2.dtb")
    if (WORK / "out/el2/a51-el2launch.efi").is_file():
        shutil.copy2(WORK / "out/el2/a51-el2launch.efi", esp_dir / "A51/a51-el2launch.efi")
    if (WORK / "out/el2/a51-qebspil.efi").is_file():
        shutil.copy2(WORK / "out/el2/a51-qebspil.efi", esp_dir / "A51/a51-qebspil.efi")
    if (WORK / "out/el2/a51-bootmenu.efi").is_file():
        shutil.copy2(WORK / "out/el2/a51-bootmenu.efi", esp_dir / "A51/a51-bootmenu.efi")
    if (DONOR_ESP / "EFI/SQ2Nat/tcblaunch.exe").is_file():
        shutil.copy2(DONOR_ESP / "EFI/SQ2Nat/tcblaunch.exe", esp_dir / "tcblaunch.exe")
    # Stage Book S DSP firmware on ESP /firmware/qcom/XIAOMI/BOOK124/ for a51-qebspil.efi EL2 preboot
    esp_fw_dst = esp_dir / "firmware/qcom/XIAOMI/BOOK124"
    book124_src = FW_DROPIN / "XIAOMI/BOOK124"
    assert book124_src.is_dir(), f"Missing {book124_src}"
    esp_fw_dst.mkdir(parents=True, exist_ok=True)
    for mbn in ("qcadsp8180.mbn", "qccdsp8180.mbn", "qcslpi8180.mbn", "qcmpss8180_nm.mbn"):
        src_mbn = book124_src / mbn
        assert src_mbn.is_file(), f"Missing DSP firmware for EL2 preboot: {src_mbn}"
        shutil.copy2(src_mbn, esp_fw_dst / mbn)
    shutil.copy2(initramfs_gz, esp_dir / "A51/initramfs.cpio.gz")
    (esp_dir / "A51-IMAGE.txt").write_text(
        "A51_GOOGLEBOOK_IMAGE=1\n"
        "profile=xiaomi-book-s-a51\n"
        "android_baseline=mica-16833189-286.R2\n"
        f"kernel_release={krel}\n"
    )
    (esp_dir / "SPX-IMAGE.txt").write_text("SPX_IMAGE_FORMAT=1\n")

    cmdline_base = (
        "console=tty0 loglevel=6 "
        "clk_ignore_unused pd_ignore_unused nohibernate panic=0 "
        "nvme_core.default_ps_max_latency_us=0 nvme_core.io_timeout=5 "
        "initcall_blacklist=nvme_init modprobe.blacklist=nvme "
        "gbos.device=a51 gbos.storage=usb gbos.payload=a51 "
        "sq2.native=ssd sq2.storage=usb sq2.audio=1 sq2.vulkan=mesa "
        "lsm=selinux enforcing=0 printk.devkmsg=on"
    )
    (esp_dir / "EFI/BOOT/grub.cfg").write_text(
        "insmod part_gpt\n"
        "insmod part_msdos\n"
        "insmod fat\n"
        "insmod gzio\n"
        "insmod search\n"
        "insmod chain\n"
        "set timeout=8\n"
        "set default=0\n\n"
        "menuentry '1. GooglebookOS Android 17 (Xiaomi Book S 12.4 a51, EL2 + Venus HW Decode + KVM)' --id a51-el2 {\n"
        "    search --no-floppy --set=root --file /A51-IMAGE.txt\n"
        "    chainloader /A51/a51-el2launch.efi\n"
        "}\n\n"
        "menuentry '2. GooglebookOS Android 17 (Xiaomi Book S 12.4 a51, EL1 Fallback)' --id a51-android {\n"
        "    search --no-floppy --set=root --file /A51-IMAGE.txt\n"
        "    devicetree /A51/sc8180x-xiaomi-book-12.4.dtb\n"
        f"    linux /A51/Image {cmdline_base}\n"
        "    initrd /A51/initramfs.cpio.gz\n"
        "}\n\n"
        "menuentry '3. GooglebookOS a51 Debug / Rescue Shell (USB)' --id a51-rescue {\n"
        "    search --no-floppy --set=root --file /A51-IMAGE.txt\n"
        "    devicetree /A51/sc8180x-xiaomi-book-12.4.dtb\n"
        f"    linux /A51/Image {cmdline_base} sq2.rescue=1 sq2.debug=1\n"
        "    initrd /A51/initramfs.cpio.gz\n"
        "}\n\n"
        "menuentry '4. Windows Boot Manager' --id win {\n"
        "    insmod part_gpt\n"
        "    insmod fat\n"
        "    search --no-floppy --file --set=root /EFI/Microsoft/Boot/bootmgfw.efi\n"
        "    chainloader /EFI/Microsoft/Boot/bootmgfw.efi\n"
        "}\n\n"
        "menuentry '5. Power off' { halt }\n"
        "menuentry '6. Reboot' { reboot }\n"
    )

    embed_cfg = OUT_DIR / "embed.cfg"
    embed_cfg.write_text(
        "search --no-floppy --file --set=esp /EFI/BOOT/grub.cfg\n"
        "if [ -n \"$esp\" ]; then\n"
        "  set root=$esp\n"
        "  set prefix=($esp)/EFI/BOOT\n"
        "fi\n"
        "normal\n"
    )
    grub_mods = (
        "normal search search_fs_file search_fs_uuid search_label part_gpt "
        "part_msdos fat ext2 exfat configfile linux fdt efi_gop all_video "
        "gfxterm gfxmenu font video terminal test echo true sleep reboot halt gzio chain"
    ).split()
    run([
        str(GRUB_BLD / "grub-mkimage"),
        "-d", str(GRUB_BLD / "grub-core"),
        "-O", "arm64-efi",
        "-p", "/EFI/BOOT",
        "-c", str(embed_cfg),
        "-o", str(esp_dir / "EFI/BOOT/BOOTAA64.EFI"),
        *grub_mods,
    ])
    shutil.copy2(esp_dir / "EFI/BOOT/BOOTAA64.EFI", esp_dir / "EFI/BOOT/GRUBAA64.EFI")

    if "--dualboot-kit" in sys.argv:
        kit_dir = PROJ / "artifacts/dualboot-kit"
        payload_dir = kit_dir / "payload"
        if kit_dir.exists():
            shutil.rmtree(kit_dir)
        payload_dir.mkdir(parents=True)
        shutil.copy2(PROJ / "scripts/windows/A51-DualBoot-Installer.ps1", kit_dir / "A51-DualBoot-Installer.ps1")
        shutil.copy2(PROJ / "scripts/windows/Launch-A51DualBootInstaller.bat", kit_dir / "Launch-A51DualBootInstaller.bat")
        shutil.copytree(esp_dir, payload_dir / "esp")
        # Extract clean super / metadata / misc / userdata raw partition images from DONOR_IMG GPT
        with DONOR_IMG.open("rb") as f:
            f.seek(512)
            hdr = f.read(512)
            assert hdr[:8] == b"EFI PART"
            entries_lba, num_entries, entry_size = struct.unpack_from("<QII", hdr, 72)
            f.seek(entries_lba * 512)
            table = f.read(num_entries * entry_size)
            for idx in range(num_entries):
                off = idx * entry_size
                ptype = table[off:off+16]
                if ptype == b"\x00" * 16:
                    continue
                first_lba, last_lba = struct.unpack_from("<QQ", table, off + 32)
                pname = table[off+56:off+128].decode("utf-16le", "ignore").rstrip("\x00")
                if pname in ("super", "metadata", "misc", "userdata"):
                    out_p = payload_dir / f"{pname}.img"
                    nbytes = (last_lba - first_lba + 1) * 512
                    print(f"Extracting {pname}.img ({nbytes / 1048576:.1f} MiB)...")
                    f.seek(first_lba * 512)
                    rem = nbytes
                    with out_p.open("wb") as wf:
                        while rem > 0:
                            chunk = f.read(min(8 * 1024 * 1024, rem))
                            if not chunk:
                                break
                            wf.write(chunk)
                            rem -= len(chunk)
        print("DUALBOOT_KIT_DONE:", kit_dir)
        return

    if "--esp-only" in sys.argv:
        print("ESP_ONLY_DONE:", esp_dir)
        return

    esp_img = OUT_DIR / "a51esp.vfat"
    if esp_img.exists():
        esp_img.unlink()
    run(["dd", "if=/dev/zero", f"of={esp_img}", "bs=1M", "count=1024", "status=none"])
    run(["mkfs.vfat", "-F", "32", "-n", "A51ESP", str(esp_img)])
    mcopy_items = [str(esp_dir / "EFI"), str(esp_dir / "A51"), str(esp_dir / "A51-IMAGE.txt")]
    if (esp_dir / "tcblaunch.exe").is_file():
        mcopy_items.append(str(esp_dir / "tcblaunch.exe"))
    if (esp_dir / "firmware").is_dir():
        mcopy_items.append(str(esp_dir / "firmware"))
    run(["mcopy", "-i", str(esp_img), "-s", *mcopy_items, "::/"])

    print("== 5. Assemble 8 GiB a51-googlebookos-usb.img ==")
    shutil.copyfile(DONOR_IMG, OUT_IMG)
    # Partition 4 starts at sector 8529920 (size 2097152 sectors = 1024 MiB)
    esp_offset = 8529920 * 512
    with esp_img.open("rb") as src, OUT_IMG.open("r+b") as dst:
        dst.seek(esp_offset)
        shutil.copyfileobj(src, dst, 8 * 1024 * 1024)
    patch_gpt_part4_name(OUT_IMG, "A51ESP")

    print("== 6. Copy to project artifacts/images/ and verify ==")
    dst_img = PROJ / "artifacts/images/a51-googlebookos-usb.img"
    dst_img.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(OUT_IMG, dst_img)
    run(["python3", str(PROJ / "scripts/verify_image.py"), str(dst_img)])
    print("DONE:", dst_img)


if __name__ == "__main__":
    main()
