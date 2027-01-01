# ai-melonds

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Headless Nintendo DS screenshot & input harness for AI agents.**  
Pure Python 3 + `ctypes` over the libretro **melonDS DS** core — no GUI, no Qt, no OpenGL.

Load a real `.nds` ROM, run frames, inject buttons and touchscreen taps, and drop crisp
**256×384 dual-screen PNGs** straight to disk. Works with plain 2D homebrew and with ROMs
that use the ARM9 **GX hardware 3D** pipeline, because the core ships a software 3D rasterizer.

<p>
  <img src="docs/ok_pickle-forest-ds.png" width="180" alt="Pickle Forest DS title screen">
  <img src="docs/gx_clown3d_world_260.png" width="180" alt="clown3d-DS GX 3D world">
  <img src="docs/touch_120.png" width="180" alt="DERBY DS betting screen after a touch injection">
  <img src="docs/07_baby_born.png" width="180" alt="TREVOR PET DS">
</p>

*Left to right: `docs/ok_pickle-forest-ds.png`, `docs/gx_clown3d_world_260.png`,
`docs/touch_120.png`, `docs/07_baby_born.png` — all captured with this harness.*

---

## Quick start

```bash
# 1. dependencies (Python 3.9+, Pillow; numpy only for non-XRGB8888 cores)
pip install -r requirements.txt

# 2. fetch the libretro melonDS DS core into ./cores/  (Linux x86_64 nightly build)
bash setup_core.sh

# 3. run 120 frames (~2 s of DS time) and save one screenshot
python3 run_nds.py game.nds --frames 120 --shot out.png

# 4. scripted input: tap A at frames 30-33, capture at frame 20 and 120
python3 run_nds.py game.nds --frames 120 \
    --press "A@30-33" --shot "20:title.png" --shot "120:day1.png" --outdir shots

# 5. touch the bottom screen at pixel (128,105) during frames 40-44
python3 run_nds.py game.nds --frames 120 --touch "40-44@128,105" --shot "120:bet.png"

# 6. whole timeline from JSON
python3 run_nds.py game.nds --script examples/seq.json --outdir shots

# 7. self-test (core + GX 3D via open-source clown3d-DS; optional boot test on your own ROMs)
python3 selftest.py --fetch-clown3d
python3 selftest.py --rom game.nds
```

### 한국어 빠른 시작

GUI·Qt·OpenGL 없이 **진짜 `.nds` ROM**(ARM9 GX 하드웨어 3D를 쓰는 ROM 포함)을 불러와
프레임을 진행시키고, 버튼·터치를 주입하고, **256×384 듀얼스크린 PNG**를 저장하는
초경량 하네스입니다. 순수 Python 3 + `ctypes`만 씁니다.

```bash
pip install -r requirements.txt        # Pillow (PNG 저장)
bash setup_core.sh                     # 공식 Libretro buildbot에서 melonDS DS 코어 받기 → cores/
python3 run_nds.py game.nds --frames 120 --shot out.png
python3 run_nds.py game.nds --frames 120 --press "A@30-33" --shot "20:title.png" --shot "120:day1.png" --outdir shots
python3 run_nds.py game.nds --frames 120 --touch "40-44@128,105" --shot "120:bet.png"
python3 run_nds.py game.nds --script examples/seq.json --outdir shots
python3 selftest.py --fetch-clown3d    # 자체 테스트 (GX 3D 검증용 clown3d-DS 자동 다운로드)
```

- `--frames N`: `retro_run()`을 N번 실행합니다(프레임 0부터 시작).
- `--press "A@30-33"`: 프레임 30~33 동안 A 버튼을 누른 상태. `"A+START@10-12"`처럼 `+`로 동시 입력.
- `--touch "40-44@128,105"`: 프레임 40~44 동안 하단 화면 픽셀 (128,105)를 터치 (`X 0..255`, `Y 0..191`).
- `--shot "F:path"`: F프레임이 지난 직후 캡처. `F`를 생략하면 `--frames` 마지막 시점.
- `--interval N --outdir DIR`: N프레임마다 자동 덤프 (`DIR/frame_00020.png` …).
- `--script FILE`: JSON 타임라인(`examples/seq.json` 참고).
- `--jit`: 기본은 **꺼 둠**. FreeBIOS 부팅 스텁에서 x86 JIT이 오작동하므로 인터프리터로 돌립니다(그래도 170~320 fps).
- `--save-dir DIR`: SRAM 저장 위치(미지정 시 임시 폴더를 쓰고 종료 시 삭제).

---

## What's in this repo

```
ai-melonds/
├── run_nds.py            # the harness (libretro frontend, pure ctypes)
├── setup_core.sh         # downloads the official Libretro melonDS DS core into ./cores/
├── selftest.py           # end-to-end self-test (core, GX 3D, boot, JSON timeline)
├── mailbox-newleaf-q/    # closed-loop RAM mailbox example (PKAI + NewLeaf-DS Q-runner)
├── requirements.txt      # Pillow (+ numpy for RGB565/1555 cores)
├── examples/seq.json     # JSON timeline example
├── docs/                 # preview screenshots (our own homebrew + open-source clown3d-DS)
├── LICENSE               # MIT
└── .gitignore            # cores/, test-roms/, *.nds, saves/, shots/, last_core_log.txt
```

**Not shipped here (gitignored):** core binaries (`cores/`), ROMs (`*.nds`, `test-roms/`),
saves (`saves/`), captured screens (`shots/`), and the per-run `last_core_log.txt`.
Bring your own ROMs (homebrew or dumps you own) and fetch the core with `setup_core.sh`.

## Closed-Loop RAM Mailbox Example (`PKAI` + NewLeaf-DS Q-Runner)

[`mailbox-newleaf-q/`](mailbox-newleaf-q/README.md) shows the loop closed: the game publishes a
64-byte state key into a fixed RAM mailbox every frame (`ai_mailbox.h`: magic `"PKAI"`, version 1,
checksum `sum ^ 0xA5A5A5A5`, a 2-line `main.c` patch), the harness scans it straight out of the
core's system RAM (no symbol addresses needed), and a learned tabular Q-policy
(`newleaf_q_policy.json`, 9,511 states, 7 DS buttons) picks the next action, which is injected
frame-by-frame — no GUI, no GDB halt, no keyboard focus.

- `auto_libretro.py` — headless closed-loop runner (recommended), can save PNGs and an
  ai-melonds `--script` replay timeline.
- `auto_melonds.py` + `extract_state.py` — same loop against a GUI melonDS GDB-stub mailbox.
- `run_q_policy.py` — standalone policy executor (`info` / `probe` / `stdin` / `watch` / `manual`).
- `train/` — the Q-learning training pipeline (`env_main.c` bridge over the unmodified game C
  core, `train_newleaf_ai.py`, `plot_training.py`) plus logs and the learning-curve figure.

ROMs and the game source are not included; rebuild the ROM with the 2-line `ai_mailbox.h` patch
described in [`mailbox-newleaf-q/README.md`](mailbox-newleaf-q/README.md).

## The core

| Item | Value |
|---|---|
| Core | **melonDS DS 1.4.0** (`melondsds_libretro.so`, Libretro nightly build 2026-12-30) |
| Size / SHA-256 | 5,381,936 B / `3a2533677b458e1f2199748a001465a95c7a2e5f8b725ba054e1db93ebe39b77` |
| Source | `https://buildbot.libretro.com/nightly/linux/x86_64/latest/melondsds_libretro.so.zip` |
| Renderer | **Software (threaded software renderer)** — works with no OpenGL context; the core falls back to its built-in software renderer |
| 3D | **ARM9 GX 3D works** — the core contains `melonDS::SoftRenderer3D` and rasterizes GX commands in software (verified with `clown3d-DS`) |
| Output | 256×384 (top-bottom), `XRGB8888` frames → PNG |
| Speed | **~170–320 fps** with the interpreter (3–5× real time), 3D ROMs included |
| BIOS / firmware | built-in **FreeBIOS** + built-in firmware (no BIOS dump needed, Direct Boot) |

> The legacy `melonds_libretro.so` (0.9.3) segfaults inside `retro_load_game` in this
> harness, so it is not used. `run_nds.py` always prefers `cores/melondsds_libretro.so`;
> pass `--core PATH` to use another libretro melonDS build.
>
> The Libretro nightly moves every day. The build above is the one this repo was tested
> with; any newer nightly should behave the same (and the SHA-256 will differ).

## CLI reference

```
run_nds.py ROM [--frames N] [--shot [FRAME:]PATH]... [--outdir DIR] [--interval N]
          [--press BTN[@A-B]]... [--touch X,Y@A-B]... [--script FILE]
          [--renderer software|threaded|opengl|compute] [--jit]
          [--layout top-bottom|bottom-top|left-right|right-left]
          [--console ds|dsi|auto] [--option KEY=VALUE]... [--core PATH]
          [--save-dir DIR] [--system-dir DIR] [--info] [--verbose]
```

- **Frame numbers**: the first `retro_run()` call is frame 0. `--press A@30-33` holds A on
  frames 30, 31, 32 and 33 (inclusive).
- **`--shot F:path`**: captures right after frames `0..F-1` have run (F frames elapsed).
  Without `F` it captures at the end of `--frames`. A relative `path` with no directory
  part is placed under `--outdir`.
- **`--touch X,Y@A-B`** (or `A-B@X,Y`): touchscreen (bottom screen) pixel coordinates,
  X 0..255, Y 0..191. Converted to libretro pointer coordinates for the active
  `--layout` automatically.
- **`--press`**: `A`, `B`, `X`, `Y`, `L`, `R`, `L2`, `R2`, `L3`, `R3`, `START`, `SELECT`,
  `UP`, `DOWN`, `LEFT`, `RIGHT`. Combine with `+` (`"A+START@10-12"`).
- **`--interval N`**: also dump a PNG every N frames as `--outdir/<prefix>_00020.png`
  (`--prefix`, default `frame`).
- **`--renderer`**: default `software`. `threaded` = multi-threaded software renderer
  (tested). `opengl` / `compute` need a GL context the harness does not provide — the
  core just falls back to software.
- **`--jit`**: **off by default.** With the x86 JIT enabled on this host, the FreeBIOS
  boot stub hits `undefined ARM9 instruction` / `prefetch abort` and the ROM never starts,
  so the harness runs the interpreter (~200 fps headless is plenty). Pass `--jit` only if
  you are providing your own BIOS/firmware via `--system-dir`.
- **`--layout`**: `top-bottom` (default, 256×384), `bottom-top`, `left-right`, `right-left`.
- **`--console`**: `ds` (default via core auto), `dsi`, `auto`.
- **`--option KEY=VALUE`**: override any core variable (repeatable).
- **`--save-dir`**: SRAM location. Without it every run uses a fresh temp dir that is
  discarded on exit (reproducible runs).
- **`--system-dir`**: melonDS system dir (BIOS/firmware/wfcsettings). Defaults to a temp dir.
- **`--info`**: print core name/version/extensions and exit.
- **`--verbose`**: stream the core log to the terminal. By default the core log goes to
  `last_core_log.txt` and only a line count is printed.

## JSON timeline (`--script`)

```json
{
  "frames": 200,
  "events": [
    {"press": "A", "start": 20, "hold": 4},
    {"press": ["DOWN"], "start": 40, "hold": 3},
    {"touch": [128, 90], "start": 90, "hold": 5},
    {"shot": {"at": 61, "path": "script_061.png"}},
    {"shot": {"at": 200, "path": "script_200.png"}}
  ]
}
```

- `press`: a string (`"A"`, `"A+START"`) or an array. `start` (frame), and `hold` (frame
  count, default 1) or `end` (inclusive last frame).
- `touch`: `[x, y]` bottom-screen pixel coordinates, with `start`/`hold` or `end`.
- `shot`: `{"at": frame, "path": "..."}` or a plain string (captured at the current frame).
  Works together with `--outdir`.
- `frames`: omit it to use `--frames`, or last event frame + 1.

See `examples/seq.json` for a ready-to-run file.

## Core option defaults set by `run_nds.py`

| Key | Value | Why |
|---|---|---|
| `melonds_render_mode` | `software` | works without GL; 3D goes through the built-in SoftRenderer3D |
| `melonds_threaded_renderer` | `disabled` (`enabled` with `--renderer threaded`) | deterministic frames |
| `melonds_screen_layout1` | `top-bottom` (`--layout`) | 256×384 dual-screen PNG |
| `melonds_screen_gap` | `0` | exactly 256×384, no padding |
| `melonds_jit_enable` | `disabled` (`enabled` with `--jit`) | see the FreeBIOS/JIT note above |
| `melonds_touch_mode` | `touch` | touchscreen input |
| `melonds_show_*` | `disabled` / `cursor=never` | no OSD overlays |
| `melonds_mic_input` | `silence` | no microphone |
| everything else | unset → core default | console auto (DS), built-in firmware, Direct Boot, … |

Any core variable can be overridden with `--option KEY=VALUE`. The full list of variables
the core asks for shows up in `last_core_log.txt` (or `--verbose`) as
`Failed to get value for ...; defaulting to ...` lines.

## Self-test

`python3 selftest.py` checks:

| Test | ROM | Expected |
|---|---|---|
| core info | — | core loads and reports `melonDS DS 1.4.0` |
| **GX 3D** | `test-roms/clown3d-DS.nds` (fetch with `--fetch-clown3d`) | after `A@20-24` the top screen turns from a blank title into a 3D world: 1 → 390 colours, 77 % non-black |
| boot | each `--rom PATH` you pass | 256×384 frame, >50 % non-black |
| JSON timeline | first `--rom` + `examples/seq.json` | `script_061.png` and `script_200.png` are written |

Results are written to `shots/selftest/` (gitignored). Without `test-roms/clown3d-DS.nds`
the GX 3D check is skipped with a note.

Sample open-source / homebrew ROMs that work well as `--rom` inputs (all published by the
same author): [pickle-forest-ds](https://github.com/cheolgwongwon-crypto/pickle-forest-ds),
[ds-horse-racing](https://github.com/cheolgwongwon-crypto/ds-horse-racing) (DERBY DS),
[trevor-pet-ds](https://github.com/cheolgwongwon-crypto/trevor-pet-ds),
[bug-csi-ds](https://github.com/cheolgwongwon-crypto/bug-csi-ds).

## Known limits

- OpenGL / compute renderers are unavailable (no GL context) — the software renderer
  handles both 2D and 3D.
- Microphone, camera and WFC networking are not supported (melonDS defaults: silence /
  offline).
- Saves do not persist between runs unless you pass `--save-dir`.
- On first run the core creates `wfcsettings.bin` etc. in its (temporary) system dir,
  removed when the process exits.
- The prebuilt core from the Libretro buildbot is **Linux x86_64**. On other platforms
  build melonDS DS as a libretro core yourself and pass `--core PATH` (or drop it in
  `cores/melondsds_libretro.so`).

## Credits

- **melonDS** by Arisotura and contributors — the DS emulator; **melonDS DS** (libretro
  core by Jesse Talavera-Greenberg and contributors).
- **Libretro / RetroArch** — the libretro API and the buildbot hosting the core.
- **clown3d-DS** by Bl0ckeduser (modified FreeBSD license) — the open-source libnds
  homebrew used to verify GX 3D rendering: <https://github.com/bl0ckeduser/clown3d-DS>
  (`clown3d-DS.nds`, SHA-256 `aa2638f126e8562dee4d53140b06dcb09a32854712614bc3af3e0440e391bfb3`).
  It is **not** redistributed in this repo; `selftest.py --fetch-clown3d` downloads it
  from upstream.
- **Pillow** for PNG encoding.

## License

[MIT](LICENSE) © 2026 cheolgwongwon-crypto

This project ships no Nintendo ROMs, BIOS dumps, or commercial assets. Use it only with
homebrew ROMs or dumps you are legally allowed to run.
