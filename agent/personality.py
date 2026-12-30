"""机器人的昵称和被单独叫到时的回应，与聊天历史分开保存。"""

import json
import re
from pathlib import Path

from agent.styles import DEFAULT, STYLES, Personalities

SETTINGS = Path(__file__).resolve().parents[1] / ".local" / "identity.json"
NAME = r"[\u4e00-\u9fffA-Za-z0-9]{1,16}"
# 只接受完整的“叫你 X 就说 Y”约定，避免将“以后叫我 X”当作改名。
RULE = re.compile(
    r"(?:你好[，,！!。\s]*)?(?:以后|从现在起)?\s*我?(?:叫|喊)你\s*"
    rf"[「“\"]?({NAME}?)[」”\"]?\s*(?:的时候|时)?[，,\s]*"
    r"你?就(?:只)?(?:说|回复|回答|回)\s*[：:]?\s*(.{1,64})"
)
COMMAND = re.compile(rf"/name\s+({NAME})(?:\s+(.{{1,64}}))?")


class Identity:
    def __init__(self, path=None):
        self.path = path
        self.styles = Personalities(path.with_name("personality.json") if path is not None else None)
        self.name = "小羊"
        self.greeting = "我在呀！"
        if path is not None and path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            self._set(data["name"], data["greeting"])

    def _set(self, name, greeting):
        if not re.fullmatch(NAME, name) or not isinstance(greeting, str):
            raise ValueError("昵称或回应格式无效")
        if not greeting.strip() or len(greeting) > 64 or not greeting.isprintable():
            raise ValueError("昵称或回应格式无效")
        self.name, self.greeting = name, greeting

    def style_command(self, text, memory, *, spoken=False):
        response = self.styles.respond(text, self.name, spoken=spoken)
        if response is not None and memory:
            memory.reset()
        return response

    def respond(self, text):
        text = text.strip()
        match = COMMAND.fullmatch(text) or RULE.fullmatch(text.rstrip("。"))
        if match:
            name, greeting = match.groups()
            greeting = (greeting or self.greeting).strip().strip('「」“”"').strip()
            previous = self.name, self.greeting
            try:
                self._set(name, greeting)
                if self.path is not None:
                    self.path.parent.mkdir(parents=True, exist_ok=True)
                    data = json.dumps({"name": name, "greeting": greeting}, ensure_ascii=False)
                    tmp = self.path.with_suffix(".tmp")
                    tmp.write_text(data + "\n", encoding="utf-8")
                    tmp.replace(self.path)
            except ValueError:
                return "请给我一个简短的文字回应。"
            except OSError:
                self.name, self.greeting = previous
                return "本地设置保存失败，昵称和回应没有改变。"
            return f"好呀，我叫{name}！单独叫我「{name}」，我就回「{greeting}」。"
        if text == "/name" or text.startswith("/name "):
            return "用法：/name 昵称 回应，例如 /name 咩咩 hi"
        phrase = text.rstrip("，,。.!！?？～~").strip()
        if phrase == self.name:
            return self.greeting
        if phrase in ("你叫什么", "你叫什么名字", "你的名字是什么", "你叫啥", "你叫啥名字"):
            style = self.styles.current
            if style != DEFAULT:
                return STYLES[style].introduce.format(name=self.name)
            return f"我叫{self.name}。"
        return None
