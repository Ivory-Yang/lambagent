"""ESP32 voice transport. Signed little-endian mono PCM at 16 kHz."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import wave

from agent.provider import ModelError
from voice.stt import BINARY
from voice.tts import say_commands
from agent.styles import DEFAULT

MIME = "application/x-lamb-pcm16"
RATE = 16000
MAX_INPUT_BYTES = RATE * 2 * 16
MAX_OUTPUT_BYTES = RATE * 2 * 40


def _run(args, data, timeout):
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    try:
        return subprocess.run(args, input=data, env=env, capture_output=True,
                              check=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        raise ModelError("本机语音处理失败，请检查听写资源和 Tingting 音色。") from exc


def transcribe(pcm):
    if not 320 <= len(pcm) <= MAX_INPUT_BYTES or len(pcm) % 2:
        raise ValueError("主板录音长度无效")
    return _run([str(BINARY), "--pcm"], pcm, 30).decode().strip()


def synthesize(text, *, personality=DEFAULT):
    # Keep incoming microphone data in RAM. Only synthesized speech uses a temporary WAV.
    text = re.sub(r"[\[\]*#`]", "", text).strip()
    if not text:
        raise ModelError("没有可朗读的内容。")
    if len(text) > 135:
        text = text[:132] + "。"
    try:
        with tempfile.TemporaryDirectory() as folder:
            name = str(Path(folder) / "reply.wav")
            for command in say_commands(personality):
                try:
                    _run(command + ["-o", name, "--data-format=LEI16@16000"],
                         (text + "\n").encode(), 12)
                    break
                except ModelError:
                    continue
            else:
                raise ModelError("无法生成主板语音，请检查 Mac 中文音色。")
            with wave.open(name, "rb") as wav:
                if wav.getparams()[:3] != (1, 2, RATE) or wav.getcomptype() != "NONE":
                    raise ModelError("合成音频格式无效。")
                data = wav.readframes(MAX_OUTPUT_BYTES // 2)
                if not data:
                    raise ModelError("朗读音频为空。")
                return data
    except (OSError, wave.Error, EOFError) as exc:
        raise ModelError("无法生成主板朗读音频。") from exc
