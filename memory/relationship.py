"""Shared relationship settings. Store a counter, never a second conversation log."""
from dataclasses import dataclass
from datetime import date
import re

from agent.styles import STAGES, phrase
from .database import Fact


@dataclass(frozen=True)
class Relationship:
    turns: int = 0
    banter: str = "auto"
    initiative: bool = True
    address: str = ""

    @property
    def stage(self):
        return max(0, min(4, (self.turns - 1) // 20))

    def profile(self):
        # No user-supplied text in system instructions, even via the remote gateway.
        return dict(stage=self.stage, banter=self.banter, initiative=self.initiative)


def read(db, records, personality, topics=()):
    turns, banter, quiet_day, initiative = db.db.execute(
        "SELECT turns, banter, quiet_day, initiative FROM relationship WHERE id=1").fetchone()
    address = ""
    if quiet_day == date.today().isoformat():
        banter = "off"
    for item in records:
        if item.kind == "address" and item.value.startswith(personality + " "):
            address = item.value.split(" ", 1)[1]
        if item.kind == "boundary" and any(phrase(item.value) in phrase(t) for t in topics):
            banter = "off"
    return Relationship(turns, banter, bool(initiative), address)


ADDRESS = re.compile(r"(?:(温柔|开朗|害羞|毒舌)(?:型|模式|性格)?(?:下|时)?|这个性格|这个模式)(?:请|以后)?(?:叫我|称呼我)(.{1,40})")
BOUNDARY = re.compile(r"(?:(?:以后|请|今后)?(?:别|不要|不许|禁止)|我不喜欢你)再?拿(?:我的?)?(.{1,28}?)开玩笑(?:了)?")
OFF = {"别开玩笑了", "别开玩笑", "不要开玩笑", "不要再开玩笑了", "今天别开玩笑", "今天别怼我",
       "别怼我", "认真回答", "认真点", "别吐槽了", "我不喜欢这个玩笑", "这个玩笑不好笑", "不要开玩笑了"}


def control(db, records, personality, text, spoken):
    # Preserve capitalization in a chosen name. Homophones only affect complete spoken commands.
    raw = re.sub(r"[\s，,。.!！?？、～~…]", "", text)
    if raw.startswith(("小羊", "咩咩")):
        raw = raw[2:]
    words = raw.lower()
    if spoken:
        words = words.replace("毒蛇", "毒舌")
    if words in {"你怎么称呼我", "你会叫我什么", "你叫我什么", "我的专属称呼是什么"}:
        alias = read(db, records, personality).address
        return f"{personality}模式下，我叫你{alias}。" if alias else "还没定呢，你可以说这个性格叫我小雨。"
    if words in {"查看熟悉度", "我们有多熟", "我们有多熟了", "熟悉度", "查看关系", "查看相处设置", "/bond"}:
        rel = read(db, records, personality)
        tone = {"off":"暂停玩笑", "auto":"自动调节", "strong":"加强吐槽", "light":"轻度吐槽"}[rel.banter]
        address = f"我会叫你{rel.address}" if rel.address else "还没有专属称呼"
        return (f"熟悉度{rel.turns}分，{STAGES[rel.stage]}。{personality}模式，"
                f"{address}。{tone}，主动找话题已{'开启' if rel.initiative else '关闭'}。")
    if words in {"重置熟悉度", "/bondreset"}:
        db.db.execute("UPDATE relationship SET turns=0 WHERE id=1")
        return "熟悉度已重置，之前的记忆仍保留。"
    if words in {"开启主动聊天", "你可以主动找话题", "关闭主动聊天", "不要主动找话题"}:
        enabled = words in {"开启主动聊天", "你可以主动找话题"}
        db.db.execute("UPDATE relationship SET initiative=? WHERE id=1", (enabled,))
        return "聊天时我会主动找话题。" if enabled else "好，我会等你来选话题。"
    match = ADDRESS.fullmatch(words)
    if match or text.startswith("/address "):
        mode = (match[1] if match else None) or personality
        alias = raw[match.start(2):] if match else text.split(maxsplit=1)[-1]
        if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{1,12}", alias):
            return "称呼请用一到十二个汉字、字母或数字。"
        db.save([Fact("address", mode + " " + alias)])
        return f"好，{mode}模式下我就叫你{alias}。"
    if words in {"恢复默认称呼", "取消专属称呼", "/addressreset"}:
        db.remove([r.id for r in records if r.kind == "address" and r.value.startswith(personality + " ")])
        return f"{personality}模式已恢复默认称呼。"
    boundary = BOUNDARY.fullmatch(words)
    if boundary:
        db.save([Fact("boundary", boundary[1])])
        return "记住了，以后聊到这件事，我会认真说。"
    if words in OFF:
        if words.startswith("今天"):
            db.db.execute("UPDATE relationship SET quiet_day=? WHERE id=1", (date.today().isoformat(),))
            return "好，今天不逗你了。"
        db.db.execute("UPDATE relationship SET banter='off' WHERE id=1")
        return "好，我会认真说。想恢复时说“可以开玩笑了”。"
    if words in {"恢复正常毒舌模式", "恢复正常毒舌", "恢复正常语气", "可以开玩笑了", "恢复玩笑"}:
        db.db.execute("UPDATE relationship SET banter='auto', quiet_day='' WHERE id=1")
        return "好，恢复平时的语气，之前说过的玩笑禁区仍然算数。"
    if words in {"再毒舌一点", "你可以再毒舌一点", "毒舌加重", "少毒舌一点", "轻点吐槽", "少怼我一点"}:
        stronger = words in {"再毒舌一点", "你可以再毒舌一点", "毒舌加重"}
        db.db.execute("UPDATE relationship SET banter=?, quiet_day='' WHERE id=1",
                      ("strong" if stronger else "light",))
        return "毒舌模式下我会多吐槽一点。" if stronger else "毒舌模式下我会收敛一点。"
    return None
