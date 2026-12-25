// Isolated Mandarin "mie mie". Compare spectral shape and syllable timing
// to positive and competing words. Same code runs on the host and ESP32.
#include "wake.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>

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

static bool extract(const int16_t *x, int n, wake_work_t *w) {
    if (n < 4000 || n > WAKE_MAX_SAMPLES) return false;
    int peak = 0;
    for (int i = 0; i <= n-160; i += 160) {
        int e = energy(x+i);
        if (e > peak) peak = e;
    }
    if (peak < 20) return false;
    int first = 0, last = n;
    while (first+160 <= last && energy(x+first) < peak/9) first += 160;
    while (last-160 >= first && energy(x+last-160) < peak/9) last -= 160;
    if (last-first < 4000 || last-first > 27200) return false;
    static const int edge[] = {3,7,11,16,21,28,35,43,53,64,76,90,107,125,146,171,199,230};
    float mean[BAND] = {0};
    for (int t = 0; t < WAKE_STEPS; t++) {
        int index = first + t*(last-first-WINDOW)/(WAKE_STEPS-1);
        spectrum(w->real, w->imag, x+index);
        float *f = w->features[t], avg = 0, power = 1;
        for (int b = 0; b < BAND; b++) {
            int lo = edge[b], mid = edge[b+1], hi = edge[b+2];
            float p = 0;
            for (int k = lo; k < mid; k++) p += w->real[k]*(k-lo)/(mid-lo);
            for (int k = mid; k < hi; k++) p += w->real[k]*(hi-k)/(hi-mid);
            f[b] = p/(hi-lo);
            if (f[b] > power) power = f[b];
        }
        for (int b = 0; b < BAND; b++) {
            f[b] = logf(f[b] + .0005f*power);
            avg += f[b]/BAND;
        }
        float loud = (float)energy(x+index+120)/peak;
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
    // Require both an absolute match and a margin over the closest rival.
    return yes <= 94 && no != INT_MAX && yes*100 < no*(yes <= 80 ? 87 : 79);
}

bool wake_feed(wake_gate_t *g, const int16_t *block) {
    const int step = WAKE_BLOCK, pre = 16*WAKE_BLOCK;
    int e = energy(block);
    if (g->warm < 40) {
        g->warm++;
        if (g->warm > 15 && (!g->noise || e*32 < g->noise)) g->noise = e*32;
        return false;
    }
    int gate = g->noise*3/32;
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
        bool match = !g->skip && g->speech >= 15 && wake_match(g->samples, g->used, &g->work);
        memset(g->samples, 0, g->used*sizeof(int16_t));
        memset(&g->work, 0, sizeof(g->work));
        g->used = g->speech = g->onset = g->silence = 0;
        return match;
    }
    return false;
}
#endif
