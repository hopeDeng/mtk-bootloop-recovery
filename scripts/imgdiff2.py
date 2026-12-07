#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IMGDIFF2 applier (Android OTA incremental block patches).

Reference: bootable/recovery/applypatch/imgpatch.cpp and
           bootable/recovery/applypatch/imgdiff.cpp

On-disk format (IMGDIFF2):

    "IMGDIFF2"
    u32 num_chunks
    for each chunk:
        u32 type            ; 0=NORMAL 1=GZIP(IMGDIFF1) 2=DEFLATE 3=RAW
        NORMAL:  u64 src_start, u64 src_len, u64 patch_offset
        DEFLATE: u64 src_start, u64 src_len, u64 patch_offset,
                 u64 source_uncompressed_len, u64 target_len,
                 u32 level, u32 method, u32 window_bits,
                 u32 mem_level, u32 strategy
        RAW:     u32 len, u8 data[len]
    then one BSDIFF40 stream per non-RAW chunk, concatenated in order.

The chunk type numbering above matches the comment in AOSP imgdiff.cpp:
    chunk type (4) [CHUNK_{NORMAL, GZIP, DEFLATE, RAW}]

A DEFLATE chunk stores:
    * src_start/src_len  : compressed bytes in the SOURCE image
    * source_uncompressed_len : inflated source length + bonus length
    * target_len         : length of the patched, recompressed bytes
    * level/method/window_bits/mem_level/strategy : zlib params used to
      recompress the patched data.  They MUST match the target exactly or
      the result will not hash to the expected image.

Strictness matters: a patch generated from a DIFFERENT boot.img may still
"work" if the deflate input is allowed to run past src_len, and produce a
plausible but wrong image.  Default here is strict; always verify the output
SHA1 against the expected value from the OTA.
"""

import bz2
import struct
import zlib

CHUNK_NORMAL = 0
CHUNK_GZIP = 1      # IMGDIFF1 only, never emitted by IMGDIFF2
CHUNK_DEFLATE = 2
CHUNK_RAW = 3

_TYPE_NAMES = {
    CHUNK_NORMAL: "normal",
    CHUNK_GZIP: "gzip",
    CHUNK_DEFLATE: "deflate",
    CHUNK_RAW: "raw",
}


class ImgdiffError(Exception):
    pass


def _rd4(buf, off):
    return struct.unpack_from("<I", buf, off)[0]


def _rd8(buf, off):
    return struct.unpack_from("<Q", buf, off)[0]


def _offtin(buf):
    """bsdiff signed-offset decoding."""
    value = int.from_bytes(buf, "little")
    if value & 0x8000000000000000:
        return -(value & 0x7FFFFFFFFFFFFFFF)
    return value


def parse_chunks(patch):
    """Return the chunk table without applying anything."""
    if patch[:8] != b"IMGDIFF2":
        raise ImgdiffError("not an IMGDIFF2 patch (magic=%r)" % (patch[:8],))
    count = _rd4(patch, 8)
    pos = 12
    chunks = []
    for index in range(count):
        if pos + 4 > len(patch):
            raise ImgdiffError("truncated chunk table at chunk %d" % index)
        ctype = _rd4(patch, pos)
        pos += 4
        chunk = {"index": index, "type": ctype, "type_name": _TYPE_NAMES.get(ctype, str(ctype))}

        if ctype == CHUNK_NORMAL:
            src_start, src_len, patch_off = struct.unpack_from("<QQQ", patch, pos)
            pos += 24
            chunk.update(src_start=src_start, src_len=src_len, patch_off=patch_off)
        elif ctype == CHUNK_DEFLATE:
            src_start, src_len, patch_off, expanded_len, target_len = \
                struct.unpack_from("<QQQQQ", patch, pos)
            level, method, window_bits, mem_level, strategy = \
                struct.unpack_from("<5I", patch, pos + 40)
            pos += 60
            if window_bits > 0x7FFFFFFF:
                window_bits -= 0x100000000
            chunk.update(src_start=src_start, src_len=src_len, patch_off=patch_off,
                         expanded_len=expanded_len, target_len=target_len,
                         level=level, method=method, window_bits=window_bits,
                         mem_level=mem_level, strategy=strategy)
        elif ctype == CHUNK_RAW:
            data_len = _rd4(patch, pos)
            pos += 4
            chunk.update(data=patch[pos:pos + data_len], data_len=data_len)
            pos += data_len
        else:
            raise ImgdiffError("unsupported chunk type %d at chunk %d" % (ctype, index))
        chunks.append(chunk)
    return chunks


def bsdiff_header(patch):
    """Return (ctrl_len, diff_len, new_size) of a BSDIFF40 stream."""
    if patch[:8] != b"BSDIFF40":
        raise ImgdiffError("not a BSDIFF40 stream (magic=%r)" % (patch[:8],))
    return (_offtin(patch[8:16]), _offtin(patch[16:24]), _offtin(patch[24:32]))


def bspatch(old, patch):
    """Apply one BSDIFF40 stream."""
    ctrl_len, diff_len, new_size = bsdiff_header(patch)
    if new_size < 0:
        raise ImgdiffError("negative new_size")
    ctrl = bz2.decompress(patch[32:32 + ctrl_len])
    diff = bz2.decompress(patch[32 + ctrl_len:32 + ctrl_len + diff_len])
    extra = bz2.decompress(patch[32 + ctrl_len + diff_len:])

    new = bytearray(new_size)
    old_pos = 0
    new_pos = 0
    ctrl_pos = 0
    diff_pos = 0
    extra_pos = 0

    while new_pos < new_size:
        if ctrl_pos + 24 > len(ctrl):
            raise ImgdiffError("bsdiff control block exhausted")
        x = _offtin(ctrl[ctrl_pos:ctrl_pos + 8])
        y = _offtin(ctrl[ctrl_pos + 8:ctrl_pos + 16])
        z = _offtin(ctrl[ctrl_pos + 16:ctrl_pos + 24])
        ctrl_pos += 24
        if x < 0 or y < 0 or new_pos + x + y > new_size:
            raise ImgdiffError("bad bsdiff triple x=%d y=%d z=%d at %d" %
                               (x, y, z, new_pos))
        if old_pos + x > len(old):
            raise ImgdiffError("bsdiff reads past old data (%d+%d > %d)" %
                               (old_pos, x, len(old)))
        if diff_pos + x > len(diff):
            raise ImgdiffError("bsdiff diff block exhausted")
        if extra_pos + y > len(extra):
            raise ImgdiffError("bsdiff extra block exhausted")

        # new = (old + diff) mod 256
        segment = bytes((a + b) & 0xFF for a, b in
                        zip(old[old_pos:old_pos + x], diff[diff_pos:diff_pos + x]))
        new[new_pos:new_pos + x] = segment
        new_pos += x
        old_pos += x
        diff_pos += x

        new[new_pos:new_pos + y] = extra[extra_pos:extra_pos + y]
        new_pos += y
        extra_pos += y
        old_pos += z

    return bytes(new)


def _inflate(data, window_bits):
    dec = zlib.decompressobj(window_bits)
    try:
        out = dec.decompress(data) + dec.flush()
    except zlib.error as exc:
        raise ImgdiffError("inflate failed: %s" % exc)
    return out, dec.eof, len(dec.unused_data)


def apply_imgdiff2(source, patch, bonus=b"", strict=True):
    """Apply an IMGDIFF2 patch.

    source : bytes of the old image (e.g. boot.img)
    patch  : bytes of recovery-from-boot.p
    bonus  : bytes of recovery-resource.dat (pass b"" if unused)
    strict : refuse a DEFLATE chunk whose recorded src_len does not contain
             the complete stream.  Keep it True for real repairs.

    Returns (output_bytes, stats_list).
    """
    chunks = parse_chunks(patch)
    out = bytearray()
    stats = []

    for chunk in chunks:
        ctype = chunk["type"]

        if ctype == CHUNK_RAW:
            out += chunk["data"]
            stats.append({"chunk": chunk["index"], "type": "raw",
                          "out_len": chunk["data_len"]})
            continue

        src_start = chunk["src_start"]
        src_len = chunk["src_len"]
        if src_start + src_len > len(source):
            raise ImgdiffError(
                "chunk %d: source range 0x%x+0x%x exceeds source size 0x%x"
                % (chunk["index"], src_start, src_len, len(source)))

        if ctype == CHUNK_NORMAL:
            old = source[src_start:src_start + src_len]
        else:
            window_bits = chunk["window_bits"]
            if strict:
                raw = source[src_start:src_start + src_len]
                old, eof, unused = _inflate(raw, window_bits)
                if not eof:
                    raise ImgdiffError(
                        "chunk %d: deflate stream is truncated by src_len=%d. "
                        "The patch was generated from a different source image "
                        "(use --tolerate-short-src only for forensics)."
                        % (chunk["index"], src_len))
                if unused:
                    raise ImgdiffError(
                        "chunk %d: %d bytes after the deflate stream inside src_len"
                        % (chunk["index"], unused))
            else:
                old, eof, unused = _inflate(source[src_start:], window_bits)
                if not eof:
                    raise ImgdiffError("chunk %d: deflate stream never ends"
                                       % chunk["index"])

            expanded = chunk["expanded_len"]
            if len(old) == expanded:
                pass
            elif len(old) + len(bonus) == expanded:
                old += bonus
            else:
                raise ImgdiffError(
                    "chunk %d: expanded_len=%d but inflated=%d + bonus=%d"
                    % (chunk["index"], expanded, len(old), len(bonus)))

        new_data = bspatch(old, patch[chunk["patch_off"]:])

        if ctype == CHUNK_NORMAL:
            out += new_data
            stats.append({"chunk": chunk["index"], "type": "normal",
                          "out_len": len(new_data),
                          "new_size": len(new_data)})
        else:
            if chunk["method"] != 8:
                raise ImgdiffError("chunk %d: unsupported zlib method %d"
                                   % (chunk["index"], chunk["method"]))
            compressor = zlib.compressobj(
                chunk["level"], chunk["method"], chunk["window_bits"],
                chunk["mem_level"], chunk["strategy"])
            compressed = compressor.compress(new_data) + compressor.flush()
            out += compressed
            # NOTE: target_len is the length of the patched UNCOMPRESSED data,
            # not the recompressed stream.  The compressed length only becomes
            # observable via the final image size / header ramdisk_size.
            stats.append({"chunk": chunk["index"], "type": "deflate",
                          "out_len": len(compressed),
                          "new_size": len(new_data),
                          "target_len": chunk["target_len"],
                          "target_len_ok": len(new_data) == chunk["target_len"],
                          "inflated_len": len(old)})

    return bytes(out), stats
