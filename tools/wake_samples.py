"""Regenerate the optional wake templates on macOS, or evaluate without a mic.

Run python3 tools/wake_samples.py [--generate]. Requires a C compiler.
Normal firmware builds use the existing wake_patterns.dat. Each record is a
label byte followed by 32 x 17 quantized features. No recorded speech.
"""
import argparse
from array import array
import random
import ctypes as c
from pathlib import Path
import subprocess
import tempfile
import wave

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "firmware/main"
DB = MAIN / "wake_patterns.dat"
VOICES = ["Tingting", "Meijia"] + [
    name + " (Chinese (China mainland))"
    for name in ("Eddy", "Flo", "Grandpa", "Grandma", "Rocko", "Sandy", "Reed", "Shelley")
]
POSITIVE = ("小羊", "小，羊")
RIVALS = "咩咩 喵喵 小猫 小狗 小鸟 小雨 小雅 小王 笑话 太阳 你好 宝宝".split()
COMMON = "谢谢 小 羊 再见 早上 明天 小心".split()
# These voices can confuse short names with the wake word at similar pitches.
EXTRA_RIVALS = "小雅 小鸟 太阳 小孩 小明 小红 想想 笑话".split()
HOST = """
#include "wake.c"
const uint8_t *patterns, *patterns_end;
int encode_sample(const int16_t *pcm, int n, void *dst) {
    wake_work_t w = {0};
    if (!extract(pcm, n, &w)) return 0;
    memcpy(dst, w.pattern, sizeof(w.pattern));
    return sizeof(w.pattern);
}
int detect(const uint8_t *data, int size, const int16_t *x, int n) {
    patterns = data;
    patterns_end = data+size;
    wake_gate_t g = {0};
    int hits = 0, dc = 0;
    for (int i = 0; i+160 <= n; i += 160) {
        int16_t block[160];
        for (int j = 0; j < 160; j++) {
            int raw = x[i+j]*16;
            dc += (raw-dc)/64;
            block[j] = (raw-dc)/16;
        }
        hits += wake_feed(&g, block);
    }
    return hits;
}
"""


def render(folder, voice, word, rate):
    name = str(folder / "word.wav")
    subprocess.run(["/usr/bin/say", "-v", voice, "-r", str(rate), "-o", name,
                    "--data-format=LEI16@16000"], input=word.encode(), check=True)
    with wave.open(name) as wav:
        if wav.getparams()[:3] != (1, 2, 16000) or wav.getnframes() < 1600:
            raise RuntimeError(f"无法生成样本 {voice}")
        return (bytes(6400) + wav.readframes(40000) + bytes(9600))[:80000]


def generate(lib, folder):
    records = bytearray()

    def add(voice, word, rate):
        pcm = render(folder, voice, word, rate)
        pattern = c.create_string_buffer(544)
        if lib.encode_sample(pcm, len(pcm)//2, pattern):
            records.append(int(word in POSITIVE))
            records.extend(pattern.raw)

    # Keep normal-speed utterances of these extra voices for evaluation.
    for i, voice in enumerate(VOICES[:5] + VOICES[6:8]):
        terms = set(POSITIVE).union(COMMON)
        if i >= 5:
            terms = set(POSITIVE)
        if i < 4:
            terms.update(RIVALS)
        for word in sorted(terms):
            rates = (145, 175, 210) if word in POSITIVE else (175,)
            if i >= 5:
                rates = (145, 210)
            if word == "谢谢":
                rates = (150, 175, 205)
            for rate in rates:
                add(voice, word, rate)
    for voice in VOICES[6:9]:
        for word in sorted(EXTRA_RIVALS):
            add(voice, word, 150)
    print("生成模板数", len(records)//545)
    DB.write_bytes(records)


def quiet_sample(pcm, noise):
    # Same 10 ms mean absolute level as the board. Reduce the loudest
    # block to 10 times the typical background level, then mix in noise.
    samples = array("h", pcm)
    peak = max(sum(map(abs, samples[i:i+160])) for i in range(0, len(samples)-159, 160))
    scale = 1100 * 160 / max(1, peak)
    return array("h", (max(-32768, min(32767, round(x * scale) + n))
                       for x, n in zip(samples, noise))).tobytes()


def evaluate(lib, folder):
    db = DB.read_bytes()
    def hits(pcm):
        return lib.detect(db, len(db), pcm, len(pcm)//2)
    if hits(bytes(100000)) or hits(b"\\x10\\x01"*50000):
        raise RuntimeError("静音或持续电平误触发")
    rng = random.Random(631)
    noise = [round(rng.gauss(0, 137)) for _ in range(90000)]
    soft_hits = 0
    for voice in VOICES[5:]:
        for word in (*POSITIVE, *EXTRA_RIVALS, "咩咩", "小猫", "小狗", "谢谢", "妹妹", "喵喵", "明天", "再见"):
            pcm = render(folder, voice, word, 175)
            padded = bytes(19200) + pcm + bytes(25600)
            count = hits(padded)
            print(voice.split()[0], word, count)
            if count != int(word in POSITIVE):
                raise RuntimeError("合成样本唤醒判定不符合预期")
            soft = hits(quiet_sample(padded, noise))
            if soft > 1 or (word not in POSITIVE and soft):
                raise RuntimeError(f"带噪样本误触发 {voice} {word}")
            soft_hits += soft
    total = len(VOICES[5:]) * len(POSITIVE)
    print(f"带噪唤醒 {soft_hits}/{total}")
    if soft_hits * 10 < total * 7:
        raise RuntimeError("通用唤醒在带噪样本上的识别率偏低")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", action="store_true", help="重新生成并覆盖模板")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        library = folder / "wake.dylib"
        subprocess.run(["cc", "-O2", "-dynamiclib", "-I", str(MAIN), "-x", "c", "-",
                        "-o", str(library)], input=HOST.encode(), check=True)
        lib = c.CDLL(str(library))
        lib.encode_sample.argtypes = [c.c_char_p, c.c_int, c.c_void_p]
        lib.detect.argtypes = [c.c_char_p, c.c_int, c.c_char_p, c.c_int]
        if args.generate:
            generate(lib, folder)
        evaluate(lib, folder)


if __name__ == "__main__":
    main()
