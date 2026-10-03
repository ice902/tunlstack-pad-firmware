#!/usr/bin/env python3
"""Refuse a CV11 build that lost a way into its bootloader.

The YMDK CV11 has no boot button. Its bootloader (DAPBoot) can be reached two
ways, and a firmware without both can only be rescued with an SWD programmer:

  1. bootmagic: hold the knob (matrix row 0, column 0) while plugging the pad
     in. Needs keyboard.json "bootmagic": true, config.h BOOTMAGIC_ROW 0 and
     BOOTMAGIC_COLUMN 0, and QMK's bootmagic_scan() linked into the firmware.
  2. the 0x7C BOOT command over Raw HID: the keymap calls bootloader_jump(),
     which cv11.c defines to write DAPBoot's magic 0x544F4F42 ("BOOT") to
     0x20004000 and then call NVIC_SystemReset(). QMK's own tinyuf2
     bootloader_jump() is weak and writes something DAPBoot ignores, so the
     linked bootloader_jump must be cv11.c's.

Checks the sources under --root (firmware/cv11, firmware/tunl_protocol.h) and
the CV11 linker map. build/build.sh runs it after compiling and writes
SHA256SUMS.txt only when it passes.

    python3 build/check_cv11_dfu_routes.py [--root DIR] [--map FILE]
    python3 build/check_cv11_dfu_routes.py --self-test [--map FILE]

--self-test proves the check can fail: it plants copies with one route broken
at a time ("bootmagic": false, a moved bootmagic key, a wrong magic word, ...)
and requires every one of them to be refused.

Exit status: 0 both routes present; 1 a route is missing (each problem is
printed); 2 a file could not be read, or the self-test failed.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
DAPBOOT_MAGIC = 0x544F4F42
DAPBOOT_MAGIC_ADDR = 0x20004000
BOOT_COMMAND = 0x7C
# QMK quantum/bootmagic/bootmagic.c at the pinned commit: bootmagic() calls
# bootmagic_scan(), which reads the matrix and calls bootloader_jump().
BOOTMAGIC_SCAN = "bootmagic_scan"
BOOTLOADER_JUMP = "bootloader_jump"
CV11_OBJECT = "keyboards/ymdk/cv11/cv11.o"


class Unreadable(Exception):
    pass


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Unreadable("%s: %s" % (path, exc)) from exc


def strip_c_comments(text: str) -> str:
    """C source without comments (string literals kept), so a commented-out
    line never counts as present."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def strip_make_comments(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _defines(c_text: str, name: str) -> List[str]:
    return re.findall(r"^[ \t]*#[ \t]*define[ \t]+%s[ \t]+(\S+)" % re.escape(name),
                      strip_c_comments(c_text), re.M)


def _int(token: str) -> Optional[int]:
    token = token.strip("()").rstrip("uUlL")
    try:
        return int(token, 0)
    except ValueError:
        return None


def check_sources(root: Path) -> List[str]:
    problems: List[str] = []
    board = root / "firmware" / "cv11"
    keymap = board / "keymaps" / "tunl"

    # Route 1, bootmagic: on, and on the knob.
    try:
        info = json.loads(_read(board / "keyboard.json"))
    except ValueError as exc:
        raise Unreadable("firmware/cv11/keyboard.json: %s" % exc) from exc
    if (info.get("features") or {}).get("bootmagic") is not True:
        problems.append('firmware/cv11/keyboard.json: features.bootmagic is not true '
                        '(holding the knob while plugging in no longer reaches the bootloader)')
    for rules in (board / "rules.mk", keymap / "rules.mk"):
        if not rules.is_file():
            continue
        for value in re.findall(r"^[ \t]*BOOTMAGIC_ENABLE[ \t]*[:?+]?=[ \t]*(\S*)",
                                strip_make_comments(_read(rules)), re.M):
            if value.lower() != "yes":
                problems.append("%s: BOOTMAGIC_ENABLE = %s switches bootmagic off"
                                % (rules.relative_to(root).as_posix(), value or "(empty)"))

    config = _read(board / "config.h")
    for name in ("BOOTMAGIC_ROW", "BOOTMAGIC_COLUMN"):
        values = _defines(config, name)
        if not values or _int(values[-1]) != 0:
            problems.append("firmware/cv11/config.h: %s is not defined as 0 (the knob is "
                            "matrix row 0, column 0)" % name)
    for path in sorted(keymap.rglob("*.[ch]")):
        text = _read(path)
        for name in ("BOOTMAGIC_ROW", "BOOTMAGIC_COLUMN"):
            if any(_int(v) != 0 for v in _defines(text, name)) or re.search(
                    r"^[ \t]*#[ \t]*undef[ \t]+%s\b" % name, strip_c_comments(text), re.M):
                problems.append("%s: moves %s off the knob"
                                % (path.relative_to(root).as_posix(), name))

    # Route 2, 0x7C BOOT: the command exists, the keymap calls bootloader_jump(),
    # and cv11.c's bootloader_jump() writes DAPBoot's magic, then resets.
    protocol = _read(root / "firmware" / "tunl_protocol.h")
    values = _defines(protocol, "TUNL_CMD_BOOTLOADER")
    if not values or _int(values[-1]) != BOOT_COMMAND:
        problems.append("firmware/tunl_protocol.h: TUNL_CMD_BOOTLOADER is not 0x%02X" % BOOT_COMMAND)
    keymap_c = strip_c_comments(_read(keymap / "keymap.c"))
    if not re.search(r"\bcase[ \t]+TUNL_CMD_BOOTLOADER[ \t]*:", keymap_c):
        problems.append("firmware/cv11/keymaps/tunl/keymap.c: no `case TUNL_CMD_BOOTLOADER:` "
                        "(the 0x7C BOOT command is not handled)")
    if not re.search(r"\b%s[ \t]*\([ \t]*\)[ \t]*;" % BOOTLOADER_JUMP, keymap_c):
        problems.append("firmware/cv11/keymaps/tunl/keymap.c: never calls bootloader_jump() "
                        "(the 0x7C BOOT command cannot reach the bootloader)")

    cv11_c = strip_c_comments(_read(board / "cv11.c"))
    body = re.search(r"\bvoid[ \t]+%s[ \t]*\([ \t]*void[ \t]*\)[ \t\n]*\{(.*?)\n\}"
                     % BOOTLOADER_JUMP, cv11_c, re.S)
    if not body:
        problems.append("firmware/cv11/cv11.c: does not define void bootloader_jump(void) "
                        "(QMK's tinyuf2 version would link instead, and DAPBoot ignores it)")
    else:
        # *((volatile uint32_t *)0x20004000) = 0x544F4F42;  (outer brackets optional)
        write = re.search(
            r"\*\s*(\()?\s*\(\s*volatile\s+uint32_t\s*\*\s*\)\s*(0[xX][0-9a-fA-F]+)[uUlL]*"
            r"\s*(?(1)\))\s*=\s*(0[xX][0-9a-fA-F]+)[uUlL]*\s*;", body.group(1))
        if (not write or int(write.group(2), 16) != DAPBOOT_MAGIC_ADDR
                or int(write.group(3), 16) != DAPBOOT_MAGIC):
            problems.append("firmware/cv11/cv11.c: bootloader_jump() does not write 0x%08X to "
                            "0x%08X" % (DAPBOOT_MAGIC, DAPBOOT_MAGIC_ADDR))
        elif not re.search(r"\bNVIC_SystemReset[ \t]*\([ \t]*\)[ \t]*;", body.group(1)[write.end():]):
            problems.append("firmware/cv11/cv11.c: bootloader_jump() does not call "
                            "NVIC_SystemReset() after writing the magic")
    return problems


def _memory_map(map_text: str) -> str:
    start = map_text.find("\nLinker script and memory map")
    end = map_text.find("\nCross Reference Table", max(start, 0))
    if start < 0:
        return ""
    return map_text[start:end if end > 0 else len(map_text)]


def _placed(memory_map: str, name: str) -> List[Tuple[int, str]]:
    """(address, object) for each linked input section .text.<name>."""
    return [(int(addr, 16), obj) for addr, obj in re.findall(
        r"^ \.text\.%s\s+0x([0-9a-fA-F]+)\s+0x[0-9a-fA-F]+\s+(\S+)$" % re.escape(name),
        memory_map, re.M)]


def check_map(map_path: Path) -> List[str]:
    problems: List[str] = []
    memory_map = _memory_map(_read(map_path))
    if not memory_map:
        raise Unreadable("%s: not a GNU ld map file (no memory map)" % map_path)
    shown = map_path.name
    scans = [a for a, _ in _placed(memory_map, BOOTMAGIC_SCAN) if a]
    if not scans:
        problems.append("%s: %s() is not linked (no bootmagic: holding the knob does nothing)"
                        % (shown, BOOTMAGIC_SCAN))
    jumps = [(a, o) for a, o in _placed(memory_map, BOOTLOADER_JUMP) if a]
    if not jumps:
        problems.append("%s: %s() is not linked" % (shown, BOOTLOADER_JUMP))
    elif not all(o.replace("\\", "/").endswith(CV11_OBJECT) for _, o in jumps):
        problems.append("%s: the linked %s() comes from %s, not cv11.c (DAPBoot would ignore it)"
                        % (shown, BOOTLOADER_JUMP, ", ".join(o for _, o in jumps)))
    if problems and ".ltrans" in memory_map:
        problems.append("%s: link-time optimisation is on, and its map no longer names each "
                        "function; keep LTO_ENABLE off for the CV11, or teach this check to "
                        "read the ELF's symbol table" % shown)
    return problems


def check(root: Path, map_path: Optional[Path]) -> List[str]:
    problems = check_sources(root)
    if map_path is not None:
        problems += check_map(map_path)
    return problems


def find_map(root: Path) -> Path:
    maps = sorted((root / "build" / "out").glob("tunlstack-cv11-*.map"))
    if len(maps) != 1:
        raise Unreadable("build/out holds %d tunlstack-cv11-*.map files, not 1 "
                         "(pass --map)" % len(maps))
    return maps[0]


# --- self-test -------------------------------------------------------------

def _sub(rel: str, old: str, new: str) -> Callable[[Path], None]:
    def plant(root: Path) -> None:
        path = root / rel
        text = path.read_text(encoding="utf-8")
        if old not in text:
            raise AssertionError("self-test: %r not found in %s" % (old, rel))
        path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")
    return plant


def _append(rel: str, line: str) -> Callable[[Path], None]:
    def plant(root: Path) -> None:
        path = root / rel
        path.write_text(path.read_text(encoding="utf-8") + "\n" + line + "\n",
                        encoding="utf-8", newline="\n")
    return plant


def _drop_map_lines(word: str) -> Callable[[Path], None]:
    def plant(root: Path) -> None:
        path = root / "cv11.map"
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
        path.write_text("".join(l for l in lines if word not in l), encoding="utf-8",
                        newline="")
    return plant


def _swap_jump_object(root: Path) -> None:
    path = root / "cv11.map"
    text = path.read_text(encoding="utf-8")
    memory = text.find("\nLinker script and memory map")
    head, tail = text[:memory], text[memory:]
    tail = tail.replace(CV11_OBJECT, "platforms/chibios/bootloaders/tinyuf2.o")
    path.write_text(head + tail, encoding="utf-8", newline="")


PLANTS: Dict[str, Callable[[Path], None]] = {
    '"bootmagic": false': _sub("firmware/cv11/keyboard.json", '"bootmagic": true', '"bootmagic": false'),
    "bootmagic key moved to row 1": _sub("firmware/cv11/config.h", "#define BOOTMAGIC_ROW 0",
                                         "#define BOOTMAGIC_ROW 1"),
    "BOOTMAGIC_COLUMN commented out": _sub("firmware/cv11/config.h", "#define BOOTMAGIC_COLUMN 0",
                                           "// #define BOOTMAGIC_COLUMN 0"),
    "keymap rules.mk: BOOTMAGIC_ENABLE = no": _append("firmware/cv11/keymaps/tunl/rules.mk",
                                                      "BOOTMAGIC_ENABLE = no"),
    "keymap config.h moves the key": _append("firmware/cv11/keymaps/tunl/config.h",
                                             "#undef BOOTMAGIC_COLUMN\n#define BOOTMAGIC_COLUMN 3"),
    "wrong magic word": _sub("firmware/cv11/cv11.c", ") = 0x544F4F42", ") = 0x544F4F43"),
    "magic at the wrong address": _sub("firmware/cv11/cv11.c", "0x20004000)", "0x20005000)"),
    "no NVIC_SystemReset": _sub("firmware/cv11/cv11.c", "NVIC_SystemReset();", ";"),
    "bootloader_jump renamed in cv11.c": _sub("firmware/cv11/cv11.c", "void bootloader_jump(void)",
                                              "void bootloader_jump_unused(void)"),
    "keymap never calls bootloader_jump": _sub("firmware/cv11/keymaps/tunl/keymap.c",
                                               "bootloader_jump();", "/* bootloader_jump(); */"),
    "0x7C renumbered": _sub("firmware/tunl_protocol.h", "#define TUNL_CMD_BOOTLOADER 0x7C",
                            "#define TUNL_CMD_BOOTLOADER 0x7D"),
    "map: no bootmagic_scan": _drop_map_lines(BOOTMAGIC_SCAN),
    "map: no bootloader_jump": _drop_map_lines(BOOTLOADER_JUMP),
    "map: tinyuf2's bootloader_jump linked": _swap_jump_object,
}


def self_test(root: Path, map_path: Path) -> int:
    failures = 0
    with tempfile.TemporaryDirectory(prefix="cv11-dfu-selftest-") as tmp:
        for number, label in enumerate(["(unchanged copy)"] + list(PLANTS)):
            planted = Path(tmp) / str(number)
            (planted / "firmware").mkdir(parents=True)
            shutil.copytree(root / "firmware" / "cv11", planted / "firmware" / "cv11")
            shutil.copy2(root / "firmware" / "tunl_protocol.h", planted / "firmware")
            shutil.copy2(map_path, planted / "cv11.map")
            if label in PLANTS:
                PLANTS[label](planted)
            problems = check(planted, planted / "cv11.map")
            refused = bool(problems)
            ok = refused != (label == "(unchanged copy)")
            failures += not ok
            print("%s %-40s %s" % ("ok  " if ok else "FAIL", label,
                                   problems[0] if problems else "passes"))
    if failures:
        print("self-test FAILED: %d case(s) above" % failures)
        return 2
    print("self-test passed: the unchanged copy passes and all %d planted breaks are refused"
          % len(PLANTS))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=REPO, help="repository root (default: this one)")
    ap.add_argument("--map", type=Path, help="CV11 linker map (default: build/out/tunlstack-cv11-*.map)")
    ap.add_argument("--self-test", action="store_true", help="prove the check refuses planted breaks")
    args = ap.parse_args(argv)
    try:
        map_path = args.map if args.map else find_map(args.root)
        if args.self_test:
            return self_test(args.root, map_path)
        problems = check(args.root, map_path)
    except (Unreadable, AssertionError) as exc:
        print("check_cv11_dfu_routes: %s" % exc, file=sys.stderr)
        return 2
    if problems:
        print("check_cv11_dfu_routes: REFUSED. The CV11 has no boot button; this build lost "
              "a way into its bootloader:", file=sys.stderr)
        for problem in problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    print("check_cv11_dfu_routes: both ways into the CV11 bootloader are present "
          "(bootmagic on the knob; 0x7C BOOT -> cv11.c bootloader_jump)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
