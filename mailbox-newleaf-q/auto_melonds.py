#!/usr/bin/env python3
"""
Fully automatic play: melonDS GDB mailbox -> Q policy -> keyboard.

Loop, once per action:
  1. halt ARM9 via the GDB stub, read the AI mailbox state key, resume
  2. epsilon-greedy decision from the Q table (eps = deploy 0.15)
  3. hold the mapped key into the focused melonDS window for the
     action's ticks, then repeat

Prerequisites:
  - ROM built with ai_mailbox.h (see README)
  - melonDS: Config > Emu settings > Devtools > Enable GDB stub
    (ARM9 port 3333), JIT off if your build needs it for the stub
  - melonDS window focused while this runs (keys go to the focus)
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Optional

from extract_state import GdbError, MailboxReader
from run_q_policy import (DEFAULT_KEYMAP, DEFAULT_POLICY, Actuator,
                          DecisionLog, Policy, Runner, emit, make_keyboard)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Auto-play NewLeaf-DS in melonDS.")
    ap.add_argument("--policy", type=Path, default=DEFAULT_POLICY)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=3333)
    ap.add_argument("--ram-mb", type=int, default=4)
    ap.add_argument("--address", type=lambda s: int(s, 0), default=None)
    ap.add_argument("--story-mask", type=lambda s: int(s, 0), default=None)
    ap.add_argument("--eps", type=float, default=None,
                    help="default: policy deploy_eps (0.15)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--unseen", choices=("nearest", "random"), default="nearest")
    ap.add_argument("--stuck-threshold", type=int, default=8)
    ap.add_argument("--max-steps", type=int, default=400,
                    help="actions to take (0 = forever, default 400)")
    ap.add_argument("--log", type=Path, default=None)
    ap.add_argument("--no-keyboard", action="store_true",
                    help="decide and print only, do not press keys")
    ap.add_argument("--dry-run-keys", action="store_true")
    ap.add_argument("--start-delay", type=float, default=3.0,
                    help="seconds to focus the melonDS window first")
    ap.add_argument("--settle-seconds", type=float, default=0.05,
                    help="extra pause after each action before sampling")
    ap.add_argument("--tick-seconds", type=float, default=1.0 / 60.0)
    ap.add_argument("--gap-seconds", type=float, default=1.0 / 60.0)
    for action in ("up", "down", "left", "right", "a", "b"):
        ap.add_argument(f"--key-{action}", default=None)
    args = ap.parse_args(argv)

    policy = Policy(args.policy)
    eps = policy.deploy_eps if args.eps is None else args.eps
    runner = Runner(policy, eps=eps, seed=args.seed, unseen=args.unseen,
                    stuck_threshold=args.stuck_threshold)

    keymap = dict(DEFAULT_KEYMAP)
    for action in ("UP", "DOWN", "LEFT", "RIGHT", "A", "B"):
        override = getattr(args, f"key_{action.lower()}")
        if override:
            keymap[action] = override.lower()
    keyboard = None if args.no_keyboard else make_keyboard(args.dry_run_keys)
    actuator = Actuator(keyboard, keymap, args.tick_seconds, args.gap_seconds)
    log = DecisionLog(args.log)

    print(f"정책: {policy.name} / eps={eps} / 키 매핑: {keymap}",
          file=sys.stderr)
    if args.start_delay > 0 and keyboard is not None:
        print(f"{args.start_delay:.0f}초 뒤 시작… melonDS 창을 클릭해 둬. "
              "중단은 Ctrl+C.", file=sys.stderr)
        time.sleep(args.start_delay)

    try:
        with MailboxReader(args.host, args.port, args.ram_mb,
                           args.address) as reader:
            while args.max_steps == 0 or runner.step < args.max_steps:
                mb = reader.sample()
                decision = runner.decide(mb.state(args.story_mask))
                emit(decision, log)
                actuator.execute(decision)
                if args.settle_seconds > 0:
                    time.sleep(args.settle_seconds)
    except (OSError, GdbError) as e:
        print(f"자동 실행 실패: {e}", file=sys.stderr)
        print("melonDS GDB 스텁이 켜져 있는지, ROM에 ai_mailbox.h가 "
              "들어가 있는지 확인해.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n종료.", file=sys.stderr)
        return 130
    finally:
        log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
