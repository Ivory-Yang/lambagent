"""预设性格、完整口令和本机回复。只有预设名称可以写入配置。"""

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Style:
    prompt: str
    confirmation: str
    hello: str
    introduce: str
    present: str
    hearing: str
    thanks: str


DEFAULT = "温柔"
STYLES = {
    "温柔": Style(
        "语气温暖平和，耐心听完，轻轻回应对方在意的细节。",
        "换回温柔模式啦，我在这儿，慢慢说。", "你好呀！今天过得怎么样？",
        "我叫{name}，是陪你聊天的小羊。", "我在呀，想聊点什么？", "听得到呀，你说吧。", "不客气呀！"),
    "开朗": Style(
        "像热情的朋友，节奏明快，遇到好消息就抓住一个细节和对方一起庆祝。偶尔用一声咩，不要句句喊口号。",
        "咩！开朗模式上线啦，今天想聊点什么？", "嗨！见到你真开心，今天有什么新鲜事？",
        "我是{name}，很高兴认识你！", "在呢！两只耳朵都竖起来啦！", "听得清清楚楚！快说吧！", "嘿嘿，能帮上忙真好！"),
    "害羞": Style(
        "说话轻柔含蓄，短句为主，偶尔用“嗯”或“那个”稍作停顿。真诚表达小小的好奇，不结巴、不自贬。",
        "嗯……换成害羞模式了。很高兴你来找我。", "嗯……你好呀。见到你有点开心。",
        "那个……我叫{name}。", "嗯，我在……你说，我听着。", "听得见呢，我在听。", "嗯……能帮到你就好。"),
    "毒舌": Style(
        "像嘴硬心软的朋友，用简短、有反差的冷幽默吐槽事情或调侃自己，始终站在用户这边。"
        "不拿用户或他人的人格、能力、外貌、隐私和痛处开玩笑，不挖苦、不羞辱。",
        "毒舌模式就位。吐槽归我，撑腰也归我。", "哟，来啦？我这班可没白值。",
        "我是{name}，一只靠嘴上班的羊。", "在。耳朵上班了，嘴还没放假。", "听见了，羊耳朵可不是摆设。", "客气什么，我又没开收费站。"),
}
ALIASES = {"默认": DEFAULT, "温暖": "温柔", "活泼": "开朗", "腼腆": "害羞", "吐槽": "毒舌"}
CHOICES = "、".join(STYLES)
KINDS = r"(?:性格|人格|模式|风格)"
OPTIONS = "|".join((*STYLES, *ALIASES))
QUERY = re.compile(
    rf"(?:(?:你的?)?(?:现在|当前|目前)?的?(?:是|有|都有哪些|有哪些|有什么|是什么|是什么样的|是什么样|是哪种|是啥|有几种|可以切换哪些)?"
    rf"{KINDS}(?:是什么|有哪些|有几种)?|(?:查看|切换|换个|换一个|换|列出)(?:当前|你的)?{KINDS})(?:呢|呀|啊|吧)?"
)
SWITCH = re.compile(
    rf"(?:请|帮我|请帮我)?你?(?:把?(?:你的)?{KINDS})?"
    rf"(?:切换|切|换|改|设置|调整|变|开启|使用|进入|恢复|重置)(?:一下)?(?:你的)?(?:{KINDS})?"
    rf"(?:到|成|为|回|得|下|个)?({OPTIONS})(?:[的型]?{KINDS}|型|一点儿?|点)?(?:吧|啦|好吗|可以吗)?"
)
SHORT = re.compile(rf"(?:请你|你)?({OPTIONS})(?:[的型]?{KINDS}|型|一点儿?|点)(?:吧|啦|好吗)?")
UNKNOWN = re.compile(
    rf"(?:请|帮我)?(?:切换|换|设置|改|开启|进入)"
    rf"(?:{KINDS}(?:到|成|为)?[\u4e00-\u9fff]{{1,6}}|(?:到|成|为)?[\u4e00-\u9fff]{{1,8}}{KINDS})(?:吧|啦)?"
)


def phrase(text):
    return re.sub(r"[\s，,。.!！?？、～~…]", "", text).lower()


class Personalities:
    def __init__(self, path=None):
        self.path = path
        self._selected = DEFAULT

    @property
    def current(self):
        # 终端和正在运行的主板服务共享选择，每轮读取一次。
        if self.path is None:
            return self._selected
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(value, dict) and isinstance(value.get("style"), str) and value["style"] in STYLES:
                return value["style"]
        except (OSError, ValueError, RecursionError):
            pass
        return DEFAULT

    def select(self, name):
        name = ALIASES.get(name, name)
        if name not in STYLES:
            return f"还没有这种性格。可以选{CHOICES}。"
        if self.path is None:
            self._selected = name
        else:
            tmp = None
            try:
                self.path.parent.mkdir(exist_ok=True, parents=True)
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.path.parent,
                                                 delete=False) as out:
                    tmp = Path(out.name)
                    json.dump({"style": name}, out, ensure_ascii=False)
                tmp.replace(self.path)
            except OSError:
                if tmp is not None:
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
                return "性格设置保存失败，还是用原来的性格。"
        return STYLES[name].confirmation

    def respond(self, text, nickname="小羊", *, spoken=False):
        cmd = text.strip().split(maxsplit=1)
        if cmd and cmd[0] in ("/personality", "/style"):
            if len(cmd) == 2:
                return self.select(cmd[1])
            return self.status()
        words = phrase(text)
        for prefix in (phrase(nickname), "小羊", "咩咩"):
            if words.startswith(prefix):
                words = words[len(prefix):]
                break
        if words in ("重置性格", "重置人格"):
            return self.select(DEFAULT)
        if QUERY.fullmatch(words):
            return self.status()
        # 普通话听写可能将“毒舌”写成同音的“毒蛇”，只在完整口令内纠正。
        command = words.replace("毒蛇", "毒舌") if spoken else words
        match = SWITCH.fullmatch(command) or SHORT.fullmatch(command)
        if match:
            return self.select(match[1])
        if UNKNOWN.fullmatch(words):
            return f"还没有这种性格。可以选{CHOICES}。"
        return None

    def status(self):
        return f"我现在是{self.current}模式。可以选{CHOICES}，比如说“换成开朗模式”。"


def style_prompt(name, text):
    tone = STYLES[name].prompt
    if re.search(r"好累|太累|很累|累了|疲惫|难过|伤心|崩溃|难受|害怕|焦虑|别开玩笑|别吐槽|认真点", text):
        tone = "这一轮收起玩笑和夸张语气，先温柔、认真地回应对方的感受。"
    return (f"当前性格是{name}。{tone}以本轮性格为准，不模仿历史回复的语气。"
            "遇到疲惫、痛苦、严肃话题或对方不想开玩笑时，停止调侃，认真倾听。"
            "性格只影响表达，不改变事实、记忆和身份。不要声称已切换性格，不要描述动作。")


def quick_reply(text, identity, personality):
    style = STYLES[personality]
    words = phrase(text)
    name = phrase(identity.name)
    if words == name:
        return identity.greeting
    if words in {"你好", "你好呀", "你好啊", "嗨", "哈喽", "hello", "hi",
                 "你好" + name, name + "你好", "小羊你好", "你好小羊"}:
        return style.hello
    if words in {"你叫什么", "你叫什么名字", "你叫啥", "你是谁", "你的名字是什么"}:
        return style.introduce.format(name=identity.name)
    if words in {"在吗", "你在吗", "你在干嘛", "你在做什么", "陪我聊聊天", "聊聊天吧"}:
        return style.present
    if words in {"听得到吗", "能听到吗", "你能听到我说话吗", "听得见吗", "你听得见吗"}:
        return style.hearing
    if words in {"谢谢", "谢谢你", "谢谢啦", "谢谢小羊"}:
        return style.thanks
    return None
