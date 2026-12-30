"""机器人访问自有服务。只有本机联调允许明文 HTTP。"""

import json
import re
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from agent.provider import ChatSession, ModelError, tls_context
from agent.styles import DEFAULT


class RemoteChat(ChatSession):
    def __init__(self, url, token):
        super().__init__()
        try:
            target = urlsplit(url)
            self.host, self.port = target.hostname, target.port
        except ValueError:
            raise ModelError("请检查 LAMB_SERVER_URL。") from None
        if (not self.host or target.username is not None or target.path not in ("", "/")
                or target.query or target.fragment or re.search(r"[\s\\]", url)):
            raise ModelError("请设置 LAMB_SERVER_URL，例如 https://lamb.example.com。")
        if target.scheme == "https":
            self.connect = HTTPSConnection
        elif target.scheme == "http" and self.host == "127.0.0.1":
            self.connect = HTTPConnection
        else:
            raise ModelError("云服务器必须使用 HTTPS。")
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
            raise ModelError("请检查 LAMB_DEVICE_TOKEN。")
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def generate(self, name, history, text, *, memories=(), personality=DEFAULT, profile=None):
        payload = {"name": name, "history": history, "text": text}
        if personality != DEFAULT:
            payload["personality"] = personality
        if profile is not None:
            payload["profile"] = profile
        if memories:
            payload["memories"] = list(memories)
        options = {"context": tls_context()} if self.connect is HTTPSConnection else {}
        connection = self.connect(self.host, self.port, timeout=40, **options)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            connection.request("POST", "/v1/chat", body, self.headers)
            response = connection.getresponse()
            if response.status == 401:
                raise ModelError("设备认证失败，请核对设备令牌。")
            if response.status == 429:
                raise ModelError("机器人服务请求过于频繁或已达到调用上限。")
            if response.status != 200:
                raise ModelError(f"机器人服务请求失败（HTTP {response.status}），请检查服务端。")
            result = json.loads(response.read(32768))
            answer = result["reply"]
            if not isinstance(answer, str) or not answer.strip():
                raise ModelError("机器人服务没有返回文字。")
            return answer.strip()
        except (ValueError, RecursionError, KeyError, TypeError):
            raise ModelError("机器人服务响应格式错误。") from None
        except (OSError, HTTPException):
            raise ModelError("无法连接机器人服务或响应超时。") from None
        finally:
            connection.close()
