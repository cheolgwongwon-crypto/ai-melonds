#!/usr/bin/env python3
"""End-to-end self-test for the headless melonDS harness.

Checks, with real .nds ROMs:
  1. core info : the libretro melonDS DS core loads and reports its name/version
  2. GX 3D     : the open-source libnds homebrew clown3d-DS (test-roms/clown3d-DS.nds)
                 renders ARM9 GX 3D polygons on the top screen after pressing A
  3. boot      : every ROM given with --rom boots to a non-black 256x384 frame
  4. script    : with --rom, examples/seq.json produces both timeline shots

Usage:
  python3 selftest.py                         # core + GX 3D test
  python3 selftest.py --fetch-clown3d         # download test-roms/clown3d-DS.nds first
  python3 selftest.py --rom game.nds          # also boot + timeline test on your ROM

clown3d-DS is (c) Bl0ckeduser, modified FreeBSD license, published at
https://github.com/bl0ckeduser/clown3d-DS (clown3d-DS.nds is in that repository).
This repo does not redistribute it; pass --fetch-clown3d to fetch it from upstream.
"""
import argparse
import os
import subprocess
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
RUN = os.path.join(HERE, "run_nds.py")
OUT = os.path.join(HERE, "shots", "selftest")
GX3D = os.path.join(HERE, "test-roms", "clown3d-DS.nds")
SCRIPT = os.path.join(HERE, "examples", "seq.json")
CLOWN3D_URL = "https://raw.githubusercontent.com/bl0ckeduser/clown3d-DS/master/clown3d-DS.nds"


def run(*args):
    cmd = [sys.executable, RUN, *args]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout[-2000:])
        print(r.stderr[-2000:])
        raise SystemExit(f"FAILED: {' '.join(cmd)}")
    return r.stdout


def load(path):
    return Image.open(path).convert("RGB")


def pixels(im):
    return im.resize((64, 96)).tobytes()


def colors(im):
    b = pixels(im)
    return len({b[i:i + 3] for i in range(0, len(b), 3)})


def nonblack_fraction(im):
    b = pixels(im)
    n = len(b) // 3
    return sum(1 for i in range(0, len(b), 3) if max(b[i], b[i + 1], b[i + 2]) > 16) / n


def fetch_clown3d():
    import urllib.request
    os.makedirs(os.path.dirname(GX3D), exist_ok=True)
    print("[fetch]", CLOWN3D_URL)
    urllib.request.urlretrieve(CLOWN3D_URL, GX3D)


def main():
    ap = argparse.ArgumentParser(description="End-to-end self-test for ai-melonds")
    ap.add_argument("--rom", action="append", default=[], metavar="PATH",
                    help="extra .nds ROM to boot-test (repeatable); also used for the JSON timeline test")
    ap.add_argument("--fetch-clown3d", action="store_true",
                    help="download test-roms/clown3d-DS.nds from its upstream GitHub repo first")
    args = ap.parse_args()

    os.makedirs(OUT, exist_ok=True)
    fails, skipped, ran = [], [], 0

    # 0. core info (--info prints the core and exits before loading the rom argument)
    r = subprocess.run([sys.executable, RUN, "--info", os.devnull], capture_output=True, text=True)
    if r.returncode == 0 and "[core]" in r.stdout:
        print("PASS core:", r.stdout.strip().splitlines()[0])
        ran += 1
    else:
        print("FAIL core:", (r.stdout + r.stderr).strip()[-500:])
        fails.append("core")
        print("FAILED:", ", ".join(fails))
        return 1

    # 1. GX 3D via clown3d-DS
    if args.fetch_clown3d and not os.path.exists(GX3D):
        fetch_clown3d()
    if os.path.exists(GX3D):
        a = os.path.join(OUT, "gx3d_title.png")
        b = os.path.join(OUT, "gx3d_world.png")
        run(GX3D, "--frames", "260", "--press", "A@20-24", "--shot", f"20:{a}", "--shot", f"260:{b}")
        title, world = load(a), load(b)
        top_title = title.crop((0, 0, 256, 192))
        top_world = world.crop((0, 0, 256, 192))
        ok = (world.size == (256, 384) and colors(top_world) > 12
              and nonblack_fraction(top_world) > 0.5
              and colors(top_world) > colors(top_title) + 5)
        print(("PASS" if ok else "FAIL"), "GX 3D: top screen colors", colors(top_title), "->",
              colors(top_world), "nonblack", round(nonblack_fraction(top_world), 2))
        ran += 1
        if not ok:
            fails.append("gx3d")
    else:
        print("SKIP GX 3D: test-roms/clown3d-DS.nds not found "
              "(run `python3 selftest.py --fetch-clown3d` or copy it from "
              "https://github.com/bl0ckeduser/clown3d-DS)")
        skipped.append("gx3d")

    # 2. boot + 3. timeline for supplied ROMs
    for i, rom in enumerate(args.rom):
        p = os.path.join(OUT, f"boot_{i}.png")
        run(rom, "--frames", "120", "--shot", f"120:{p}")
        im = load(p)
        ok = im.size == (256, 384) and nonblack_fraction(im) > 0.5
        print(("PASS" if ok else "FAIL"), f"boot {os.path.basename(rom)}:", im.size, "colors", colors(im))
        ran += 1
        if not ok:
            fails.append(f"boot:{os.path.basename(rom)}")
    if args.rom:
        sd = os.path.join(OUT, "script")
        os.makedirs(sd, exist_ok=True)
        run(args.rom[0], "--script", SCRIPT, "--outdir", sd)
        ok = (os.path.exists(os.path.join(sd, "script_061.png"))
              and os.path.exists(os.path.join(sd, "script_200.png")))
        print(("PASS" if ok else "FAIL"), "JSON script: shots written")
        ran += 1
        if not ok:
            fails.append("script")

    if fails:
        print("FAILED:", ", ".join(fails))
        return 1
    if ran == 0:
        print("No test ran.")
        return 1
    print("ALL SELFTESTS PASSED" + (f" ({len(skipped)} skipped)" if skipped else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
