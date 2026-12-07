#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Recover the expected recovery/boot size + SHA1 from an OTA system image.

`/system/bin/install-recovery.sh` is a tiny shell script.  Its text survives
verbatim inside system.new.dat / system.img, so a byte scan finds it even
without root or a loop mount:

    applypatch -c EMMC:/dev/block/platform/bootdevice/by-name/recovery:SIZE:SHA1
    applypatch -b .../recovery-resource.dat \
        EMMC:.../boot:BSIZE:BSHA1 EMMC:.../recovery RSIZE:RSHA1 \
        BSHA1:/system/recovery-from-boot.p

The recovery SIZE/SHA1 is the value the device itself uses to decide whether
the recovery partition is correct.  Use it to validate a rebuild.

Usage:
    python expected_sha1.py system.new.dat
    python expected_sha1.py system.img
"""

import mmap
import os
import re
import sys

PATTERN = re.compile(
    rb"EMMC:/dev/block/[^\s\"']*by-name/(recovery|boot):(\d+):([0-9a-fA-F]{40})")


def scan(path):
    size = os.path.getsize(path)
    print("scan   : %s (%d bytes)" % (path, size))
    found = {}
    with open(path, "rb") as fh:
        with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            pos = 0
            hits = 0
            while True:
                pos = mm.find(b"applypatch", pos)
                if pos < 0:
                    break
                hits += 1
                start = max(0, pos - 512)
                end = min(len(mm), pos + 1600)
                window = mm[start:end]
                for match in PATTERN.finditer(window):
                    name = match.group(1).decode()
                    length = int(match.group(2))
                    sha1 = match.group(3).decode().lower()
                    found.setdefault(name, set()).add((length, sha1))
                pos += len(b"applypatch")

    if not found:
        print("no install-recovery.sh EMMC:...:size:sha1 strings found.")
        print("Tip: scan system.new.dat / system.img, not the outer OTA zip.")
        return 1

    print("applypatch hits: %d" % hits)
    for name in sorted(found):
        for length, sha1 in sorted(found[name]):
            print("  %-8s size=%d sha1=%s" % (name, length, sha1))

    recovery = found.get("recovery")
    if recovery:
        length, sha1 = sorted(recovery)[0]
        print("\nValidate a rebuild with:")
        print("  python rebuild_recovery.py ... --expect-size %d --expect-sha1 %s"
              % (length, sha1))
        print("  python verify_recovery.py recovery.img --expect-size %d --expect-sha1 %s"
              % (length, sha1))
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    status = 0
    for path in argv[1:]:
        status |= scan(path)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv))
