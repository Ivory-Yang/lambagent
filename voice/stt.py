"""Mac 中文离线听写。子进程只返回文字，不将录音写入磁盘。"""

import os
import platform
import select
import subprocess
import sys
import tempfile
from pathlib import Path

from agent.provider import ModelError

HERE = Path(__file__).resolve().parent
BINARY = HERE.parent / ".local" / "lamb-listen"


def prepare():
    if sys.platform != "darwin" or int(platform.mac_ver()[0].split(".")[0]) < 26:
        raise ModelError("本地语音模式需要 macOS 26 或更新版本。")
    swift, plist = HERE / "Listen.swift", HERE / "Info.plist"
    if BINARY.is_file() and BINARY.stat().st_mtime >= max(p.stat().st_mtime for p in (swift, plist)):
        return
    print("正在编译本机听写组件，首次启动可能需要一分钟…", flush=True)
    BINARY.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BINARY.parent) as tmp:
        output = Path(tmp) / BINARY.name
        try:
            subprocess.run([
                "/usr/bin/xcrun", "swiftc", "-parse-as-library", str(swift),
                "-Xlinker", "-sectcreate", "-Xlinker", "__TEXT", "-Xlinker", "__info_plist",
                "-Xlinker", str(plist), "-o", str(output),
            ], check=True, timeout=240)
            os.replace(output, BINARY)
        except (OSError, subprocess.SubprocessError):
            raise ModelError("编译听写组件失败，请检查 Xcode 命令行工具和 macOS 26 SDK。") from None


def listen(*, builtin=False):
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    command = [str(BINARY)] + (["--builtin"] if builtin else [])
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, env=env) as proc:
        try:
            if not select.select([proc.stdout], [], [], 60)[0]:
                raise ModelError("等待麦克风授权超时。")
            if proc.stdout.readline().strip() == "READY":
                print("正在听，请说话…", flush=True)
            text, error = proc.communicate(timeout=45)
        except subprocess.TimeoutExpired:
            raise ModelError("本机听写超时，没有发送内容。") from None
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        if proc.returncode:
            raise ModelError(error.strip().splitlines()[-1] if error.strip() else "本机听写启动失败。")
        return text.strip()


def read_voice(*, builtin=False):
    while True:
        command = input("回车开始说话，或输入文字、/clear、/exit：").strip()
        if command:
            return None if command == "/exit" else command
        text = listen(builtin=builtin)
        if not text:
            print("没有听清，本轮未发送。请靠近麦克风再试。")
            continue
        print(f"听到：{text}")
        choice = input("回车发送，直接输入可改写，/skip 跳过，/exit 退出：").strip()
        if choice == "/skip":
            continue
        if choice == "/exit":
            return None
        return choice or text
