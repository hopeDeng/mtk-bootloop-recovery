#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Parse a GPT dump (gpt_main.bin, full disk dump, or backup GPT) and list
partitions with their real names, sectors and sizes.

This is how you find the device's actual BCB partition ("para" vs "misc"),
the recovery partition name, and whether a recovery partition exists at all
(some A/B or "recovery-in-boot" devices have none).

Usage:
    python partition_scan.py gpt_main.bin
    python partition_scan.py disk.img --json
    python partition_scan.py gpt_main.bin --filter boot,recovery,para,misc

Reading GPT does not modify anything.
"""

import argparse
import json
import struct
import sys

SECTOR = 512
SIGNATURE = b"EFI PART"


class GptError(Exception):
    pass


def utf16z(raw):
    end = raw.find(b"\x00\x00")
    if end >= 0:
        if end % 2:
            end += 1
        raw = raw[:end]
    return raw.decode("utf-16le", "replace").rstrip("\x00")


def find_gpt_header(data):
    """Return the offset of the primary GPT header, or raise."""
    pos = data.find(SIGNATURE)
    if pos < 0:
        raise GptError("no 'EFI PART' signature (not a GPT dump)")
    # A dump that starts at LBA 0 puts the header at 512.
    if pos == SECTOR and len(data) >= SECTOR * 3:
        return pos, 1
    # Otherwise trust the header's current_lba to locate itself.
    current_lba = struct.unpack_from("<Q", data, pos + 24)[0]
    if current_lba < 1:
        current_lba = 1
    return pos, current_lba


def parse_gpt(data):
    pos, current_lba = find_gpt_header(data)
    (revision, header_size, header_crc, reserved,
     cur, backup, first_usable, last_usable) = struct.unpack_from("<IIIIQQQQ", data, pos + 8)
    if header_size < 92 or header_size > 512:
        raise GptError("implausible GPT header size %d" % header_size)

    disk_guid = data[pos + 56:pos + 72].hex()
    entry_lba, count, entry_size = struct.unpack_from("<QII", data, pos + 72)
    if entry_size < 128 or entry_size > 4096:
        raise GptError("implausible partition entry size %d" % entry_size)
    if count > 4096:
        raise GptError("implausible partition entry count %d" % count)

    # Entries follow the header.  Using relative arithmetic copes with dumps
    # that start at the GPT (no MBR) as well as full-disk dumps.
    entry_off = pos + (entry_lba - current_lba) * SECTOR
    if entry_off < 0 or entry_off >= len(data):
        raise GptError("partition entries fall outside the dump")

    partitions = []
    for index in range(count):
        off = entry_off + index * entry_size
        if off + entry_size > len(data):
            break
        entry = data[off:off + entry_size]
        if entry[:16] == b"\x00" * 16:
            continue
        first, last = struct.unpack_from("<QQ", entry, 32)
        attrs = struct.unpack_from("<Q", entry, 48)[0]
        name = utf16z(entry[56:entry_size])
        partitions.append({
            "index": index,
            "name": name,
            "first_lba": first,
            "last_lba": last,
            "sectors": last - first + 1,
            "bytes": (last - first + 1) * SECTOR,
            "offset": first * SECTOR,
            "type_guid": entry[:16].hex(),
            "attrs": attrs,
        })
    return {
        "signature_offset": pos,
        "current_lba": cur,
        "backup_lba": backup,
        "first_usable_lba": first_usable,
        "last_usable_lba": last_usable,
        "disk_guid": disk_guid,
        "entry_lba": entry_lba,
        "entry_count": count,
        "entry_size": entry_size,
        "partitions": partitions,
    }


def human_size(value):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit == "B":
                return "%d %s" % (value, unit)
            return "%.2f %s" % (value, unit)
        value /= 1024.0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("image", help="GPT dump (gpt_main.bin / disk image)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--filter", help="comma separated name substrings")
    args = parser.parse_args(argv)

    with open(args.image, "rb") as fh:
        data = fh.read()

    try:
        table = parse_gpt(data)
    except GptError as exc:
        print("ERROR:", exc)
        return 1

    wanted = None
    if args.filter:
        wanted = [item.strip().lower() for item in args.filter.split(",") if item.strip()]
        table["partitions"] = [p for p in table["partitions"]
                               if any(w in p["name"].lower() for w in wanted)]

    if args.json:
        print(json.dumps(table, indent=2, ensure_ascii=False))
        return 0

    print("file    :", args.image)
    print("size    : %d (%s)" % (len(data), human_size(len(data))))
    print("disk    : %s" % table["disk_guid"])
    print("sectors : entry_count=%d entry_size=%d entry_lba=%d"
          % (table["entry_count"], table["entry_size"], table["entry_lba"]))
    print()
    print("%-3s %-18s %-12s %-12s %-10s %s"
          % ("#", "name", "first", "last", "size", "bytes"))
    for part in table["partitions"]:
        print("%-3d %-18s %-12d %-12d %-10s %d"
              % (part["index"], part["name"], part["first_lba"], part["last_lba"],
                 human_size(part["bytes"]), part["bytes"]))

    names = {part["name"] for part in table["partitions"]}
    hints = []
    if "recovery" not in names:
        hints.append("no 'recovery' partition: this may be an A/B or "
                     "recovery-in-boot device (recovery is in 'boot' ramdisk)")
    for candidate in ("para", "misc"):
        if candidate in names:
            hints.append("BCB candidate: %s" % candidate)
    if hints:
        print()
        for hint in hints:
            print("note:", hint)
    return 0


if __name__ == "__main__":
    sys.exit(main())
