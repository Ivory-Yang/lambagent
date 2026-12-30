"""Check the timing code used by the ESP32 without opening a microphone."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ButtonMode(unittest.TestCase):
    def test_launcher_uses_button(self):
        launch = (ROOT / "小羊语音.command").read_text()
        self.assertIn("exec ./lamb server --voice", launch)
        self.assertNotIn("--wake", launch)

    @unittest.skipUnless(shutil.which("cc"), "requires a C compiler")
    def test_silence_and_continuous_turns(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/"timing"
            subprocess.run(["cc", "-std=c11", "-I", str(ROOT/"firmware/main"), "-x", "c", "-",
                            "-o", str(exe)], input=TEST.encode(), check=True)
            subprocess.run([exe], check=True)


TEST = r"""
#include "turn_gate.h"
#include <assert.h>

int main(void) {
    turn_gate_t first = {0};
    for (int t = 0; t < 499; ++t) assert(turn_feed(&first, false) == TURN_LISTEN);
    assert(turn_feed(&first, false) == TURN_TIMEOUT);

    // Small scattered clicks do not extend idle listening.
    turn_gate_t clicks = {0};
    for (int t = 0; t < 499; ++t) assert(turn_feed(&clicks, t%25==0) == TURN_LISTEN);
    assert(turn_feed(&clicks, false) == TURN_TIMEOUT);

    // Begin speaking at 4.8s and keep speaking past 5s. Send after a 1s pause.
    turn_gate_t speech = {0};
    for (int t = 0; t < 480; ++t) assert(turn_feed(&speech, false) == TURN_LISTEN);
    for (int t = 0; t < 650; ++t) assert(turn_feed(&speech, true) == TURN_LISTEN);
    for (int t = 0; t < 99; ++t) assert(turn_feed(&speech, false) == TURN_LISTEN);
    assert(turn_feed(&speech, false) == TURN_SEND);

    turn_gate_t next = {0};
    for (int t = 0; t < 499; ++t) assert(turn_feed(&next, false) == TURN_LISTEN);
    assert(turn_feed(&next, false) == TURN_TIMEOUT);
    return 0;
}
"""
