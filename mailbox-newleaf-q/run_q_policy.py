#!/usr/bin/env python3
"""
NewLeaf-DS Q-policy runner for melonDS.

This program is the *policy executor* half of the setup:

    state key  ->  epsilon-greedy over the Q table  ->  action (+ hold ticks)
                                                              |
                                                    optional keyboard press
                                                    into the focused melonDS

It does not read the game's RAM or screen by itself.  A state extractor
(RAM reader, screen parser, or you typing states by hand) supplies state
keys through one of the modes below; this runner turns them into actions.

Modes
-----
  info     Print a summary of the policy file.
  probe    Decide one action for one --state and print it as JSON.
  stdin    Read one state per line (JSON list / {"state": [...]} / "5,0,14,1,0,0"),
           print one action JSON per line.  Pipe an extractor into this.
  manual   Type state keys at a prompt; optionally press keys into melonDS.
  watch    Watch a state file; every time the extractor rewrites it,
           decide and (optionally) press the action.

Important: the policy was evaluated with deploy eps=0.15.  Pure greedy
(eps=0) loops badly in this game (see the evaluation block in the JSON),
so eps defaults to the policy's own deploy_eps.  Override with --eps only
if you know why.

Only the Python standard library is required.  Keyboard output uses
pynput if it is installed, otherwise a small platform fallback
(Windows: SendInput via ctypes, Linux/X11: xdotool, macOS: osascript).
"""

from __future__ import annotations

import argparse
import json
import os
import random
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

DEFAULT_POLICY = Path(__file__).with_name("newleaf_q_policy.json")


# --------------------------------------------------------------------------
# Policy
# --------------------------------------------------------------------------

@dataclass
class Decision:
    step: int
    state: tuple[int, ...]
    action: str
    action_index: int
    ticks: int
    source: str            # greedy | epsilon | unseen-random | unseen-nearest | stuck-escape
    known_state: bool
    q: Optional[list[float]] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "state": list(self.state),
            "action": self.action,
            "action_index": self.action_index,
            "ticks": self.ticks,
            "source": self.source,
            "known_state": self.known_state,
            "q": self.q,
        }


class Policy:
    def __init__(self, path: Path):
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        self.raw = raw
        self.name: str = raw.get("name", path.name)
        self.game: str = raw.get("game", "")
        self.actions: list[str] = list(raw["actions"])
        self.action_ticks: list[int] = list(
            raw.get("action_ticks", [8] * len(self.actions))
        )
        if len(self.action_ticks) != len(self.actions):
            raise ValueError("action_ticks length does not match actions")
        self.deploy_eps: float = float(raw.get("deploy_eps", 0.15))

        self.table: dict[tuple[int, ...], list[float]] = {}
        for row in raw["q_rows"]:
            key = tuple(int(x) for x in row["key"])
            q = [float(x) for x in row["q"]]
            if len(q) != len(self.actions):
                raise ValueError(f"Q row for {key} has {len(q)} values, "
                                 f"expected {len(self.actions)}")
            if key in self.table:
                raise ValueError(f"duplicate Q row for state {key}")
            self.table[key] = q

        # Index for the overworld nearest fallback: (zone, tx, ty) -> rows
        self._tile_index: dict[tuple[int, int, int], list[list[float]]] = {}
        for key, q in self.table.items():
            if len(key) >= 6 and key[0] == 5:
                self._tile_index.setdefault((key[1], key[2], key[3]), []).append(q)

    # -- Q lookup ---------------------------------------------------------
    def lookup(self, state: tuple[int, ...], unseen: str) -> tuple[Optional[list[float]], bool, str]:
        """Return (q_values, known, how). q_values is None for pure-random unseen."""
        q = self.table.get(state)
        if q is not None:
            return q, True, "exact"
        if unseen == "nearest":
            q = self._nearest_q(state)
            if q is not None:
                return q, False, "nearest"
        return None, False, "random"

    def _nearest_q(self, state: tuple[int, ...]) -> Optional[list[float]]:
        # Overworld: average Q of every known row on the same tile
        # (same zone/tx/ty, any act_kind / story_flags).  Standing on the
        # same tile with a different interactable nearby is the closest
        # thing the table knows about.
        if len(state) >= 6 and state[0] == 5:
            rows = self._tile_index.get((state[1], state[2], state[3]))
            if rows:
                return [sum(r[i] for r in rows) / len(rows)
                        for i in range(len(self.actions))]
            return None  # unknown tile: no meaningful neighbour, go random
        # Other state types: same type, same length, fewest differing fields.
        best_dist: Optional[int] = None
        best: list[list[float]] = []
        for key, q in self.table.items():
            if key[0] != state[0] or len(key) != len(state):
                continue
            dist = sum(1 for a, b in zip(key, state) if a != b)
            if best_dist is None or dist < best_dist:
                best_dist, best = dist, [q]
            elif dist == best_dist:
                best.append(q)
        if best:
            return [sum(r[i] for r in best) / len(best)
                    for i in range(len(self.actions))]
        return None


class Runner:
    """Stateful epsilon-greedy executor with stuck-state escape."""

    def __init__(self, policy: Policy, eps: float, seed: Optional[int],
                 unseen: str = "nearest", stuck_threshold: int = 8):
        if not 0.0 <= eps <= 1.0:
            raise ValueError("--eps must be between 0 and 1")
        self.policy = policy
        self.eps = eps
        self.unseen = unseen
        self.stuck_threshold = stuck_threshold
        self.rng = random.Random(seed)
        self.step = 0
        self._last_state: Optional[tuple[int, ...]] = None
        self._same_state_run = 0
        self._last_action_index: Optional[int] = None

    def decide(self, state: Sequence[int]) -> Decision:
        state = tuple(int(x) for x in state)
        if not state:
            raise ValueError("empty state key")
        self.step += 1

        if state == self._last_state:
            self._same_state_run += 1
        else:
            self._last_state = state
            self._same_state_run = 1

        q, known, how = self.policy.lookup(state, self.unseen)
        n = len(self.policy.actions)

        stuck = (self.stuck_threshold > 0
                 and self._same_state_run >= self.stuck_threshold)
        if stuck:
            # Same state over and over: the greedy action is not changing
            # anything.  Force a different, non-WAIT action once.
            pool = [i for i in range(n)
                    if i != self._last_action_index
                    and self.policy.actions[i] != "WAIT"] or list(range(n))
            idx = self.rng.choice(pool)
            source = "stuck-escape"
            self._same_state_run = 0
        elif q is None:
            # Unseen state, q_init was optimistic-equal for every action,
            # so this is a uniform tie-break, same as in training.
            idx = self.rng.randrange(n)
            source = "unseen-random"
        elif self.rng.random() < self.eps:
            idx = self.rng.randrange(n)
            source = "epsilon" if known else "epsilon-unseen-nearest"
        else:
            best = max(q)
            ties = [i for i, v in enumerate(q) if abs(v - best) <= 1e-12]
            idx = self.rng.choice(ties)  # uniform on exact ties, per deploy_policy
            source = "greedy" if known else "unseen-nearest"

        self._last_action_index = idx
        return Decision(
            step=self.step,
            state=state,
            action=self.policy.actions[idx],
            action_index=idx,
            ticks=self.policy.action_ticks[idx],
            source=source,
            known_state=known,
            q=q,
        )


# --------------------------------------------------------------------------
# Keyboard output into melonDS
# --------------------------------------------------------------------------

# Default mapping.  CHECK THIS against melonDS > Settings > Input on your
# machine and override with --key-up/--key-down/... if yours differs.
DEFAULT_KEYMAP = {
    "UP": "up",
    "DOWN": "down",
    "LEFT": "left",
    "RIGHT": "right",
    "A": "x",
    "B": "z",
    "WAIT": None,
}


class DryRunKeyboard:
    def press(self, key: Optional[str], seconds: float) -> None:
        print(f"[dry-run] hold {key!r} for {seconds:.3f}s", file=sys.stderr)
        time.sleep(seconds)


class PynputKeyboard:
    def __init__(self):
        from pynput.keyboard import Controller, Key  # type: ignore
        self._ctl = Controller()
        self._special = {
            "up": Key.up, "down": Key.down, "left": Key.left, "right": Key.right,
            "enter": Key.enter, "shift": Key.shift, "space": Key.space,
            "esc": Key.esc, "tab": Key.tab,
        }

    def press(self, key: Optional[str], seconds: float) -> None:
        if key is None:
            time.sleep(seconds)
            return
        k = self._special.get(key, key)
        self._ctl.press(k)
        try:
            time.sleep(seconds)
        finally:
            self._ctl.release(k)


class WindowsKeyboard:
    VK = {"up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
          "enter": 0x0D, "shift": 0x10, "space": 0x20, "esc": 0x1B, "tab": 0x09}

    def press(self, key: Optional[str], seconds: float) -> None:
        if key is None:
            time.sleep(seconds)
            return
        import ctypes
        vk = self.VK.get(key)
        if vk is None:
            if len(key) != 1:
                raise ValueError(f"unsupported key {key!r} on Windows backend")
            vk = ord(key.upper())
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        user32.keybd_event(vk, 0, 0, 0)
        try:
            time.sleep(seconds)
        finally:
            user32.keybd_event(vk, 0, 0x0002, 0)  # KEYEVENTF_KEYUP


class XdotoolKeyboard:
    NAMES = {"up": "Up", "down": "Down", "left": "Left", "right": "Right",
             "enter": "Return", "shift": "Shift_L", "space": "space",
             "esc": "Escape", "tab": "Tab"}

    def press(self, key: Optional[str], seconds: float) -> None:
        if key is None:
            time.sleep(seconds)
            return
        name = self.NAMES.get(key, key)
        subprocess.run(["xdotool", "keydown", name], check=True)
        try:
            time.sleep(seconds)
        finally:
            subprocess.run(["xdotool", "keyup", name], check=False)


class MacKeyboard:
    CODES = {"up": 126, "down": 125, "left": 123, "right": 124,
             "enter": 36, "shift": 56, "space": 49, "esc": 53, "tab": 48}

    def press(self, key: Optional[str], seconds: float) -> None:
        if key is None:
            time.sleep(seconds)
            return
        if key in self.CODES:
            down = f'key code {self.CODES[key]}'
            up = down  # key code is a tap; duration is approximated by the sleep
            script = f'tell application "System Events" to {down}'
            subprocess.run(["osascript", "-e", script], check=True)
            time.sleep(seconds)
        elif len(key) == 1:
            script = f'tell application "System Events" to keystroke "{key}"'
            subprocess.run(["osascript", "-e", script], check=True)
            time.sleep(seconds)
        else:
            raise ValueError(f"unsupported key {key!r} on macOS backend")


def make_keyboard(dry_run: bool):
    if dry_run:
        return DryRunKeyboard()
    try:
        return PynputKeyboard()
    except Exception:
        pass
    if sys.platform.startswith("win"):
        return WindowsKeyboard()
    if sys.platform == "darwin":
        return MacKeyboard()
    # Linux: xdotool needs X11 (or XWayland focus).
    from shutil import which
    if which("xdotool"):
        return XdotoolKeyboard()
    raise RuntimeError(
        "No keyboard backend available. Install pynput (pip install pynput) "
        "or xdotool, or run without --keyboard and consume the action JSON."
    )


class Actuator:
    """Turns a Decision into a timed key hold (or just a timed wait)."""

    def __init__(self, keyboard, keymap: dict[str, Optional[str]],
                 tick_seconds: float, gap_seconds: float):
        self.keyboard = keyboard
        self.keymap = keymap
        self.tick_seconds = tick_seconds
        self.gap_seconds = gap_seconds

    def execute(self, decision: Decision) -> None:
        seconds = decision.ticks * self.tick_seconds
        if self.keyboard is None:
            return  # JSON-only mode: the consumer owns timing.
        key = self.keymap.get(decision.action)
        self.keyboard.press(key, seconds)
        if self.gap_seconds > 0:
            time.sleep(self.gap_seconds)


# --------------------------------------------------------------------------
# State parsing / logging
# --------------------------------------------------------------------------

def parse_state(text: str) -> tuple[int, ...]:
    text = text.strip()
    if not text:
        raise ValueError("empty state")
    if text.startswith("{"):
        obj = json.loads(text)
        for field_name in ("state", "key", "state_key"):
            if field_name in obj:
                return tuple(int(x) for x in obj[field_name])
        raise ValueError('JSON object needs a "state" (or "key") field')
    if text.startswith("["):
        return tuple(int(x) for x in json.loads(text))
    return tuple(int(x) for x in text.replace(" ", ",").split(",") if x != "")


class DecisionLog:
    def __init__(self, path: Optional[Path]):
        self._f = open(path, "a", encoding="utf-8") if path else None

    def write(self, decision: Decision) -> None:
        if self._f:
            record = {"ts": time.time(), **decision.as_dict()}
            self._f.write(json.dumps(record, ensure_ascii=False) + "\n")
            self._f.flush()

    def close(self) -> None:
        if self._f:
            self._f.close()


# --------------------------------------------------------------------------
# Modes
# --------------------------------------------------------------------------

def emit(decision: Decision, log: DecisionLog) -> None:
    print(json.dumps(decision.as_dict(), ensure_ascii=False), flush=True)
    log.write(decision)


def run_stdin(runner: Runner, actuator: Actuator, log: DecisionLog,
              max_steps: int) -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            state = parse_state(line)
        except Exception as e:
            print(json.dumps({"error": str(e), "input": line.strip()[:200]}),
                  flush=True)
            continue
        decision = runner.decide(state)
        emit(decision, log)
        actuator.execute(decision)
        if max_steps and runner.step >= max_steps:
            break
    return 0


def run_manual(runner: Runner, actuator: Actuator, log: DecisionLog,
               max_steps: int) -> int:
    print("상태키를 입력해 (예: 5,0,14,1,0,0 / 종료: q)", file=sys.stderr)
    while True:
        try:
            line = input(f"[{runner.step + 1}] state> ")
        except EOFError:
            break
        if line.strip().lower() in ("q", "quit", "exit"):
            break
        if not line.strip():
            continue
        try:
            state = parse_state(line)
        except Exception as e:
            print(f"파싱 실패: {e}", file=sys.stderr)
            continue
        decision = runner.decide(state)
        emit(decision, log)
        actuator.execute(decision)
        if max_steps and runner.step >= max_steps:
            break
    return 0


def run_watch(runner: Runner, actuator: Actuator, log: DecisionLog,
              max_steps: int, state_file: Path, poll_seconds: float) -> int:
    print(f"상태 파일 감시 중: {state_file} (Ctrl+C 종료)", file=sys.stderr)
    last_stamp: Optional[tuple[int, int]] = None
    while True:
        try:
            st = state_file.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            stamp = None
        if stamp is not None and stamp != last_stamp:
            # Give the writer a moment to finish; extractors should write
            # atomically (tmp file + rename), but be forgiving.
            time.sleep(0.01)
            try:
                text = state_file.read_text(encoding="utf-8")
                state = parse_state(text)
            except Exception as e:
                print(f"상태 파일 읽기 실패: {e}", file=sys.stderr)
                last_stamp = stamp
                continue
            last_stamp = stamp
            decision = runner.decide(state)
            emit(decision, log)
            actuator.execute(decision)
            if max_steps and runner.step >= max_steps:
                break
        time.sleep(poll_seconds)
    return 0


def print_info(policy: Policy) -> int:
    raw = policy.raw
    print(f"name:          {policy.name}")
    print(f"game:          {policy.game}")
    print(f"algorithm:     {raw.get('algorithm', '')}")
    print(f"actions:       {policy.actions}")
    print(f"action_ticks:  {policy.action_ticks}  (frames held per action)")
    print(f"q_states:      {len(policy.table)}")
    print(f"deploy_eps:    {policy.deploy_eps}  <- use this; greedy loops")
    print(f"training:      {raw.get('training_steps', '?')} steps, "
          f"{raw.get('training_seconds', '?')}s")
    schema = raw.get("state_key_schema", {})
    if schema:
        print("state schema:")
        for k in sorted(schema, key=lambda x: int(x)):
            print(f"  {k}: {schema[k]}")
    ev = raw.get("evaluation", {})
    for label in ("untrained_random", "trained_greedy_eps0", "trained_deploy_policy"):
        if label in ev:
            e = ev[label]
            print(f"{label}: reward_mean={e.get('reward_mean')} "
                  f"tiles_mean={e.get('tiles_mean')} "
                  f"flags_mean={e.get('flags_mean')} "
                  f"best={e.get('best_flag_names', '')}")
    return 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--policy", type=Path, default=DEFAULT_POLICY,
                        help="Q policy JSON (default: next to this script)")
    common.add_argument("--eps", type=float, default=None,
                        help="epsilon for exploration (default: policy deploy_eps)")
    common.add_argument("--seed", type=int, default=None,
                        help="RNG seed for reproducible runs")
    common.add_argument("--unseen", choices=("nearest", "random"),
                        default="nearest",
                        help="unseen-state handling (default: nearest)")
    common.add_argument("--stuck-threshold", type=int, default=8,
                        help="force a different action after this many "
                             "identical states in a row (0 = off)")
    common.add_argument("--max-steps", type=int, default=400,
                        help="stop after N decisions (0 = no limit)")
    common.add_argument("--log", type=Path, default=None,
                        help="append decisions to this JSONL file")
    common.add_argument("--keyboard", action="store_true",
                        help="press keys into the focused window (melonDS)")
    common.add_argument("--dry-run-keys", action="store_true",
                        help="with --keyboard, print key holds instead of pressing")
    common.add_argument("--start-delay", type=float, default=0.0,
                        help="seconds to wait before starting (focus melonDS)")
    common.add_argument("--tick-seconds", type=float, default=1.0 / 60.0,
                        help="seconds per action tick (default: 1/60)")
    common.add_argument("--gap-seconds", type=float, default=1.0 / 60.0,
                        help="pause between actions (default: 1 frame)")
    for action in ("up", "down", "left", "right", "a", "b"):
        common.add_argument(f"--key-{action}", default=None,
                            help=f"keyboard key for {action.upper()}")

    parser = argparse.ArgumentParser(
        description="Run the NewLeaf-DS Q policy against melonDS.")
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("info", parents=[common], help="summarise the policy")
    p_probe = sub.add_parser("probe", parents=[common],
                             help="decide one action for one state")
    p_probe.add_argument("--state", required=True,
                         help='state key, e.g. "5,0,14,1,0,0"')
    sub.add_parser("stdin", parents=[common],
                   help="one state per line in, one action JSON per line out")
    sub.add_parser("manual", parents=[common],
                   help="type state keys interactively")
    p_watch = sub.add_parser("watch", parents=[common],
                             help="act whenever a state file is rewritten")
    p_watch.add_argument("--state-file", type=Path, required=True)
    p_watch.add_argument("--poll-seconds", type=float, default=0.02)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    policy = Policy(args.policy)

    if args.mode == "info":
        return print_info(policy)

    eps = policy.deploy_eps if args.eps is None else args.eps
    if eps == 0:
        print("경고: eps=0 (순수 greedy)은 평가에서 루프에 빠졌어. "
              f"배포값은 eps={policy.deploy_eps}야.", file=sys.stderr)
    runner = Runner(policy, eps=eps, seed=args.seed, unseen=args.unseen,
                    stuck_threshold=args.stuck_threshold)

    keymap = dict(DEFAULT_KEYMAP)
    for action in ("UP", "DOWN", "LEFT", "RIGHT", "A", "B"):
        override = getattr(args, f"key_{action.lower()}")
        if override:
            keymap[action] = override.lower()

    keyboard = None
    if args.keyboard:
        keyboard = make_keyboard(dry_run=args.dry_run_keys)
        print(f"키 매핑: {keymap}  (melonDS 입력 설정과 같은지 확인해)",
              file=sys.stderr)
    actuator = Actuator(keyboard, keymap, args.tick_seconds, args.gap_seconds)
    log = DecisionLog(args.log)

    if args.start_delay > 0:
        print(f"{args.start_delay:.0f}초 뒤 시작… melonDS 창을 클릭해 둬.",
              file=sys.stderr)
        time.sleep(args.start_delay)

    try:
        if args.mode == "probe":
            decision = runner.decide(parse_state(args.state))
            emit(decision, log)
            actuator.execute(decision)
            return 0
        if args.mode == "stdin":
            return run_stdin(runner, actuator, log, args.max_steps)
        if args.mode == "manual":
            return run_manual(runner, actuator, log, args.max_steps)
        if args.mode == "watch":
            return run_watch(runner, actuator, log, args.max_steps,
                             args.state_file, args.poll_seconds)
    except KeyboardInterrupt:
        print("\n종료.", file=sys.stderr)
        return 130
    finally:
        log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
