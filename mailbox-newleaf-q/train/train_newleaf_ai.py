#!/usr/bin/env python3
"""
train_newleaf_ai.py — genuine tabular Q-learning agent for 「튀어나와요 피클의 숲 DS+」 v1.1.0

The environment is the REAL game core (world.c / systems.c / play.c / cutscene.c ...)
compiled unmodified into ./env_bin (see env_main.c).  Every episode boots a fresh
game at the title screen and the agent plays with real DS buttons
(UP/DOWN/LEFT/RIGHT/A/WAIT/B) — no game-specific scripts, no fake numbers.

RL formulation
  action a ∈ {UP, DOWN, LEFT, RIGHT, A, WAIT, B}
       -> one decision = hold the button for 12 ticks (dpad movement, 1.25 px/tick)
          or 8 ticks (A / B tap or WAIT); 1 tick = 1/60 s of game time
  state  s = structured tuple derived from the real game state:
       title            ('T',)
       cutscene         ('C', cs_id, beat_i, wait_input, is_choice, text_shown, branch)
       name/town picker ('P', is_color, picker_sel, has_text)
       dialogue         ('D', dlg_action, has_choice, sel, text_shown)
       bottom panel     ('B', bot_mode)
       overworld        ('W', zone, tx, ty, act_kind, act_arg, story_flags)
  reward r = 8.0 per new story flag, 25.0 per chapter, 2.0 per new resident met,
       3.0 per resident greeted, 2.0 per photo/heart event, 0.5 per friendship point,
       1.0/1.5 per new dex seen/donated, 2.0 per medal, 0.005 per coin,
       0.25 for each newly visited tile (first visit in the episode),
       small event bonuses (cutscene start/finish, dialogue open/close, picker commit),
       -0.02 per decision (time cost).
  update  Q(s,a) <- Q(s,a) + alpha * (r + gamma * max_a' Q(s',a') - Q(s,a))
          epsilon-greedy, epsilon linearly decayed 1.0 -> 0.05
  The untrained baseline is the uniform-random policy (epsilon = 1).

Outputs (in --out dir, default: this script's directory):
  newleaf_q_policy.json   trained Q table + metadata + evaluation numbers
  training_log.csv        one row per training episode (real measured values)
  eval_log.csv            greedy-policy checkpoints during training
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from newleaf_env import (Env, IDX, N_ACT, ACT_NAMES, UP, DOWN, LEFT, RIGHT, A, WAIT, B,
                         flags_of, flag_names_of, FLAG_NAMES, BOT_NAMES)

HERE = os.path.dirname(os.path.abspath(__file__))

# ---- decision duration (game ticks @60Hz) ----
MOVE_TICKS = 12   # 12 ticks * 1.25 px = 15 px ≈ 1 tile
TAP_TICKS = 8
ACTION_TICKS = [MOVE_TICKS, MOVE_TICKS, MOVE_TICKS, MOVE_TICKS, TAP_TICKS, TAP_TICKS, TAP_TICKS]

# ---- reward weights ----
W_FLAG = 8.0
W_CHAPTER = 25.0
W_MET = 2.0
W_GREET = 3.0
W_PHOTO = 2.0
W_FRIEND = 0.5
W_DEXSEEN = 1.0
W_DEXDONE = 1.5
W_MEDAL = 2.0
W_COIN = 0.005
W_TILE = 0.25
W_CS_START = 0.5
W_CS_DONE = 1.0
W_ENGAGE = 0.5
W_PICKER_COMMIT = 0.5
W_STEP = -0.02


WORLD_FLAGS_MODE = "interact"   # "full" | "interact" | "none" (see state_key)


def state_key(o):
    st = o[IDX["st"]]
    if st == 0:
        return (0,)
    bot = o[IDX["bot"]]
    if bot == 14:  # BOT_PICKER (name / town / hat-colour)
        pk = o[IDX["pk"]]
        if pk in (2, 5):            # colour picker: A commits straight away
            return (1, 0)
        return (1, 1, o[IDX["psel"]], 1 if o[IDX["plen"]] > 0 else 0)
    if o[IDX["cs"]]:  # cutscene dialogue / choice (shared across beats and scenes)
        cw = o[IDX["cwait"]]
        if cw == 0:
            return (2, 0)           # timed beat / camera / fade: nothing to press
        is_choice = 1 if o[IDX["cnc"]] > 1 else 0
        return (2, 1, is_choice, o[IDX["csel"]] if is_choice else 0, o[IDX["cshown"]])
    if o[IDX["dlg"]]:  # overworld dialogue
        has_choice = 1 if o[IDX["dnc"]] > 0 else 0
        return (3, has_choice, min(o[IDX["dsel"]], 3) if has_choice else 0, o[IDX["dshown"]])
    if bot != 0:        # bottom panel (shop, bag, pwp, ...)
        return (4, bot)
    ak = o[IDX["ak"]]
    aa = o[IDX["aa"]] if ak else 0
    if WORLD_FLAGS_MODE == "full" or (WORLD_FLAGS_MODE == "interact" and ak):
        return (5, o[IDX["zone"]], o[IDX["tx"]], o[IDX["ty"]], ak, aa, flags_of(o) & ~1)
    return (5, o[IDX["zone"]], o[IDX["tx"]], o[IDX["ty"]], ak, aa)


def ep_reward(prev, cur, prev_flags, visited, engaged):
    """Reward for one decision transition (prev obs -> cur obs).

    Every bonus is novelty-gated (first time per episode) so the agent cannot farm
    it by repeating an action.
    """
    r = W_STEP
    cur_flags = flags_of(cur)
    # F_SOUND (bit 0) is a title-menu toggle (소리 켜기/끄기), not story progress
    new_flags = (cur_flags & ~prev_flags) & ~1
    if new_flags:
        r += W_FLAG * new_flags.bit_count()
    dch = cur[IDX["ch"]] - prev[IDX["ch"]]
    if dch > 0:
        r += W_CHAPTER * dch
    for k, w in (("met", W_MET), ("greet", W_GREET), ("photo", W_PHOTO), ("friend", W_FRIEND),
                 ("dexseen", W_DEXSEEN), ("dexd", W_DEXDONE), ("medals", W_MEDAL)):
        d = cur[IDX[k]] - prev[IDX[k]]
        if d > 0:
            r += w * d
    dcoins = cur[IDX["coins"]] - prev[IDX["coins"]]
    if dcoins > 0:
        r += W_COIN * dcoins
    dbag = cur[IDX["bagtot"]] - prev[IDX["bagtot"]]
    if dbag > 0:
        r += 0.02 * dbag
    # ---- novelty-gated event bonuses (once per episode) ----
    if prev[IDX["cs"]] == 0 and cur[IDX["cs"]] == 1:
        tk = ("cs", cur[IDX["cid"]])
        if tk not in engaged:
            engaged.add(tk)
            r += W_CS_START
    if prev[IDX["cs"]] == 1 and cur[IDX["cs"]] == 0:
        tk = ("csdone", prev[IDX["cid"]])
        if tk not in engaged:
            engaged.add(tk)
            r += W_CS_DONE
    if prev[IDX["dlg"]] == 0 and cur[IDX["dlg"]] == 1:
        tk = ("dlg", cur[IDX["ak"]], cur[IDX["aa"]] if cur[IDX["ak"]] else 0)
        if tk not in engaged:
            engaged.add(tk)
            r += W_ENGAGE
    if prev[IDX["bot"]] == 14 and cur[IDX["bot"]] != 14:
        tk = ("pk", prev[IDX["pk"]])
        if tk not in engaged:
            engaged.add(tk)
            r += W_PICKER_COMMIT
    # novelty: first visit of an overworld tile in this episode
    if cur[IDX["bot"]] == 0 and cur[IDX["cs"]] == 0 and cur[IDX["dlg"]] == 0 and cur[IDX["st"]] == 1:
        tk = ("tile", cur[IDX["zone"]], cur[IDX["tx"]], cur[IDX["ty"]])
        if tk not in visited:
            visited.add(tk)
            r += W_TILE
    return r


class QAgent:
    def __init__(self, alpha=0.15, gamma=0.97, seed=0, q_init=0.0):
        self.q = {}
        self.alpha = alpha
        self.gamma = gamma
        self.q_init = q_init
        self.rng = random.Random(seed)

    def qval(self, key):
        return self.q.get(key)

    def act(self, key, eps):
        if self.rng.random() < eps:
            return self.rng.randrange(N_ACT)
        return self.greedy(key)

    def greedy(self, key):
        qv = self.q.get(key)
        if qv is None:
            return self.rng.randrange(N_ACT)
        best = max(qv)
        cands = [i for i, v in enumerate(qv) if v == best]
        return cands[0] if len(cands) == 1 else self.rng.choice(cands)

    def update(self, key, a, r, next_key, done):
        qv = self.q.get(key)
        if qv is None:
            qv = [self.q_init] * N_ACT
            self.q[key] = qv
        nv = 0.0 if done else qmax(self.q, next_key)
        target = r if done else r + self.gamma * nv
        qv[a] += self.alpha * (target - qv[a])


def qmax(q, key):
    qv = q.get(key)
    return max(qv) if qv is not None else 0.0


def run_episode(env, agent, horizon, eps, learn, seed, trace=None):
    """Play one fresh episode from the title screen. Returns metrics dict."""
    o = env.reset(seed)
    visited = set()
    engaged = set()
    prev_flags = flags_of(o)
    ep_r = 0.0
    keys = [] if trace is not None else None
    for t in range(horizon):
        key = state_key(o)
        a = agent.act(key, eps)
        nxt = env.step(a, ACTION_TICKS[a])
        r = ep_reward(o, nxt, prev_flags, visited, engaged)
        ep_r += r
        nkey = state_key(nxt)
        if learn:
            # make sure the next state exists so its value is used in this update
            if nkey not in agent.q:
                agent.q[nkey] = [agent.q_init] * N_ACT
            agent.update(key, a, r, nkey, False)
        if trace is not None:
            trace.append({"t": t, "act": ACT_NAMES[a], "r": round(r, 4),
                          "tile": [nxt[IDX["zone"]], nxt[IDX["tx"]], nxt[IDX["ty"]]],
                          "ak": nxt[IDX["ak"]], "aa": nxt[IDX["aa"]],
                          "ch": nxt[IDX["ch"]], "flags": flag_names_of(nxt),
                          "bot": BOT_NAMES[nxt[IDX["bot"]]] if nxt[IDX["bot"]] < len(BOT_NAMES) else nxt[IDX["bot"]],
                          "cs": nxt[IDX["cs"]], "cid": nxt[IDX["cid"]],
                          "dlg": nxt[IDX["dlg"]], "st": nxt[IDX["st"]]})
        o = nxt
        prev_flags = flags_of(o)
    return {
        "reward": ep_r,
        "steps": horizon,
        "tiles": len(visited),
        "chapter": o[IDX["ch"]],
        "flags": flags_of(o).bit_count() - 1,          # minus F_SOUND
        "flag_names": "|".join(flag_names_of(o)),
        "met": o[IDX["met"]], "greet": o[IDX["greet"]], "photo": o[IDX["photo"]],
        "friend": o[IDX["friend"]], "coins": o[IDX["coins"]],
        "dexseen": o[IDX["dexseen"]], "dexd": o[IDX["dexd"]], "medals": o[IDX["medals"]],
        "final_state": BOT_NAMES[o[IDX["bot"]]] if o[IDX["bot"]] < len(BOT_NAMES) else str(o[IDX["bot"]]),
    }


def evaluate(env, agent, episodes, horizon, seeds, eps, learn=False):
    res = []
    for i in range(episodes):
        res.append(run_episode(env, agent, horizon, eps, learn, seeds[i % len(seeds)]))
    n = len(res)
    return {
        "episodes": episodes,
        "horizon": horizon,
        "reward_mean": sum(x["reward"] for x in res) / n,
        "reward_std": (sum((x["reward"] - sum(y["reward"] for y in res) / n) ** 2 for x in res) / n) ** 0.5,
        "tiles_mean": sum(x["tiles"] for x in res) / n,
        "chapter_mean": sum(x["chapter"] for x in res) / n,
        "flags_mean": sum(x["flags"] for x in res) / n,
        "met_mean": sum(x["met"] for x in res) / n,
        "photo_mean": sum(x["photo"] for x in res) / n,
        "per_episode": res,
    }


def main():
    global WORLD_FLAGS_MODE, W_TILE, W_FLAG
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", type=int, default=600)
    ap.add_argument("--horizon", type=int, default=400)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--alpha", type=float, default=0.15)
    ap.add_argument("--alpha-end", type=float, default=0.03)
    ap.add_argument("--gamma", type=float, default=0.97)
    ap.add_argument("--eps-start", type=float, default=1.0)
    ap.add_argument("--eps-end", type=float, default=0.05)
    ap.add_argument("--eps-decay-frac", type=float, default=0.75)
    ap.add_argument("--eval-every", type=int, default=50)
    ap.add_argument("--eval-eps", type=float, default=0.02)
    ap.add_argument("--eval-episodes", type=int, default=4)
    ap.add_argument("--q-init", type=float, default=0.0)
    ap.add_argument("--world-flags", default=WORLD_FLAGS_MODE, choices=["full", "interact", "none"])
    ap.add_argument("--tile-w", type=float, default=None)
    ap.add_argument("--flag-w", type=float, default=None)
    ap.add_argument("--out", default=HERE)
    args = ap.parse_args()
    WORLD_FLAGS_MODE = args.world_flags
    if args.tile_w is not None:
        W_TILE = args.tile_w
    if args.flag_w is not None:
        W_FLAG = args.flag_w

    os.makedirs(args.out, exist_ok=True)
    env = Env(seed=1)
    agent = QAgent(alpha=args.alpha, gamma=args.gamma, seed=args.seed, q_init=args.q_init)

    eval_seeds = [101, 202, 303, 404, 505, 606]

    # ---- untrained baseline: uniform random policy ----
    t0 = time.time()
    rand_agent = QAgent(seed=999)          # empty Q table -> greedy() = random
    base = evaluate(env, rand_agent, episodes=12, horizon=args.horizon,
                    seeds=eval_seeds, eps=1.0, learn=False)
    print(f"[baseline: uniform random] reward {base['reward_mean']:.2f} ± {base['reward_std']:.2f} "
          f"tiles {base['tiles_mean']:.1f} ch {base['chapter_mean']:.2f} flags {base['flags_mean']:.2f} "
          f"({time.time()-t0:.1f}s)")

    log_path = os.path.join(args.out, "training_log.csv")
    eval_path = os.path.join(args.out, "eval_log.csv")
    log_fields = ["episode", "epsilon", "reward", "steps", "tiles", "chapter", "flags",
                  "flag_names", "met", "greet", "photo", "friend", "coins", "dexseen", "dexd",
                  "medals", "final_state", "wall_s"]
    eval_fields = ["episode", "reward_mean", "reward_std", "tiles_mean", "chapter_mean",
                   "flags_mean", "met_mean", "photo_mean"]

    t_train0 = time.time()
    eps_decay_eps = max(1, int(args.episodes * args.eps_decay_frac))
    eval_rows = []
    with open(log_path, "w", newline="") as fl:
        w = csv.DictWriter(fl, fieldnames=log_fields)
        w.writeheader()
        for ep in range(args.episodes):
            frac = min(1.0, ep / eps_decay_eps)
            eps = args.eps_start + (args.eps_end - args.eps_start) * frac
            agent.alpha = args.alpha + (args.alpha_end - args.alpha) * frac
            seed = 1000 + ep
            m = run_episode(env, agent, args.horizon, eps, True, seed)
            m["episode"] = ep
            m["epsilon"] = round(eps, 4)
            m["wall_s"] = round(time.time() - t_train0, 2)
            w.writerow({k: m[k] for k in log_fields})
            if ep % 25 == 0 or ep == args.episodes - 1:
                print(f"ep {ep:4d} eps {eps:.3f} reward {m['reward']:7.2f} tiles {m['tiles']:3d} "
                      f"ch {m['chapter']} flags {m['flags']} [{m['flag_names']}] ({m['wall_s']:.1f}s)")
            if ep % args.eval_every == 0 or ep == args.episodes - 1:
                ev = evaluate(env, agent, episodes=args.eval_episodes, horizon=args.horizon,
                              seeds=eval_seeds, eps=args.eval_eps, learn=False)
                row = {"episode": ep, "reward_mean": round(ev["reward_mean"], 3),
                       "reward_std": round(ev["reward_std"], 3),
                       "tiles_mean": round(ev["tiles_mean"], 2),
                       "chapter_mean": round(ev["chapter_mean"], 3),
                       "flags_mean": round(ev["flags_mean"], 3),
                       "met_mean": round(ev["met_mean"], 3),
                       "photo_mean": round(ev["photo_mean"], 3)}
                eval_rows.append(row)
                print(f"   [deploy-policy eval @ ep {ep} (eps={args.eval_eps})] reward {row['reward_mean']:.2f} "
                      f"tiles {row['tiles_mean']:.1f} ch {row['chapter_mean']:.2f} flags {row['flags_mean']:.2f}")
    t_train = time.time() - t_train0

    with open(eval_path, "w", newline="") as fe:
        w = csv.DictWriter(fe, fieldnames=eval_fields)
        w.writeheader()
        for row in eval_rows:
            w.writerow(row)

    # ---- final evaluation: trained policy vs untrained random policy ----
    trained = evaluate(env, agent, episodes=12, horizon=args.horizon, seeds=eval_seeds, eps=args.eval_eps)
    print(f"[trained deploy policy eps={args.eval_eps}] reward {trained['reward_mean']:.2f} ± {trained['reward_std']:.2f} "
          f"tiles {trained['tiles_mean']:.1f} ch {trained['chapter_mean']:.2f} "
          f"flags {trained['flags_mean']:.2f} met {trained['met_mean']:.2f} photo {trained['photo_mean']:.2f}")
    trained_greedy = evaluate(env, agent, episodes=12, horizon=args.horizon, seeds=eval_seeds, eps=0.0)
    print(f"[trained greedy eps=0] reward {trained_greedy['reward_mean']:.2f} ± {trained_greedy['reward_std']:.2f} "
          f"tiles {trained_greedy['tiles_mean']:.1f} flags {trained_greedy['flags_mean']:.2f}")

    # ---- save policy ----
    rows = []
    for k, v in agent.q.items():
        if all(abs(x - args.q_init) < 1e-9 for x in v):
            continue   # never-updated state row
        rows.append({"key": list(k), "q": [round(x, 5) for x in v]})
    policy = {
        "name": "NewLeaf-DS Q-agent (tabular Q-learning)",
        "game": "튀어나와요 피클의 숲 DS+ v1.1.0 (pickle-newleaf-ds.nds)",
        "algorithm": "tabular Q-learning, epsilon-greedy (linear decay), alpha=%.3f gamma=%.3f" % (args.alpha, args.gamma),
        "actions": ACT_NAMES,
        "action_ticks": ACTION_TICKS,
        "state_key_schema": {
            "0": "title (0,)",
            "1": "picker (1, 0) colour picker | (1, 1, picker_sel, has_text)",
            "2": "cutscene waiting (2, 0) | (2, 1, is_choice, sel, text_shown)",
            "3": "dialogue (3, has_choice, sel, text_shown)",
            "4": "bottom panel (4, bot_mode)",
            "5": "overworld (5, zone, tx, ty, act_kind, act_arg) [+ story_flags when act_kind != 0]",
        },
        "deploy_policy": "epsilon-greedy over the Q table with eps=%.3f (ties broken uniformly)" % args.eval_eps,
        "reward_weights": {
            "flag": W_FLAG, "chapter": W_CHAPTER, "met": W_MET, "greet": W_GREET, "photo": W_PHOTO,
            "friend": W_FRIEND, "dex_seen": W_DEXSEEN, "dex_done": W_DEXDONE, "medal": W_MEDAL,
            "coin": W_COIN, "new_tile": W_TILE, "cs_start": W_CS_START, "cs_done": W_CS_DONE,
            "engage_first": W_ENGAGE, "picker_commit": W_PICKER_COMMIT, "step": W_STEP,
        },
        "hyperparams": {"episodes": args.episodes, "horizon": args.horizon, "alpha": args.alpha,
                        "alpha_end": args.alpha_end, "gamma": args.gamma, "eps_start": args.eps_start,
                        "eps_end": args.eps_end, "eps_decay_frac": args.eps_decay_frac, "seed": args.seed,
                        "world_flags_mode": WORLD_FLAGS_MODE, "tile_w": W_TILE, "flag_w": W_FLAG,
                        "q_init": args.q_init},
        "training_seconds": round(t_train, 3),
        "training_steps": args.episodes * args.horizon,
        "q_states_saved": len(rows),
        "evaluation": {
            "episodes_each": 12, "horizon": args.horizon, "eval_seeds": eval_seeds,
            "deploy_eps": args.eval_eps,
            "untrained_random": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in base.items() if k != "per_episode"},
            "trained_deploy_policy": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in trained.items() if k != "per_episode"},
            "trained_greedy_eps0": {k: (round(v, 3) if isinstance(v, float) else v) for k, v in trained_greedy.items() if k != "per_episode"},
        },
        "q_rows": rows,
    }
    pol_path = os.path.join(args.out, "newleaf_q_policy.json")
    with open(pol_path, "w") as f:
        json.dump(policy, f, ensure_ascii=False)
    print(f"saved {pol_path} ({os.path.getsize(pol_path)/1e6:.2f} MB, {len(rows)} Q states) "
          f"| training took {t_train:.1f}s")
    env.close()


if __name__ == "__main__":
    main()
