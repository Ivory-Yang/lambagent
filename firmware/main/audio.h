#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#include "wake.h"

// Relative to the original v6 output, including both status tones.
#define AUDIO_DEFAULT_VOLUME 5
void audio_set_volume(unsigned percent);
unsigned audio_volume(void);

#define AUDIO_RATE 16000
#define INPUT_FRAMES (AUDIO_RATE * 16)
#define OUTPUT_FRAMES (AUDIO_RATE * 40)
typedef bool (*audio_active_t)(void);
// Positive sample count, zero on silence, negative on error/cancel.
int audio_capture(int16_t *pcm, audio_active_t active);
bool audio_play(const int16_t *pcm, size_t frames, audio_active_t active);
void audio_cue(bool ready);
// Standby owns the same RX peripheral as conversation. Never returns PCM.
bool audio_wait_wake(audio_active_t enabled);
bool audio_learn_wake(audio_active_t enabled, wake_pattern_t examples[3]);
