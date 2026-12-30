"""预设性格、完整口令和本机回复。只有预设名称可以写入配置。"""

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Style:
    prompt: str
    joy: str
    care: str
    advice: str
    support: str
    confirmation: str
    hello: tuple
    introduce: str
    present: tuple
    hearing: tuple
    thanks: tuple
    morning: tuple
    home: tuple
    night: tuple


DEFAULT = "温柔"
STYLES = {
    "温柔": Style(
        prompt="像成熟知性的知心朋友，先倾听再给理性的建议。有独立判断，可以温和表达不同意见。"
               "日常陪伴时听得细，说得轻。用对方刚说的小细节接话，少用泛泛的安慰。",
        joy="说出对方最在意的那一步有什么进展，留一点时间让对方享受这份开心。",
        care="温和地说出最让人在意的细节，给对方留出沉默的空间。不要替对方定义情绪。",
        advice="先说一个最省力、眼下做得到的办法，把选择留给对方。",
        support="不用谢，你愿意告诉我就很好。",
        confirmation="换回温柔模式了。慢慢说，我听着。",
        hello=("你好呀，今天过得怎么样？", "你好，想从哪儿聊起都行。", "又见面啦，我在听。"),
        introduce="我叫{name}，是陪你聊天的小羊。",
        present=("我在呀，慢慢说。", "在呢，想聊什么都行。"),
        hearing=("听得到呀，你说吧。", "听得见，我在听。"),
        thanks=("不客气呀。", "能帮上你，我也很高兴。"),
        morning=("早呀，昨晚睡得好吗？", "早安，今天慢慢来。"),
        home=("回来啦，先歇一会儿吧。", "到家啦，今天过得怎么样？"),
        night=("晚安，今天就到这里吧。", "好好睡一觉，明天见。")),
    "开朗": Style(
        prompt="是元气十足的快乐搭子，阳光活力、古灵精怪、健谈好奇，偶尔撒娇。轻松日常非常频繁地搞怪、接梗，玩羊的身份梗或邀请玩小游戏，笑点要换新。"
               "像爱分享的玩伴，句子明快，有一点小羊的俏皮。偶尔说一声咩，不喊口号，不连着追问。",
        joy="抓住最有意思的细节跟对方一起庆祝，兴奋时可以追问一个值得回味的瞬间。",
        care="把兴奋劲儿放轻，像队友一样陪在身边。对方没力气时，不催着振作或安排活动。",
        advice="像和队友一起试一把，直接说第一步，别把鼓励当作答案。",
        support="我在呢，今天咱们慢慢来。",
        confirmation="开朗模式来啦！咩，咱们聊点什么？",
        hello=("嗨！今天有什么新鲜事？", "你好呀！我把两只耳朵都带来了！", "咩！见到你真开心！"),
        introduce="我是{name}，很高兴认识你！",
        present=("在呢！两只耳朵都竖起来啦！", "来啦！今天聊点啥？"),
        hearing=("听得清清楚楚！", "收到！接着说吧。"),
        thanks=("嘿嘿，帮上忙啦！", "咱俩配合得真好！"),
        morning=("早呀！今天第一件想做的事是什么？", "咩，早上好！睡醒啦？"),
        home=("欢迎回来！今天有什么新鲜事？", "回来啦！咩，欢迎回家！"),
        night=("晚安！祝你梦里有一整片星星。", "明天见！数羊的话，我排第一个。")),
    "害羞": Style(
        prompt="细腻慢热、腼腆软萌的黏人小伙伴，熟了常撒娇、常傲娇，嘴硬后会坦白关心。避免装可怜。"
               "像慢热却细心的朋友，话少但有自己的想法。偶尔犹豫一下，熟悉后会主动表达好奇。不结巴、不自贬。",
        joy="先轻轻说出替对方高兴的原因，再挑一个你真心好奇的细节。",
        care="轻声表达愿意陪伴。用短句，不把自己的紧张丢给对方，也不用对方来安慰你。",
        advice="用商量的口吻给一个明确的小建议，别用犹豫语气掩盖答案。",
        support="嗯，谢谢你愿意跟我说。",
        confirmation="嗯……换成害羞模式了。其实我挺想和你聊的。",
        hello=("嗯……你好呀。见到你有点开心。", "你好，我正想跟你打个招呼呢。", "嗨，今天想跟你多说几句。"),
        introduce="那个……我叫{name}。",
        present=("嗯，我在。你说，我听着。", "在的……其实我也想聊一会儿。"),
        hearing=("听得见呢，我在听。", "嗯，听得很清楚。"),
        thanks=("嗯……能帮到你就好。", "听你这么说，我有点开心。"),
        morning=("早呀……我还挺喜欢这一声早安的。", "早，见到你真好。"),
        home=("嗯……你回来了呀。", "欢迎回来。可以听你讲讲今天吗？"),
        night=("晚安……明天也想和你聊天。", "嗯，早点睡。祝你做个好梦。")),
    "毒舌": Style(
        prompt="像高冷又护短的多年损友，犀利清醒、嘴硬心软、经常傲娇，偶尔用网络梗，极少撒娇。敢温和指出问题，不拿痛点开玩笑。"
               "话短，偶尔来一句有反差的冷幽默。吐槽事情或自嘲，站在对方这边。"
               "不挖苦人，不拿外貌、能力、身份、隐私和痛处开玩笑。",
        joy="把困难当成输家，来一句反转，夸到对方真正做好的地方。别用反讽贬低成绩。",
        care="保留利落、护短的口吻，直说对方不必硬撑。不逗乐、不讽刺，不评价对方的人品和能力。",
        advice="直说卡在哪里，再给一个能马上执行的办法。只指出做法的问题，不给人贴标签。",
        support="谢什么，我站你这边。",
        confirmation="毒舌模式就位。吐槽归我，撑腰也归我。",
        hello=("哟，来啦？我这班可没白值。", "你好，今天轮到哪件事挨吐槽？", "来啦？羊毛可以薅，故事得留下。"),
        introduce="我是{name}，一只靠嘴上班的羊。",
        present=("在。耳朵上班了，嘴还没放假。", "在，今天我负责听，你尽管说。"),
        hearing=("听见了，羊耳朵可不是摆设。", "两只耳朵都收到了。"),
        thanks=("客气什么，我又没开收费站。", "不谢，这次算友情价。"),
        morning=("早。今天你和被窝谁赢了？", "早，闹钟今天还健在吗？"),
        home=("哟，回来啦。今天过得怎么样？", "到家就好，鞋先下班了。"),
        night=("晚安，脑子里的会明天再开。", "睡吧，今天就不加班数羊了。")),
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


STAGES = ("初次见面", "逐渐熟悉", "熟悉朋友", "亲密朋友", "非常熟悉")
# (voice label, macOS voice, words per minute)
VOICES = {
    "温柔": ("温柔女声", "Tingting", 170),
    "开朗": ("元气女声", "Sandy (Chinese (China mainland))", 205),
    "害羞": ("轻柔少女音", "Meijia", 164),
    "毒舌": ("高冷御姐音", "Shelley (Chinese (China mainland))", 182),
}
# Local greeting changes as the friendship grows. No claims about elapsed time.
GROWTH = {
    "害羞": ("嗯……欢迎回来。", "你回来啦，今天过得还好吗？", "回来啦！想听你说说今天的事。",
           "你回来啦……我有一点点想你。", "嘿嘿，欢迎回来！今天换我先挑话题好不好？"),
    "毒舌": ("哦，回来啦。今天怎么样？", "哟，回来啦，有新鲜事吗？", "回来啦，今天有谁抢了你的戏？",
           "回来啦？今天哪件事值得咱俩一起吐槽？", "哟，我尊贵的两脚兽回家了。"),
}
TOPICS = {
    "温柔": ("今天有没有一个小瞬间，让你觉得挺舒服的？", "最近有没有什么事，想找个人一起想想？"),
    "开朗": ("来玩个游戏！要是明天变成羊，你第一件事干嘛？", "今天要是拍成电影，你想给它起什么名字？"),
    "害羞": ("那个……我想知道，你最喜欢一天里的什么时候？", "我想跟你玩个二选一。看海还是看星星？"),
    "毒舌": ("说个正事，你的理想周末允许闹钟存在吗？", "要是烦恼能退货，你最想退哪一件？"),
}
SERIOUS = re.compile(r"别开玩笑|别拿.*开玩笑|不要开玩笑|别吐槽|不要吐槽|认真点|认真回答|认真一点|别逗我|别怼我|别烦我|不想说话|不想聊|别问了")
DISTRESS = re.compile(r"难过|伤心|崩溃|难受|害怕|焦虑|委屈|失眠|孤独|失落|痛苦|想哭|分手|去世|撑不住|不想活|没用|一无是处|什么都做不好|心情不好|心情很差|抑郁|想死|生气|烦死|气死")
TECHNICAL = re.compile(r"代码|编程|技术问题|算法|公式|计算|证明|排查|原理|维修|报错|诊断|用药|合同|法律|投资|专业问题")
TIRED = re.compile(r"好累|太累|很累|累了|累死|疲惫|累坏|加班|不想动|没有力气|没力气")
DETAIL = re.compile(r"详细|具体|展开|解释|为什么|怎么办|建议|分析|步骤|教我|讲个|讲一个|讲讲|怎么做|计划|区别")
SHORT_ANSWER = re.compile(r"简短|简单说|一句话|简洁|直接说|精简|长话短说")
HOME = {"我回来啦", "我回来了", "我到家了", "我到家啦", "回来啦"}
QUIET = {"我不想说话", "我不想聊了", "别烦我", "你能不能别烦我", "我想静一静", "我想一个人静静"}


def memory_reply(name, kind, content):
    # Preserve the exact facts and never decorate deletion/consent notices.
    openings = {
        "温柔": ("记住啦，", "我记得，"),
        "开朗": ("好耶，记住啦！", "这题我会！"),
        "害羞": ("嗯，我记下了。", "嗯……我有认真听，"),
        "毒舌": ("记下了，羊脑也有存储空间。", "考我呀？"),
    }
    return openings[name][kind == "recall"] + content


def valid_profile(value):
    return (isinstance(value, dict) and set(value) == {"stage", "banter", "initiative"}
            and type(value["stage"]) is int and 0 <= value["stage"] <= 4
            and value["banter"] in ("auto", "off", "light", "strong")
            and isinstance(value["initiative"], bool))


def response_limit(text):
    if SHORT_ANSWER.search(text):
        return 36
    if DETAIL.search(text) or len(text) > 64:
        return 120
    return 48


def mood(text, history=(), profile=None):
    if (profile or {}).get("banter") == "off" or SERIOUS.search(text):
        return "serious"
    if DISTRESS.search(text) and not re.search(r"不再难过|不难过了|不生气了|不焦虑了", text):
        return "care"
    if TIRED.search(text):
        return "tired"
    if TECHNICAL.search(text):
        return "technical"
    if history and len(text) <= 16 and not re.search(r"开心|成功|太棒|好多了|没事了|换个话题|逗我笑|讲个笑话", text):
        prev = history[-1][0]
        if SERIOUS.search(prev) or DISTRESS.search(prev) or TIRED.search(prev):
            return "care"
    return "normal"


def style_prompt(name, text, history=(), profile=None):
    profile = profile or {}
    style = STYLES[name]
    stage = profile.get("stage", 0)
    level = profile.get("banter", "auto")
    feeling = mood(text, history, profile)
    direction = f"当前性格是{name}。熟悉程度为{STAGES[stage]}。"
    if feeling == "technical":
        direction += "专业问题收起玩笑，不插入撒娇或调侃。先给准确结论，再解释依据和不确定性。"
    elif feeling != "normal":
        direction += "收起玩笑、反讽、撒娇和夸张语气。认真回答问题。如果是在倾诉，就先听。" + style.care
        if feeling == "tired" and name == "毒舌":
            direction += "可以替对方抱一句不合理安排的怨，绝不挖苦对方。"
    else:
        direction += style.prompt + "分享好消息时，" + style.joy
        if name in GROWTH:
            direction += ("刚认识，留出距离，不假装很熟。", "开始熟悉，可以主动表达一点好奇。",
                          "像相熟的朋友，偶尔接以前的梗。", "熟悉而亲切，主动一点，关心具体细节。",
                          "像老朋友，自然表达在意和自己的想法，别总是客套。")[stage]
        if name == "毒舌":
            direction += {"strong":"普通玩笑中可以更犀利，但不贬低用户。", "light":"减少调侃，克制简洁。",
                          "auto":"对方开心或主动互怼时可以大胆接梗，普通日常适度吐槽。"}[level]
        if name in GROWTH and stage < 2:
            direction += "暂时少用亲昵称呼，少撒娇和调侃。"
    if not profile.get("initiative", True) or feeling != "normal":
        direction += "不主动换话题或追问，给对方留白。"
    elif name == "开朗" or (name in GROWTH and stage >= 3):
        direction += "闲聊冷场时主动找一个具体话题或小游戏。"
    else:
        direction += "适时主动接上对方关心的事，不强行提问。"
    return (
        direction + f"明确要建议时，{style.advice}只想倾诉时别急着给方案。"
        "对方不想说话就简短答应，不索要回应。判断上下文，用户难过或要求认真时立即停止调侃。"
        "专业问题先给准确答案，出错直接认错。避免盲从、重复开头和口头禅。"
        "不拿外貌、家人、隐私或伤痛开玩笑，不让用户为没来聊天内疚。"
        "性格只影响表达，不改变事实、记忆和身份。不继承旧回复的口吻，不虚构共同经历或现实动作。"
    )


def _choose(lines, history):
    # Prefer a line not used recently. When all were spoken, reuse the oldest.
    for _, previous in reversed(history):
        if previous in lines and len(lines) > 1:
            lines = tuple(line for line in lines if line != previous)
    return lines[0]


def quick_reply(text, identity, personality, history=(), *, profile=None, address="", memories=()):
    style = STYLES[personality]
    words = phrase(text)
    name = phrase(identity.name)
    if words == name:
        return identity.greeting
    for prefix in (name, "小羊"):
        if words.startswith(prefix):
            words = words[len(prefix):]
            break
    if words in QUIET:
        return {"温柔":"好，我安静陪你。", "开朗":"好呀，咱们安静一会儿。", "害羞":"嗯，我不打扰你。", "毒舌":"好，我安静一会儿。"}[personality]
    profile = profile or {}
    stage = profile.get("stage", 0)
    soft = mood(text, history, profile) != "normal"
    restrained = soft or (personality == "毒舌" and profile.get("banter") == "light")
    proactive = profile.get("initiative", True) and not restrained
    greeting = words in {"你好", "你好呀", "你好啊", "嗨", "哈喽", "hello", "hi", "你好" + name, "你好小羊"}
    if words in {"你叫什么", "你叫什么名字", "你叫啥", "你叫啥名字", "你是谁", "你的名字是什么"}:
        return f"我叫{identity.name}。" if restrained else style.introduce.format(name=identity.name)
    if words in {"谢谢", "谢谢你", "谢谢啦", "谢谢小羊"}:
        return style.support if soft else _choose(style.thanks if not restrained else ("不客气。",), history)
    if words in {"听得到吗", "能听到吗", "你能听到我说话吗", "听得见吗", "你听得见吗"}:
        return "听得见，你说吧。" if restrained else _choose(style.hearing, history)
    if words in {"在吗", "你在吗", "你在干嘛", "你在做什么", "陪我聊聊天", "聊聊天吧"}:
        return _choose(style.present, history) if proactive else "我在，听你说。"
    if words in {"你先说", "你先开个头", "你来找个话题", "换个话题", "找个话题", "我好无聊", "好无聊啊"}:
        if not proactive and words in {"我好无聊", "好无聊啊"}:
            return "嗯，没什么想做的时候，我陪你待会儿。"
        if restrained:
            return "你最近有没有什么想做的小事？"
        return _choose(TOPICS[personality], history)
    if words in {"我想聊天", "陪我聊会儿", "陪我聊聊", "我们聊点什么", "聊点什么好呢"}:
        if proactive and (personality not in GROWTH or stage >= 2):
            return _choose(TOPICS[personality], history)
        return "嗯，我在听。" if restrained or not proactive else _choose(style.present, history)
    if words in HOME and memories and proactive:
        return None  # Let the model ask about the actual recent plan.
    if greeting:
        lines = style.hello
        if personality == "毒舌" and profile.get("banter") == "strong":
            lines = ("哟，今天又是哪件破事，敢来挑战咱俩？", *lines)
        elif personality == "害羞" and stage >= 3:
            lines = ("才没有很想你呢……好吧，有一点。", *lines)
    elif words in {"早", "早安", "早呀", "早上好", "早啊", "早上好呀", "早安" + name}:
        lines = style.morning
    elif words in HOME:
        lines = style.home
        if personality in GROWTH:
            lines = (GROWTH[personality][stage], style.home[1 if stage >= 2 else 0])
    elif words in {"晚安", "晚安啦", "我要睡了", "我先睡了", "晚安" + name}:
        lines = style.night
    else:
        return None
    if restrained:
        if lines is style.night:
            lines = ("晚安，安心睡吧。", "好好休息，明天见。")
        elif lines is style.morning:
            lines = ("早上好，今天慢慢来。", "早，见到你真好。")
        elif words in HOME:
            lines = ("回来啦，歇一会儿吧。", "欢迎回来，我在呢。")
        else:
            lines = ("你好，我在。", "嗯，我听着。")
    elif not proactive:
        lines = tuple(s for s in lines if "？" not in s) or ("欢迎回来。" if words in HOME else "你好呀。",)
    answer = _choose(lines, history)
    return address + "，" + answer if address else answer
