#pragma once
#include <stdbool.h>

// One call per 10 ms of actual mic input after the listening cue.
// The five-second timeout covers waiting, not the length of the sentence.
enum {
    TURN_WAIT_BLOCKS = 500,
    TURN_VOICE_BLOCKS = 12,
    TURN_END_BLOCKS = 100
};

typedef struct {
    int elapsed, voiced, quiet;
} turn_gate_t;

typedef enum { TURN_LISTEN, TURN_TIMEOUT, TURN_SEND } turn_result_t;

static inline turn_result_t turn_feed(turn_gate_t *g, bool loud) {
    g->elapsed++;
    if (loud) {
        g->voiced++;
        g->quiet = 0;
    } else {
        g->quiet++;
        // Do not combine isolated clicks seconds apart into one utterance.
        if (g->voiced < TURN_VOICE_BLOCKS && g->quiet >= 8) g->voiced = 0;
    }
    if (g->voiced >= TURN_VOICE_BLOCKS)
        return g->quiet >= TURN_END_BLOCKS ? TURN_SEND : TURN_LISTEN;
    return g->elapsed >= TURN_WAIT_BLOCKS ? TURN_TIMEOUT : TURN_LISTEN;
}
