#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Android boot image parser / validator (header v0, v1 and v2).

recovery.img uses the same container as boot.img; only the ramdisk differs.

Layout (all little-endian):

    v0: header | kernel | ramdisk | second | dt (optional, vendor)
    v1: header | kernel | ramdisk | second | recovery_dtbo (optional)
    v2: header | kernel | ramdisk | second | recovery_dtbo | dtb (optional)

Every section is padded to page_size.  Header fields:

    8..39   kernel_size, kernel_addr, ramdisk_size, ramdisk_addr,
            second_size, second_addr, tags_addr, page_size
    40      dt_size (v0) or header_version (v1/v2)
    44      os_version
    48      name[16]
    64      cmdline[512]
    576     id[32]
    1632    recovery_dtbo_size (u64, v1/v2)
    1640    recovery_dtbo_offset (u64, v1/v2)
    1648    header_size (u64, v1/v2)
    1656    dtb_size (u32, v2)
    1660    dtb_addr (u64, v2)

Supported ramdisk compression: gzip (stdlib), lzma/xz (stdlib), lz4 and zstd
only when the optional Python packages are installed.  Unsupported formats are
reported clearly instead of producing a false pass.

Usage:
    python bootimg.py IMAGE [IMAGE ...]
    python bootimg.py IMAGE --json
"""

import binascii
import hashlib
import json
import lzma
import struct
import sys
import zlib

MAGIC = b"ANDROID!"
GZIP_MAGIC = b"\x1f\x8b"
XZ_MAGIC = b"\xfd7zXZ\x00"
LZ4_MAGIC = b"\x04\x22\x4d\x18"        # standard frame
LZ4_LEGACY_MAGIC = b"\x02\x21\x4c\x18"  # `lz4 -l` / older Android
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


class BootImageError(Exception):
    pass


def align(value, page):
    if not value:
        return 0
    return (value + page - 1) // page * page


def parse_header(img):
    if len(img) < 608 or img[:8] != MAGIC:
        raise BootImageError("not an Android boot image (magic=%r)" % (img[:8],))

    (kernel_size, kernel_addr, ramdisk_size, ramdisk_addr,
     second_size, second_addr, tags_addr, page_size) = struct.unpack_from("<8I", img, 8)
    if page_size < 512 or page_size > 65536 or (page_size & (page_size - 1)):
        raise BootImageError("bad page_size %d" % page_size)

    head40 = struct.unpack_from("<I", img, 40)[0]
    os_version = struct.unpack_from("<I", img, 44)[0]
    # v0 repurposes offset 40 as dt_size.  Real dt_size of 1 or 2 bytes is
    # not a thing, so values 1/2 mean header_version.
    if head40 in (1, 2):
        header_version = head40
    else:
        header_version = 0

    name = img[48:64].split(b"\0", 1)[0].decode("latin-1", "replace")
    cmdline = img[64:576].split(b"\0", 1)[0].decode("latin-1", "replace")
    ident = img[576:608]

    header = {
        "kernel_size": kernel_size,
        "kernel_addr": kernel_addr,
        "ramdisk_size": ramdisk_size,
        "ramdisk_addr": ramdisk_addr,
        "second_size": second_size,
        "second_addr": second_addr,
        "tags_addr": tags_addr,
        "page_size": page_size,
        "header_version": header_version,
        "os_version": os_version,
        "name": name,
        "cmdline": cmdline,
        "id": ident,
        # v0 only
        "dt_size": 0,
        # v1/v2
        "recovery_dtbo_size": 0,
        "recovery_dtbo_offset": 0,
        "header_size": page_size,
        # v2 only
        "dtb_size": 0,
        "dtb_addr": 0,
    }

    if header_version == 0:
        header["dt_size"] = head40
    else:
        if len(img) < 1660:
            raise BootImageError("header v%d requires at least 1660 bytes" % header_version)
        (header["recovery_dtbo_size"],
         header["recovery_dtbo_offset"],
         header["header_size"]) = struct.unpack_from("<QQQ", img, 1632)
        if header_version >= 2:
            if len(img) < 1668:
                raise BootImageError("header v2 requires at least 1668 bytes")
            header["dtb_size"] = struct.unpack_from("<I", img, 1656)[0]
            header["dtb_addr"] = struct.unpack_from("<Q", img, 1660)[0]
    return header


def layout(img):
    """Return (header, [{name, offset, size, padded}, ...])."""
    header = parse_header(img)
    page = header["page_size"]
    offset = page
    sections = []

    def add(name, size):
        nonlocal offset
        padded = align(size, page)
        sections.append({"name": name, "offset": offset,
                         "size": size, "padded": padded})
        offset += padded

    add("kernel", header["kernel_size"])
    add("ramdisk", header["ramdisk_size"])
    add("second", header["second_size"])
    if header["header_version"] == 0:
        add("dt", header["dt_size"])
    else:
        add("recovery_dtbo", header["recovery_dtbo_size"])
        if header["header_version"] >= 2:
            add("dtb", header["dtb_size"])
    return header, sections


def section_data(img, name):
    _, sections = layout(img)
    for sec in sections:
        if sec["name"] == name:
            return img[sec["offset"]:sec["offset"] + sec["size"]]
    raise BootImageError("unknown section %r" % (name,))


def _ramdisk_bytes(img):
    header, sections = layout(img)
    ram = next(s for s in sections if s["name"] == "ramdisk")
    raw = img[ram["offset"]:ram["offset"] + ram["size"]]
    if not raw:
        raise BootImageError("ramdisk is empty")
    return raw, ram


def _gzip_decode(raw):
    dec = zlib.decompressobj(31)
    try:
        data = dec.decompress(raw) + dec.flush()
    except zlib.error as exc:
        raise BootImageError("gzip decompress failed: %s" % exc)
    return data, dec.eof, len(dec.unused_data)


def _lzma_decode(raw):
    last_error = None
    for fmt in (lzma.FORMAT_ALONE, lzma.FORMAT_AUTO, lzma.FORMAT_XZ):
        try:
            dec = lzma.LZMADecompressor(format=fmt)
            data = dec.decompress(raw)
            if data:
                return data, getattr(dec, "eof", True), len(getattr(dec, "unused_data", b""))
        except (lzma.LZMAError, ValueError) as exc:
            last_error = exc
    raise BootImageError("lzma/xz decompress failed: %s" % last_error)


def _lz4_decode(raw, legacy):
    try:
        if legacy:
            import lz4.block as block
            # Android legacy lz4 files are a sequence of blocks; the optional
            # lz4 package does not expose that stream format, so require CLI.
            raise ImportError
        import lz4.frame as frame
        return frame.decompress(raw), True, 0
    except ImportError:
        hint = "lz4 -l" if legacy else "lz4"
        raise BootImageError(
            "ramdisk is lz4-compressed; decode it with the '%s' command line "
            "tool, or install the 'lz4' Python package" % hint)


def _zstd_decode(raw):
    try:
        import zstandard
    except ImportError:
        raise BootImageError(
            "ramdisk is zstd-compressed; install 'zstandard' or decode with the "
            "'zstd' command line tool")
    dec = zstandard.ZstdDecompressor().decompressobj()
    data = dec.decompress(raw) + dec.flush()
    return data, True, 0


def decompress_ramdisk(img):
    """Inflate the ramdisk.

    Returns (data, info).  info always contains:
        offset, declared_size, stream_len, trailing_in_ramdisk, eof,
        out_len, format
    Trailing bytes inside the declared ramdisk_size are reported, not treated
    as an error: some vendor images round the size up past the stream.
    """
    raw, ram = _ramdisk_bytes(img)
    info = {
        "offset": ram["offset"],
        "declared_size": ram["size"],
        "stream_len": ram["size"],
        "trailing_in_ramdisk": 0,
        "eof": False,
        "out_len": 0,
        "format": "unknown",
    }

    if raw[:2] == GZIP_MAGIC:
        data, eof, unused = _gzip_decode(raw)
        info["format"] = "gzip"
        info["stream_len"] = ram["size"] - unused
        info["trailing_in_ramdisk"] = unused
        info["eof"] = eof
    elif raw[:4] in (LZ4_MAGIC, LZ4_LEGACY_MAGIC):
        data, eof, unused = _lz4_decode(raw, raw[:4] == LZ4_LEGACY_MAGIC)
        info["format"] = "lz4"
        info["eof"] = eof
        info["trailing_in_ramdisk"] = unused
    elif raw[:4] == ZSTD_MAGIC:
        data, eof, unused = _zstd_decode(raw)
        info["format"] = "zstd"
        info["eof"] = eof
        info["trailing_in_ramdisk"] = unused
    else:
        data, eof, unused = _lzma_decode(raw)
        info["format"] = "lzma"
        info["stream_len"] = ram["size"] - unused
        info["trailing_in_ramdisk"] = unused
        info["eof"] = eof

    info["out_len"] = len(data)
    return data, info


def gzip_footer_check(img, data, info):
    """Compare the stored gzip CRC32/ISIZE with the inflated data."""
    if info["format"] != "gzip":
        return None
    raw = img[info["offset"]:info["offset"] + info["declared_size"]]
    stream_len = info["stream_len"]
    if stream_len < 8:
        return None
    footer = raw[stream_len - 8:stream_len]
    crc_stored, isize_stored = struct.unpack("<II", footer)
    crc_calc = binascii.crc32(data) & 0xFFFFFFFF
    isize_calc = len(data) & 0xFFFFFFFF
    return {
        "footer": footer,
        "crc_stored": crc_stored,
        "crc_calc": crc_calc,
        "isize_stored": isize_stored,
        "isize_calc": isize_calc,
        "crc_ok": crc_stored == crc_calc,
        "isize_ok": isize_stored == isize_calc,
    }


def cpio_entries(data):
    """Parse a newc ('070701'/'070702') cpio archive into a list of entries."""
    entries = []
    pos = 0
    while pos + 110 <= len(data):
        if data[pos:pos + 6] not in (b"070701", b"070702"):
            break

        def field(index):
            start = pos + 6 + 8 * index
            return int(data[start:start + 8], 16)

        mode = field(1)
        size = field(6)
        namesize = field(11)
        name_start = pos + 110
        name = data[name_start:name_start + namesize - 1].decode("latin-1", "replace")
        data_start = align(name_start + namesize, 4)
        entries.append({"name": name, "mode": mode, "size": size})
        pos = align(data_start + size, 4)
        if name == "TRAILER!!!":
            break
    return entries


def verify_id(img):
    """Standard mkbootimg id = SHA1(kernel + ramdisk + second + dt).

    Header v1/v2 images normally carry an all-zero id.  Many vivo/MTK images
    carry a vendor signature instead, so a mismatch is informational, not fatal.
    """
    header, sections = layout(img)
    if header["header_version"] >= 1:
        return (header["id"] == b"\0" * 20), header["id"], b"\0" * 20
    blob = b"".join(img[s["offset"]:s["offset"] + s["size"]]
                    for s in sections if s["size"])
    calculated = hashlib.sha1(blob).digest()
    return calculated == header["id"], header["id"], calculated


def describe(img, path="<memory>"):
    header, sections = layout(img)
    ok, stored, calculated = verify_id(img)
    info = {
        "path": path,
        "size": len(img),
        "magic": img[:8],
        "sha1": hashlib.sha1(img).hexdigest(),
        "sha256": hashlib.sha256(img).hexdigest(),
        "header": header,
        "sections": sections,
        "id_ok": ok,
        "id_stored": stored.hex(),
        "id_calculated": calculated.hex(),
    }
    try:
        data, ram_info = decompress_ramdisk(img)
        info["ramdisk"] = ram_info
        info["gzip"] = gzip_footer_check(img, data, ram_info)
        info["cpio"] = cpio_entries(data)
    except BootImageError as exc:
        info["ramdisk_error"] = str(exc)
    return info


def to_json(info):
    """Convert describe() output into something json.dumps accepts."""
    out = dict(info)
    out["magic"] = info["magic"].hex()
    header = dict(info["header"])
    header["id"] = info["header"]["id"].hex()
    out["header"] = header
    if "gzip" in info and info["gzip"]:
        gz = dict(info["gzip"])
        gz["footer"] = gz["footer"].hex()
        out["gzip"] = gz
    return out


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    argv = [item for item in argv if item != "--json"]
    if not argv:
        print(__doc__)
        return 2

    status = 0
    results = []
    for path in argv:
        with open(path, "rb") as fh:
            img = fh.read()
        try:
            info = describe(img, path)
        except BootImageError as exc:
            print("%s: ERROR %s" % (path, exc))
            status = 1
            continue
        results.append(info)
        if as_json:
            continue

        h = info["header"]
        print("=" * 72)
        print("file    :", path)
        print("size    : %d (0x%x)" % (info["size"], info["size"]))
        print("sha1    :", info["sha1"])
        print("sha256  :", info["sha256"])
        print("version : %d" % h["header_version"])
        print("name    :", h["name"])
        print("cmdline :", h["cmdline"][:200])
        print("kernel  : %d" % h["kernel_size"])
        print("ramdisk : %d" % h["ramdisk_size"])
        print("second  : %d" % h["second_size"])
        if h["header_version"] == 0:
            print("dt      : %d   page: %d" % (h["dt_size"], h["page_size"]))
        else:
            print("dtbo    : %d   dtb: %d   page: %d"
                  % (h["recovery_dtbo_size"], h["dtb_size"], h["page_size"]))
        print("id      : %s%s" % (info["id_stored"][:64],
                                  "" if info["id_ok"] else "  (vendor signature / mismatch)"))
        for sec in info["sections"]:
            print("  %-13s offset=0x%08x size=%d" % (sec["name"], sec["offset"], sec["size"]))
        if "ramdisk_error" in info:
            print("ramdisk : ERROR", info["ramdisk_error"])
            status = 1
            continue
        ram = info["ramdisk"]
        print("ramdisk : format=%s out=%d eof=%s trailing=%d stream_len=%d"
              % (ram["format"], ram["out_len"], ram["eof"],
                 ram["trailing_in_ramdisk"], ram["stream_len"]))
        gz = info["gzip"]
        if gz:
            print("gzip crc: stored=%08x calc=%08x %s"
                  % (gz["crc_stored"], gz["crc_calc"], "OK" if gz["crc_ok"] else "MISMATCH"))
            print("gzip isz: stored=%d calc=%d %s"
                  % (gz["isize_stored"], gz["isize_calc"], "OK" if gz["isize_ok"] else "MISMATCH"))
        cpio = info["cpio"]
        print("cpio    : %d entries" % len(cpio))
        for want in ("etc/recovery.fstab", "sbin/recovery", "init.rc", "default.prop"):
            print("  %-24s %s" % (want, any(e["name"] == want for e in cpio)))

    if as_json:
        print(json.dumps([to_json(item) for item in results], indent=2, ensure_ascii=False))
    return status


if __name__ == "__main__":
    sys.exit(main())
