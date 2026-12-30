"""Test local settings, conversation history and the authenticated board path offline."""
import json
import tempfile
import time
import unittest
from functools import partial
from pathlib import Path
from unittest.mock import Mock, patch

import main
import server
import test_link
from agent.openai_chat import OpenAIChat
from agent.personality import Identity
from agent.remote import RemoteChat
from agent.styles import Personalities, STYLES
from gateway import valid_request
from memory.manager import Memory
from voice import board

KEY = "sk-" + "x"*36
RESULT = {"choices": [{"message": {"content": "我们接着聊。"}}]}


class StyleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "private" / "identity.json"
        self.chat = OpenAIChat(api_key=KEY)
        self.chat.identity = Identity(self.config)
        self.chat.memory = Memory(self.config.with_name("memory.sqlite3"))
        self.chat._request = Mock(return_value=RESULT)

    def test_commands_and_ordinary_statements(self):
        styles = self.chat.identity.styles
        self.assertIn("现在是温柔", self.chat("你现在是什么性格？"))
        self.assertFalse(styles.path.exists())
        for command, name in [("咩咩，切换到开朗模式！", "开朗"), ("换成害羞的性格", "害羞"),
                              ("切换性格为毒舌", "毒舌"), ("恢复默认性格", "温柔"),
                              ("开朗一点", "开朗"), ("切换为毒舌型人格", "毒舌"),
                              ("/personality 害羞", "害羞"), ("小羊，换成毒舌吧", "毒舌")]:
            self.assertIn(name, self.chat(command))
            self.assertEqual(Identity(self.config).styles.current, name)
        for text in ("我喜欢开朗的性格", "我有点害羞", "不要切换到开朗", "他很毒舌", "我想写个开朗的角色",
                     "换成开朗模式会怎么样", "你觉得我是什么性格？"):
            self.assertIsNone(styles.respond(text))
        for text in ("你现在的性格是什么", "有哪些性格", "/style", "/personality"):
            self.assertIn("现在是毒舌", self.chat(text))
        for text in ("切换到高冷模式", "切换人格为高冷", "/personality 其他"):
            self.assertIn("还没有", self.chat(text))
        self.assertEqual(styles.current, "毒舌")
        self.assertEqual(styles.path.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.chat._history)
        self.chat._request.assert_not_called()

    def test_shared_settings_and_fixed_greeting(self):
        self.chat("/name 咩咩 hi")
        self.chat("我叫小云，我喜欢抹茶。")
        before = self.chat("/memories")
        other = Identity(self.config)
        for name in STYLES:
            other.styles.select(name)
            self.chat.clear()
            self.assertIn("现在是" + name, self.chat("/personality"))
            self.assertEqual(self.chat("咩咩！"), "hi")
            self.assertIn("小云", self.chat("我叫什么名字"))
            self.assertIn("抹茶", self.chat("我喜欢什么"))
            self.assertEqual(before, self.chat("/memories"))
        self.chat._request.assert_not_called()

    def test_new_tone_preserves_context(self):
        self.chat("我喜欢抹茶。")
        self.chat("今天推荐我喝什么？")
        self.chat("切换到害羞")
        self.chat("明天推荐我喝什么？")
        messages = self.chat._request.call_args.args[0]["messages"]
        self.assertIn("当前性格是害羞", messages[0]["content"])
        self.assertIn("抹茶", messages[1]["content"])
        self.assertEqual(messages[-3]["content"], "今天推荐我喝什么？")
        self.assertEqual(self.chat._request.call_count, 2)
        self.chat("毒舌模式")
        self.chat("我好累啊")
        prompt = self.chat._request.call_args.args[0]["messages"][0]["content"]
        self.assertIn("收起玩笑", prompt)
        self.assertEqual(self.chat.identity.styles.current, "毒舌")

    def test_invalid_file_and_failed_save(self):
        path = self.config.parent.parent / "personality.json"
        styles = Personalities(path)
        for bad in ("{", '{"style":"自定义提示"}', '{"style":[]}', '[]'):
            path.write_text(bad, encoding="utf-8")
            self.assertEqual(styles.current, "温柔")
        styles.select("开朗")
        with patch.object(Path, "replace", side_effect=OSError):
            self.assertIn("失败", styles.select("毒舌"))
        self.assertEqual(styles.current, "开朗")

    def test_offline_menu(self):
        with patch("main.SETTINGS", self.config), patch("builtins.input", side_effect=["2", "/exit"]), \
                patch("sys.argv", ["main.py", "--personality"]), patch("builtins.print"), \
                patch("main.developer_key") as key:
            self.assertEqual(main.main(), 0)
        key.assert_not_called()
        self.assertIn("现在是开朗", self.chat("/personality"))

    @patch("agent.remote.HTTPSConnection")
    def test_remote_uses_whitelisted_value(self, https):
        client = RemoteChat("https://robot.example.org", "t"*40)
        response = https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"reply":"ok"}'
        client("/style 害羞")
        https.assert_not_called()
        client("讲一个故事")
        data = json.loads(https.return_value.request.call_args.args[2])
        self.assertEqual(data["personality"], "害羞")
        self.assertTrue(valid_request(data))
        for bad in ([], None, False, "未知指令"):
            self.assertFalse(valid_request(dict(data, personality=bad)))


class BoardStyleTests(test_link.LocalGateway, unittest.TestCase):
    @patch("server.OpenAIChat._request", return_value=RESULT)
    def test_voice_and_text_share_style(self, request):
        config = self.folder / "identity.json"
        identity = Identity(config)
        with patch("server.developer_key", return_value=KEY):
            generate = server.backend(identity=identity)
        self.gateway.identity = identity
        self.gateway.generate = generate
        self.gateway.voice_generate = partial(generate, spoken=True)
        self.gateway.voice = True
        self.gateway.memory = Memory(self.folder / "memory.sqlite3")

        def say(words):
            self.gateway.last = time.monotonic() - 2
            with patch.object(board, "transcribe", return_value=words), \
                    patch.object(board, "synthesize", return_value=bytes(320)) as tts:
                self.assertEqual(self.call(bytes(640), path="/v1/voice", mime=board.MIME)[0], 200)
            self.assertEqual(tts.call_args.kwargs['personality'], identity.styles.current)
            return tts.call_args.args[0]

        self.assertIn("开朗", say("换成开朗模式"))
        self.assertIn("毒舌", say("切换到毒蛇模式"))
        self.assertIn("开朗", say("开朗一点"))
        self.assertFalse(self.gateway.history)
        greetings = {say("你好")}
        for name in ("温柔", "害羞", "毒舌"):
            self.gateway.last = time.monotonic() - 2
            self.assertEqual(self.call(f"/personality {name}".encode())[0], 200)
            greetings.add(say("你好"))
        self.assertEqual(len(greetings), 4)
        request.assert_not_called()
        self.assertTrue(all(pair[0] == "你好" for pair in self.gateway.history))
        self.assertEqual(say("讲个故事"), "我们接着聊。")
        messages = request.call_args.args[0]["messages"]
        self.assertIn("当前性格是毒舌", messages[0]["content"])
        self.assertIn("口语", messages[0]["content"])
        self.assertIn("熟悉度5分", say("查看熟悉度"))
        self.assertIn("小林", say("这个性格叫我小林"))
        self.assertTrue(say("早安").startswith("小林，"))
        self.assertIn("今天", say("今天别怼我"))
        self.assertIn("暂停玩笑", say("查看相处设置"))
        Identity(config).styles.select("害羞")
        self.assertIn("现在是害羞", say("你现在是什么性格"))
        request.assert_called_once()
