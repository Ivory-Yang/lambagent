#pragma once
#include <stdbool.h>
#include <stdint.h>
#define WAKE_MAX_SAMPLES 40000
#define WAKE_STEPS 32
#define WAKE_FEATURES 17
typedef int8_t wake_pattern_t[WAKE_STEPS][WAKE_FEATURES];
typedef struct {
    float real[512], imag[512];
    float features[WAKE_STEPS][WAKE_FEATURES];
    wake_pattern_t pattern;
} wake_work_t;
// One bounded utterance of 16 kHz mono PCM. No networking or storage.
bool wake_match(const int16_t *samples, int count, wake_work_t *work);
