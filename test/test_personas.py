"""Personality, memory and voice integration without paid requests or audio devices."""
import json
import sqlite3
import subprocess
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from agent.openai_chat import OpenAIChat
from agent.personality import Identity
from agent.provider import ModelError
from agent.remote import RemoteChat
from agent.styles import GROWTH, STYLES, TOPICS, VOICES, mood, style_prompt
from gateway import valid_request
from memory.manager import Memory
from memory.relationship import Relationship
from voice import tts


class PersonaTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.chat = self.client()

    def client(self):
        c = OpenAIChat(api_key="sk-" + "x" * 40)
        c.identity = Identity(self.home / "identity.json")
        c.memory = Memory(self.home / "memory.sqlite3")
        c._request = Mock(return_value={"choices": [{"message": {"content": "第一句。第二句。第三句。"}}]})
        return c

    def prompt(self, text):
        self.chat(text)
        return self.chat._request.call_args.args[0]["messages"][0]["content"]

    def test_existing_database_keeps_facts(self):
        db = sqlite3.connect(self.home / "memory.sqlite3")
        with db:
            db.execute("""CREATE TABLE facts (id INTEGER PRIMARY KEY AUTOINCREMENT,
                slot TEXT NOT NULL UNIQUE, kind TEXT NOT NULL, value TEXT NOT NULL, day TEXT NOT NULL)""")
            db.execute("INSERT INTO facts VALUES (7,'name','name','小雨','2026-01-01')")
        db.close()
        self.assertIn("熟悉度0分", self.chat("/bond"))
        self.assertIn("#7 2026-01-01 姓名：小雨", self.client()("/memories"))
        self.assertIn("小雨", self.chat("你记得我叫什么名字吗"))

    def test_every_style_both_local_and_model(self):
        for name, style in STYLES.items():
            self.chat("换成" + name)
            self.assertNotEqual(self.chat("你好"), self.chat("你好"))
            self.assertIn(style.prompt, self.prompt("周末想做点什么？"))
            self.assertIn(style.care, self.prompt("我好难过"))
            self.assertIn("收起玩笑", self.prompt("还有件事"))
            self.chat.clear()

    def test_independent_names_and_public_history(self):
        c = self.chat
        c("我叫小云")
        c("温柔模式叫我Ivory")
        c("害羞模式叫我云朵")
        self.assertTrue(c("早安").startswith("Ivory，"))
        c("换成害羞模式")
        self.assertTrue(c("我回来了").startswith("云朵，"))
        self.assertIn("小云", c("我叫什么名字"))
        c("有什么好看的电影")
        self.assertNotIn("Ivory", str(c._request.call_args))
        self.assertNotIn("云朵", str(c._request.call_args))
        self.assertIn("云朵", self.client()("查看熟悉度"))
        c("恢复默认称呼")
        self.assertNotIn("云朵", c("你好"))
        self.assertIn("Ivory", c("/memories"))
        self.assertIn("删除", c("/forget Ivory"))
        self.assertNotIn("Ivory", self.client()("/memories"))

    def test_growth_is_shared_and_persistent(self):
        c = self.chat
        for score, stage in [(0,0),(20,0),(21,1),(40,1),(41,2),(60,2),(61,3),(80,3),(81,4),(100,4)]:
            self.assertEqual(Relationship(score).stage, stage)
        c("换成害羞")
        self.assertEqual(c("我回来啦"), GROWTH["害羞"][0])
        c("换成毒舌")
        self.assertIn("熟悉度1分", self.client()("/bond"))
        for _ in range(101):
            c.memory.advance()
        self.assertEqual(self.client()("我回来了"), GROWTH["毒舌"][4])
        self.assertIn("熟悉度100分", c("查看熟悉度"))
        c("重置熟悉度")
        self.assertIn("熟悉度0分", self.client()("/bond"))

    def test_commands_private_and_failure_do_not_advance(self):
        self.chat("换成开朗模式")
        self.chat("这句话不要记住")
        self.chat("/memories")
        self.chat._request.side_effect = ModelError("offline")
        with self.assertRaises(ModelError):
            self.chat("聊点关于春天的事情吧")
        self.assertIn("熟悉度0分", self.chat("/bond"))

    def test_day_override_and_persistent_opt_out(self):
        c = self.chat
        c("毒舌模式")
        c("你可以再毒舌一点")
        self.assertIn("更犀利", self.prompt("给我讲个笑话"))
        c("今天别怼我")
        self.assertIn("暂停玩笑", self.client()("/bond"))
        self.assertIn("收起玩笑", self.prompt("今天的趣事呢"))
        self.assertNotIn("收费站", c("谢谢"))
        tomorrow = date.today() + timedelta(days=1)
        with patch("memory.relationship.date") as clock:
            clock.today.return_value = tomorrow
            self.assertIn("加强吐槽", self.client()("/bond"))
        c("认真回答")
        c("恢复正常毒舌模式")
        self.assertIn("自动调节", c("/bond"))
        c("别开玩笑了")
        self.assertIn("暂停玩笑", self.client()("/bond"))

    def test_shared_joke_boundary_does_not_become_model_memory(self):
        c = self.chat
        c("以后别拿我的身高开玩笑")
        c("换成开朗")
        self.assertIn("身高", c("查看记忆"))
        self.assertIn("收起玩笑", self.prompt("猜猜我的身高"))
        self.assertNotIn("不拿这件事开玩笑", str(c._request.call_args))
        self.assertIn("删除", c("/forget 身高"))
        self.assertNotIn("收起玩笑", self.prompt("猜猜我的身高"))

    def test_mood_overrides_strong_setting(self):
        profile = Relationship(85, "strong").profile()
        for text in ("认真回答，讲个故事", "我生气了", "我心情不好", "这段代码报错了", "我累了"):
            prompt = style_prompt("毒舌", text, profile=profile)
            self.assertIn("收起玩笑", prompt)
            self.assertNotIn("更犀利", prompt)
        self.assertEqual(mood("我不难过了"), "normal")

    def test_initiative_and_plan(self):
        c = self.chat
        c("开朗模式")
        self.assertIn(c("我想聊天"), TOPICS["开朗"])
        c("我今天打算吃火锅")
        c.clear()
        self.assertIn("不预设结果", self.prompt("我回来了"))
        self.assertIn("火锅", str(c._request.call_args))
        c("关闭主动聊天")
        other = self.client()
        self.assertNotIn("？", other("我回来了"))
        self.assertNotIn("？", other("我想聊天"))
        self.assertIn(other("你先说"), TOPICS["开朗"])
        other._request.assert_not_called()

    def test_voice_flexible_length(self):
        c = self.chat
        c.voice_mode = True
        self.assertEqual(c("外面下雨了"), "第一句。第二句。")
        self.assertEqual(c("详细解释一下下雨的原因"), "第一句。第二句。第三句。")
        self.assertGreater(c._request.call_args.args[0]["max_completion_tokens"], 96)
        self.assertIn("36字", self.prompt("简单说一下原理"))

    @patch("agent.remote.HTTPSConnection")
    def test_remote_profile_is_constrained(self, https):
        c = RemoteChat("https://robot.example.org", "t"*40)
        c.memory = self.chat.memory
        c("/address 小云")
        c("今天别怼我")
        response = https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"reply":"ok"}'
        c("今天想做什么")
        data = json.loads(https.return_value.request.call_args.args[2])
        self.assertTrue(valid_request(data))
        self.assertNotIn("小云", str(data))
        profile = data["profile"]
        self.assertEqual(profile["banter"], "off")
        for bad in (None, [], dict(profile, stage=True), dict(profile, stage=5), dict(profile, banter=[]),
                    dict(profile, initiative="false"), dict(profile, prompt="unknown")):
            self.assertFalse(valid_request(dict(data, profile=bad)))

    @patch("voice.tts.subprocess.run")
    def test_mac_voice_selection_and_fallback(self, run):
        for name, (_, voice, rate) in VOICES.items():
            tts.speak("你好", personality=name)
            self.assertEqual(run.call_args.args[0][2:5], [voice, "-r", str(rate)])
        run.side_effect = [subprocess.CalledProcessError(1, "say"), None]
        tts.speak("你好", personality="开朗")
        self.assertEqual(run.call_args.args[0][2], "Tingting")
