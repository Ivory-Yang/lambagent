"""One shared store, with per-conversation paging and deletion confirmation."""
import re
import sqlite3
import time
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Optional

from .database import Store
from . import relationship
from agent.styles import DEFAULT, HOME, memory_reply, mood
from .extract import SECRET, PRIVATE, QUESTION, clean, extract


@dataclass(frozen=True)
class Turn:
    reply: Optional[str] = None
    memories: tuple = ()
    keep: bool = False
    social: Optional[relationship.Relationship] = None
    kind: str = ""

    def history_reply(self, answer):
        # A locally added nickname need not go to the model on the next turn.
        if self.social and self.social.address:
            return answer.removeprefix(self.social.address + "，")
        return answer


NAME_QUERY = re.compile(r"(?:你(?:还)?(?:知道|记得|记不记得))?(?:我叫什么(?:名字|名)?|我叫啥(?:名字)?|"
                        r"我的名字(?:是什么|叫(?:什么|啥))?|我是谁|我叫什么来着)(?:吗|呀|啊|呢|嘛)?")
PREF_QUERY = re.compile(r"(?:你(?:还)?(?:知道|记得|记不记得))?我(?:最|平时|有|的)?"
                        r"(不喜欢|喜欢|讨厌|爱好|喜好|偏好|爱吃|爱喝)(吃|喝|做)?(?:什么|有哪些|啥|是什么)?(?:吗|呀|啊|呢)?")
PAST = re.compile(r"(?:你(?:还)?记得)?(?:我(?:们)?|咱们|我们俩)?(?:上次|以前|之前|昨天|前天|最近|今天)?"
                  r"(?:我们|我|咱们)?(?:跟你|和你|对你|跟我|和我)?(?:都)?(?:聊|说|谈|提到)(?:了|过|过了)?"
                  r"(?:些|了些)?(?:什么|啥)(?:事|事情|内容|话题)?(?:吗|呀|啊|呢)?")
LIST = {"查看记忆", "看看记忆", "我的记忆", "你记得什么", "你记得我什么", "你还记得什么",
        "你记住了什么", "你记住了哪些事", "你都记住了什么", "你记得关于我的什么", "你对我有哪些记忆",
        "你还记得我哪些事", "你还记得我的哪些事", "你还记得我什么", "你记住了什么关于我的事"}
ALL = {"清空记忆", "清空长期记忆", "删除所有记忆", "清空所有记忆", "清除所有记忆", "忘掉所有记忆", "忘记所有记忆",
       "忘记全部", "忘掉全部", "忘掉所有事情", "忘记我的所有信息", "忘掉关于我的一切", "/forget all"}
CONFIRM = {"确认清空记忆", "确认删除", "确认忘记", "/forget confirm"}
GROUPS = {"名字": ("name",), "姓名": ("name",), "喜好": ("like", "dislike"),
          "爱好": ("like", "dislike"), "偏好": ("like", "dislike"),
          "经历": ("event",), "聊天记录": ("event", "topic")}
HELP = "说“记住”加内容，或输入 /memories 查看、/forget 编号 删除。"
FOLLOW = re.compile(r"它|那件事|后来呢|接着|继续|我讲完|结束了|成功了|怎么样了|考完了|我做到了|我通过了")
FILLER = re.compile(r"你(?:还)?记得|我(?:的|们|家|在|有|养了?)|[昨今明前后]天|上次|之前|最近|"
                    r"什么|怎么|有没有|提到|说过|聊过|一只|一个|那只|那个|名字|告诉|叫做")
DAYS = {"前天": -2, "昨天": -1, "今天": 0, "明天": 1, "后天": 2}
RECALL_TIME = re.compile(r"记得|还记得|哪[里儿]|什么|谁|怎么|哪天|你知道|过得如何")
SUGGEST = re.compile(r"推荐|建议|适合我|选什么|吃什么|喝什么|点什么|玩什么|送我|按我的喜好")


def grams(text):
    parts = re.findall(r"[\u4e00-\u9fff]+|[a-z0-9]+", text.casefold())
    return {part[i:i+2] for part in parts for i in range(len(part)-1)}


def select(records, text):
    """Return only a few dated, user-sourced notes. Never include the full ledger."""
    query = FILLER.sub(" ", text)
    words = grams(query)
    scored = []
    recent = []
    when = next((date.today()+timedelta(days=n) for word, n in DAYS.items()
                 if word in text and RECALL_TIME.search(text)), None)
    for record in records:
        if record.kind in ("address", "boundary"):
            continue
        value = record.value
        match = len(words & grams(FILLER.sub(" ", value)))
        if record.kind == "name":
            match = 2 if re.search("称呼|我的名字|我叫什么|我是谁|自我介绍|署名|怎么叫我", text) else 0
        elif record.kind in ("like", "dislike"):
            if SUGGEST.search(text) or re.search("喜欢|爱好|喜好|讨厌", text):
                match += 2
        else:
            if any(k in query and k in value for k in "猫狗鱼鸟兔羊花树"):
                match += 2
            if when and record.kind == "event":
                offset = next((n for day, n in DAYS.items() if day in value), 0)
                if (when - timedelta(days=offset)).isoformat() == record.day:
                    match += 1
            if FOLLOW.search(text):
                recent.append(record)
        if value in text and len(value) >= 2:
            match += 4
        if match:
            scored.append((match, record))
    if not scored and recent:
        scored = [(1, r) for r in recent[:2]]
    scored.sort(key=lambda item: -item[0])
    return tuple(f"{r.day} {r.label}" for _, r in scored[:5])


class Memory:
    def __init__(self, path):
        self.store = Store(path)
        self.revision = None
        self.reset()

    def reset(self):
        self.pending = None
        self.page = []

    def advance(self):
        # A failed reply, private input or management command must not earn a turn.
        try:
            with self.store.transaction() as db:
                db.db.execute("UPDATE relationship SET turns=MIN(100,turns+1) WHERE id=1")
        except (OSError, sqlite3.Error):
            # Do not retry a model request merely because a counter could not be saved.
            return False
        return True

    def prepare(self, text, history, *, spoken=False, personality=DEFAULT):
        try:
            with self.store.transaction() as db:
                if self.revision is not None and self.revision != db.revision:
                    self.reset()
                    history.clear()
                before = db.revision
                turn = self._process(db, text.strip(), spoken, personality)
                if turn.keep or turn.kind:
                    topics = (text, *turn.memories, *(question for question, _ in history))
                    social = relationship.read(db, db.records(), personality, topics)
                    turn = replace(turn, social=social)
                    if turn.kind:
                        tone = personality if mood(text, history, social.profile()) == "normal" else "温柔"
                        turn = replace(turn, reply=memory_reply(tone, turn.kind, turn.reply))
                if db.revision != before:
                    self.reset()
                    history.clear()
                revision = db.revision
            self.revision = revision
            return turn
        except (OSError, sqlite3.Error, UnicodeError):
            self.reset()
            return Turn("本机记忆库暂时无法读写。这句话没有发送，请检查文件权限或磁盘空间。")

    def _show(self, entries, spoken):
        rows = []
        limit = 110 if spoken else 850
        while entries and len(rows) < (3 if spoken else 10):
            r = entries[0]
            prefix = f"第{r.id}条" if spoken else f"#{r.id} {r.day} "
            row = prefix + r.label
            if rows and sum(map(len, rows)) + len(row) + len(rows) > limit:
                break
            rows.append(row if len(row) <= limit else row[:limit-1]+"…")
            entries.pop(0)
        self.page = [r.id for r in entries]
        return Turn(("。" if spoken else "\n").join(rows) + ("。说“下一页”继续。" if entries else ""))

    def _process(self, db, text, spoken, personality):
        phrase = clean(text).rstrip("？?").strip()
        q = re.sub(r"[，,。！!？?\s]", "", phrase)
        records = db.records()
        direct = self._manage(db, text, records, spoken)
        if direct is not None:
            return direct
        if PRIVATE.search(text):
            return Turn("好，这句话不会保存。")
        if SECRET.search(text):
            return Turn("这句话可能包含隐私信息，我没有保存或发送。")
        command = relationship.control(db, records, personality, text, spoken)
        if command is not None:
            return Turn(command)
        if NAME_QUERY.fullmatch(q):
            name = next((r.value for r in records if r.kind == "name"), None)
            return Turn(f"你叫{name}。", kind="recall") if name else Turn("我还不知道你的名字，你希望我怎么称呼你？")
        pref = PREF_QUERY.fullmatch(q)
        if pref or q in ("我有什么爱好", "我有什么喜好", "我有哪些喜好", "我有哪些爱好"):
            kind = "dislike" if pref and pref[1] in ("不喜欢", "讨厌") else "like"
            values = [r.value for r in records if r.kind == kind]
            if pref and (pref[2] in ("吃", "喝") or pref[1] in ("爱吃", "爱喝")):
                verb = pref[2] or pref[1][-1]
                values = [v for v in values if not v.startswith("喝" if verb == "吃" else "吃")]
            if not values:
                return Turn("我还没记下这方面的喜好。")
            values = [v.split("是", 1)[1] if re.match(r"^(颜色|水果|饮料|食物|电影|歌曲|运动)是.", v)
                      else v for v in values]
            intro = "你不喜欢" if kind == "dislike" else "你喜欢"
            return Turn(intro + "、".join(values[:5])[:100]+"。", kind="recall")
        if PAST.fullmatch(q):
            day = next((date.today()+timedelta(days=i) for t, i in DAYS.items() if t in q), None)
            items = [r for r in records if r.kind in ("event", "topic") and
                     (day is None or day.isoformat() == r.day)]
            if not items:
                return Turn("我还没记下那次聊的事情。")
            return Turn("你当时说过「" + "」「".join(r.value for r in items[:3])[:100]+"」。", kind="recall")
        explicit = re.fullmatch(r"(?:/remember\s+|(?:请|帮我|请帮我|你要|请你)?(?:记住|记下|记一下))(.*)", phrase)
        if text.startswith(("/forget", "/memories", "/remember")) and not explicit:
            return Turn(HELP)
        content = clean(explicit[1]) if explicit else text
        if not content:
            return Turn(HELP)
        if explicit and len(content) > 160:
            return Turn("这条记忆太长了，请分开说，每条最多160字。")
        facts = extract(content, explicit=bool(explicit))
        if facts:
            db.save(facts)
            if explicit or (all(f.kind in ("name", "like", "dislike") for f in facts)
                            and not QUESTION.search(text) and not re.search(r"帮我|给我|能不能|推荐|怎么样|聊聊|请你", text)):
                if len(facts) == 1 and facts[0].kind == "name":
                    return Turn(f"你叫{facts[0].value}。", kind="save")
                phrases = {"name": "你叫", "like": "你喜欢", "dislike": "你不喜欢"}
                notes = [phrases[f.kind] + f.value if f.kind in phrases else f"你说「{f.value}」" for f in facts]
                return Turn("，".join(notes)[:105]+"。", kind="save")
        changed = {f.key for f in facts}
        context = select([r for r in records if r.key not in changed], text)
        # Only follow up on explicit, recent plans. A plan is not a completed event.
        if q in HOME:
            context = ()
            if relationship.read(db, records, personality).initiative:
                for r in records:
                    if (r.kind == "event" and r.day in {date.today().isoformat(),
                            (date.today()-timedelta(days=1)).isoformat()}
                            and re.search(r"打算|计划|准备|明天我要|今天我要", r.value)
                            and not re.search(r"医院|生病|分手|去世|心理|病历|药|借钱|工资", r.value)):
                        context = (f"{r.day} {r.label}",)
                        break
        return Turn(memories=context, keep=True)

    def _manage(self, db, text, records, spoken):
        phrase = clean(text).rstrip("？?").strip()
        q = re.sub(r"[，,。！!？?\s]", "", phrase)
        pending, self.pending = self.pending, None
        page, self.page = self.page, []
        if phrase in CONFIRM or q in CONFIRM:
            if not pending or spoken != pending[2] or time.monotonic() > pending[0]:
                return Turn("当前没有待确认的删除。")
            ids = pending[1]
            if not ids.issubset({r.id for r in records}):
                return Turn("记忆已经变化，请重新选择。")
            db.remove(ids)
            return Turn(f"已删除{len(ids)}条记忆。")
        if pending and q in {"取消", "算了", "不删了"}:
            return Turn("已取消删除。")
        if q in {"下一页", "继续查看记忆"} or phrase == "/memories next":
            entries = [r for r in records if r.id in page]
            return self._show(entries, spoken) if entries else Turn("已经没有下一页了。")
        if phrase == "/memories" or q in LIST or phrase.startswith("/memories "):
            key = phrase[9:].strip() if phrase.startswith("/") else ""
            entries = [r for r in records if key.casefold() in r.label.casefold()]
            return self._show(entries, spoken) if entries else Turn("没有找到相关记忆。")
        forget = re.fullmatch(r"(?:/forget\s+|(?:请)?(?:忘掉|忘记|删除记忆|删除(?=第|关于|我的|\d)))(.+)", phrase)
        if phrase in ALL or q in ALL or forget:
            if phrase in ALL or q in ALL:
                entries = records
            else:
                key = clean(forget[1]).removeprefix("关于").removesuffix("的记忆")
                key = key.removeprefix("我的")
                digits = "〇一二三四五六七八九十"
                chinese = re.fullmatch(r"第?([一二三四五六七八九十])条(?:记忆)?", key)
                if chinese:
                    key = str(digits.index(chinese[1]))
                num = re.fullmatch(r"[#第]?(\d{1,10})(?:条(?:记忆)?)?", key)
                if num:
                    entries = [r for r in records if r.id == int(num[1])]
                elif key in GROUPS:
                    entries = [r for r in records if r.kind in GROUPS[key]]
                else:
                    key = re.sub(r"^我(?:不喜欢|喜欢|讨厌|叫)", "", key)
                    entries = [r for r in records if key and key.casefold() in r.value.casefold()]
            if not entries:
                return Turn("没找到对应的记忆。可以先说“查看记忆”。")
            if spoken or text.endswith(("?", "？")) or len(entries) > 1 or phrase in ALL or q in ALL:
                self.pending = time.monotonic()+60, {r.id for r in entries}, spoken
                target = entries[0].label[:35] if len(entries) == 1 else f"{len(entries)}条记忆"
                return Turn(f"要删除{target}吗？请在一分钟内说“确认删除”，或说“取消”。")
            db.remove([entries[0].id])
            return Turn("已删除这条记忆。")
        return None
