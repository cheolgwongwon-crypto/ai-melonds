/*
 * env_main.c - line-based RL environment bridge for 「튀어나와요 피클의 숲 DS+」 v1.1.0
 *
 * Compiles the *unmodified* game core (world.c systems.c play.c cutscene.c
 * render.c ui.c gfx.c from the game's source/ directory) into a tiny
 * headless simulator that speaks a one-line CSV protocol on stdin/stdout.
 *
 * Protocol
 *   R <seed>            reset: fresh title screen (like booting the ROM)
 *   S <act> <frames>    hold action for <frames> game ticks (1 tick = 1/60 s)
 *   Q                   quit
 *
 * Actions: 0=UP 1=DOWN 2=LEFT 3=RIGHT 4=A(tap) 5=WAIT(nothing) 6=B(tap)
 *   directional actions: key held for all <frames> ticks (keys_down on tick 0)
 *   A/B taps: pressed on tick 0 only, released afterwards
 *
 * After R and after every S one CSV line is printed with the fields in
 * kFields (same order as newleaf_env.py's FIELDS list).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "game.h"

static Game g;

static int pc32(uint32_t v) { return __builtin_popcount(v); }
static int pc64(uint64_t v) { return __builtin_popcountll(v); }

static void emit(int act, int nframes, int sfx[32])
{
    int i, bagk = 0, bagtot = 0, friend_sum = 0;
    for (i = 0; i < BAG_SLOTS; i++) if (g.bag_cnt[i] > 0) { bagk++; bagtot += g.bag_cnt[i]; }
    for (i = 0; i < CONS_TOTAL; i++) friend_sum += g.friendliness[i];

    /* CSV: keep the exact same order as newleaf_env.FIELDS */
    {
        int v[71];
        v[0] = g.frames; v[1] = g.state; v[2] = g.bot_mode; v[3] = g.zone;
        v[4] = g.px; v[5] = g.py; v[6] = g.px >> 4; v[7] = g.py >> 4;
        v[8] = g.pdir; v[9] = g.chapter; v[10] = g.day; v[11] = g.day_time;
        v[12] = (int)g.coins; v[13] = (int)(g.flags & 0x7FFFFFFFu); /* bit31 sign-free split below */
        v[14] = pc64(g.dex_seen); v[15] = pc64(g.dex_done); v[16] = g.medals;
        v[17] = pc32(g.resident_mask); v[18] = pc32(g.met_mask); v[19] = pc32(g.greet_mask);
        v[20] = pc32(g.photo_mask); v[21] = friend_sum; v[22] = pc32(g.pwp_built);
        v[23] = g.house_level; v[24] = g.mart_tier; v[25] = g.ordinance;
        v[26] = flowers_bloomed(&g); v[27] = bagk; v[28] = bagtot;
        v[29] = g.dlg.active; v[30] = g.dlg.action; v[31] = g.dlg.nchoice; v[32] = g.dlg.sel;
        v[33] = (g.dlg.active && g.dlg.shown >= g.dlg.text_len) ? 1 : 0;
        v[34] = g.cs.active; v[35] = g.cs.id; v[36] = g.cs.beat_i; v[37] = g.cs.wait_input;
        v[38] = g.cs.nchoice; v[39] = g.cs.sel;
        v[40] = (g.cs.active && g.cs.shown >= g.cs.text_len) ? 1 : 0;
        v[41] = g.cs.branch; v[42] = g.picker_for; v[43] = g.picker_sel; v[44] = g.picker_len;
        v[45] = g.picker_color; v[46] = g.act_kind; v[47] = g.act_arg; v[48] = g.tour_kind;
        v[49] = g.tour_frames; v[50] = g.fish_phase; v[51] = g.ch2_fish; v[52] = g.ch2_bug;
        v[53] = g.ch2_fossil; v[54] = g.ch2_don_done; v[55] = g.relic_mask; v[56] = g.cafe_total;
        v[57] = g.tours_done_mask; v[58] = sfx[SFX_CHAPTER]; v[59] = sfx[SFX_CHIME]; v[60] = sfx[SFX_GOLD];
        v[61] = sfx[SFX_BUY]; v[62] = sfx[SFX_CATCH]; v[63] = sfx[SFX_OPEN]; v[64] = sfx[SFX_GATHER];
        v[65] = sfx[SFX_SAVE]; v[66] = sfx[SFX_ERROR]; v[67] = sfx[SFX_TALK]; v[68] = sfx[SFX_CLICK];
        v[69] = act; v[70] = nframes;
        for (i = 0; i < 69; i++) printf("%d,", v[i]);
        printf("%d,%d,%d\n", v[69], v[70], (g.flags >> 31) & 1u);
    }
    fflush(stdout);
}

static void do_reset(int seed)
{
    int sfx[32];
    memset(sfx, 0, sizeof(sfx));
    game_init(&g);
    g.rng = seed ? (uint32_t)seed : 0x4200C0DEu;
    emit(-1, 0, sfx);
}

static void do_step(int act, int nframes)
{
    GameInput in;
    int i, sfx[32];
    uint16_t down = 0, held = 0;
    memset(sfx, 0, sizeof(sfx));
    if (nframes < 1) nframes = 1;
    if (nframes > 60) nframes = 60;
    switch (act) {
        case 0: down = held = GK_UP; break;
        case 1: down = held = GK_DOWN; break;
        case 2: down = held = GK_LEFT; break;
        case 3: down = held = GK_RIGHT; break;
        case 4: down = held = GK_A; break;
        case 6: down = held = GK_B; break;
        default: break; /* 5 = WAIT */
    }
    memset(&in, 0, sizeof(in));
    for (i = 0; i < nframes; i++) {
        in.keys_down = (i == 0) ? down : 0;
        if (act == 4 || act == 6) in.keys_held = (i == 0) ? held : 0; /* tap */
        else in.keys_held = held;                                      /* hold dir */
        in.touch = 0; in.touch_down = 0; in.tx = 0; in.ty = 0;
        game_update(&g, &in);
        {
            int k;
            for (k = 0; k < g.sfx_n; k++)
                if (g.sfx[k] < 32) sfx[g.sfx[k]]++;
            g.sfx_n = 0;
        }
    }
    emit(act, nframes, sfx);
}

static void do_view(const char *path)
{
    /* render the current twin state with the real 2D renderer (bottom screen =
       identical code path to the NDS build; top screen 2D modes only) -> PPM */
    static uint16_t top_fb[256 * 192], bot_fb[256 * 192];
    int i;
    FILE *f;
    game_render_top(&g, top_fb);
    game_render_bottom(&g, bot_fb);
    f = fopen(path, "wb");
    if (!f) { printf("ERR\n"); fflush(stdout); return; }
    fprintf(f, "P6\n%d %d\n255\n", 256, 384);
    for (i = 0; i < 256 * 192 * 2; i++) {
        uint16_t c = i < 256 * 192 ? top_fb[i] : bot_fb[i - 256 * 192];
        unsigned r = (c & 31u), gg = ((c >> 5) & 31u), b = ((c >> 10) & 31u);
        unsigned char rgb[3];
        rgb[0] = (unsigned char)((r << 3) | (r >> 2));
        rgb[1] = (unsigned char)((gg << 3) | (gg >> 2));
        rgb[2] = (unsigned char)((b << 3) | (b >> 2));
        fwrite(rgb, 1, 3, f);
    }
    fclose(f);
    printf("OK\n");
    fflush(stdout);
}

int main(void)
{
    char line[512];
    game_init(&g);
    while (fgets(line, sizeof(line), stdin)) {
        if (line[0] == 'R') {
            int seed = 0;
            sscanf(line + 1, "%d", &seed);
            do_reset(seed);
        } else if (line[0] == 'S') {
            int act = 5, nf = 8;
            sscanf(line + 1, "%d %d", &act, &nf);
            do_step(act, nf);
        } else if (line[0] == 'V') {
            char path[400];
            sscanf(line + 1, "%399s", path);
            do_view(path);
        } else if (line[0] == 'Q') {
            break;
        }
    }
    return 0;
}
