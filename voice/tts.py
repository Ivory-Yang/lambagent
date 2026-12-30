"""调用 Mac 已安装的普通话音色，同步播完才进入下一轮。"""

import os
import re
import subprocess
import tempfile
from pathlib import Path

from agent.provider import ModelError
from agent.styles import DEFAULT, VOICES


def say_commands(personality):
    _, voice, rate = VOICES[personality]
    for name in dict.fromkeys((voice, VOICES[DEFAULT][1])):
        yield ["/usr/bin/say", "-v", name, "-r", str(rate)]


def speak(text, *, builtin=False, personality=DEFAULT):
    # 通过标准输入传文字，避免将聊天内容暴露在进程参数里。
    clean = re.sub(r"[\[\]*#`]", "", text).strip()
    if not clean:
        return
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    try:
        output = []
        if builtin:
            from voice.stt import BINARY
            device = subprocess.check_output([str(BINARY), "--speaker"], text=True,
                                             env=env, timeout=10).strip()
            if not device.isdigit():
                raise ModelError("没有找到 Mac 内置扬声器。")
            output = ["-a", device]
        for command in say_commands(personality):
            try:
                subprocess.run(command + output, env=env, text=True, input=clean + "\n",
                               check=True, timeout=120)
                return
            except subprocess.CalledProcessError:
                continue
        raise ModelError("本机朗读失败，请检查中文音色。")
    except (OSError, subprocess.SubprocessError):
        raise ModelError("本机朗读失败，请检查系统扬声器及普通话音色 Tingting。") from None

def silent_test():
    """只对固定样本做本地回环，不访问真实录音设备或模型。"""
    from voice.stt import BINARY
    sample = "你好，请给我讲一个关于月亮的故事。"
    try:
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "sample.wav")
            subprocess.run(["/usr/bin/say", "-v", "Tingting", "-r", "185", "-o", path,
                            "--data-format=LEI16@16000"], text=True, input=sample + "\n",
                           check=True, timeout=20)
            result = subprocess.run([str(BINARY), "--self-test", path], capture_output=True,
                                    text=True, timeout=45)
            if result.returncode:
                raise ModelError(result.stderr.strip() or "无声测试失败。")
    except (OSError, subprocess.SubprocessError):
        raise ModelError("无法完成本机语音测试，请检查中文音色和听写资源。") from None
    print("测试原文：" + sample)
    print("听写结果：" + result.stdout.strip())
    if not all(word in result.stdout for word in ("月亮", "故事")):
        raise ModelError("听写没有识别出测试关键词。")
    print("本地合成、停顿检测、静音过滤及中文听写通过。未使用麦克风、扬声器或 API。")
