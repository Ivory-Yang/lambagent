"""机器人会话和文字模型接口。"""

import json
import ssl
import sys
from collections import deque
from http.client import HTTPException, HTTPSConnection

from agent.personality import Identity

MAX_INPUT = 500
HISTORY_TURNS = 3
SYSTEM_PROMPT = (
    "你是陪伴机器人，名字是「{name}」。这是你自己的名字，用户叫你时不要把这个名字用来称呼用户。用温暖自然的中文回答，一到两句即可。"
    "称呼用户为“你”，称自己为“我”。用户的经历属于用户。"
    "回答有关用户的问题时，只依据当前对话中用户提供的信息。"
    "不知道的事就请用户补充，不要猜测或重复问题。"
    "用户倾诉时回应他提到的具体事情，适当联系上文。避免重复上一轮的安慰话，"
    "不催人开心，不必每次都追问。用户要建议时再给具体办法。"
)
SPOKEN_PROMPT = (
    "现在是小羊和用户面对面说话。接着刚才的话题，先直接回答，只说一两句口语，尽量在三十字以内。"
    "对方说得短时结合上一轮理解。适合时问一个容易接话的小问题。"
    "不要列清单、写标题、表情或动作描写。"
)
NEW_SESSION = (
    "这是新会话，你没有任何关于用户的记忆。"
    "如果用户考你是否记得之前说过的事，只回答“我还不知道呢，能给我一点提示吗？”"
)


def tls_context():
    # python.org 的 Mac 安装可能没有绑定证书包，此时使用系统根证书。
    paths = ssl.get_default_verify_paths()
    if sys.platform == "darwin" and not paths.cafile and not paths.capath:
        return ssl.create_default_context(cafile="/etc/ssl/cert.pem")
    return ssl.create_default_context()


def echo_reply(text: str) -> str:
    return f"咩，我听到你说「{text}」"


class ModelError(Exception):
    """可直接展示给用户的报错，不包含请求正文、密钥或原始响应。"""


class ChatSession:
    """在机器人端管理昵称和上下文，只有普通对话会交给模型。"""

    def __init__(self):
        self._history = deque(maxlen=HISTORY_TURNS)
        self.identity = Identity()

    def clear(self):
        self._history.clear()

    def __call__(self, text: str) -> str:
        if len(text) > MAX_INPUT:
            raise ModelError(f"一句话请控制在 {MAX_INPUT} 字以内，本次没有发送。")
        direct = self.identity.respond(text)
        if direct is not None:
            return direct
        answer = self.generate(self.identity.name, list(self._history), text)
        self._history.append((text, answer))
        return answer

    def generate(self, name, history, text):
        raise NotImplementedError


class ChatCompletions(ChatSession):
    def generate(self, name, history, text, *, spoken=False):
        prompt = SYSTEM_PROMPT.format(name=name)
        if spoken:
            prompt += SPOKEN_PROMPT
        if not history:
            prompt += NEW_SESSION
        messages = [{"role": "system", "content": prompt}]
        for question, reply in history:
            messages.append({"role": "user", "content": question})
            messages.append({"role": "assistant", "content": reply})
        messages.append({"role": "user", "content": text})
        payload = {"model": self.model, "messages": messages, "stream": False, **self.options}
        if spoken:
            payload["max_completion_tokens"] = 96
        data = self._request(payload)
        try:
            answer = data["choices"][0]["message"]["content"]
        except (KeyError, TypeError, IndexError):
            raise ModelError("模型回复格式异常。") from None
        if not isinstance(answer, str) or not answer.strip():
            raise ModelError("模型没有返回文字。")
        answer = answer.strip()
        return answer

    def _request(self, payload):
        # 直接连接指定主机，不跟随重定向，也不自动重试可能计费的请求。
        connection = HTTPSConnection(self.host, timeout=30, context=tls_context())
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request("POST", self.path, body, self.headers)
            response = connection.getresponse()
            raw = response.read()
            if response.status != 200:
                if response.status in (401, 403):
                    raise ModelError("模型认证失败，请检查密钥、服务区域和模型权限。")
                if response.status == 429:
                    raise ModelError("请求过于频繁或额度不足，请稍后再试。")
                raise ModelError(f"模型请求失败（HTTP {response.status}）。")
            return json.loads(raw)
        except ssl.SSLCertVerificationError:
            raise ModelError("TLS 证书验证失败，请检查本机受信任的根证书。") from None
        except (ValueError, RecursionError):
            raise ModelError("模型响应无法解析。") from None
        except (OSError, HTTPException):
            raise ModelError("无法连接模型或响应超时，请检查服务状态。") from None
        finally:
            connection.close()
