// d4eee4 voice board. Philips I2S, separate clock lines. Single audio worker.
#include "audio.h"
#include <stdatomic.h>
#include "wake_gate.h"
#include "esp_heap_caps.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "driver/i2s_std.h"
#include "driver/gpio.h"

enum { BLOCK = 160 }; // 10 ms
static int32_t rxbuf[BLOCK * 2];
static int16_t txbuf[BLOCK * 2];
static atomic_int volume = AUDIO_DEFAULT_VOLUME;

void audio_set_volume(unsigned percent) {
    if (percent >= 1 && percent <= 100) atomic_store(&volume, (int)percent);
}

unsigned audio_volume(void) { return (unsigned)atomic_load(&volume); }

static i2s_chan_handle_t start(bool mic) {
    i2s_chan_handle_t chan = NULL;
    i2s_chan_config_t cfg = I2S_CHANNEL_DEFAULT_CONFIG(mic ? I2S_NUM_0 : I2S_NUM_1, I2S_ROLE_MASTER);
    cfg.dma_desc_num = 6;
    cfg.dma_frame_num = BLOCK;
    cfg.auto_clear_after_cb = !mic;
    if (i2s_new_channel(&cfg, mic ? NULL : &chan, mic ? &chan : NULL) != ESP_OK) return NULL;
    const i2s_std_config_t mode = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(
            (mic ? I2S_DATA_BIT_WIDTH_32BIT : I2S_DATA_BIT_WIDTH_16BIT), I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED,
            .bclk = mic ? GPIO_NUM_5 : GPIO_NUM_15,
            .ws = mic ? GPIO_NUM_4 : GPIO_NUM_16,
            .din = mic ? GPIO_NUM_6 : I2S_GPIO_UNUSED,
            .dout = mic ? I2S_GPIO_UNUSED : GPIO_NUM_7,
        },
    };
    if (i2s_channel_init_std_mode(chan, &mode) != ESP_OK ||
        (mic && gpio_set_pull_mode(GPIO_NUM_6, GPIO_PULLDOWN_ONLY) != ESP_OK) ||
        i2s_channel_enable(chan) != ESP_OK) {
        i2s_del_channel(chan);
        return NULL;
    }
    return chan;
}

static void stop(i2s_chan_handle_t chan) {
    i2s_channel_disable(chan);
    i2s_del_channel(chan);
}

static bool send_block(i2s_chan_handle_t tx) {
    size_t n = 0;
    return i2s_channel_write(tx, txbuf, sizeof(txbuf), &n, 500) == ESP_OK && n == sizeof(txbuf);
}

// Short, quiet status beep. Silence before and after drains the DMA queue.
static bool play(const int16_t *pcm, size_t frames, audio_active_t active, bool ready) {
    i2s_chan_handle_t tx = start(false);
    if (!tx) return false;
    bool ok = true;
    const int16_t sine[] = {0,196,362,473,512,473,362,196,0,-196,-362,-473,-512,-473,-362,-196};
    for (int base = -5*BLOCK; base < (int)frames + 9*BLOCK; base += BLOCK) {
        if (active && !active()) { ok = false; break; }
        // One gain per 10 ms block. Signed math preserves the negative half-wave.
        const int gain = atomic_load(&volume);
        for (int i = 0; i < BLOCK; ++i) {
            int j = base + i, x = 0;
            if (j >= 0 && j < (int)frames) {
                x = pcm ? pcm[j] / 6 : sine[(j / (ready ? 1 : 2)) % 16];
                if (j < BLOCK) x = x * j / BLOCK;
                if (frames - j < BLOCK) x = x * (int)(frames - j) / BLOCK;
            }
            txbuf[2*i] = txbuf[2*i+1] = (int16_t)(x * gain / 100);
        }
        if (!send_block(tx)) { ok = false; break; }
    }
    stop(tx);
    explicit_bzero(txbuf, sizeof(txbuf));
    return ok;
}

void audio_cue(bool ready) { play(NULL, 9*BLOCK, NULL, ready); }
bool audio_play(const int16_t *pcm, size_t frames, audio_active_t active) {
    return pcm && frames && frames <= OUTPUT_FRAMES && play(pcm, frames, active, false);
}

static bool read_block(i2s_chan_handle_t rx) {
    size_t n = 0;
    return i2s_channel_read(rx, rxbuf, sizeof(rxbuf), &n, 500) == ESP_OK && n == sizeof(rxbuf);
}

// Left slot only. High pass to remove mic bias. Compare mean absolute
// amplitude to the noise floor measured before the listening cue.
static int record(i2s_chan_handle_t rx, int16_t *pcm, audio_active_t active) {
    int dc = 0, floor = 0, peak = 0, voiced = 0, quiet = 0;
    for (int b = -70; b < INPUT_FRAMES/BLOCK; b++) {
        if (!active()) return -1;
        if (b == 0) {
            audio_cue(true);
            // Discard queued frames and the tail of the cue.
            for (int k = 0; k < 11; k++) if (!read_block(rx)) return -1;
            puts("LAMB LISTENING");
        }
        if (!read_block(rx)) return -1;
        int level = 0;
        for (int i = 0; i < BLOCK; i++) {
            int raw = rxbuf[2*i] >> 12;
            dc += (raw - dc) / 64;
            int x = (raw - dc) / 16;
            level += abs(x);
            if (b >= 0) {
                if (abs(x) > peak) peak = abs(x);
                pcm[b*BLOCK+i] = x > 32767 ? 32767 : x < -32768 ? -32768 : x;
            }
        }
        level /= BLOCK;
        if (b < 0) {
            if (b >= -20) floor += level;
            continue;
        }
        int gate = floor * 3 / 20;
        if (gate < 20) gate = 20;
        if (gate > 600) gate = 600;
        if (level > gate) { voiced++; quiet = 0; }
        else quiet++;
        if ((voiced >= 12 && quiet >= 100) || (voiced < 12 && b >= 799) ||
            b == INPUT_FRAMES/BLOCK-1) {
            printf("LAMB LEVEL noise=%d peak=%d voice_ms=%d\n", floor/20, peak, voiced*10);
            return voiced >= 12 ? (b+1)*BLOCK : 0;
        }
    }
    return -1;
}

int audio_capture(int16_t *pcm, audio_active_t active) {
    i2s_chan_handle_t rx = start(true);
    if (!rx) return -1;
    int frames = record(rx, pcm, active);
    stop(rx);
    explicit_bzero(rxbuf, sizeof(rxbuf));
    return frames;
}


static bool detect(audio_active_t enabled, wake_pattern_t *examples) {
    wake_gate_t *g = heap_caps_calloc(1, sizeof(*g), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!g) {
        puts("LAMB FAIL wake_memory");
        return false;
    }
    i2s_chan_handle_t rx = start(true);
    int16_t block[BLOCK];
    int dc = 0;
    bool match = false;
    if (rx) {
        int learned = 0;
        g->learn = examples;
        if (!examples) puts("LAMB WAKE_ARMED");
        int count = 0, peak = 0, clipped = 0;
        while (enabled()) {
            if (!read_block(rx)) {
                puts("LAMB FAIL wake_read");
                break;
            }
            int level = 0;
            for (int i = 0; i < BLOCK; i++) {
                int raw = rxbuf[2*i] >> 12;
                dc += (raw-dc)/64;
                int x = (raw-dc)/16;
                level += abs(x);
                if (abs(x) >= 32767) clipped++;
                block[i] = x > 32767 ? 32767 : x < -32768 ? -32768 : x;
            }
            if (level / BLOCK > peak) peak = level / BLOCK;
            // Only signal statistics leave the standby detector, never PCM.
            if (++count == 300) {
                printf("LAMB WAKE_LEVEL noise=%d peak=%d clip=%d\n", g->noise/32, peak, clipped);
                count = peak = clipped = 0;
            }
            if (examples && g->warm == 39) puts("LAMB LEARN_READY");
            if (wake_feed(g, block)) {
                if (examples) {
                    printf("LAMB LEARN_SAMPLE %d\n", ++learned);
                    if (learned < 3) {
                        g->learn = &examples[learned];
                        continue;
                    }
                }
                match = true;
                break;
            }
        }
        stop(rx);
        if (!examples) puts("LAMB WAKE_IDLE");
    } else {
        puts("LAMB FAIL wake_i2s");
    }
    explicit_bzero(rxbuf, sizeof(rxbuf));
    explicit_bzero(block, sizeof(block));
    explicit_bzero(g, sizeof(*g));
    free(g);
    return match;
}

bool audio_wait_wake(audio_active_t enabled) {
    return detect(enabled, NULL);
}

bool audio_learn_wake(audio_active_t enabled, wake_pattern_t examples[3]) {
    return detect(enabled, examples);
}
