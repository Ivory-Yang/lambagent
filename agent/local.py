"""为一次终端会话启动本机千问 API，退出时释放资源。"""

import os
import socket
import subprocess
import time
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from shutil import which

from agent.provider import LOCAL_MODEL, ModelError, QwenChat

ROOT = Path(__file__).resolve().parents[1] / ".local"
MODEL_FILE = ROOT / "Qwen3-1.7B-Q8_0.gguf"
SERVER_FILE = ROOT / "llama-b13681" / "llama-server"
HOST = "127.0.0.1"


def _wait_for_server(process, port):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ModelError("本地服务启动失败，请检查 llama-server 和模型文件。")
        connection = HTTPConnection(HOST, port, timeout=1)
        try:
            connection.request("GET", "/health")
            if connection.getresponse().status == 200:
                return
        except (OSError, HTTPException):
            pass
        finally:
            connection.close()
        time.sleep(0.2)
    raise ModelError("本地模型加载超时，请检查可用内存。")


@contextmanager
def local_chat():
    server = SERVER_FILE if SERVER_FILE.is_file() else which("llama-server")
    if not server or not MODEL_FILE.is_file():
        raise ModelError("缺少本地千问或 llama-server，请按 README 安装，或用 --echo 测试。")
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        port = listener.getsockname()[1]
    command = [
        str(server), "-m", str(MODEL_FILE), "--alias", LOCAL_MODEL,
        "--host", HOST, "--port", str(port), "-c", "8192", "-np", "1",
        "--offline", "--no-webui", "--jinja", "--reasoning", "off",
    ]
    # 只向子进程传递运行所需的环境，避免继承云端密钥或外部服务设置。
    env = {k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ}
    process = subprocess.Popen(
        command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        _wait_for_server(process, port)
        yield QwenChat(port=port)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
