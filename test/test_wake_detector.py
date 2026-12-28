"""Run the firmware detector on synthetic PCM without ESP-IDF or a microphone."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


@unittest.skipUnless(shutil.which("cc"), "requires a C compiler")
class DetectorTest(unittest.TestCase):
    def test_learn_match_clear(self):
        main = Path(__file__).resolve().parents[1] / "firmware/main"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "detector"
            subprocess.run(["cc", "-std=c11", "-I", str(main), str(main/"wake.c"),
                            "-x", "c", "-", "-lm", "-o", str(exe)], input=TEST.encode(), check=True)
            subprocess.run([exe, main/"wake_patterns.dat"], check=True)


TEST = r"""
#include "wake_gate.h"
#include "enrollment.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

const uint8_t *patterns, *patterns_end;
static uint8_t db[128*1024];

static int feed(int frequency, int gain, wake_pattern_t *dest) {
    wake_gate_t g = { .learn = dest };
    int hits = 0;
    for (int t = 0; t < 200; t++) {
        int16_t block[WAKE_BLOCK] = {0};
        if ((t >= 60 && t < 86) || (t >= 100 && t < 126)) {
            for (int i = 0; i < WAKE_BLOCK; i++)
                block[i] = gain * sin((t*WAKE_BLOCK+i) * frequency * 6.28318530718 / 16000);
        }
        hits += wake_feed(&g, block);
    }
    return hits;
}

int main(int argc, char **argv) {
    FILE *f = fopen(argv[1], "rb");
    assert(f);
    patterns = db;
    patterns_end = db + fread(db, 1, sizeof(db), f);
    assert(feof(f) && patterns_end > patterns);
    fclose(f);
    wake_pattern_t examples[3] = {0};
    wake_profile_t profile;
    assert(!wake_choose(examples, &profile));
    assert(!feed(0, 0, &examples[0]));
    assert(!feed(470, 1000, NULL));
    assert(feed(470, 1400, &examples[0]) == 1);
    assert(feed(1700, 2000, &examples[1]) == 1);
    assert(feed(3600, 1100, &examples[2]) == 1);
    assert(!wake_choose(examples, &profile));
    assert(feed(470, 2000, &examples[2]) == 1);
    assert(wake_choose(examples, &profile));
    assert(wake_set_profile(&profile));
    assert(feed(470, 1250, NULL) == 1);
    assert(!feed(1700, 1400, NULL));
    assert(!wake_set_profile(NULL));
    assert(!feed(470, 1250, NULL));
    assert(wake_set_profile(&profile));
    profile.format++;
    assert(!wake_set_profile(&profile));
    assert(!feed(470, 1250, NULL));
    return 0;
}
"""
