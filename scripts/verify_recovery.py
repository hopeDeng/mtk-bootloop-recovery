#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Validate a boot/recovery image before flashing.

Checks:
  * ANDROID! magic and sane header (v0/v1/v2)
  * ramdisk inflates completely (gzip/lzma; lz4/zstd if libs present)
  * stored gzip CRC32 / ISIZE match the inflated data (gzip only)
  * ramdisk is a newc cpio with recovery entries
  * optional expected size / SHA1 (from install-recovery.sh or a profile)

Usage:
    python verify_recovery.py recovery.img
    python verify_recovery.py recovery.img --expect-size 22047632 \
        --expect-sha1 a5980ff9d437178c4acf8ce00b8760074bc8ac88
    python verify_recovery.py recovery.img --profile pd1718

Exit codes: 0 = all checks passed, 1 = a hard check failed, 2 = usage error.
"""

import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import bootimg

try:
    import device_profile
except ImportError:  # pragma: no cover
    device_profile = None

REQUIRED_CPIO = ("etc/recovery.fstab", "sbin/recovery")


def apply_profile(args):
    if not args.profile:
        return
    if device_profile is None:
        raise SystemExit("device_profile.py not found next to this script")
    profile, path = device_profile.load_profile(args.profile)
    rec = profile.get("recovery") or {}
    print("profile: %s (%s)" % (profile.get("id"), path))
    if args.expect_size is None and rec.get("expected_size"):
        args.expect_size = int(rec["expected_size"])
    if not args.expect_sha1 and rec.get("expected_sha1"):
        args.expect_sha1 = rec["expected_sha1"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image")
    parser.add_argument("--expect-size", type=int)
    parser.add_argument("--expect-sha1")
    parser.add_argument("--profile", help="model profile id/path for expected size + SHA1")
    parser.add_argument("--require", action="append", default=[],
                        help="extra cpio path that must exist (repeatable)")
    parser.add_argument("--json", action="store_true", help="machine-readable result")
    args = parser.parse_args(argv)

    with open(args.image, "rb") as fh:
        img = fh.read()

    result = {
        "file": args.image,
        "size": len(img),
        "sha1": hashlib.sha1(img).hexdigest(),
        "sha256": hashlib.sha256(img).hexdigest(),
        "failures": [],
        "checks": {},
    }
    failures = result["failures"]

    if not args.json:
        apply_profile(args)

    def fail(message):
        failures.append(message)

    if len(img) < 2048 or img[:8] != bootimg.MAGIC:
        fail("not an ANDROID! boot image (magic %s)" % img[:8].hex(" "))
        return finish(result, args.json)

    try:
        info = bootimg.describe(img, args.image)
    except bootimg.BootImageError as exc:
        fail(str(exc))
        return finish(result, args.json)

    h = info["header"]
    result.update({
        "header_version": h["header_version"],
        "name": h["name"],
        "cmdline": h["cmdline"],
        "kernel_size": h["kernel_size"],
        "ramdisk_size": h["ramdisk_size"],
        "second_size": h["second_size"],
        "dt_size": h["dt_size"],
        "dtb_size": h["dtb_size"],
        "page_size": h["page_size"],
        "id_ok": info["id_ok"],
    })

    if args.expect_size is not None and len(img) != args.expect_size:
        fail("size %d != expected %d" % (len(img), args.expect_size))
    if args.expect_sha1 and result["sha1"].lower() != args.expect_sha1.lower():
        fail("sha1 mismatch (expected %s)" % args.expect_sha1)

    names = set()
    if "ramdisk_error" in info:
        fail("ramdisk does not inflate: %s" % info["ramdisk_error"])
    else:
        ram = info["ramdisk"]
        result["ramdisk"] = ram
        if not ram["eof"]:
            fail("ramdisk stream is incomplete (%s)" % ram["format"])
        gz = info["gzip"]
        if gz:
            result["gzip"] = {k: gz[k] for k in ("crc_stored", "crc_calc",
                                                 "isize_stored", "isize_calc",
                                                 "crc_ok", "isize_ok")}
            if not gz["crc_ok"]:
                fail("gzip CRC32 mismatch (truncated/corrupt stream)")
            if not gz["isize_ok"]:
                fail("gzip ISIZE mismatch")

        cpio = info["cpio"]
        result["cpio_entries"] = len(cpio)
        names = {entry["name"] for entry in cpio}
        result["cpio_sample"] = {name: (name in names) for name in
                                 ("etc/recovery.fstab", "sbin/recovery",
                                  "init.rc", "default.prop")}
        if not cpio:
            fail("ramdisk is not a newc cpio archive")
        elif not any(name in names for name in REQUIRED_CPIO):
            fail("cpio has neither etc/recovery.fstab nor sbin/recovery")
        for want in args.require:
            result["cpio_sample"][want] = want in names
            if want not in names:
                fail("missing cpio entry %s" % want)

    if not args.json:
        print("file   :", args.image)
        print("size   : %d (0x%x)" % (len(img), len(img)))
        print("sha1   :", result["sha1"])
        print("sha256 :", result["sha256"])
        print("version:", h["header_version"])
        print("name   :", h["name"])
        print("cmdline:", h["cmdline"][:200])
        print("layout : kernel=%d ramdisk=%d second=%d dt=%d dtb=%d page=%d"
              % (h["kernel_size"], h["ramdisk_size"], h["second_size"],
                 h["dt_size"], h["dtb_size"], h["page_size"]))
        if not info["id_ok"]:
            print("header : id mismatch (vendor signature, normally fine)")
        if "ramdisk_error" in info:
            print("ramdisk: ERROR", info["ramdisk_error"])
        else:
            ram = info["ramdisk"]
            print("ramdisk: format=%s out=%d eof=%s stream=%d trailing=%d"
                  % (ram["format"], ram["out_len"], ram["eof"],
                     ram["stream_len"], ram["trailing_in_ramdisk"]))
            gz = info["gzip"]
            if gz:
                print("crc    : stored=%08x calc=%08x %s"
                      % (gz["crc_stored"], gz["crc_calc"],
                         "OK" if gz["crc_ok"] else "MISMATCH"))
                print("isize  : stored=%d calc=%d %s"
                      % (gz["isize_stored"], gz["isize_calc"],
                         "OK" if gz["isize_ok"] else "MISMATCH"))
            print("cpio   : %d entries" % len(info["cpio"]))
            for name, present in result.get("cpio_sample", {}).items():
                print("  %-24s %s" % (name, "yes" if present else "-"))

    return finish(result, args.json)


def finish(result, as_json):
    if as_json:
        result["ok"] = not result["failures"]
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["ok"] else 1
    if result["failures"]:
        print("\nFAILED:")
        for item in result["failures"]:
            print("  -", item)
        return 1
    print("\nOK: image structure is valid.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
