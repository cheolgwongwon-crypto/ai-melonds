#!/usr/bin/env python3
"""plot_training.py — real learning-curve figure for the NewLeaf-DS Q-agent.

Reads training_log.csv / eval_log.csv / newleaf_q_policy.json (all produced by
train_newleaf_ai.py from genuine game rollouts) and renders a dark-mint figure:
  A) episode reward (raw + 100-episode moving average) and epsilon decay
  B) newly explored village tiles per episode (moving average)
  C) story flags / chapter progress (moving average, plus max tiles)
  D) Untrained uniform-random baseline vs Trained policy (12 fixed seeds)
"""
import csv
import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "newleaf_ai_training_curve.png")

# Optional Korean font; falls back to the default font when absent.
for FONT in ("/usr/share/fonts/opentype/noto/NotoSansCJKkr-Regular.ttf",
             "/usr/share/fonts/truetype/noto/NotoSansCJKkr-Regular.ttf",
             "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
             "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf"):
    if os.path.exists(FONT):
        font_manager.fontManager.addfont(FONT)
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=FONT).get_name()
        break
plt.rcParams["axes.unicode_minus"] = False

BG = "#0c1a17"
PANEL = "#122a25"
GRID = "#23443c"
MINT = "#6fe8c4"
MINT2 = "#2fb58f"
PINK = "#ff8fb8"
YELLOW = "#ffd14d"
TXT = "#e8fff7"


def movavg(xs, k):
    out, s = [], 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= k:
            s -= xs[i - k]
        out.append(s / min(i + 1, k))
    return out


def main():
    log_p = os.path.join(HERE, "training_log.csv")
    pol_p = os.path.join(HERE, "newleaf_q_policy.json")
    if not os.path.exists(pol_p):
        pol_p = os.path.join(os.path.dirname(HERE), "newleaf_q_policy.json")
    rows = list(csv.DictReader(open(log_p)))
    pol = json.load(open(pol_p))
    ep = [int(r["episode"]) for r in rows]
    rew = [float(r["reward"]) for r in rows]
    eps = [float(r["epsilon"]) for r in rows]
    tiles = [int(r["tiles"]) for r in rows]
    flags = [int(r["flags"]) for r in rows]
    n = len(rows)
    ev = pol["evaluation"]
    base = ev["untrained_random"]
    dep = ev["trained_deploy_policy"]
    greedy = ev.get("trained_greedy_eps0", {})
    hp = pol["hyperparams"]

    fig = plt.figure(figsize=(15, 9.4), dpi=110, facecolor=BG)
    gs = fig.add_gridspec(2, 2, hspace=0.30, wspace=0.18, left=0.06, right=0.955, top=0.865, bottom=0.07)
    ax = [fig.add_subplot(gs[0, 0]), fig.add_subplot(gs[0, 1]),
          fig.add_subplot(gs[1, 0]), fig.add_subplot(gs[1, 1])]
    for a in ax:
        a.set_facecolor(PANEL)
        a.tick_params(colors=TXT, labelsize=9)
        for s in a.spines.values():
            s.set_color(GRID)
        a.grid(True, color=GRID, lw=0.6, alpha=0.7)

    fig.suptitle("▶ 튀어나와요 피클의 숲 DS+ — Q-learning 학습 곡선 (실제 게임 엔진 롤아웃)",
                 color=TXT, fontsize=17, x=0.06, ha="left", y=0.972)
    fig.text(0.06, 0.938,
             f"tabular Q-learning · {hp['episodes']} episodes × {hp['horizon']} decisions = {hp['episodes']*hp['horizon']:,} decisions "
             f"({pol['training_seconds']:.1f}s) · α {hp['alpha']}→{hp['alpha_end']} · γ {hp['gamma']} · ε {hp['eps_start']}→{hp['eps_end']} "
             f"· Q-states {pol['q_states_saved']:,}",
             color=MINT2, fontsize=10.5)

    # A) reward + epsilon
    a = ax[0]
    a.scatter(ep, rew, s=5, color=MINT2, alpha=0.28, label="episode reward")
    a.plot(ep, movavg(rew, 100), color=MINT, lw=2.4, label="100-episode moving average")
    a.set_title("A. Episode reward (ε-greedy training policy)", color=TXT, fontsize=12, loc="left")
    a.set_xlabel("episode", color=TXT); a.set_ylabel("reward", color=TXT)
    a.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
    a2 = a.twinx()
    a2.plot(ep, eps, color=PINK, lw=1.6, ls="--", label="ε (exploration)")
    a2.set_ylabel("ε", color=PINK); a2.tick_params(colors=PINK)
    a2.spines["right"].set_color(GRID)
    for s in ("top", "left", "bottom"):
        a2.spines[s].set_visible(False)
    a2.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="center right")
    mv = movavg(rew, 100)
    a.annotate(f"first 100 eps: {mv[99]:.1f}", xy=(99, mv[99]), xytext=(500, mv[99] + 12),
               color=YELLOW, fontsize=9, arrowprops=dict(arrowstyle="->", color=YELLOW))
    a.annotate(f"last 500 eps: {sum(rew[-500:])/500:.1f}", xy=(n - 1, mv[-1]), xytext=(n - 1650, mv[-1] + 14),
               color=YELLOW, fontsize=9, arrowprops=dict(arrowstyle="->", color=YELLOW))

    # B) tiles
    a = ax[1]
    a.scatter(ep, tiles, s=4, color=MINT2, alpha=0.22)
    a.plot(ep, movavg(tiles, 100), color=MINT, lw=2.4)
    a.set_title("B. Newly visited tiles per episode (first visit = +0.25)", color=TXT, fontsize=12, loc="left")
    a.set_xlabel("episode", color=TXT); a.set_ylabel("tiles visited", color=TXT)
    a.annotate(f"max {max(tiles)} tiles", xy=(ep[tiles.index(max(tiles))], max(tiles)), xytext=(n * 0.4, max(tiles) * 0.98),
               color=YELLOW, fontsize=9, arrowprops=dict(arrowstyle="->", color=YELLOW))

    # C) flags
    a = ax[2]
    a.scatter(ep, flags, s=4, color=PINK, alpha=0.18)
    a.plot(ep, movavg(flags, 100), color=PINK, lw=2.4)
    a.set_title("C. Story flags earned per episode (chapter progress, chapter 1→2+)", color=TXT, fontsize=12, loc="left")
    a.set_xlabel("episode", color=TXT); a.set_ylabel("new story flags (excl. SOUND)", color=TXT)
    reached = sum(1 for r in rows if "INAUG" in r["flag_names"])
    a.text(0.02, 0.95, f"episodes reaching 취임(F_INAUG): {reached}\nmax flags in one episode: {max(flags)}",
           transform=a.transAxes, color=TXT, fontsize=9, va="top",
           bbox=dict(facecolor=BG, edgecolor=GRID, alpha=0.8))

    # D) before vs after bars
    a = ax[3]
    labels = ["reward", "tiles / 10", "flags × 5"]
    untrained = [base["reward_mean"], base["tiles_mean"] / 10.0, base["flags_mean"] * 5]
    trained = [dep["reward_mean"], dep["tiles_mean"] / 10.0, dep["flags_mean"] * 5]
    x = range(len(labels))
    w = 0.36
    b1 = a.bar([i - w / 2 for i in x], untrained, w, color="#5a6f6a", label="untrained (uniform random)")
    b2 = a.bar([i + w / 2 for i in x], trained, w, color=MINT, label="trained Q-policy (ε=0.15)")
    for bars, vals in ((b1, [base["reward_mean"], base["tiles_mean"], base["flags_mean"]]),
                       (b2, [dep["reward_mean"], dep["tiles_mean"], dep["flags_mean"]])):
        for bar, v in zip(bars, vals):
            a.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + (0.6 if bar.get_height() >= 0 else -1.6),
                   f"{v:.1f}", ha="center", va="bottom", color=TXT, fontsize=8.5)
    a.axhline(0, color=GRID, lw=0.8)
    a.set_xticks(list(x)); a.set_xticklabels(labels, color=TXT)
    a.set_title("D. Before vs After — 12 fixed seeds, 400 decisions each", color=TXT, fontsize=12, loc="left")
    a.legend(facecolor=PANEL, edgecolor=GRID, labelcolor=TXT, fontsize=8.5, loc="upper left")
    a.text(0.98, 0.72,
           f"trained reward {dep['reward_mean']:.1f} ± {dep['reward_std']:.1f}\n"
           f"untrained reward {base['reward_mean']:.1f} ± {base['reward_std']:.1f}\n"
           f"greedy ε=0: {greedy.get('reward_mean', float('nan')):.1f} (near-tie deadlocks)\n"
           f"best trained episode flags: {dep.get('best_flag_names','?')}",
           transform=a.transAxes, ha="right", va="top", color=TXT, fontsize=8.5,
           bbox=dict(facecolor=BG, edgecolor=GRID, alpha=0.85))

    fig.savefig(OUT, facecolor=BG)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
