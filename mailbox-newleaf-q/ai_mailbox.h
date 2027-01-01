/*
 * ai_mailbox.h - publish the Q-policy state key into a fixed RAM mailbox
 * so an external agent (melonDS GDB stub + extract_state.py) can read it
 * without knowing any symbol addresses: the extractor scans main RAM for
 * the magic word, validates version + checksum, and reads the key.
 *
 * Integration (2 lines in source/main.c):
 *
 *     #include "ai_mailbox.h"          // after #include "game.h"
 *     ...
 *     game_update(&game_data, &in);
 *     ai_mailbox_publish(&game_data);  // right after each game_update
 *
 * State key layout matches newleaf_q_policy.json "state_key_schema":
 *     0 title      (0,)
 *     1 picker     (1, 0) colour picker | (1, 1, picker_sel, has_text)
 *     2 cutscene   (2, 0) waiting | (2, 1, is_choice, sel, text_shown)
 *     3 dialogue   (3, has_choice, sel, text_shown)
 *     4 panel      (4, bot_mode)
 *     5 overworld  (5, zone, tx, ty, act_kind, act_arg)
 *                  [+ story_flags when act_kind != 0]
 *
 * story_flags is g->flags masked to the bits that appear in the trained
 * policy table (CS02|TOOLS|TENT|INAUG|ORD_SET).  The raw flags word is
 * published too, so the extractor can recompute with a different mask
 * (--story-mask) if the training environment used another one.
 */
#ifndef PICKLE_AI_MAILBOX_H
#define PICKLE_AI_MAILBOX_H

#include <stdint.h>
#include "game.h"

#define AI_MAILBOX_MAGIC   0x504B4149u /* "PKAI" */
#define AI_MAILBOX_VERSION 1u
#define AI_STORY_FLAG_MASK 0x0000011Eu /* F_CS02|F_TOOLS|F_TENT|F_INAUG|F_ORD_SET */

typedef struct {
    uint32_t magic;      /* AI_MAILBOX_MAGIC */
    uint32_t version;    /* AI_MAILBOX_VERSION */
    uint32_t seq;        /* increments every publish */
    int32_t  key_len;    /* valid entries in key[] */
    int32_t  key[8];     /* state key, zero padded */
    int32_t  frames;     /* g->frames at publish time */
    uint32_t flags;      /* raw g->flags */
    uint32_t checksum;   /* sum of all words above, xor 0xA5A5A5A5 */
    uint32_t reserved;   /* pad to 64 bytes */
} AiMailbox;

/* volatile + used: the whole point is that something outside the ROM
 * reads this, so the compiler/linker must keep every store. */
static volatile AiMailbox ai_mailbox __attribute__((used)) = {
    AI_MAILBOX_MAGIC, AI_MAILBOX_VERSION, 0, 0,
    { 0, 0, 0, 0, 0, 0, 0, 0 }, 0, 0, 0, 0
};

static inline int ai_state_key(const Game *g, int32_t key[8])
{
    int i;
    for (i = 0; i < 8; i++) key[i] = 0;

    if (g->state == ST_TITLE) {
        key[0] = 0;
        return 1;
    }
    /* picker wins over cutscene: during CB_INPUT the cutscene waits while
     * picker_update() runs (see game_update in play.c). */
    if (g->bot_mode == BOT_PICKER) {
        key[0] = 1;
        if (g->picker_for == 2 || g->picker_for == 5) {
            key[1] = 0; /* colour picker */
            return 2;
        }
        key[1] = 1;
        key[2] = g->picker_sel;
        key[3] = g->picker_len > 0 ? 1 : 0;
        return 4;
    }
    if (g->cs.active) {
        key[0] = 2;
        if (g->cs.wait_input != 1) {
            key[1] = 0; /* cutscene playing / waiting */
            return 2;
        }
        key[1] = 1;
        key[2] = g->cs.nchoice > 1 ? 1 : 0;
        key[3] = g->cs.sel;
        key[4] = g->cs.shown >= g->cs.text_len ? 1 : 0;
        return 5;
    }
    if (g->dlg.active) {
        key[0] = 3;
        key[1] = g->dlg.nchoice > 0 ? 1 : 0;
        key[2] = g->dlg.sel;
        key[3] = g->dlg.shown >= g->dlg.text_len ? 1 : 0;
        return 4;
    }
    if (g->bot_mode != BOT_HUD) {
        key[0] = 4;
        key[1] = g->bot_mode;
        return 2;
    }
    key[0] = 5;
    key[1] = g->zone;
    key[2] = g->px / 16;
    key[3] = g->py / 16;
    key[4] = g->act_kind;
    key[5] = g->act_kind != 0 ? g->act_arg : 0;
    if (g->act_kind != 0) {
        key[6] = (int32_t)(g->flags & AI_STORY_FLAG_MASK);
        return 7;
    }
    return 6;
}

static inline void ai_mailbox_publish(const Game *g)
{
    int32_t key[8];
    int len = ai_state_key(g, key);
    uint32_t seq = ai_mailbox.seq + 1;
    uint32_t sum;
    int i;

    ai_mailbox.magic = AI_MAILBOX_MAGIC;
    ai_mailbox.version = AI_MAILBOX_VERSION;
    ai_mailbox.key_len = len;
    for (i = 0; i < 8; i++) ai_mailbox.key[i] = key[i];
    ai_mailbox.frames = g->frames;
    ai_mailbox.flags = g->flags;
    ai_mailbox.reserved = 0;

    sum = AI_MAILBOX_MAGIC + AI_MAILBOX_VERSION + seq + (uint32_t)len
        + (uint32_t)g->frames + g->flags;
    for (i = 0; i < 8; i++) sum += (uint32_t)key[i];
    ai_mailbox.checksum = sum ^ 0xA5A5A5A5u;
    ai_mailbox.seq = seq; /* last: a reader that sees the new seq sees all */
}

#endif /* PICKLE_AI_MAILBOX_H */
