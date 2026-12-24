"""单设备试用的 WSGI 入口。公网部署需由前置服务器终止 TLS。"""

import json
import os
import re
import secrets
import threading
import time
from collections import deque
from http import HTTPStatus

from agent.openai_chat import OpenAIChat
from agent.personality import NAME
from agent.provider import AzureChat, HISTORY_TURNS, MAX_INPUT, ModelError, QwenChat


def valid_request(data):
    if not isinstance(data, dict) or set(data) != {"name", "text", "history"}:
        return False
    if not isinstance(data["name"], str) or not re.fullmatch(NAME, data["name"]):
        return False

    def valid_text(value, limit):
        return isinstance(value, str) and value.strip() and len(value) <= limit

    if not valid_text(data["text"], MAX_INPUT):
        return False
    history = data["history"]
    return (isinstance(history, list) and len(history) <= HISTORY_TURNS and
            all(isinstance(turn, list) and len(turn) == 2 and valid_text(turn[0], MAX_INPUT)
                and valid_text(turn[1], 2048) for turn in history))


def make_app(model, token, limit=100):
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        raise ModelError("请为服务端设置独立的 LAMB_DEVICE_TOKEN。")
    if not 1 <= limit <= 10000:
        raise ModelError("LAMB_CALL_LIMIT 应在 1 至 10000 之间。")
    calls = deque()
    lock = threading.Lock()

    def application(environ, start_response):
        def respond(status, data=None):
            body = json.dumps(data or {}, ensure_ascii=False).encode("utf-8")
            start_response(f"{status} {HTTPStatus(status).phrase}", [
                ("Content-Type", "application/json; charset=utf-8"),
                ("Cache-Control", "no-store"), ("Content-Length", str(len(body))),
            ])
            return [body]

        if environ.get("PATH_INFO") != "/v1/chat":
            return respond(404)
        auth = environ.get("HTTP_AUTHORIZATION", "")
        if not auth.isascii() or not secrets.compare_digest(auth, "Bearer " + token):
            return respond(401)
        if environ.get("REQUEST_METHOD") != "POST":
            return respond(405)
        if environ.get("CONTENT_TYPE", "").split(";")[0] != "application/json":
            return respond(415)
        try:
            size = int(environ.get("CONTENT_LENGTH") or 0)
            if not 0 < size <= 32768:
                return respond(413)
            payload = json.loads(environ["wsgi.input"].read(size))
            if not valid_request(payload):
                return respond(400)
            # 拒绝 JSON 转义中未配对的代理字符。
            json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except (ValueError, RecursionError):
            return respond(400)

        # 单进程滚动 24 小时窗口。上游失败也计入，避免异常重试产生费用。
        with lock:
            now = time.monotonic()
            while calls and now - calls[0] >= 86400:
                calls.popleft()
            if len(calls) >= limit or (calls and now - calls[-1] < 1):
                return respond(429)
            calls.append(now)
        try:
            answer = model.generate(**payload)
            return respond(200, {"reply": answer})
        except (ModelError, UnicodeError):
            return respond(502)

    return application


def create_app():
    provider = os.getenv("LAMB_PROVIDER")
    if provider == "openai":
        model = OpenAIChat(api_key=os.getenv("OPENAI_API_KEY", ""))
    elif provider == "azure":
        model = AzureChat(resource=os.getenv("AZURE_OPENAI_RESOURCE", ""),
                          deployment=os.getenv("AZURE_OPENAI_DEPLOYMENT", ""),
                          api_key=os.getenv("AZURE_OPENAI_API_KEY", ""))
    elif provider == "qwen":
        model = QwenChat(workspace=os.getenv("DASHSCOPE_WORKSPACE_ID", ""),
                         api_key=os.getenv("DASHSCOPE_API_KEY", ""))
    else:
        raise ModelError("请明确选择 LAMB_PROVIDER=openai、azure 或 qwen。")
    token = os.getenv("LAMB_DEVICE_TOKEN", "")
    if token and token in (os.getenv("OPENAI_API_KEY"), os.getenv("AZURE_OPENAI_API_KEY"),
                           os.getenv("DASHSCOPE_API_KEY")):
        raise ModelError("设备令牌不能复用模型密钥。")
    return make_app(model, token, int(os.getenv("LAMB_CALL_LIMIT", "100")))
