#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inspect or clear the Android bootloader control block (BCB) in misc/para.

A bootloop that starts right after a failed recovery flash is often just the
BCB still saying "boot-recovery": the bootloader keeps rebooting into a broken
recovery.  Clearing the BCB makes it boot Android normally again.

AOSP struct bootloader_message (little-endian):

    command[32]     0x000  e.g. "boot-recovery"
    status[32]      0x020
    recovery[768]   0x040  e.g. "--wipe_data"
    stage[32]       0x340
    reserved[1184]  0x360

MTK "para" (512 KiB) stores this block at offset 0; ENV/other vendor data
lives further in and must be preserved.  Qualcomm uses "misc".  Some devices
put the BCB at a non-zero offset - pass --offset.

The tool never edits the input file.  --clear writes a new file with
[offset, offset+size) zeroed (default 0x400 bytes at offset 0).

Usage:
    python clear_misc_bcb.py para.bin
    python clear_misc_bcb.py para.bin --clear --out para_cleared.bin
    python clear_misc_bcb.py misc.bin --offset 0x800 --clear --out misc_fixed.bin
    python clear_misc_bcb.py para.bin --profile pd1718 --clear --out fixed.bin

Exit codes: 0 = clean / cleared, 1 = needs attention, 2 = usage error.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import device_profile
except ImportError:  # pragma: no cover
    device_profile = None

BOOT_COMMANDS = (
    b"boot-recovery",
    b"bootonce-bootloader",
    b"bootonce-recovery",
    b"boot-fastboot",
    b"boot-bootloader",
)

BCB_TEXT_SIZE = 0x400  # command + status + recovery + stage


def parse_bcb(buf, offset=0):
    def text(start, length):
        field = bytes(buf[offset + start:offset + start + length])
        return field.split(b"\0", 1)[0]

    return {
        "command": text(0x000, 32),
        "status": text(0x020, 32),
        "recovery": text(0x040, 768),
        "stage": text(0x340, 32),
    }


def nonzero_runs(buf, start, end, limit=50):
    runs = []
    run_start = None
    for index in range(start, min(end, len(buf))):
        if buf[index]:
            if run_start is None:
                run_start = index
        elif run_start is not None:
            runs.append((run_start, index))
            run_start = None
            if len(runs) >= limit:
                break
    if run_start is not None and len(runs) < limit:
        runs.append((run_start, min(end, len(buf))))
    return runs


def apply_profile(args):
    if not args.profile:
        return
    if device_profile is None:
        raise SystemExit("device_profile.py not found next to this script")
    profile, path = device_profile.load_profile(args.profile)
    bcb = profile.get("bcb") or {}
    print("profile : %s (%s)" % (profile.get("id"), path))
    if args.offset is None:
        args.offset = int(bcb.get("offset", 0))
    if args.size is None:
        args.size = int(bcb.get("clear_size", BCB_TEXT_SIZE))
    if not args.partition:
        args.partition = bcb.get("partition", "")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", help="misc or para partition dump")
    parser.add_argument("--clear", action="store_true", help="write a cleared copy")
    parser.add_argument("--out", help="output path for --clear")
    parser.add_argument("--offset", type=lambda s: int(s, 0),
                        help="BCB offset (default 0, or profile)")
    parser.add_argument("--size", type=lambda s: int(s, 0),
                        help="bytes to zero from offset (default 0x400, or profile)")
    parser.add_argument("--partition", help="partition name, display only (para/misc)")
    parser.add_argument("--profile", help="model profile id/path for offset/size")
    parser.add_argument("--force", action="store_true",
                        help="clear even if command is not a known boot command")
    args = parser.parse_args(argv)

    apply_profile(args)
    if args.offset is None:
        args.offset = 0
    if args.size is None:
        args.size = BCB_TEXT_SIZE

    with open(args.image, "rb") as fh:
        data = bytearray(fh.read())

    if len(data) < args.offset + BCB_TEXT_SIZE:
        print("ERROR: %s is smaller than offset 0x%x + 0x%x"
              % (args.image, args.offset, BCB_TEXT_SIZE))
        return 2

    bcb = parse_bcb(data, args.offset)
    print("file    :", args.image)
    if args.partition:
        print("partition:", args.partition)
    print("size    : %d (0x%x)" % (len(data), len(data)))
    print("offset  : 0x%x" % args.offset)
    print("command : %r" % bcb["command"])
    print("status  : %r" % bcb["status"])
    print("recovery: %r" % bcb["recovery"][:120])
    print("stage   : %r" % bcb["stage"])

    dirty = any(bcb[key] for key in ("command", "status", "recovery", "stage"))
    if not dirty:
        print("\nBCB is empty (clean). Nothing to do.")
        return 0

    known = any(bcb["command"].startswith(cmd) for cmd in BOOT_COMMANDS)
    if bcb["command"] and not known:
        print("\nWARNING: command %r is not a known Android boot command."
              % bcb["command"])

    if not args.clear:
        print("\nBCB is dirty. Re-run with --clear --out <file> to produce a fixed copy.")
        return 1

    if not known and not args.force:
        print("\nRefusing to clear an unknown command. Re-run with --force if you are sure.")
        return 1
    if not args.out:
        print("\nERROR: --clear requires --out")
        return 2

    size = max(0x20, min(args.size, len(data) - args.offset))
    preserved = nonzero_runs(data, args.offset + size, len(data))
    cleared = bytearray(data)
    cleared[args.offset:args.offset + size] = b"\0" * size
    with open(args.out, "wb") as fh:
        fh.write(cleared)

    print("\ncleared : %d bytes (0x%x) at offset 0x%x" % (size, size, args.offset))
    print("written :", args.out)
    preserved_bytes = sum(end - start for start, end in preserved)
    print("preserved: %d nonzero bytes in %d regions after 0x%x"
          % (preserved_bytes, len(preserved), args.offset + size))
    for start, end in preserved[:10]:
        print("  0x%06x..0x%06x (%d bytes)" % (start, end, end - start))
    print("\nVerify with: python clear_misc_bcb.py %s --offset 0x%x"
          % (args.out, args.offset))
    print("Write back with mtkclient, e.g.:")
    print("  python mtk w %s %s" % (args.partition or "para", args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
