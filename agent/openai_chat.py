"""开发用 OpenAI API 客户端。仅直接连接官方 HTTPS 接口。"""

import os
import re
import subprocess
import sys

from agent.provider import ChatCompletions, ModelError

MODEL = "gpt-5.4-mini"
SERVICE = "com.lambagent.openai"
ACCOUNT = "LambChat-Dev"


def developer_key():
    """在 Mac 上优先使用小羊专用密钥；服务器只读环境变量。"""
    if sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", ACCOUNT, "-w"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=20,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise ModelError("无法读取小羊的 macOS 钥匙串条目。") from None
        if result.returncode == 0:
            return result.stdout.decode("utf-8", errors="replace").strip()
        if result.returncode != 44:
            raise ModelError("无法读取小羊的 macOS 钥匙串条目，请检查访问权限。")
    return os.getenv("OPENAI_API_KEY", "").strip()


class OpenAIChat(ChatCompletions):
    def __init__(self, *, api_key):
        super().__init__()
        if not re.fullmatch(r"sk-[A-Za-z0-9_-]{20,}", api_key):
            raise ModelError("请检查小羊的 OpenAI 密钥或 OPENAI_API_KEY。")
        self.port = None
        self.host = "api.openai.com"
        self.path = "/v1/chat/completions"
        self.model = MODEL
        self.options = {"max_completion_tokens": 256, "store": False, "reasoning_effort": "none"}
        self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
