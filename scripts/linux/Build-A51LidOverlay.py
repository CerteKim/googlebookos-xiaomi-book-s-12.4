#!/usr/bin/env python3
"""Build Xiaomi Book S 12.4 (a51) AOSP Framework RRO Overlay (a51-lid-overlay.apk).

Sets <bool name="config_lidControlsSleep">true</bool> for targetPackage="android"
(isStatic=true, priority=999) so Android's PhoneWindowManager natively handles
the kernel gpio-keys SW_LID switch for lid close sleep and lid open wake.

Zero Android SDK dependency: constructs the minimal binary resources.arsc and
AndroidManifest.xml (derived from donor spx-sensors-overlay.apk), aligns
resources.arsc uncompressed on a 4-byte boundary, signs with APK Signature
Scheme v2 (RSA-SHA256) using openssl, and self-verifies the signature.
"""
import hashlib
import os
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

WORK = Path(os.environ.get("WORK", Path.home() / "work/a51"))
DONOR_OVERLAY = WORK / "build/a51-android-initramfs/etc/spx-sensors/userspace/spx-sensors-overlay.apk"
OUT_APK = Path(os.environ.get("OUT_APK", WORK / "out/power/a51-lid-overlay.apk"))
KEY_DIR = Path(os.environ.get("KEY_DIR", WORK / "out/power/overlay-keys"))

OLD_PKG = "org.surface.sensors.overlay"
NEW_PKG = "org.xiaomi.book.lid.overlay"
assert len(OLD_PKG) == len(NEW_PKG) == 27


def build_utf8_string_pool(strings: list[str]) -> bytes:
    """Build an Android RES_STRING_POOL_TYPE (0x0001) chunk with UTF-8 flag (0x100)."""
    offsets = []
    blob = bytearray()
    for s in strings:
        offsets.append(len(blob))
        enc = s.encode("utf-8")
        assert len(s) < 0x80 and len(enc) < 0x80
        blob.append(len(s))
        blob.append(len(enc))
        blob.extend(enc)
        blob.append(0)
    while len(blob) % 4 != 0:
        blob.append(0)
    hdr_size = 28
    strings_start = hdr_size + 4 * len(strings) if strings else 0
    total_size = hdr_size + 4 * len(strings) + len(blob)
    hdr = struct.pack(
        "<HHIIIIII",
        0x0001,          # RES_STRING_POOL_TYPE
        hdr_size,
        total_size,
        len(strings),    # stringCount
        0,               # styleCount
        0x00000100,      # UTF8_FLAG
        strings_start,
        0,               # stylesStart
    )
    off_bytes = b"".join(struct.pack("<I", o) for o in offsets)
    return hdr + off_bytes + bytes(blob)


def build_resources_arsc(pkg_name: str, bool_entries: list[tuple[str, bool]]) -> bytes:
    """Build a minimal Android resources.arsc containing only bool resources."""
    global_pool = build_utf8_string_pool([])
    type_pool = build_utf8_string_pool(["bool"])
    key_pool = build_utf8_string_pool([k for k, _ in bool_entries])

    n = len(bool_entries)
    # RES_TABLE_TYPE_SPEC_TYPE (0x0202)
    spec_size = 16 + 4 * n
    type_spec = struct.pack(
        "<HHIBBHI",
        0x0202, 16, spec_size,
        1, 0, 1, n,
    ) + (b"\x00\x00\x00\x00" * n)

    # RES_TABLE_TYPE_TYPE (0x0201)
    # Header = 20 bytes + 64-byte ResTable_config (size=64, rest 0) = 84 bytes
    cfg = struct.pack("<I", 64) + b"\x00" * 60
    entries_start = 84 + 4 * n
    entry_offsets = bytearray()
    entry_data = bytearray()
    for idx, (_, val) in enumerate(bool_entries):
        entry_offsets.extend(struct.pack("<I", len(entry_data)))
        # ResTable_entry (8 bytes): size=8, flags=0, key=idx
        # Res_value (8 bytes): size=8, res0=0, dataType=0x12 (TYPE_INT_BOOLEAN), data=0xffffffff/0
        entry_data.extend(struct.pack(
            "<HHIHBBI",
            8, 0, idx,
            8, 0, 0x12, 0xFFFFFFFF if val else 0,
        ))
    type_size = entries_start + len(entry_data)
    type_chunk = (
        struct.pack("<HHIBBHI", 0x0201, 84, type_size, 1, 0, 0, n)
        + struct.pack("<I", entries_start)
        + cfg
        + bytes(entry_offsets)
        + bytes(entry_data)
    )

    # RES_TABLE_PACKAGE_TYPE (0x0200), hdr=288
    pkg_hdr_size = 288
    name_utf16 = pkg_name.encode("utf-16le")
    assert len(name_utf16) <= 254
    name_field = name_utf16 + b"\x00" * (256 - len(name_utf16))
    type_strings_off = pkg_hdr_size
    key_strings_off = pkg_hdr_size + len(type_pool)
    pkg_body = type_pool + key_pool + type_spec + type_chunk
    pkg_size = pkg_hdr_size + len(pkg_body)
    pkg_hdr = (
        struct.pack("<HHII", 0x0200, pkg_hdr_size, pkg_size, 0x7F)
        + name_field
        + struct.pack("<IIIII", type_strings_off, 0, key_strings_off, 0, 0)
    )
    assert len(pkg_hdr) == pkg_hdr_size

    # RES_TABLE_TYPE (0x0002), hdr=12
    table_body = global_pool + pkg_hdr + pkg_body
    table_hdr = struct.pack("<HHII", 0x0002, 12, 12 + len(table_body), 1)
    return table_hdr + table_body


def build_aligned_zip(axml: bytes, arsc: bytes) -> bytes:
    """Create a ZIP with AndroidManifest.xml (deflated) and resources.arsc (stored, 4-byte aligned)."""
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
        tmp = Path(tf.name)
    try:
        with zipfile.ZipFile(tmp, "w") as zf:
            zi_m = zipfile.ZipInfo("AndroidManifest.xml", date_time=(1980, 1, 1, 0, 0, 0))
            zi_m.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi_m, axml)

            # Calculate exact local header size for resources.arsc to 4-byte align its data
            cur_pos = zf.fp.tell()
            base_hdr = 30 + len("resources.arsc")
            pad = (4 - ((cur_pos + base_hdr) % 4)) % 4
            zi_r = zipfile.ZipInfo("resources.arsc", date_time=(1980, 1, 1, 0, 0, 0))
            zi_r.compress_type = zipfile.ZIP_STORED
            zi_r.extra = b"\x00" * pad
            zf.writestr(zi_r, arsc)
        return tmp.read_bytes()
    finally:
        tmp.unlink(missing_ok=True)


def ensure_keys(key_dir: Path) -> tuple[Path, Path, bytes, bytes]:
    """Generate or reuse local RSA-2048 signing keypair and X.509 DER cert."""
    key_dir.mkdir(parents=True, exist_ok=True)
    priv_pem = key_dir / "a51-lid-overlay.key.pem"
    cert_pem = key_dir / "a51-lid-overlay.cert.pem"
    if not priv_pem.exists() or not cert_pem.exists():
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(priv_pem), "-out", str(cert_pem),
            "-days", "10000", "-subj", "/CN=Xiaomi Book S 12.4 Lid Overlay",
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cert_der = subprocess.check_output(["openssl", "x509", "-in", str(cert_pem), "-outform", "DER"])
    pub_der = subprocess.check_output(["openssl", "pkey", "-in", str(priv_pem), "-pubout", "-outform", "DER"])
    return priv_pem, cert_pem, cert_der, pub_der


def _lp(data: bytes) -> bytes:
    """Length-prefixed (uint32 LE) byte sequence per APK Signature Scheme v2."""
    return struct.pack("<I", len(data)) + data


def _apk_v2_chunk_digests(sections: list[bytes]) -> bytes:
    """Compute APK Signature Scheme v2 top-level SHA-256 digest over 1 MiB chunks."""
    chunk_size = 1024 * 1024
    digests = []
    for sec in sections:
        off = 0
        while off < len(sec):
            chunk = sec[off:off + chunk_size]
            h = hashlib.sha256()
            h.update(b"\xa5")
            h.update(struct.pack("<I", len(chunk)))
            h.update(chunk)
            digests.append(h.digest())
            off += chunk_size
    top = hashlib.sha256()
    top.update(b"\x5a")
    top.update(struct.pack("<I", len(digests)))
    for d in digests:
        top.update(d)
    return top.digest()


def sign_apk_v2(zip_bytes: bytes, priv_pem: Path, cert_der: bytes, pub_der: bytes) -> bytes:
    """Sign an aligned ZIP with APK Signature Scheme v2 (RSA-PKCS1-v1_5 + SHA-256, 0x0103)."""
    eocd_off = zip_bytes.rfind(b"PK\x05\x06")
    assert eocd_off > 0 and eocd_off + 22 == len(zip_bytes), "Unexpected ZIP EOCD"
    cd_size, cd_off = struct.unpack_from("<II", zip_bytes, eocd_off + 12)
    assert cd_off + cd_size == eocd_off, "Unexpected Central Directory layout"

    sec1 = zip_bytes[:cd_off]
    sec3 = zip_bytes[cd_off:eocd_off]
    # Per APK v2 spec, EOCD's cd_offset is set to the start of the APK Signing Block (= cd_off)
    sec4 = bytearray(zip_bytes[eocd_off:])
    struct.pack_into("<I", sec4, 16, cd_off)

    top_digest = _apk_v2_chunk_digests([sec1, sec3, bytes(sec4)])
    sig_alg = 0x0103  # RSASSA-PKCS1-v1_5 with SHA-256

    digests_seq = _lp(struct.pack("<I", sig_alg) + _lp(top_digest))
    certs_seq = _lp(cert_der)
    attrs_seq = b""
    signed_data = _lp(digests_seq) + _lp(certs_seq) + _lp(attrs_seq)

    sig_bytes = subprocess.check_output(
        ["openssl", "dgst", "-sha256", "-sign", str(priv_pem)],
        input=signed_data,
    )
    # Self-verify signature with public key
    with tempfile.NamedTemporaryFile(suffix=".pub.der", delete=False) as pf, \
         tempfile.NamedTemporaryFile(suffix=".sig", delete=False) as sf:
        pf.write(pub_der)
        sf.write(sig_bytes)
        pub_path, sig_path = Path(pf.name), Path(sf.name)
    try:
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-verify", str(pub_path), "-keyform", "DER", "-signature", str(sig_path)],
            input=signed_data, check=True, stdout=subprocess.DEVNULL,
        )
    finally:
        pub_path.unlink(missing_ok=True)
        sig_path.unlink(missing_ok=True)

    sigs_seq = _lp(struct.pack("<I", sig_alg) + _lp(sig_bytes))
    signer = _lp(signed_data) + _lp(sigs_seq) + _lp(pub_der)
    v2_val = _lp(_lp(signer))

    # APK Signing Block: uint64 size_of_block + [pair(uint64 len, uint32 id, bytes val)] + uint64 size_of_block + "APK Sig Block 42"
    pair = struct.pack("<QI", 4 + len(v2_val), 0x7109871A) + v2_val
    # Pad signing block to multiple of 4096 bytes for clean alignment (optional, standard)
    block_size = len(pair) + 8 + 16
    signing_block = struct.pack("<Q", block_size) + pair + struct.pack("<Q", block_size) + b"APK Sig Block 42"
    new_cd_off = cd_off + len(signing_block)
    new_eocd = bytearray(zip_bytes[eocd_off:])
    struct.pack_into("<I", new_eocd, 16, new_cd_off)
    return sec1 + signing_block + sec3 + bytes(new_eocd)


def main() -> None:
    assert DONOR_OVERLAY.is_file(), f"Missing donor overlay: {DONOR_OVERLAY}"
    with zipfile.ZipFile(DONOR_OVERLAY, "r") as zf:
        donor_axml = zf.read("AndroidManifest.xml")

    old_u16 = OLD_PKG.encode("utf-16le")
    new_u16 = NEW_PKG.encode("utf-16le")
    assert donor_axml.count(old_u16) == 1, "Unexpected package name count in donor AXML"
    axml = donor_axml.replace(old_u16, new_u16, 1)

    arsc = build_resources_arsc(NEW_PKG, [("config_lidControlsSleep", True)])
    raw_zip = build_aligned_zip(axml, arsc)

    # Verify resources.arsc is uncompressed and 4-byte aligned
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tf:
        tf.write(raw_zip)
        tmp = Path(tf.name)
    try:
        with zipfile.ZipFile(tmp, "r") as zf:
            zi = zf.getinfo("resources.arsc")
            assert zi.compress_type == zipfile.ZIP_STORED
            data_off = zi.header_offset + 30 + len(zi.filename) + len(zi.extra)
            assert data_off % 4 == 0, f"resources.arsc not 4-byte aligned: {data_off}"
    finally:
        tmp.unlink(missing_ok=True)

    priv_pem, _, cert_der, pub_der = ensure_keys(KEY_DIR)
    signed_apk = sign_apk_v2(raw_zip, priv_pem, cert_der, pub_der)

    OUT_APK.parent.mkdir(parents=True, exist_ok=True)
    OUT_APK.write_bytes(signed_apk)
    print(f"Built & verified {OUT_APK} ({len(signed_apk)} bytes, pkg={NEW_PKG}, config_lidControlsSleep=true)")


if __name__ == "__main__":
    main()
