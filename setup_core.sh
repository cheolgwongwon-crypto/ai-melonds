#!/usr/bin/env bash
# Fetch the precompiled libretro melonDS DS core from the official Libretro buildbot
# into ./cores/. No compiler, Qt, or OpenGL is needed.
#
#   bash setup_core.sh            # download if missing
#   FORCE=1 bash setup_core.sh    # download again
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
BASE="https://buildbot.libretro.com/nightly/linux/x86_64/latest"
ZIP="melondsds_libretro.so.zip"
mkdir -p "$DIR/cores"
if [ -s "$DIR/cores/melondsds_libretro.so" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "[skip] $DIR/cores/melondsds_libretro.so already exists (FORCE=1 to redownload)"
else
  echo "[get ] $BASE/$ZIP"
  curl -fsSL --retry 3 -o "$DIR/cores/$ZIP" "$BASE/$ZIP"
  python3 - "$DIR/cores/$ZIP" "$DIR/cores" <<'PY'
import sys, zipfile
zpath, dest = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(zpath) as z:
    for name in z.namelist():
        if name.endswith('.so'):
            with open(f"{dest}/{name}", 'wb') as fh:
                fh.write(z.read(name))
            print("[ok  ]", f"{dest}/{name}")
PY
  rm -f "$DIR/cores/$ZIP"
fi
ls -l "$DIR/cores"/*.so
echo "Core ready. Try: python3 run_nds.py --info"
