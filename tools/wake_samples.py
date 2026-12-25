"""Regenerate the optional wake templates on macOS, or evaluate without a mic.

Run python3 tools/wake_samples.py [--generate]. Requires a C compiler.
Normal firmware builds use the existing wake_patterns.dat. Each record is a
label byte followed by 32 x 17 quantized features. No recorded speech.
"""
import argparse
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
POSITIVE = ("咩咩", "咩，咩")
RIVALS = "喵喵 妹妹 妈妈 绵绵 明天 爷爷 咩 没有 咪咪 谢谢 面面 美美 么么 小羊 宝宝".split()
COMMON = "谢谢 滴滴 天天 姐姐 歇歇 名字 咩".split()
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
    for i, voice in enumerate(VOICES[:5]):
        terms = set(POSITIVE).union(COMMON)
        if i < 4:
            terms.update(RIVALS)
        for word in sorted(terms):
            rates = (145, 175, 210) if word in POSITIVE else (175,)
            if word == "谢谢":
                rates = (150, 175, 205)
            for rate in rates:
                pcm = render(folder, voice, word, rate)
                pattern = c.create_string_buffer(544)
                if lib.encode_sample(pcm, len(pcm)//2, pattern):
                    records.append(int(word in POSITIVE))
                    records.extend(pattern.raw)
    print("生成模板数", len(records)//545)
    DB.write_bytes(records)


def evaluate(lib, folder):
    db = DB.read_bytes()
    def hits(pcm):
        return lib.detect(db, len(db), pcm, len(pcm)//2)
    if hits(bytes(100000)) or hits(b"\\x10\\x01"*50000):
        raise RuntimeError("静音或持续电平误触发")
    for voice in VOICES[5:]:
        for word in (*POSITIVE, "谢谢", "妹妹", "喵喵", "明天", "再见"):
            pcm = render(folder, voice, word, 175)
            count = hits(bytes(19200) + pcm + bytes(25600))
            print(voice.split()[0], word, count)
            if count != int(word in POSITIVE):
                raise RuntimeError("合成样本唤醒判定不符合预期")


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
