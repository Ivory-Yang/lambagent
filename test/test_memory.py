"""Memory behavior with isolated SQLite databases, fake speech and no cloud calls."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import main
import server
import test_link
from agent.openai_chat import OpenAIChat
from agent.remote import RemoteChat
from gateway import valid_request
from memory.manager import Memory
from voice import board

KEY = "sk-" + "z"*32


class MemoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "private" / "memory.sqlite3"
        self.chat = self.session()

    def session(self):
        model = OpenAIChat(api_key=KEY)
        model.memory = Memory(self.path)
        model._request = Mock(return_value={"choices": [{"message": {"content": "听起来不错！"}}]})
        return model

    def test_restart_in_new_python_process(self):
        code = """
import main,sys
from pathlib import Path
from agent.openai_chat import OpenAIChat
main.SETTINGS=Path(sys.argv[1]).with_name("identity.json")
client=OpenAIChat(api_key="sk-"+"a"*30)
client._request=lambda payload: {"choices":[{"message":{"content":"知道啦"}}]}
main.chat(client)
"""
        def run(*texts):
            return subprocess.run([sys.executable, "-B", "-c", code, str(self.path)],
                                  input="\n".join((*texts, "/exit"))+"\n", text=True,
                                  capture_output=True, check=True, cwd=Path(main.__file__).parent).stdout
        run("/name 咩咩 hi", "我叫小雨，我最喜欢抹茶。", "明天我要上台分享，最担心忘词。")
        output = run("/clear", "我叫什么名字？", "你叫什么名字？", "我喜欢什么？", "上次聊了什么？")
        for part in ("你叫小雨", "我叫咩咩", "抹茶", "上台分享"):
            self.assertIn(part, output)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        run("忘记我的名字", "忘掉抹茶")
        self.assertNotIn("小雨", run("我叫什么名字？", "/memories"))
        self.assertNotIn("抹茶", run("我喜欢什么？"))

    def test_local_management_no_api(self):
        with patch("main.SETTINGS", self.path.with_name("identity.json")), \
                patch("builtins.input", side_effect=["/remember 我的名字是阿秋", "/exit"]), \
                patch("main.developer_key") as key, patch("builtins.print"):
            main.manage_memory()
        key.assert_not_called()
        self.assertIn("阿秋", self.chat("我叫什么？"))

    def test_topic_and_ordered_date_lookup(self):
        self.chat("给我讲讲长颈鹿的故事")
        fresh = self.session()
        self.assertIn("长颈鹿", fresh("今天我们聊了些什么？"))
        self.assertNotIn("长颈鹿", fresh("昨天聊了什么？"))
        self.assertNotIn("听起来不错", fresh("/memories"))

    def test_identity_and_corrections(self):
        chat = self.chat
        chat("以后我叫你咩咩，你就说hi")
        chat("我叫小云。")
        chat("我现在叫安安。")
        chat("我喜欢喝咖啡")
        chat("我不喜欢咖啡了。")
        chat("我喜欢唱歌、跳舞。")
        chat("我喜欢唱歌")
        self.assertEqual(chat("咩咩"), "hi")
        self.assertIn("安安", chat("你还记得我叫什么名字吗？"))
        self.assertNotIn("咖啡", chat("我喜欢什么？"))
        self.assertIn("咖啡", chat("我不喜欢什么？"))
        self.assertEqual(chat("查看记忆").count("唱歌"), 1)
        self.assertNotIn("小云", chat("/memories"))
        chat._request.assert_not_called()
        self.assertFalse(chat._history)

    def test_no_question_speculation_or_assistant_writes(self):
        self.chat("我叫了一辆车")
        self.chat("如果我叫小鱼，我喜欢猫，你会怎样？")
        self.chat("我喜欢跑步吗？")
        self.chat("我叫你猜猜看。")
        self.chat("她说，我叫小丽。")
        self.chat("我叫张三，请不要记住。")
        self.assertNotIn("小丽", self.chat("我叫什么？"))
        self.assertIn("没有找到", self.chat("/memories"))

    def test_selects_relevant_notes_on_first_turn(self):
        self.chat("我养了一只猫，叫奶茶。")
        self.chat("今天跟妈妈去看了熊猫以外的动物。")
        self.chat("上周我去参加演讲比赛。")
        fresh = self.session()
        fresh("还记得我养的猫叫什么吗？")
        items = fresh._request.call_args.args[0]["messages"]
        self.assertNotIn("没有任何关于用户的记忆", items[0]["content"])
        self.assertEqual(items[1]["role"], "user")
        self.assertIn("奶茶", items[1]["content"])
        self.assertNotIn("演讲比赛", str(items))
        self.assertTrue(items[-1]["content"].endswith("吗？"))
        fresh.clear()
        fresh("给我讲一个月亮的故事。")
        self.assertNotIn("奶茶", str(fresh._request.call_args))
        self.assertEqual(len(fresh._request.call_args.args[0]["messages"]), 2)

    def test_relative_event_date_is_not_record_date(self):
        self.chat("我昨天去了迪士尼。")
        self.chat("今天我在河边散步。")
        fresh = self.session()
        fresh("你还记得昨天去哪里了吗？")
        self.assertIn("迪士尼", str(fresh._request.call_args))
        self.assertNotIn("河边", str(fresh._request.call_args))

    def test_suggestion_and_cross_client_deletion(self):
        self.chat("我喜欢酸奶")
        self.chat("今天喝什么好？")
        self.assertIn("酸奶", str(self.chat._request.call_args))
        other = self.session()
        self.assertIn("删除", other("忘记酸奶"))
        self.chat("你还有推荐吗？")
        self.assertNotIn("酸奶", str(self.chat._request.call_args))
        self.assertNotIn("今天喝什么", str(self.chat._request.call_args))
        self.assertNotIn("酸奶", self.session()("查看记忆"))

    def test_private_and_secret_stay_local(self):
        for text in ("我的密码是六个八", "/remember 我的手机号是12345678901", "我叫小明，别记住这句话"):
            self.chat(text)
        self.chat._request.assert_not_called()
        self.assertFalse(self.chat._history)
        self.assertIn("没有找到", self.chat("/memories"))

    def test_confirmation_timeout_and_page(self):
        for i in range(12):
            self.chat(f"/remember 今天学习了第{i}课")
        self.assertIn("下一页", self.chat("/memories"))
        self.assertIn("第0课", self.chat("下一页"))
        self.chat("/forget all")
        with patch("memory.manager.time.monotonic", return_value=time.monotonic()+61):
            self.assertIn("没有待确认", self.chat("确认删除"))
        self.assertIn("确认", self.chat("/forget all"))
        self.assertIn("取消", self.chat("取消"))
        self.assertIn("确认", self.chat("/forget all"))
        self.assertIn("12条", self.chat("/forget confirm"))
        self.assertIn("没有找到", self.session()("/memories"))

    def test_io_failure_does_not_send_private_commands(self):
        self.path.parent.write_text("unavailable")
        self.assertIn("无法读写", self.chat("/remember 我叫小雨"))
        self.chat._request.assert_not_called()

    @patch("agent.remote.HTTPSConnection")
    def test_remote_only_receives_selected_records(self, connection):
        remote = RemoteChat("https://example.org", "a"*40)
        remote.memory = Memory(self.path)
        remote("我叫小白")
        remote("我喜欢喝柠檬茶")
        connection.assert_not_called()
        conn = connection.return_value
        conn.getresponse.return_value.status = 200
        conn.getresponse.return_value.read.return_value = b'{"reply":"ok"}'
        remote("下午喝什么？")
        payload = json.loads(conn.request.call_args.args[2])
        self.assertIn("柠檬茶", str(payload["memories"]))
        self.assertNotIn("小白", str(payload))
        self.assertTrue(valid_request(payload))
        for bad in (["x"]*6, ["x"*201], [1], "invalid"):
            self.assertFalse(valid_request(dict(payload, memories=bad)))


class BoardMemory(test_link.LocalGateway, unittest.TestCase):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "memory.sqlite3"
        self.gateway.voice = True
        self.gateway.memory = Memory(self.path)
        self.gateway.voice_generate = Mock(return_value="收到。")

    def say(self, text):
        self.gateway.last = time.monotonic()-2
        with patch.object(board, "transcribe", return_value=text), \
                patch.object(board, "synthesize", return_value=bytes(320)) as speak:
            result = self.call(bytes(320), path="/v1/voice", mime=board.MIME)
        self.assertEqual(result[0], 200)
        return speak.call_args.args[0]

    def test_voice_and_text_share_memory(self):
        self.assertIn("小溪", self.say("我叫小溪。"))
        self.assertIn("小溪", Memory(self.path).prepare("我叫什么？", []).reply)
        self.gateway.memory = Memory(self.path)
        self.assertIn("小溪", self.say("你记得我的名字吗？"))
        self.assertIn("确认删除", self.say("忘记我的名字。"))
        self.assertIn("删除", self.say("确认删除。"))
        self.assertNotIn("小溪", self.say("我叫什么？"))
        self.gateway.voice_generate.assert_not_called()
        self.assertFalse(self.gateway.history)

    def test_event_recall_after_restart(self):
        self.say("明天我要上台做分享，最怕忘词。")
        self.gateway.history.clear()
        self.gateway.memory = Memory(self.path)
        self.say("我讲完啦！")
        self.assertIn("上台做分享", str(self.gateway.voice_generate.call_args.kwargs["memories"]))

    def test_pending_voice_delete_cannot_cross_wake(self):
        self.say("我叫小溪")
        self.say("清空记忆")
        self.assertEqual(self.call(path="/v1/voice")[0], 204)
        self.assertIn("没有待确认", self.say("确认删除"))
        self.assertIn("小溪", self.say("我叫什么名字？"))
