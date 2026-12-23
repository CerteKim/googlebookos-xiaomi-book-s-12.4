#!/usr/bin/env python3
"""Port GooglebookOS QTI DPU contract, Adreno 680 GPU fixes, and quiet permissive AVC
into the Xiaomi Book S 12.4 (a51) Linux 6.18.60 kernel tree.

Mirrors GooglebookOS v1.0.2 full_image_display.py + full_image.py kernel patches:
  1. QTI DPU contract (required by vendor.qti.hardware.display.composer-service / libsdmcore):
     - catalog-backed QCOM_DPU_CAPS blobs (patch-sq2-dpu-caps.py + dpu-caps.h)
     - real CRTC release/output fence (sq2-dpu-output-fence.patch)
     - hardware-filtered UBWC modifiers (patch-sq2-qti-display.py)
     - BT.601/BT.709 limited SDR color properties (patch-sq2-dpu-sdr-color.py + dpu-sdr-color.h)
  2. Adreno 680 / DPU / MSM fixes:
     - patches/drm-618-a6xx-upstream/*.patch
     - patches/drm-618-a6xx-mmio-fix/*.patch
     - patches/drm-618-dpu-crtc-kickoff/*.patch
     - patches/drm-618-msm-async-close/*.patch
  3. Permissive SELinux AVC flood suppression (prevents audit backlog limit exceeded):
     - patches/spx-portable-boot/0001-quiet-permissive-avc.patch
"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys

WORK = Path(os.environ.get("WORK", os.path.expanduser("~/work/a51")))
KDIR = WORK / "kernel/linux-6.18.60"
REF = Path(os.environ.get(
    "REF_DIR",
    str(Path(__file__).resolve().parents[3] / "references/googlebookos_surface_pro_x"),
))
COMMIT_SUBJECT = "a51: port GooglebookOS QTI DPU contract, A680 GPU fixes, and quiet permissive AVC"


def load_ref_module(name: str, filename: str):
    path = REF / "scripts" / filename
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader, f"Failed to load {path}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run(cmd, cwd=KDIR, input_bytes=None):
    print("+", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, input=input_bytes, check=True)


def align_a680_gmem_base_2m():
    """Align Adreno 680 UCHE GMEM base to SZ_2M (from linux-a51 82ca6c27839c).

    SPX patch 0003-drm-msm-a6xx-Fix-GMEM-range-on-a680.patch sets the base to 0,
    which avoids the 0x100000 bit-20 wrap but leaves [0x0, 0x1fffff] (including
    VA 0) inside the UCHE GMEM window.  Match downstream KGSL and linux-a51 by
    using SZ_2M (0x200000) instead.
    """
    a6xx = KDIR / "drivers/gpu/drm/msm/adreno/a6xx_gpu.c"
    a6xx_src = a6xx.read_text()
    old_a6xx = (
        "\t\telse if (adreno_is_a680(adreno_gpu))\n"
        "\t\t\tgmem_range_min = 0;\n"
        "\n"
        "\t\t/* Set the GMEM VA range [0x100000:0x100000 + gpu->gmem - 1] */"
    )
    new_a6xx = (
        "\t\telse if (adreno_is_a680(adreno_gpu))\n"
        "\t\t\tgmem_range_min = SZ_2M;\n"
        "\n"
        "\t\t/* Set the GMEM VA range [gmem_range_min:gmem_range_min + gpu->gmem - 1] */"
    )
    if new_a6xx in a6xx_src:
        print("  already applied: a6xx_gpu.c (a680 gmem_range_min = SZ_2M)")
    else:
        assert a6xx_src.count(old_a6xx) == 1, "a6xx_gpu.c a680 gmem_range_min anchor not found"
        a6xx.write_text(a6xx_src.replace(old_a6xx, new_a6xx, 1))
        print("  patched: a6xx_gpu.c (a680 gmem_range_min = SZ_2M)")

    adreno = KDIR / "drivers/gpu/drm/msm/adreno/adreno_gpu.c"
    adreno_src = adreno.read_text()
    old_adreno = (
        "\tcase MSM_PARAM_GMEM_BASE:\n"
        "\t\tif (adreno_is_a650_family(adreno_gpu) ||\n"
        "\t\t    adreno_is_a740_family(adreno_gpu) ||\n"
        "\t\t    adreno_is_a680(adreno_gpu))\n"
        "\t\t\t*value = 0;\n"
        "\t\telse\n"
        "\t\t\t*value = 0x100000;\n"
        "\t\treturn 0;"
    )
    new_adreno = (
        "\tcase MSM_PARAM_GMEM_BASE:\n"
        "\t\tif (adreno_is_a650_family(adreno_gpu) ||\n"
        "\t\t    adreno_is_a740_family(adreno_gpu))\n"
        "\t\t\t*value = 0;\n"
        "\t\telse if (adreno_is_a680(adreno_gpu))\n"
        "\t\t\t*value = SZ_2M;\n"
        "\t\telse\n"
        "\t\t\t*value = SZ_1M;\n"
        "\t\treturn 0;"
    )
    if new_adreno in adreno_src:
        print("  already applied: adreno_gpu.c (a680 MSM_PARAM_GMEM_BASE = SZ_2M)")
    else:
        assert adreno_src.count(old_adreno) == 1, "adreno_gpu.c MSM_PARAM_GMEM_BASE anchor not found"
        adreno.write_text(adreno_src.replace(old_adreno, new_adreno, 1))
        print("  patched: adreno_gpu.c (a680 MSM_PARAM_GMEM_BASE = SZ_2M)")


def apply_v110_slpi_shutdown_patches():
    """Apply SPX v1.1.0 GLINK fast-abort and readonly remoteproc crash cleanup patches.

    Note: SPX v1.1.0's patches/drm-618-a6xx-ubwc-hbb/ (a680 HBB=16) is intentionally
    NOT applied on Xiaomi Book S 12.4, which uses LPDDR4X (highest_bank_bit = 15)
    matching a6xx_gpu.c's default and Port-A51BoardPatches.sh's ubwc_config.c override.
    """
    patches = [
        (
            "drivers/rpmsg/qcom_glink_native.c",
            "qcom_glink_is_shutting_down",
            REF / "patches/spx-portable-boot/0021-rpmsg-qcom-glink-fast-abort-on-shutdown.patch",
        ),
        (
            "drivers/remoteproc/remoteproc_core.c",
            "rproc->recovery_disabled && rproc->sysfs_read_only",
            REF / "patches/spx-portable-boot/0022-remoteproc-stop-subdevs-on-readonly-crash.patch",
        ),
    ]
    for check_rel, marker, pf in patches:
        assert pf.is_file(), f"Missing SPX v1.1.0 patch: {pf}"
        if marker in (KDIR / check_rel).read_text():
            print(f"  already applied: {pf.relative_to(REF)}")
            continue
        print(f"  Applying {pf.relative_to(REF)}...")
        run(
            ["patch", "--batch", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-p1", "-i", str(pf)],
        )


def main():
    assert KDIR.is_dir(), f"Missing kernel tree: {KDIR}"
    assert REF.is_dir(), f"Missing reference repo: {REF}"

    log_out = subprocess.check_output(
        ["git", "log", "--format=%s", "-n", "15"], cwd=KDIR, text=True
    )
    if COMMIT_SUBJECT in log_out.splitlines():
        print(f"Already applied: {COMMIT_SUBJECT}")
        align_a680_gmem_base_2m()
        apply_v110_slpi_shutdown_patches()
        return

    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=KDIR, text=True)
    if status.strip():
        raise SystemExit(f"Kernel tree has uncommitted changes; aborting:\n{status}")

    dpu = KDIR / "drivers/gpu/drm/msm/disp/dpu1"
    assert not (dpu / "dpu_caps.h").exists(), "dpu_caps.h already exists"

    print("== 1. Apply QTI DPU caps (QCOM_DPU_CAPS) ==")
    caps = load_ref_module("full_dpu_caps", "patch-sq2-dpu-caps.py")
    changed = {
        name: caps.transform(name, (dpu / name).read_text())
        for name in caps.SOURCE_HASHES
    }
    for name, body in changed.items():
        (dpu / name).write_text(body)
    (dpu / "dpu_caps.h").write_bytes((REF / "probe/graphics/dpu-caps.h").read_bytes())

    print("== 2. Apply QTI DPU release/output fence ==")
    run(
        ["patch", "--batch", "--fuzz=0", "--no-backup-if-mismatch", "-p1"],
        input_bytes=(REF / "patches/sq2-dpu-output-fence.patch").read_bytes(),
    )

    print("== 3. Apply QTI DPU UBWC + SDR color properties ==")
    plane = dpu / "dpu_plane.c"
    ubwc = load_ref_module("full_dpu_ubwc", "patch-sq2-qti-display.py")
    color = load_ref_module("full_dpu_color", "patch-sq2-dpu-sdr-color.py")
    plane.write_text(color.transform(ubwc.patch(plane.read_text())))
    (dpu / "dpu-sdr-color.h").write_bytes((REF / "probe/graphics/dpu-sdr-color.h").read_bytes())

    print("== 4. Apply Adreno 680, DPU kickoff, MSM async close, and quiet AVC patches ==")
    patch_files = []
    for rel_dir in (
        "patches/drm-618-a6xx-upstream",
        "patches/drm-618-a6xx-mmio-fix",
        "patches/drm-618-dpu-crtc-kickoff",
        "patches/drm-618-msm-async-close",
    ):
        d = REF / rel_dir
        patch_files.extend(sorted(p for p in d.iterdir() if p.suffix == ".patch"))
    patch_files.append(REF / "patches/spx-portable-boot/0001-quiet-permissive-avc.patch")

    for pf in patch_files:
        print(f"  Applying {pf.relative_to(REF)}...")
        run(
            ["patch", "--batch", "--forward", "--fuzz=0", "--no-backup-if-mismatch", "-p1", "-i", str(pf)],
        )

    align_a680_gmem_base_2m()
    apply_v110_slpi_shutdown_patches()

    print("== 5. Commit to a51 kernel tree ==")
    run(["git", "add", "-A"])
    run(["git", "commit", "-q", "-m", COMMIT_SUBJECT])
    run(["git", "log", "--oneline", "-n", "5"])
    print("DONE: QTI DPU + A680 + quiet AVC patches committed.")


if __name__ == "__main__":
    main()
