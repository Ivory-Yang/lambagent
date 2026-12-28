#pragma once
#include "wake.h"
#define WAKE_BLOCK 160
typedef struct {
    int16_t samples[WAKE_MAX_SAMPLES];
    int noise, warm, used, speech, silence, onset;
    bool skip;
    wake_pattern_t *learn;  // Non-null only during local enrollment.
    wake_work_t work;
} wake_gate_t;
// Consume one 10 ms block. Keep the last 160 ms before onset, never more
// than 2.5 s in total, and skip sustained noise until the next pause.
bool wake_feed(wake_gate_t *g, const int16_t *block);
