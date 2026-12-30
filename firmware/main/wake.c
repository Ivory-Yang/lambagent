// Isolated Mandarin "xiao yang". Compare spectral shape and syllable timing
// to positive and competing words. Same code runs on the host and ESP32.
#include "wake.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#ifdef ESP_PLATFORM
#include <stdio.h>
#endif

enum { N = 512, WINDOW = 400, BAND = 16 };
static const float tau = 6.28318530718f;

static void spectrum(float *r, float *im, const int16_t *x) {
    memset(im, 0, sizeof(float)*N);
    memset(r, 0, sizeof(float)*N);
    float prev = x[0];
    int rev = 0;
    for (int i = 0; i < WINDOW; i++) {
        float window = 0.54f - 0.46f*cosf(tau*i/(WINDOW-1));
        r[rev] = window * (x[i] - .94f*prev);
        prev = x[i];
        int mask = N/2;
        while (rev & mask) { rev ^= mask; mask >>= 1; }
        rev |= mask;
    }
    for (int half = 1; half < N; half *= 2) {
        float angle = -tau/(2*half);
        float c = cosf(angle), s = sinf(angle);
        float u = 1, v = 0;
        for (int k = 0; k < half; k++) {
            for (int a = k; a < N; a += 2*half) {
                int b = a + half;
                float re = r[b]*u-im[b]*v, ii = r[b]*v+im[b]*u;
                r[b] = r[a]-re; im[b] = im[a]-ii;
                r[a] += re; im[a] += ii;
            }
            float temp = u*c-v*s;
            v = u*s+v*c;
            u = temp;
        }
    }
    for (int i = 0; i <= N/2; i++) r[i] = r[i]*r[i] + im[i]*im[i];
}

static int energy(const int16_t *samples) {
    int sum = 0;
    for (int j = 0; j < 160; j++) sum += abs((int)samples[j]);
    return sum/160;
}

// Triangular filters shared by the candidate and the trailing noise sample.
static float band_power(const float *bins, int b) {
    static const int edge[] = {3,7,11,16,21,28,35,43,53,64,76,90,107,125,146,171,199,230};
    int lo = edge[b], mid = edge[b+1], hi = edge[b+2];
    float p = 0;
    for (int k = lo; k < mid; k++) p += bins[k]*(k-lo)/(mid-lo);
    for (int k = mid; k < hi; k++) p += bins[k]*(hi-k)/(hi-mid);
    return p/(hi-lo);
}

static bool extract(const int16_t *x, int n, wake_work_t *w) {
    if (n < 4000 || n > WAKE_MAX_SAMPLES) return false;
    int peak = 0;
    for (int i = 0; i <= n-160; i += 160) {
        int e = energy(x+i);
        if (e > peak) peak = e;
    }
    if (peak < 20) return false;
    int trim = peak / 9;
    // The live gate supplies 420 ms of trailing quiet. Use its noise level
    // to keep the pre-roll and quiet tail out of the word's time axis.
    int noise = 0;
    if (n >= 8000) {
        for (int b = 1; b <= 20; ++b) noise += energy(x+n-b*160);
        noise /= 20;
        if (noise*3 < peak && noise*2 > trim) trim = noise*2;
    }
    int first = 0, last = n;
    while (first+160 <= last && energy(x+first) < trim) first += 160;
    while (last-160 >= first && energy(x+last-160) < trim) last -= 160;
    if (last-first < 4000 || last-first > 27200) return false;
    const float noise_ratio = (float)noise / peak;
    float mean[BAND] = {0}, background[BAND] = {0};
    // Only use noise measurements if there is a full quiet tail.
    if (n-last >= 3200) {
        for (int i = n-3200; i+WINDOW <= n; i+=WINDOW) {
            spectrum(w->real, w->imag, x+i);
            for (int b = 0; b < BAND; b++) {
                background[b] += band_power(w->real,b)/8;
            }
        }
    }
    for (int t = 0; t < WAKE_STEPS; t++) {
        int index = first + t*(last-first-WINDOW)/(WAKE_STEPS-1);
        spectrum(w->real, w->imag, x+index);
        float *f = w->features[t], avg = 0, power = 1;
        for (int b = 0; b < BAND; b++) {
            float e = band_power(w->real,b);
            // Subtract steady noise without driving quiet bands to log(0).
            f[b] = fmaxf(e*.03f, e - 1.5f*background[b]);
            if (f[b] > power) power = f[b];
        }
        for (int b = 0; b < BAND; b++) {
            f[b] = logf(f[b] + .0005f*power);
            avg += f[b]/BAND;
        }
        // Suppress the noise floor between syllables as well as in the spectrum.
        float loud = (float)energy(x+index+120) / peak;
        if (noise_ratio > 0 && noise_ratio < .34f) {
            float floor_power = noise_ratio * noise_ratio;
            loud = sqrtf(fmaxf(0, loud*loud - floor_power) / (1 - floor_power));
        }
        float weight = fminf(1, loud*5);
        for (int b = 0; b < BAND; b++) {
            f[b] = (f[b]-avg)*weight;
            mean[b] += f[b]/WAKE_STEPS;
        }
        f[BAND] = 6*logf(0.08f+loud);
    }
    for (int t = 0; t < WAKE_STEPS; t++) {
        for (int b = 0; b <= BAND; b++) {
            float v = w->features[t][b];
            if (b < BAND) v -= .45f*mean[b];
            w->pattern[t][b] = (int8_t)fmaxf(-127, fminf(127, roundf(8*v)));
        }
    }
    return true;
}

// Banded dynamic time warping with bounded stack use.
static int distance(const wake_pattern_t a, const wake_pattern_t b) {
    int costs[2][WAKE_STEPS+1];
    for (int i = 0; i <= WAKE_STEPS; i++) costs[0][i] = i ? INT_MAX/2 : 0;
    for (int i = 1; i <= WAKE_STEPS; i++) {
        int *curr = costs[i%2], *prev = costs[(i-1)%2];
        curr[0] = INT_MAX/2;
        for (int j = 1; j <= WAKE_STEPS; j++) {
            if (abs(i-j) > 6) { curr[j] = INT_MAX/2; continue; }
            int best = prev[j-1];
            if (curr[j-1] < best) best = curr[j-1];
            if (prev[j] < best) best = prev[j];
            int sum = 0;
            for (int k = 0; k < WAKE_FEATURES; k++) {
                int d = a[i-1][k]-b[j-1][k];
                sum += d*d;
            }
            curr[j] = best + sum;
        }
    }
    return costs[WAKE_STEPS%2][WAKE_STEPS]/(WAKE_STEPS*WAKE_FEATURES);
}

#ifndef WAKE_GENERATOR
#include "wake_gate.h"
#include "enrollment.h"

static wake_profile_t local_profile;

static bool valid_word(const wake_pattern_t word) {
    int magnitude = 0;
    for (int i = 0; i < WAKE_STEPS; i++)
        for (int j = 0; j < WAKE_FEATURES; j++) magnitude += abs(word[i][j]);
    return magnitude > WAKE_STEPS * WAKE_FEATURES;
}

// Called with exclusive access to the detector. Discard the least consistent
// example; don't learn arbitrary sounds when none of the three repeats.
bool wake_choose(const wake_pattern_t examples[3], wake_profile_t *profile) {
    int closest = INT_MAX, left = 0, right = 1;
    for (int i = 0; i < 2; i++) {
        for (int j = i + 1; j < 3; j++) {
            if (!valid_word(examples[i]) || !valid_word(examples[j])) continue;
            int d = distance(examples[i], examples[j]);
            if (d < closest) { closest = d; left = i; right = j; }
        }
    }
    if (closest > 75) return false;
    profile->format = WAKE_PROFILE_FORMAT;
    int limit = closest * 3 / 2 + 8;
    profile->limit = limit < 35 ? 35 : limit > 84 ? 84 : limit;
    memcpy(profile->word[0], examples[left], sizeof(wake_pattern_t));
    memcpy(profile->word[1], examples[right], sizeof(wake_pattern_t));
    return true;
}

bool wake_set_profile(const wake_profile_t *p) {
    if (p && p->format == WAKE_PROFILE_FORMAT && p->limit >= 35 && p->limit <= 84 &&
        valid_word(p->word[0]) && valid_word(p->word[1]) && distance(p->word[0], p->word[1]) <= 75) {
        local_profile = *p;
        return true;
    }
    memset(&local_profile, 0, sizeof(local_profile));
    return false;
}

#ifdef ESP_PLATFORM
extern const uint8_t patterns[] asm("_binary_wake_patterns_dat_start");
extern const uint8_t patterns_end[] asm("_binary_wake_patterns_dat_end");
#else
extern const uint8_t *patterns, *patterns_end;
#endif

bool wake_match(const int16_t *x, int n, wake_work_t *w) {
    if (!extract(x, n, w)) return false;
    int yes = INT_MAX, no = INT_MAX;
    const size_t stride = 1 + sizeof(wake_pattern_t);
    for (const uint8_t *p = patterns; patterns_end-p >= (int)stride; p += stride) {
        int d = distance(w->pattern, (const int8_t (*)[WAKE_FEATURES])(p+1));
        if (p[0] == 1 && d < yes) yes = d;
        if (p[0] == 0 && d < no) no = d;
    }
#ifdef ESP_PLATFORM
    printf("LAMB WAKE_SCORE yes=%d no=%d\n", yes, no);
#endif
    if (local_profile.format == WAKE_PROFILE_FORMAT && no != INT_MAX) {
        int a = distance(w->pattern, local_profile.word[0]);
        int b = distance(w->pattern, local_profile.word[1]);
        int best = a < b ? a : b;
        int limit = (int)local_profile.limit;
        bool matched = best <= limit && best * 100 < no * 85 && a + b <= limit * 2 + 12;
#ifdef ESP_PLATFORM
        printf("LAMB WAKE_LOCAL a=%d b=%d limit=%d match=%d\n", a, b, limit, (int)matched);
#endif
        if (matched) return true;
    }
    // Require both an absolute match and a margin over the closest rival.
    return yes <= 112 && no != INT_MAX && yes*100 < no*(yes <= 94 ? 90 : 86);
}

bool wake_feed(wake_gate_t *g, const int16_t *block) {
    const int step = WAKE_BLOCK, pre = 16*WAKE_BLOCK;
    int e = energy(block);
    if (g->warm < 40) {
        g->warm++;
        if (g->warm > 15 && (!g->noise || e*32 < g->noise)) g->noise = e*32;
        return false;
    }
    // Noise is scaled by 32. Require 2.5x background for three frames
    // even without a personal profile. Matching still needs both syllables.
    int gate = g->noise * 5 / 64;
    if (gate < 16) gate = 16;
    if (gate > 600) gate = 600;
    bool loud = e > gate;
    if (loud) g->silence = 0;
    else if (g->silence < 100) g->silence++;
    if (g->skip) {
        // Follow a changed, steady background instead of getting stuck.
        if (e <= 600) g->noise += e - g->noise/32;
        if (g->silence >= 35) g->skip = false;
        return false;
    }
    if (!g->speech) {
        if (!loud) g->noise += e - g->noise/32;
        g->onset = loud ? g->onset+1 : 0;
        if (g->used >= pre) {
            memmove(g->samples, g->samples+step, (pre-step)*sizeof(int16_t));
            g->used -= step;
        }
        if (g->onset >= 3) g->speech = 2;
    }
    memcpy(g->samples+g->used, block, step*sizeof(int16_t));
    g->used += step;
    if (g->speech && loud) g->speech++;
    if (g->speech && (g->silence >= 42 || g->used >= WAKE_MAX_SAMPLES)) {
        g->skip = g->silence < 42;
        bool match = false;
        if (!g->skip && g->speech >= 12) {
            if (g->learn) {
                // The stock templates may reject precisely the word being taught.
                int clipped = 0;
                for (int i = 0; i < g->used; i++) clipped += abs(g->samples[i]) >= 32767;
                if (clipped * 100 < g->used && extract(g->samples, g->used, &g->work)) {
                    memcpy(*g->learn, g->work.pattern, sizeof(wake_pattern_t));
                    match = true;
                }
            } else {
                match = wake_match(g->samples, g->used, &g->work);
            }
        }
#ifdef ESP_PLATFORM
        if (g->learn && !match && g->speech >= 5) puts("LAMB LEARN_RETRY");
        if (g->speech >= 5) {
            printf("LAMB WAKE_CHECK gate=%d voiced_ms=%d total_ms=%d skip=%d match=%d\n",
                   gate, g->speech*10, g->used/16, (int)g->skip, (int)match);
        }
#endif
        memset(g->samples, 0, g->used*sizeof(int16_t));
        memset(&g->work, 0, sizeof(g->work));
        g->used = g->speech = g->onset = g->silence = 0;
        return match;
    }
    return false;
}
#endif
