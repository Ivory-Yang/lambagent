"""小羊的对话循环。"""

from typing import Callable, Optional


def run_loop(
    receive: Callable[[], Optional[str]],
    reply: Callable[[str], str],
    send: Callable[[str], None],
) -> None:
    """每次处理一句话。收到 None 时结束会话。"""
    while True:
        message = receive()
        if message is None:
            return

        text = message.strip()
        if not text:
            continue

        response = reply(text)
        send(response)
