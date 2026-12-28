#pragma once
#include "wake.h"

// Only quantized features. Raw audio is never included in the saved record.
typedef struct {
    uint32_t format;
    uint32_t limit;
    wake_pattern_t word[2];
} wake_profile_t;
#define WAKE_PROFILE_FORMAT 0x4c570001u
bool wake_choose(const wake_pattern_t examples[3], wake_profile_t *profile);
bool wake_set_profile(const wake_profile_t *profile);
