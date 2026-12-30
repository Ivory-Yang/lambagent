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
from agent.styles import DEFAULT, STYLES, valid_profile
from agent.provider import HISTORY_TURNS, MAX_INPUT, ModelError


def valid_request(data):
    if not isinstance(data, dict) or set(data) - {"memories", "personality", "profile"} != {"name", "text", "history"}:
        return False
    if not isinstance(data["name"], str) or not re.fullmatch(NAME, data["name"]):
        return False

    def valid_text(value, limit):
        return isinstance(value, str) and value.strip() and len(value) <= limit

    if "profile" in data and not valid_profile(data["profile"]):
        return False
    personality = data.get("personality", DEFAULT)
    if not isinstance(personality, str) or personality not in STYLES:
        return False
    memories = data.get("memories", [])
    if not isinstance(memories, list) or len(memories) > 5 or not all(
            valid_text(item, 200) and item.isprintable() for item in memories):
        return False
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
    if os.getenv("LAMB_PROVIDER", "openai") != "openai":
        raise ModelError("此网关仅支持 OpenAI，请检查 LAMB_PROVIDER。")
    key = os.getenv("OPENAI_API_KEY", "").strip()
    model = OpenAIChat(api_key=key)
    token = os.getenv("LAMB_DEVICE_TOKEN", "")
    if token == key:
        raise ModelError("设备令牌不能复用模型密钥。")
    return make_app(model, token, int(os.getenv("LAMB_CALL_LIMIT", "100")))
