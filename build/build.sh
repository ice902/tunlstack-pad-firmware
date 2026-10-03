#!/usr/bin/env bash
# Build both TUNLstack pad firmware files: this repository's firmware/ on top of
# QMK at the commit pinned in build/qmk-pin.env.
#
#   bash build/build.sh                       fetch QMK at the pin (and its submodules),
#                                             add firmware/, build both pads
#   bash build/build.sh --offline <qmk-dir>   build against a QMK tree you already have,
#                                             with no network: for example the
#                                             qmk_firmware/ folder of the source archive
#
# Environment:
#   VERSION   names the output files (default: dev)
#   QMK_DIR   where the online mode puts QMK (default: build/qmk_firmware)
#   JOBS      parallel compile jobs (default: all CPUs; the output does not depend on it)
#
# Output, in build/out/:
#   tunlstack-kb16-$VERSION.bin   DOIO KB16 rev2
#   tunlstack-cv11-$VERSION.uf2   YMDK CV11
#   tunlstack-kb16-$VERSION.map,
#   tunlstack-cv11-$VERSION.map   the linker maps
#   SHA256SUMS.txt                SHA-256 of the two firmware files, written only
#                                 after build/check_cv11_dfu_routes.py passes
#
# Run it inside the QMK build container pinned (by digest) in
# .github/workflows/firmware.yml and README.md. The same container, the same QMK
# commit and the same firmware/ give the same SHA256SUMS.txt.
set -euo pipefail

say() { printf 'build.sh: %s\n' "$*" >&2; }
die() { say "$*"; exit 1; }
usage() {
    sed -n '2,12p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2
    exit "${1:-2}"
}

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="${VERSION:-dev}"
OFFLINE=""
while [ $# -gt 0 ]; do
    case "$1" in
        --offline)
            [ $# -ge 2 ] || usage
            OFFLINE="$2"
            shift 2
            ;;
        -h|--help) usage 0 ;;
        *) usage ;;
    esac
done
case "$VERSION" in
    ''|*[!A-Za-z0-9._+-]*) die "VERSION may hold only letters, digits and . _ + - (got '$VERSION')" ;;
esac

QMK_SHA="$(sed -n 's/^QMK_SHA=\([0-9a-f]\{40\}\)[[:space:]]*$/\1/p' "$REPO/build/qmk-pin.env")"
[ -n "$QMK_SHA" ] || die "build/qmk-pin.env has no QMK_SHA=<40 hex digits> line"

# --- QMK at the pin ---------------------------------------------------------
fetch_qmk() {
    local dir="$1" url="${QMK_URL:-https://github.com/qmk/qmk_firmware.git}" head
    if [ -e "$dir/.git" ]; then
        head="$(git -C "$dir" rev-parse HEAD)"
        [ "$head" = "$QMK_SHA" ] || die "$dir is at $head, not the pin $QMK_SHA (remove it, or set QMK_DIR)"
        say "reusing QMK at $dir"
    else
        if [ -e "$dir" ] && [ -n "$(ls -A "$dir")" ]; then
            die "$dir exists and is not a QMK checkout (remove it, or set QMK_DIR)"
        fi
        mkdir -p "$dir"
        git -C "$dir" -c init.defaultBranch=main init -q
        git -C "$dir" remote add origin "$url"
        say "fetching QMK $QMK_SHA"
        if ! git -C "$dir" fetch -q --depth 1 origin "$QMK_SHA"; then
            say "a shallow fetch of the pinned commit failed; fetching QMK's full history"
            git -C "$dir" fetch -q origin
        fi
        git -C "$dir" -c advice.detachedHead=false checkout -q --detach "$QMK_SHA"
    fi
    [ "$(git -C "$dir" rev-parse HEAD)" = "$QMK_SHA" ] || die "QMK is not at the pin after checkout"

    say "fetching QMK's submodules at the commits QMK records"
    if ! git -C "$dir" submodule update --init --recursive --depth 1; then
        # A shallow fetch can miss a pinned commit the server will not hand out
        # by itself. Give each submodule that is not at its recorded commit its
        # full history, then try again without --depth.
        local line path
        git -C "$dir" submodule status --recursive | while read -r line; do
            case "$line" in
                [-+U]*)
                    path="$(printf '%s\n' "$line" | awk '{print $2}')"
                    say "submodule $path: the shallow fetch failed; fetching its full history"
                    if [ -e "$dir/$path/.git" ]; then
                        git -C "$dir/$path" fetch -q --unshallow origin 2>/dev/null \
                            || git -C "$dir/$path" fetch -q origin
                    fi
                    ;;
            esac
        done
        git -C "$dir" submodule update --init --recursive
    fi
    if git -C "$dir" submodule status --recursive | grep -q '^[-+U]'; then
        git -C "$dir" submodule status --recursive | grep '^[-+U]' >&2
        die "a QMK submodule is not at the commit QMK records"
    fi
}

if [ -n "$OFFLINE" ]; then
    [ -d "$OFFLINE" ] || die "--offline: $OFFLINE is not a folder"
    QMK="$(cd "$OFFLINE" && pwd)"
    say "offline: building against the QMK tree at $QMK (no fetch)"
else
    QMK="${QMK_DIR:-$REPO/build/qmk_firmware}"
    fetch_qmk "$QMK"
    QMK="$(cd "$QMK" && pwd)"
fi
for need in Makefile quantum/bootmagic/bootmagic.c lib/chibios/os keyboards/doio/kb16/rev2/keyboard.json; do
    [ -e "$QMK/$need" ] || die "$QMK has no $need: not a complete QMK tree"
done

# --- our files over QMK -----------------------------------------------------
# A mirror, not a merge: a file deleted from firmware/ must not survive in QMK.
# The CV11 board is not in upstream QMK, so the whole board folder is ours.
KB16_KEYMAP="$QMK/keyboards/doio/kb16/keymaps/tunl"
CV11_BOARD="$QMK/keyboards/ymdk/cv11"
rm -rf "$KB16_KEYMAP" "$CV11_BOARD"
mkdir -p "$KB16_KEYMAP" "$CV11_BOARD"
cp -R "$REPO/firmware/kb16/keymaps/tunl/." "$KB16_KEYMAP/"
cp -R "$REPO/firmware/cv11/." "$CV11_BOARD/"
# One protocol header for both pads, placed beside each keymap.
cp "$REPO/firmware/tunl_protocol.h" "$KB16_KEYMAP/tunl_protocol.h"
cp "$REPO/firmware/tunl_protocol.h" "$CV11_BOARD/keymaps/tunl/tunl_protocol.h"

# --- compile ------------------------------------------------------------------
export QMK_HOME="$QMK"
unset QMK_USERSPACE          # never let a userspace folder change what gets built
JOBS="${JOBS:-$(nproc 2>/dev/null || echo 1)}"

cd "$QMK"
rm -rf .build doio_kb16_rev2_tunl.bin ymdk_cv11_tunl.uf2
say "compiling doio/kb16/rev2:tunl"
qmk compile -j "$JOBS" -kb doio/kb16/rev2 -km tunl -e SKIP_VERSION=yes
say "compiling ymdk/cv11:tunl"
qmk compile -j "$JOBS" -kb ymdk/cv11 -km tunl -e SKIP_VERSION=yes

OUT="$REPO/build/out"
mkdir -p "$OUT"
rm -f "$OUT"/tunlstack-kb16-* "$OUT"/tunlstack-cv11-* "$OUT/SHA256SUMS.txt"
KB16_BIN="tunlstack-kb16-$VERSION.bin"
CV11_UF2="tunlstack-cv11-$VERSION.uf2"
cp doio_kb16_rev2_tunl.bin "$OUT/$KB16_BIN"
cp ymdk_cv11_tunl.uf2 "$OUT/$CV11_UF2"
cp .build/doio_kb16_rev2_tunl.map "$OUT/tunlstack-kb16-$VERSION.map"
cp .build/ymdk_cv11_tunl.map "$OUT/tunlstack-cv11-$VERSION.map"

# --- the CV11 has no boot button: refuse a build that lost a way into DFU -----
# A refused CV11 file is deleted, so nobody copies it onto a pad by hand. The
# map stays, to show what is missing.
if ! python3 "$REPO/build/check_cv11_dfu_routes.py" --root "$REPO" \
        --map "$OUT/tunlstack-cv11-$VERSION.map"; then
    rm -f "$OUT/$CV11_UF2"
    die "refused: $CV11_UF2 deleted, no SHA256SUMS.txt written"
fi

cd "$OUT"
sha256sum "$KB16_BIN" "$CV11_UF2" > SHA256SUMS.txt
say "done: $OUT"
ls -l "$KB16_BIN" "$CV11_UF2" >&2
cat SHA256SUMS.txt
