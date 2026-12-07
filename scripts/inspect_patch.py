#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Inspect an IMGDIFF2 patch (recovery-from-boot.p), and compare two patches.

This is the tool that reveals the classic trap: the patch shipped in
/system and the patch inside the OTA can point at slightly different
source images.

Usage:
    python inspect_patch.py --patch recovery-from-boot.p
    python inspect_patch.py --patch device.p --compare ota.p
"""

import argparse
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import imgdiff2


def dump(path):
    with open(path, "rb") as fh:
        patch = fh.read()
    print("=" * 72)
    print("patch  :", path)
    print("size   : %d" % len(patch))
    print("sha256 :", hashlib.sha256(patch).hexdigest())
    chunks = imgdiff2.parse_chunks(patch)
    print("chunks : %d" % len(chunks))
    for ch in chunks:
        base = "  chunk %d %-7s" % (ch["index"], ch["type_name"])
        if ch["type"] == imgdiff2.CHUNK_RAW:
            print(base + " len=%d" % ch["data_len"])
            continue
        print(base + " src=0x%x+0x%x patch@0x%x"
              % (ch["src_start"], ch["src_len"], ch["patch_off"]))
        if ch["type"] == imgdiff2.CHUNK_DEFLATE:
            print("           expanded=%d target=%d params=%d,%d,%d,%d,%d"
                  % (ch["expanded_len"], ch["target_len"], ch["level"],
                     ch["method"], ch["window_bits"], ch["mem_level"],
                     ch["strategy"]))
        try:
            _, _, new_size = imgdiff2.bsdiff_header(patch[ch["patch_off"]:])
            print("           bsdiff new_size=%d" % new_size)
        except imgdiff2.ImgdiffError as exc:
            print("           bsdiff: %s" % exc)
    return chunks


def compare(path_a, path_b):
    chunks_a = dump(path_a)
    chunks_b = dump(path_b)
    print("=" * 72)
    print("DIFF: %s  ->  %s" % (path_a, path_b))
    if len(chunks_a) != len(chunks_b):
        print("  chunk count differs: %d vs %d" % (len(chunks_a), len(chunks_b)))
    for a, b in zip(chunks_a, chunks_b):
        keys = ["type", "src_start", "src_len", "expanded_len", "target_len",
                "level", "method", "window_bits", "mem_level", "strategy"]
        changes = []
        for key in keys:
            if a.get(key) != b.get(key):
                changes.append("%s: %r -> %r" % (key, a.get(key), b.get(key)))
        if changes:
            print("  chunk %d %s" % (a["index"], a["type_name"]))
            for change in changes:
                print("    " + change)
    if not any(a.get(k) != b.get(k)
               for a, b in zip(chunks_a, chunks_b)
               for k in ("type", "src_start", "src_len", "expanded_len",
                         "target_len", "level", "method", "window_bits",
                         "mem_level", "strategy")):
        print("  chunk tables are identical")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--patch", required=True, help="IMGDIFF2 file")
    parser.add_argument("--compare", help="second IMGDIFF2 file to compare against")
    args = parser.parse_args(argv)

    if args.compare:
        compare(args.patch, args.compare)
    else:
        dump(args.patch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
