#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Load, detect and generate per-model profiles.

A profile records everything that differs between devices:

    {
      "id": "pd1718",
      "name": "vivo Y75a (PD1718)",
      "match": { "ro.product.device": "PD1718", "ro.board.platform": "mt6763" },
      "bcb":     { "partition": "para", "offset": 0, "clear_size": 1024, "size": 524288 },
      "recovery":{ "partition": "recovery", "patch_source": "boot",
                   "expected_size": 22047632, "expected_sha1": "..." },
      "flash":   { "enter_recovery": ["fastboot", "oem", "reboot-recovery"] }
    }

Usage:
    python device_profile.py --list
    python device_profile.py --show pd1718
    python device_profile.py --detect                 # uses adb + connected device
    python device_profile.py --detect --json
    python device_profile.py --from-device --out profiles/myphone.json
    python device_profile.py --validate profiles/myphone.json

Exit codes: 0 ok, 1 no match / validation failed, 2 usage error.
"""

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROFILE_DIR = os.path.join(os.path.dirname(HERE), "profiles")

# Keys copied from getprop into "match" by --from-device.
MATCH_KEYS = ("ro.product.device", "ro.board.platform")


def list_profiles():
    if not os.path.isdir(PROFILE_DIR):
        return []
    return [os.path.join(PROFILE_DIR, name) for name in sorted(os.listdir(PROFILE_DIR))
            if name.endswith(".json")]


def load_profile(ref):
    """Load a profile by path or by id (without .json)."""
    if os.path.isfile(ref):
        path = ref
    else:
        candidate = os.path.join(PROFILE_DIR, ref if ref.endswith(".json") else ref + ".json")
        if not os.path.isfile(candidate):
            raise FileNotFoundError("profile not found: %s (looked in %s)"
                                    % (ref, PROFILE_DIR))
        path = candidate
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    data.setdefault("id", os.path.splitext(os.path.basename(path))[0])
    return data, path


def validate(profile):
    problems = []
    if not profile.get("id"):
        problems.append("missing id")
    bcb = profile.get("bcb") or {}
    if bcb:
        if not bcb.get("partition"):
            problems.append("bcb.partition missing")
        offset = bcb.get("offset", 0)
        size = bcb.get("clear_size", 0)
        if not isinstance(offset, int) or offset < 0:
            problems.append("bcb.offset must be an integer >= 0")
        if not isinstance(size, int) or size < 0x20:
            problems.append("bcb.clear_size must be an integer >= 32")
        part_size = bcb.get("size")
        if part_size is not None and offset + size > part_size:
            problems.append("bcb.offset + bcb.clear_size exceeds bcb.size")
    rec = profile.get("recovery") or {}
    sha1 = rec.get("expected_sha1")
    if sha1 and (len(sha1) != 40 or any(c not in "0123456789abcdefABCDEF" for c in sha1)):
        problems.append("recovery.expected_sha1 must be 40 hex characters")
    part = profile.get("recovery", {}).get("partition")
    if part is not None and not part:
        problems.append("recovery.partition is empty")
    return problems


def adb_props(adb, serial, keys=None):
    keys = tuple(keys or MATCH_KEYS)
    prefix = [adb] + (["-s", serial] if serial else [])
    props = {}
    for key in keys:
        try:
            result = subprocess.run(prefix + ["shell", "getprop", key],
                                    capture_output=True, text=True, timeout=20)
            props[key] = result.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            props[key] = ""
    return props


def detect(props):
    """Best matching profile for a getprop snapshot."""
    best = None
    for path in list_profiles():
        try:
            profile, _ = load_profile(path)
        except (ValueError, OSError):
            continue
        match = profile.get("match") or {}
        if not match:
            continue
        score = 0
        ok = True
        for key, value in match.items():
            if props.get(key, "") == value:
                score += 1
            else:
                ok = False
        if ok and score > 0 and (best is None or score > best[1]):
            best = (profile, score, path)
    return best


def skeleton(props):
    ident = (props.get("ro.product.device") or "unknown").lower().replace(" ", "-")
    return {
        "id": ident,
        "name": props.get("ro.product.model") or props.get("ro.product.device") or "unknown",
        "match": {key: props.get(key, "") for key in MATCH_KEYS if props.get(key)},
        "soc": props.get("ro.board.platform", ""),
        "android": props.get("ro.build.version.release", ""),
        "bcb": {
            "partition": "para",
            "offset": 0,
            "clear_size": 1024,
            "size": 524288,
            "notes": "MTK uses para, Qualcomm uses misc. Confirm with partition_scan.py.",
        },
        "recovery": {
            "partition": "recovery",
            "patch_source": "boot",
            "boot_partition": "boot",
            "expected_size": 0,
            "expected_sha1": "",
            "notes": "Fill expected_* from expected_sha1.py after extracting the OTA.",
        },
        "flash": {
            "enter_bootloader": ["adb", "reboot", "bootloader"],
            "enter_recovery": ["fastboot", "oem", "reboot-recovery"],
            "avoid": ["adb reboot recovery"],
        },
        "notes": "Generated by device_profile.py --from-device. Review before use.",
    }


def print_profile(profile, path=None):
    print("id      :", profile.get("id"))
    print("name    :", profile.get("name"))
    if path:
        print("file    :", path)
    match = profile.get("match") or {}
    if match:
        print("match   :", ", ".join("%s=%s" % (k, v) for k, v in match.items()))
    bcb = profile.get("bcb") or {}
    if bcb:
        print("bcb     : partition=%s offset=0x%x clear=0x%x size=%s"
              % (bcb.get("partition"), bcb.get("offset", 0),
                 bcb.get("clear_size", 0), bcb.get("size", "?")))
    rec = profile.get("recovery") or {}
    if rec:
        print("recovery: partition=%s source=%s size=%s sha1=%s"
              % (rec.get("partition"), rec.get("patch_source", "boot"),
                 rec.get("expected_size") or "?", rec.get("expected_sha1") or "?"))
    flash = profile.get("flash") or {}
    if flash.get("enter_recovery"):
        print("enter   :", " ".join(flash["enter_recovery"]))
    if flash.get("avoid"):
        print("avoid   :", ", ".join(flash["avoid"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="list profiles")
    group.add_argument("--show", metavar="ID_OR_PATH", help="print one profile")
    group.add_argument("--detect", action="store_true", help="match the connected device")
    group.add_argument("--from-device", action="store_true", help="generate a profile")
    group.add_argument("--validate", metavar="ID_OR_PATH", help="validate a profile")
    parser.add_argument("--adb", default=os.environ.get("ADB", "adb"))
    parser.add_argument("--serial", default="")
    parser.add_argument("--out", help="output path for --from-device")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    if args.list:
        paths = list_profiles()
        if not paths:
            print("no profiles in", PROFILE_DIR)
            return 1
        for path in paths:
            try:
                profile, _ = load_profile(path)
            except (ValueError, OSError) as exc:
                print("%-24s ERROR %s" % (os.path.basename(path), exc))
                continue
            print("%-24s %s" % (profile.get("id"), profile.get("name", "")))
        return 0

    if args.show:
        profile, path = load_profile(args.show)
        if args.json:
            print(json.dumps({"profile": profile, "path": path}, indent=2, ensure_ascii=False))
        else:
            print_profile(profile, path)
        return 0

    if args.validate:
        profile, path = load_profile(args.validate)
        problems = validate(profile)
        if problems:
            print("INVALID:", path)
            for problem in problems:
                print("  -", problem)
            return 1
        print("OK:", path)
        return 0

    # --detect / --from-device need a device
    props = adb_props(args.adb, args.serial,
                      keys=MATCH_KEYS + ("ro.product.model", "ro.product.manufacturer",
                                         "ro.build.version.release",
                                         "ro.build.fingerprint"))
    if not any(props.values()):
        print("No adb properties. Is the device connected and authorized?", file=sys.stderr)
        return 1

    if args.detect:
        best = detect(props)
        if not best:
            print("no profile matches:", ", ".join("%s=%s" % (k, v) for k, v in props.items()
                                                   if k in MATCH_KEYS), file=sys.stderr)
            return 1
        profile, score, path = best
        if args.json:
            print(json.dumps({"profile": profile, "path": path, "score": score}, indent=2,
                             ensure_ascii=False))
        else:
            print_profile(profile, path)
            print("score   :", score)
        return 0

    profile = skeleton(props)
    problems = validate(profile)
    if problems:
        for problem in problems:
            print("WARNING:", problem, file=sys.stderr)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(profile, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        print("written:", args.out)
    else:
        print(json.dumps(profile, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
