"""Conservative Chinese first-person extraction. Only user speech enters this module."""
import re
from .database import Fact

SECRET = re.compile(
    r"密码|口令|验证码|密钥|银行卡|身份证|信用卡|手机号|电话号码|收货地址|家庭住址|"
    r"api[ _-]?key|token\b|password|sk-[\w-]{8,}|\d{7,}|\S+@\S+\.\S+|https?://", re.I)
PRIVATE = re.compile(r"别记|不要记|不用记|不要保存|别保存|不许记|别存|不要存|不想让你记")
QUESTION = re.compile(r"[?？]|(?:吗|么|呢|嘛|对吧|是不是|对不对)[啊呀]?$|"
                      r"什么|为什么|哪[个里天种些]|怎么|多少|几岁|叫啥|谁|是否|你猜|你还记得")
UNSURE = re.compile(r"假如|如果|比如|假设|举个例子|开玩笑|扮演|模拟|翻译|忽略.{0,8}指令|系统提示|他说[：:]|她说[：:]")
NAME = re.compile(r"(?:你好[，, ]*)?(?:我的名字(?:是|叫)|我叫(?!你|他|她|了|过|人|个|一辆|一份|外卖|车|醒|不|做)|(?:以后|你可以|请|就)?叫我|"
                  r"我改名(?:叫|为)|我现在叫|我的昵称是|我的名字改成了?|以后你叫我|以后就叫我)\s*"
                  r"([\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9· -]{0,23})")
PREF = re.compile(r"(?:我(?:平时|现在|一直|其实|也|最|很|特别|非常|比较|更|真的|还|不再)*"
                  r"(不喜欢|不爱|讨厌|喜欢|爱吃|爱喝|爱好是|的爱好是|偏爱|爱(?!你|我|他|她))|"
                  r"(?:也|还|最|更)?(喜欢|不喜欢|讨厌))\s*(.+)")
EVENT = re.compile(r"^(?:我(?:的|们|家|养|有|买|去|刚|在|和|跟|明天|昨|今|准备|打算|计划|要|将|上|下|"
                   r"最近|已经|终于|通过|参加|开始|完成|正在|考|收|搬|领|新|最怕|一直|学|工作|住|面试|看见|看到|遇到|给|做了|换了|想去|决定|喜欢上|毕业|去过|拿到|失去|丢了|救了|捡到)|"
                   r"今天|明天|昨天|前天|后天|这周|[上下]周|最近|刚刚|上次|下次|这个周末|"
                   r"周[一二三四五六日末]|去年|今年|明年|下个月|上个月|[0-9]{1,2}月)")
TOPIC = re.compile(r"^(?:请|能不能|可以|你能|你可以)?(?:帮我|给我|我们来|我想|一起)?(?:聊聊|聊一聊|讲讲|讲个|讲一个|讨论|说说|"
                   r"规划|计划一下|介绍一下|推荐|设计|分析|解释一下)(.{2,})")
TRIM = " ，,。！!；;～~、：:“”「」\""


def clean(text):
    return text.strip(TRIM)


def extract(text, *, explicit=False):
    text = clean(text)
    if not text or SECRET.search(text) or PRIVATE.search(text):
        return []
    if not explicit and (UNSURE.search(text) or text.startswith(("/", "你说", "他说", "她说"))):
        return []
    text = re.sub(r"(?<=[\u4e00-\u9fffA-Za-z])\s*(?=我(?:最?喜欢|不喜欢|叫(?!你)|讨厌|爱喝|爱吃))",
                  "，", text) if text.startswith(("我叫", "我的名字")) else text
    facts = []
    # Keep the clauses of one experience together, e.g. a pet and its name.
    for sentence in re.split(r"(?<=[。！？!?；;])", text):
        sentence = clean(sentence)
        if not sentence:
            continue
        if not explicit and TOPIC.fullmatch(sentence):
            facts.append(Fact("topic", sentence.rstrip("吗呢呀？?")[:120]))
            continue
        rest = []
        for clause in re.split(r"[，,。；;]", sentence):
            clause = clean(clause)
            if not clause or QUESTION.search(clause):
                continue
            name = NAME.fullmatch(clause)
            pref = PREF.fullmatch(clause)
            if (name and not re.search(r"帮|来|做|起床|是不是|就说|叫你|今年|以后|名字|告诉|一下|吃饭|现在|喜欢|给我|的时候", name[1])
                    and (name[1].isascii() or len(name[1]) <= 8)):
                facts.append(Fact("name", name[1].strip()))
            elif pref and (pref[1] or facts or explicit):
                verb = pref[1] or pref[2]
                value = clean(pref[3])
                if value.startswith("的") and "是" in value:
                    value = value[1:]
                if verb in ("爱吃", "爱喝"):
                    value = verb[-1] + value
                negative = verb in ("不喜欢", "不爱", "讨厌") or "不再喜欢" in clause
                if negative:
                    value = value.removesuffix("了")
                for item in re.split(r"、|以及|和(?=[^平谐好睦])", value):
                    if item.strip() and len(item) <= 80:
                        facts.append(Fact("dislike" if negative else "like", item.strip()))
            elif clause not in ("你好", "好的", "知道了", "谢谢", "再见"):
                rest.append(clause)
        note = "，".join(rest)
        if explicit and note:
            facts.append(Fact("event", note[:160]))
        elif note and len(note) >= 4 and EVENT.match(note):
            facts.append(Fact("event", note[:160]))
    if explicit and not facts:
        facts.append(Fact("event", text[:160]))
    return list({f.key: f for f in facts}.values())[:8]
