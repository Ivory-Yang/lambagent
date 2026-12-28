"""Short spoken replies for the paired robot. Never read or write audio here."""

import re

# Match whole utterances, so "你好，我今天有点累" still reaches the model.
def phrase(text):
    return re.sub(r"[\s，,。.!！?？、～~…]", "", text).lower()


def finished(text):
    return phrase(text) in {
        "再见", "再见啦", "拜拜", "拜拜啦", "结束对话", "结束聊天", "停止对话",
        "不聊了", "先不聊了", "下次再聊", "小羊再见", "再见小羊",
    }


def quick_reply(text, identity):
    words = phrase(text)
    name = phrase(identity.name)
    if words == name:
        return identity.greeting
    if words in {"你好", "你好呀", "你好啊", "嗨", "哈喽", "hello", "hi",
                 "你好" + name, name + "你好", "小羊你好", "你好小羊"}:
        return "你好呀！今天过得怎么样？"
    if words in {"你叫什么", "你叫什么名字", "你叫啥", "你是谁", "你的名字是什么"}:
        return f"我叫{identity.name}，是陪你聊天的小羊。"
    if words in {"在吗", "你在吗", "你在干嘛", "你在做什么", "陪我聊聊天", "聊聊天吧"}:
        return "我在呀，想聊点什么？"
    if words in {"听得到吗", "能听到吗", "你能听到我说话吗", "听得见吗", "你听得见吗"}:
        return "听得到呀，你说吧。"
    if words in {"谢谢", "谢谢你", "谢谢啦", "谢谢小羊"}:
        return "不客气呀！"
    return None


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
