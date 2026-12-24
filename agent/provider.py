"""小羊的文字模型接口，支持本机 llama.cpp 和阿里云百炼北京区。"""

import json
import re
from collections import deque
from http.client import HTTPConnection, HTTPException, HTTPSConnection

CLOUD_MODEL = "qwen3.8-flash"
LOCAL_MODEL = "qwen3-1.7b"
MAX_INPUT = 500
HISTORY_TURNS = 3
SYSTEM_PROMPT = (
    "你是陪伴机器人小羊。用温暖自然的中文回答，一到两句即可。"
    "称呼用户为“你”，称自己为“我”。用户的经历属于用户。"
    "回答有关用户的问题时，只依据当前对话中用户提供的信息。"
    "不知道的事就请用户补充，不要猜测或重复问题。"
)
NEW_SESSION = (
    "这是新会话，你没有任何关于用户的记忆。"
    "如果用户考你是否记得之前说过的事，只回答“我还不知道呢，能给我一点提示吗？”"
)


def echo_reply(text: str) -> str:
    return f"咩，我听到你说「{text}」"


class ModelError(Exception):
    """可直接展示给用户的报错，不包含请求正文、密钥或原始响应。"""


class QwenChat:
    def __init__(self, *, port=None, workspace="", api_key=""):
        self._history = deque(maxlen=HISTORY_TURNS)
        self.port = port
        if port is not None:
            self.model = LOCAL_MODEL
            self.path = "/v1/chat/completions"
            self.headers = {"Content-Type": "application/json"}
        else:
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}", workspace):
                raise ModelError("请设置北京区的 DASHSCOPE_WORKSPACE_ID。")
            if not api_key or not api_key.isascii() or not api_key.isprintable() or " " in api_key:
                raise ModelError("请检查北京区的 DASHSCOPE_API_KEY。")
            self.host = f"{workspace}.cn-beijing.maas.aliyuncs.com"
            self.model = CLOUD_MODEL
            self.path = "/compatible-mode/v1/chat/completions"
            self.headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}

    def clear(self):
        self._history.clear()

    def __call__(self, text: str) -> str:
        if len(text) > MAX_INPUT:
            raise ModelError(f"一句话请控制在 {MAX_INPUT} 字以内，本次没有发送。")
        user = {"role": "user", "content": text}
        prompt = SYSTEM_PROMPT if self._history else SYSTEM_PROMPT + NEW_SESSION
        messages = [{"role": "system", "content": prompt}]
        for turn in self._history:
            messages.extend(turn)
        messages.append(user)
        payload = {"model": self.model, "messages": messages, "max_tokens": 160, "stream": False}
        if self.port is None:
            payload["enable_thinking"] = False
        else:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            payload["temperature"] = 0.3

        data = self._request(payload)
        try:
            answer = data["choices"][0]["message"]["content"]
        except (KeyError, TypeError, IndexError):
            raise ModelError("模型回复格式异常。") from None
        if not isinstance(answer, str) or not answer.strip():
            raise ModelError("模型没有返回文字。")
        answer = answer.strip()
        self._history.append((user, {"role": "assistant", "content": answer}))
        return answer

    def _request(self, payload):
        # 直接连接指定主机，不跟随重定向，也不自动重试可能计费的请求。
        if self.port is None:
            connection = HTTPSConnection(self.host, timeout=30)
        else:
            connection = HTTPConnection("127.0.0.1", self.port, timeout=60)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request("POST", self.path, body, self.headers)
            response = connection.getresponse()
            raw = response.read()
            if response.status != 200:
                if response.status == 403 and b"AllocationQuota.FreeTierOnly" in raw:
                    raise ModelError("百炼免费额度已用完或到期。请切回本地模式。")
                if response.status in (401, 403):
                    raise ModelError("请检查百炼北京区的密钥、业务空间和模型权限。")
                if response.status == 429:
                    raise ModelError("请求过于频繁或额度不足，请稍后再试。")
                raise ModelError(f"模型请求失败（HTTP {response.status}）。")
            return json.loads(raw)
        except (ValueError, RecursionError):
            raise ModelError("模型响应无法解析。") from None
        except (OSError, HTTPException):
            raise ModelError("无法连接模型或响应超时，请检查服务状态。") from None
        finally:
            connection.close()
