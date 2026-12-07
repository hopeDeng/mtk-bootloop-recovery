#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert an Android sparse data file (system.new.dat) + transfer list to a
raw ext4 image, so 7-Zip can extract recovery-from-boot.p.

Derived from xpirt/luxi78/howellzhu sdat2img (public domain / Apache-2.0).

Usage:
    python sdat2img.py system.transfer.list system.new.dat system.img

Then:
    7z x system.img recovery-from-boot.p etc/recovery-resource.dat
"""

import sys

BLOCK_SIZE = 4096
CHUNK_BLOCKS = 1024  # write in 4 MiB chunks


def rangeset(text):
    values = [int(item) for item in text.split(",")]
    if len(values) != values[0] + 1:
        raise ValueError("bad rangeset: %r" % text)
    return [(values[i], values[i + 1]) for i in range(1, len(values) - 1, 2)]


def parse_transfer_list(path):
    with open(path, "r", encoding="utf-8") as fh:
        version = int(fh.readline())
        new_blocks = int(fh.readline())
        if version >= 2:
            fh.readline()  # block size
            fh.readline()  # total blocks
        commands = []
        for line in fh:
            parts = line.split(" ")
            if parts[0] in ("erase", "new", "zero"):
                commands.append((parts[0], rangeset(parts[1].strip())))
    return version, new_blocks, commands


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    transfer_list, new_data, output = argv[1:]

    version, new_blocks, commands = parse_transfer_list(transfer_list)
    print("transfer list version %d, new_blocks %d, commands %d"
          % (version, new_blocks, len(commands)))

    pairs = [pair for _, ranges in commands for pair in ranges]
    if not pairs:
        print("no new/zero ranges")
        return 1
    max_block = max(pair[1] for pair in pairs)
    max_size = max_block * BLOCK_SIZE

    done = 0
    with open(new_data, "rb") as src, open(output, "wb") as dst:
        for command, ranges in commands:
            if command != "new":
                continue
            for begin, end in ranges:
                dst.seek(begin * BLOCK_SIZE)
                remaining = end - begin
                while remaining > 0:
                    count = min(remaining, CHUNK_BLOCKS)
                    data = src.read(count * BLOCK_SIZE)
                    if len(data) != count * BLOCK_SIZE:
                        raise ValueError("new.dat is shorter than the transfer list")
                    dst.write(data)
                    remaining -= count
                done += end - begin
        if dst.tell() < max_size:
            dst.truncate(max_size)

    print("done: %s (%d blocks, %d bytes)" % (output, done, max_size))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
