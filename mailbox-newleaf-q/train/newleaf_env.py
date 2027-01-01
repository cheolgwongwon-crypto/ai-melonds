#!/usr/bin/env python3
"""Thin Python client for the env_bin bridge (real 「튀어나와요 피클의 숲 DS+」 C game core)."""
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ENV_BIN = os.path.join(HERE, "env_bin")

# field order emitted by env_main.c
FIELDS = [
    "frame", "st", "bot", "zone", "px", "py", "tx", "ty", "dir", "ch", "day", "dtime",
    "coins", "flags_lo", "dexseen", "dexd", "medals", "res", "met", "greet", "photo",
    "friend", "pwp", "house", "mart", "ord", "flowers", "bagk", "bagtot",
    "dlg", "da", "dnc", "dsel", "dshown", "cs", "cid", "cbeat", "cwait", "cnc", "csel",
    "cshown", "cbranch", "pk", "psel", "plen", "pcol", "ak", "aa", "tourk", "tourf",
    "fishp", "ch2fish", "ch2bug", "ch2foss", "ch2don", "relic", "cafe", "tours",
    "sfx_chapter", "sfx_chime", "sfx_gold", "sfx_buy", "sfx_catch", "sfx_open",
    "sfx_gather", "sfx_save", "sfx_error", "sfx_talk", "sfx_click",
    "act", "nframes", "flags_hi",
]
IDX = {n: i for i, n in enumerate(FIELDS)}

# actions understood by env_main.c
UP, DOWN, LEFT, RIGHT, A, WAIT, B = 0, 1, 2, 3, 4, 5, 6
ACT_NAMES = ["UP", "DOWN", "LEFT", "RIGHT", "A", "WAIT", "B"]
N_ACT = 7

# bit positions of the 32 story flags (game.h)
FLAG_NAMES = [
    "SOUND", "CS02", "TOOLS", "TENT", "INAUG", "CS03", "GREET3", "ERRAND3",
    "ORD_SET", "CS04", "MAIN_OPEN", "CROSS_SEEN", "SHOP_BOUGHT", "CLOTHES_CHG", "PWP_FIRST", "CAFE_DONE",
    "CS07", "ISLAND_OPEN", "TOUR_FISH", "TOUR_BUG", "TOUR_FOSSIL", "ISLAND_FISH", "RELIC_SPECIAL", "SSANG",
    "BELL_DONE", "ENDING", "LETTER_SENT", "CAMP_INVITED", "RELIC_TALK", "SEEN_PETLINK", "SEEN_FORESTLINK", "HAS_UPGRADE3",
]

# bottom-screen modes (BottomMode enum)
BOT_NAMES = ["HUD", "DIALOGUE", "FISH", "BAG", "DEX", "NOTE", "SHOP", "MUSEUM", "CAFE",
             "CLOTHES", "POST", "PWP", "HOUSE", "ISLAND", "PICKER", "CREDITS", "ORD"]


class Env:
    def __init__(self, seed=0):
        self.p = subprocess.Popen([ENV_BIN], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, bufsize=1)
        self.reset(seed)

    def reset(self, seed=0):
        self.p.stdin.write(f"R {seed}\n")
        self.p.stdin.flush()
        return self._read()

    def step(self, act, frames=8):
        self.p.stdin.write(f"S {act} {frames}\n")
        self.p.stdin.flush()
        return self._read()

    def _read(self):
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError("env_bin closed")
        return [int(x) for x in line.strip().split(",")]

    def close(self):
        try:
            self.p.stdin.write("Q\n")
            self.p.stdin.flush()
            self.p.wait(timeout=2)
        except Exception:
            self.p.kill()


def flags_of(o):
    return (o[IDX["flags_lo"]] & 0x7FFFFFFF) | (o[IDX["flags_hi"]] << 31)


def flag_names_of(o):
    f = flags_of(o)
    return [FLAG_NAMES[i] for i in range(32) if (f >> i) & 1]


if __name__ == "__main__":
    import sys
    env = Env(0)
    o = env.reset(1)
    print("fresh:", dict(zip(FIELDS, o)))
    env.close()
