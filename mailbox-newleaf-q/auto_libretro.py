#!/usr/bin/env python3
"""
Fully automatic, headless play on the ai-melonds harness.

    ai-melonds Emulator (libretro melonDS DS core, ctypes)
        |  retro_get_memory_data(SYSTEM_RAM)   <- AI mailbox state key
        v
    Q policy (eps = deploy 0.15)  ->  action + ticks
        |  emu.step(ticks, buttons=[action])   <- frame-exact input
        v
    repeat, optionally saving PNG screenshots and a replayable
    ai-melonds --script timeline

This is the recommended path: no GUI, no keyboard focus, no GDB halt,
deterministic frame stepping at several times real time.

Prerequisites:
  - ai-melonds checkout with the core fetched:
        git clone https://github.com/cheolgwongwon-crypto/ai-melonds
        cd ai-melonds && bash setup_core.sh
  - ROM built with ai_mailbox.h (see README)
  - Pillow if you want screenshots (ai-melonds requirement)

Example:
    python3 auto_libretro.py game.nds --harness-dir ../ai-melonds \
        --max-steps 400 --seed 7 --shot-dir shots --script-out replay.json
"""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import sys
from pathlib import Path
from typing import Optional

from extract_state import MAILBOX_SIZE, Mailbox, parse_mailbox, scan_bytes
from run_q_policy import DEFAULT_POLICY, DecisionLog, Policy, Runner, emit

RETRO_MEMORY_SYSTEM_RAM = 2

# Same core-option defaults as ai-melonds' run_nds.py CLI.
DEFAULT_OPTIONS = {
    "melonds_render_mode": "software",
    "melonds_threaded_renderer": "disabled",
    "melonds_screen_layout1": "top-bottom",
    "melonds_screen_gap": "0",
    "melonds_show_bios_warnings": "disabled",
    "melonds_show_cursor": "never",
    "melonds_show_lid_state": "disabled",
    "melonds_show_mic_state": "disabled",
    "melonds_show_camera_state": "disabled",
    "melonds_show_sensor_reading": "disabled",
    "melonds_show_unsupported_features": "disabled",
    "melonds_show_current_layout": "disabled",
    "melonds_touch_mode": "touch",
    "melonds_jit_enable": "disabled",  # FreeBIOS boot breaks with JIT on
    "melonds_audio_bitdepth": "16bit",
    "melonds_mic_input": "silence",
}


def load_emulator_class(harness_dir: Optional[Path]):
    """Import Emulator from an ai-melonds checkout (run_nds.py)."""
    candidates = []
    if harness_dir:
        candidates.append(harness_dir)
    if os.environ.get("AI_MELONDS_DIR"):
        candidates.append(Path(os.environ["AI_MELONDS_DIR"]))
    here = Path(__file__).resolve().parent
    # here.parent is the ai-melonds checkout root when this folder sits
    # inside the repository as mailbox-newleaf-q/.
    candidates += [here.parent, here / "ai-melonds",
                   Path.cwd() / "ai-melonds", Path.cwd().parent / "ai-melonds",
                   Path.cwd(), Path.home() / "ai-melonds"]
    for cand in candidates:
        run_nds = cand / "run_nds.py"
        if run_nds.is_file():
            spec = importlib.util.spec_from_file_location("ai_melonds_run_nds",
                                                          run_nds)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
            return module.Emulator, cand
    raise FileNotFoundError(
        "ai-melonds를 찾지 못했어. --harness-dir로 체크아웃 경로를 주거나 "
        "AI_MELONDS_DIR 환경변수를 설정해. "
        "(git clone https://github.com/cheolgwongwon-crypto/ai-melonds)")


class MailboxMemory:
    """Read the AI mailbox from libretro system RAM (or savestate)."""

    def __init__(self, emu, mode: str = "auto"):
        self.emu = emu
        self.mode = mode
        self.offset: Optional[int] = None
        lib = emu.lib
        lib.retro_get_memory_data.argtypes = [ctypes.c_uint]
        lib.retro_get_memory_data.restype = ctypes.c_void_p
        lib.retro_get_memory_size.argtypes = [ctypes.c_uint]
        lib.retro_get_memory_size.restype = ctypes.c_size_t
        lib.retro_serialize_size.argtypes = []
        lib.retro_serialize_size.restype = ctypes.c_size_t
        lib.retro_serialize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        lib.retro_serialize.restype = ctypes.c_bool

    def _ram_image(self) -> Optional[bytes]:
        ptr = self.emu.lib.retro_get_memory_data(RETRO_MEMORY_SYSTEM_RAM)
        size = self.emu.lib.retro_get_memory_size(RETRO_MEMORY_SYSTEM_RAM)
        if not ptr or size < MAILBOX_SIZE:
            return None
        return ctypes.string_at(ptr, size)

    def _serialize_image(self) -> Optional[bytes]:
        size = self.emu.lib.retro_serialize_size()
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not self.emu.lib.retro_serialize(buf, size):
            return None
        return buf.raw

    def _image(self) -> tuple[Optional[bytes], str]:
        if self.mode in ("auto", "ram"):
            img = self._ram_image()
            if img is not None:
                return img, "ram"
            if self.mode == "ram":
                return None, "ram"
        return self._serialize_image(), "serialize"

    def sample(self) -> Optional[Mailbox]:
        """Current mailbox, or None if the game has not published yet."""
        img, _how = self._image()
        if img is None:
            return None
        if self.offset is not None:
            mb = parse_mailbox(img[self.offset:self.offset + MAILBOX_SIZE],
                               address=self.offset)
            if mb is not None:
                return mb
            self.offset = None  # stale (reset?): rescan below
        mb = scan_bytes(img)
        if mb is not None:
            self.offset = mb.address
        return mb


def execute_action(emu, action: str, ticks: int, gap_frames: int,
                   shot_path: Optional[Path]) -> None:
    """Hold the action's button for `ticks` frames, then release.

    The release gap matters: dialogue/cutscene advance is keys_down
    (edge) triggered, so back-to-back A actions need at least one
    released frame between them to register as a new press.
    """
    buttons = [] if action == "WAIT" else [action]
    emu.set_buttons(buttons)
    for i in range(ticks):
        if shot_path is not None and i == ticks - 1:
            # ai-melonds captures only frames flagged in advance.
            if hasattr(emu, "_capture_requested"):
                emu._capture_requested = True
        emu.run_frame()
        if hasattr(emu, "_capture_requested"):
            emu._capture_requested = False
    if shot_path is not None:
        shot_path.parent.mkdir(parents=True, exist_ok=True)
        emu.screenshot(str(shot_path))
    if gap_frames > 0:
        emu.set_buttons([])
        for _ in range(gap_frames):
            emu.run_frame()


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="Auto-play NewLeaf-DS headless via ai-melonds.")
    ap.add_argument("rom", help="path to .nds ROM (built with ai_mailbox.h)")
    ap.add_argument("--harness-dir", type=Path, default=None,
                    help="ai-melonds checkout directory")
    ap.add_argument("--core", default=None, help="libretro core .so path")
    ap.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    ap.add_argument("--eps", type=float, default=None,
                    help="default: policy deploy_eps (0.15)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--unseen", choices=("nearest", "random"), default="nearest")
    ap.add_argument("--stuck-threshold", type=int, default=8)
    ap.add_argument("--max-steps", type=int, default=400,
                    help="actions to take (0 = forever, default 400)")
    ap.add_argument("--boot-frames", type=int, default=600,
                    help="max frames to wait for the first mailbox publish")
    ap.add_argument("--gap-frames", type=int, default=1,
                    help="released frames between actions (default 1)")
    ap.add_argument("--memory-mode", choices=("auto", "ram", "serialize"),
                    default="auto")
    ap.add_argument("--story-mask", type=lambda s: int(s, 0), default=None)
    ap.add_argument("--log", type=Path, default=None)
    ap.add_argument("--shot-dir", type=Path, default=None,
                    help="save a PNG every --shot-every decisions")
    ap.add_argument("--shot-every", type=int, default=50)
    ap.add_argument("--script-out", type=Path, default=None,
                    help="write an ai-melonds --script replay timeline")
    ap.add_argument("--save-dir", default=None)
    ap.add_argument("--system-dir", default=None)
    ap.add_argument("--console", choices=("ds", "dsi", "auto"), default=None)
    ap.add_argument("--jit", action="store_true",
                    help="enable JIT (breaks FreeBIOS boot on some hosts)")
    ap.add_argument("--option", action="append", default=[],
                    metavar="KEY=VALUE", help="core option override")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    try:
        Emulator, harness_dir = load_emulator_class(args.harness_dir)
    except FileNotFoundError as e:
        print(str(e), file=sys.stderr)
        return 1

    options = dict(DEFAULT_OPTIONS)
    if args.jit:
        options["melonds_jit_enable"] = "enabled"
    if args.console:
        options["melonds_console_mode"] = args.console
    for kv in args.option:
        k, _, v = kv.partition("=")
        options[k] = v

    policy = Policy(args.policy)
    eps = policy.deploy_eps if args.eps is None else args.eps
    runner = Runner(policy, eps=eps, seed=args.seed, unseen=args.unseen,
                    stuck_threshold=args.stuck_threshold)
    log = DecisionLog(args.log)
    timeline_events = []

    emu = Emulator(args.rom, core_path=args.core, options=options,
                   system_dir=args.system_dir, save_dir=args.save_dir,
                   verbose=args.verbose)
    try:
        emu.load()
        memory = MailboxMemory(emu, mode=args.memory_mode)
        print(f"[ai-melonds] {harness_dir} / eps={eps} / "
              f"geometry={emu.geometry}", file=sys.stderr)

        # Boot until the game publishes its first state key.
        mb = None
        for _ in range(args.boot_frames):
            emu.run_frame()
            mb = memory.sample()
            if mb is not None:
                break
        if mb is None:
            print("메일박스가 발행되지 않았어. ai_mailbox.h를 넣고 빌드한 "
                  "ROM인지, 코어가 SYSTEM_RAM을 노출하는지 확인해 "
                  "(--memory-mode serialize도 시도해봐).", file=sys.stderr)
            return 1
        print(f"[mailbox] offset={mb.address:#x} first state={mb.state()}",
              file=sys.stderr)

        while args.max_steps == 0 or runner.step < args.max_steps:
            if runner.step > 0:
                mb = memory.sample()
                if mb is None:
                    print("메일박스를 잃어버렸어 (리셋?).", file=sys.stderr)
                    return 1
            decision = runner.decide(mb.state(args.story_mask))
            emit(decision, log)
            if args.script_out and decision.action != "WAIT":
                timeline_events.append({
                    "press": decision.action,
                    "start": emu.frame,
                    "hold": decision.ticks,
                })
            shot_path = None
            if (args.shot_dir and args.shot_every > 0
                    and decision.step % args.shot_every == 0):
                shot_path = args.shot_dir / f"step_{decision.step:05d}.png"
            execute_action(emu, decision.action, decision.ticks,
                           args.gap_frames, shot_path)
    except KeyboardInterrupt:
        print("\n종료.", file=sys.stderr)
        return 130
    finally:
        if args.script_out and timeline_events:
            args.script_out.parent.mkdir(parents=True, exist_ok=True)
            with open(args.script_out, "w", encoding="utf-8") as f:
                json.dump({"frames": emu.frame, "events": timeline_events},
                          f, ensure_ascii=False, indent=1)
            print(f"[script] {args.script_out} "
                  f"({len(timeline_events)} events, {emu.frame} frames)",
                  file=sys.stderr)
        log.close()
        emu.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
