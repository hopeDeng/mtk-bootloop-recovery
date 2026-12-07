#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Summarize an MTK expdb partition dump: boot reason, panics, resets.

expdb survives reboots and usually holds the last boot reason, kernel panic
traces and LK logs.  It is the fastest way to tell WHY a device rebooted
(watchdog? power key? recovery hang?).

Usage:
    python expdb_report.py expdb.bin
    python expdb_report.py expdb.bin --all
"""

import argparse
import sys

KEYWORDS = (
    "panic", "watchdog", "wdt", "reset", "reboot", "boot reason", "bootreason",
    "boot mode", "bootmode", "recovery", "kernel", "fatal", "exception",
    "abort", "assert", "preloader", "lk", "uboot", "brom", "dram", "emmc",
    "storage", "ext4", "f2fs", "corrupt", "fail", "error", "invalid",
    "charging", "battery", "vivo", "mt6763", "signature", "verify", "secure",
)


def ascii_strings(data, min_len=6, max_count=200000):
    out = []
    current = bytearray()
    start = 0
    for index, value in enumerate(data):
        if 32 <= value < 127 or value in (9, 10, 13):
            if not current:
                start = index
            current.append(value)
        else:
            if len(current) >= min_len:
                out.append((start, current.decode("latin-1")))
                if len(out) >= max_count:
                    return out
            current = bytearray()
    if len(current) >= min_len:
        out.append((start, current.decode("latin-1")))
    return out


def is_filler(text):
    """Skip padding runs such as 'MMMM....' or '====....'."""
    body = "".join(text.split())
    if len(body) < 12:
        return False
    head = body[:32]
    if len(set(head)) == 1:
        return True
    distinct = len(set(body))
    if distinct <= 2 and len(body) > 12:
        return True
    for char in set(body):
        if body.count(char) > len(body) * 0.9:
            return True
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image")
    parser.add_argument("--all", action="store_true", help="print every filtered string")
    parser.add_argument("--max", type=int, default=200, help="max lines (default 200)")
    args = parser.parse_args(argv)

    with open(args.image, "rb") as fh:
        data = fh.read()

    nonzero = sum(1 for b in data if b)
    print("file    :", args.image)
    print("size    : %d (0x%x)" % (len(data), len(data)))
    print("nonzero : %d bytes (%.1f%%)" % (nonzero, 100.0 * nonzero / max(1, len(data))))

    strings = ascii_strings(data)
    print("strings : %d (>=6 chars)" % len(strings))

    matches = []
    seen = set()
    for offset, text in strings:
        if is_filler(text):
            continue
        low = text.lower()
        if any(keyword in low for keyword in KEYWORDS):
            key = text.strip()
            if key in seen:
                continue
            seen.add(key)
            matches.append((offset, text))

    print("matches : %d" % len(matches))
    limit = len(matches) if args.all else args.max
    for offset, text in matches[:limit]:
        line = text.replace("\r", " ").replace("\n", " | ")
        print("  0x%06x  %s" % (offset, line[:220]))
    if len(matches) > limit:
        print("  ... %d more (use --all)" % (len(matches) - limit))
    return 0


if __name__ == "__main__":
    sys.exit(main())
