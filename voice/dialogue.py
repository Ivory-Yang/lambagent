"""Short spoken replies for the paired robot. Never read or write audio here."""

import re

from agent.styles import phrase


def finished(text):
    return phrase(text) in {
        "再见", "再见啦", "拜拜", "拜拜啦", "结束对话", "结束聊天", "停止对话",
        "不聊了", "先不聊了", "下次再聊", "小羊再见", "再见小羊",
    }


def short_reply(text):
    """Prefer complete sentences and keep the spoken words in conversation history."""
    clean = " ".join(re.sub(r"[\[\]*#`]", "", text).split())
    sentences = re.findall(r"[^。！？!?]+[。！？!?]*", clean)
    if not sentences:
        return ""
    first = sentences[0]
    if len(sentences) > 1 and len(first + sentences[1]) <= 48:
        return first + sentences[1]
    if len(first) <= 48:
        return first
    # If a long answer has no sentence break, stop at a clause when possible.
    cut = max(first.rfind(mark, 12, 48) for mark in "，,；;")
    if cut > 0:
        return first[:cut].rstrip() + "。"
    return first[:47].rstrip() + "…"
