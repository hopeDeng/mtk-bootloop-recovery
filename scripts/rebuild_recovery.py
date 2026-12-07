#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rebuild recovery.img from an OTA's IMGDIFF2 patch + the matching source image.

The source image is normally the OTA's boot.img.  On devices whose OTA patch
is relative to a previous recovery.img, pass that file with --boot instead
(the container layout is identical).

    python rebuild_recovery.py \
        --boot boot.img \
        --patch recovery-from-boot.p \
        --bonus recovery-resource.dat \
        --out recovery.img \
        --expect-size 22047632 \
        --expect-sha1 a5980ff9d437178c4acf8ce00b8760074bc8ac88

    # expected values can come from a model profile:
    python rebuild_recovery.py --profile pd1718 \
        --boot boot.img --patch recovery-from-boot.p \
        --bonus recovery-resource.dat --out recovery.img

Exit codes: 0 = rebuilt and (if expectations given) matched
            1 = rebuilt but verification failed  -> DO NOT FLASH
            2 = usage / parse error
"""

import argparse
import gzip
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootimg
import imgdiff2

try:
    import device_profile
except ImportError:  # pragma: no cover - only when scripts dir is missing
    device_profile = None


def read_maybe_compressed(path, limit=None):
    with open(path, "rb") as fh:
        data = fh.read() if limit is None else fh.read(limit)
    if data[:2] == b"\x1f\x8b":
        print("note     : %s is gzip-compressed, decompressing" % path)
        data = gzip.decompress(data)
    return data


def apply_profile(args):
    """Fill expectation placeholders from a profile (explicit args win)."""
    if not args.profile:
        return
    if device_profile is None:
        raise SystemExit("device_profile.py not found next to this script")
    profile, path = device_profile.load_profile(args.profile)
    rec = profile.get("recovery") or {}
    print("profile  : %s (%s)" % (profile.get("id"), path))
    if args.expect_size is None and rec.get("expected_size"):
        args.expect_size = int(rec["expected_size"])
        print("profile  : expect-size = %d" % args.expect_size)
    if not args.expect_sha1 and rec.get("expected_sha1"):
        args.expect_sha1 = rec["expected_sha1"]
        print("profile  : expect-sha1 = %s" % args.expect_sha1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--boot", "--source", dest="boot",
                        help="source image from the SAME OTA/build (usually boot.img)")
    parser.add_argument("--patch", required=True, help="recovery-from-boot.p (IMGDIFF2, raw or gzip)")
    parser.add_argument("--bonus", help="recovery-resource.dat (bonus data)")
    parser.add_argument("--out", required=True, help="output recovery image")
    parser.add_argument("--expect-size", type=int, help="expected output size")
    parser.add_argument("--expect-sha1", help="expected output SHA1 (from install-recovery.sh)")
    parser.add_argument("--profile", help="model profile id/path for expected size + SHA1")
    parser.add_argument("--tolerate-short-src", action="store_true",
                        help="forensics only: inflate past src_len")
    args = parser.parse_args(argv)

    if not args.boot:
        parser.error("--boot/--source is required")
    apply_profile(args)

    source = read_maybe_compressed(args.boot)
    patch = read_maybe_compressed(args.patch)
    bonus = b""
    if args.bonus:
        bonus = read_maybe_compressed(args.bonus)

    print("source   : %s (%d bytes)" % (args.boot, len(source)))
    print("patch    : %s (%d bytes)" % (args.patch, len(patch)))
    if args.bonus:
        print("bonus    : %s (%d bytes)" % (args.bonus, len(bonus)))

    try:
        header = bootimg.parse_header(source)
        print("container: version=%d kernel=%d ramdisk=%d page=%d"
              % (header["header_version"], header["kernel_size"],
                 header["ramdisk_size"], header["page_size"]))
        chunks = imgdiff2.parse_chunks(patch)
        print("chunks   : %d (%s)" % (len(chunks),
                                      ", ".join(c["type_name"] for c in chunks)))
        for chunk in chunks:
            if chunk["type"] == imgdiff2.CHUNK_DEFLATE:
                print("  deflate chunk %d: src=0x%x+0x%x expanded=%d target=%d"
                      % (chunk["index"], chunk["src_start"], chunk["src_len"],
                         chunk["expanded_len"], chunk["target_len"]))

        output, stats = imgdiff2.apply_imgdiff2(
            source, patch, bonus, strict=not args.tolerate_short_src)
    except (bootimg.BootImageError, imgdiff2.ImgdiffError) as exc:
        print("ERROR:", exc)
        return 2

    with open(args.out, "wb") as fh:
        fh.write(output)

    size = len(output)
    sha1 = hashlib.sha1(output).hexdigest()
    sha256 = hashlib.sha256(output).hexdigest()
    print("rebuilt  : %s (%d bytes)" % (args.out, size))
    print("sha1     :", sha1)
    print("sha256   :", sha256)

    for stat in stats:
        if stat["type"] == "deflate" and not stat.get("target_len_ok", True):
            print("WARNING  : chunk %d patched data is %d bytes, patch expects %d"
                  % (stat["chunk"], stat["new_size"], stat["target_len"]))
            print("           The patch and the source image do not belong together.")

    failures = []
    if args.expect_size is not None and size != args.expect_size:
        failures.append("size %d != expected %d" % (size, args.expect_size))
    if args.expect_sha1 and sha1.lower() != args.expect_sha1.lower():
        failures.append("sha1 %s != expected %s" % (sha1, args.expect_sha1))

    try:
        info = bootimg.describe(output, args.out)
    except bootimg.BootImageError as exc:
        failures.append("output is not a valid boot image: %s" % exc)
        info = None

    if info:
        print("header   : version=%d name=%r page=%d kernel=%d ramdisk=%d"
              % (info["header"]["header_version"], info["header"]["name"],
                 info["header"]["page_size"], info["header"]["kernel_size"],
                 info["header"]["ramdisk_size"]))
        print("cmdline  :", info["header"]["cmdline"][:200])
        if "ramdisk_error" in info:
            failures.append("ramdisk invalid: %s" % info["ramdisk_error"])
        else:
            ram = info["ramdisk"]
            gz = info["gzip"]
            print("ramdisk  : format=%s out=%d eof=%s crc=%s isize=%s"
                  % (ram["format"], ram["out_len"], ram["eof"],
                     ("OK" if gz["crc_ok"] else "MISMATCH") if gz else "n/a",
                     ("OK" if gz["isize_ok"] else "MISMATCH") if gz else "n/a"))
            if not ram["eof"]:
                failures.append("ramdisk stream incomplete")
            if gz and not (gz["crc_ok"] and gz["isize_ok"]):
                failures.append("gzip footer CRC/ISIZE mismatch")
            print("cpio     : %d entries" % len(info["cpio"]))

    if failures:
        print("\nVERIFICATION FAILED:")
        for item in failures:
            print("  -", item)
        print("DO NOT FLASH %s" % args.out)
        return 1

    print("\nOK: image verified. Safe to flash once the device partition is backed up.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
