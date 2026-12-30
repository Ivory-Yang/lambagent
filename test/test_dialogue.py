"""Multi-turn board speech with fake audio and a stubbed model."""
from functools import partial
import json
import time
import unittest
from unittest.mock import patch

import server
import test_link
from voice import board, dialogue


class ShortConversation(test_link.LocalGateway, unittest.TestCase):
    def setUp(self):
        super().setUp()
        with patch.object(server, "SETTINGS", None), \
                patch.object(server, "developer_key", return_value="sk-" + "x" * 40):
            generate = server.backend()
        self.gateway.generate = generate
        self.gateway.voice = True
        self.gateway.voice_generate = partial(generate, spoken=True)
        self.assertEqual(self.call(path="/v1/voice")[0], 204)

    def say(self, text, expected=200):
        self.gateway.last = time.monotonic() - 2
        with patch.object(board, "transcribe", return_value=text), \
                patch.object(board, "synthesize", return_value=b"\x01\x00"*160) as tts:
            status, pcm, mime = self.call(bytes(640), path="/v1/voice", mime=board.MIME, include_type=True)
        self.assertEqual(status, expected)
        if expected == 200:
            self.assertEqual(mime, board.MIME)
            self.assertTrue(pcm and len(pcm) % 2 == 0)
            if not tts.called:
                self.assertFalse(any(pcm))
                return None
            self.assertEqual(pcm, tts.return_value)
            return tts.call_args.args[0]
        tts.assert_not_called()

    @patch("server.OpenAIChat._request")
    def test_local_and_two_related_turns(self, api):
        self.assertIn("你好", self.say("你好！"))
        api.assert_not_called()
        api.return_value = {"choices": [{"message": {"content": "小鸭子真可爱！它在游泳吗？多余的第三句。"}}]}
        self.assertEqual(self.say("我看见了小鸭子。"), "小鸭子真可爱！它在游泳吗？")
        self.assertEqual(api.call_args.args[0]["max_completion_tokens"], 96)
        self.assertIn("口语", api.call_args.args[0]["messages"][0]["content"])
        api.return_value = {"choices": [{"message": {"content": "你看见的是小鸭子呀。"}}]}
        self.assertIn("小鸭子", self.say("我看见了什么？"))
        messages = api.call_args.args[0]["messages"]
        self.assertEqual([row["role"] for row in messages],
                         ["system", "user", "assistant", "user", "assistant", "user"])
        self.assertEqual(messages[-3]["content"], "我看见了小鸭子。")
        self.assertEqual(messages[-2]["content"], "小鸭子真可爱！它在游泳吗？")
        self.say("拜拜。", 204)
        self.assertEqual(len(self.gateway.history), 3)
        self.assertEqual(api.call_count, 2)

    @patch("server.OpenAIChat._request")
    def test_manual_mode_closes_on_unrecognized_noise(self, api):
        self.say("……", 204)
        self.assertFalse(self.gateway.history)
        self.assertFalse(self.gateway.retry_available)
        api.assert_not_called()

    @patch("server.OpenAIChat._request")
    def test_one_retry_per_conversation(self, api):
        self.gateway.wake = True
        self.assertIsNone(self.say("……"))
        self.assertIn("听得到", self.say("能听到吗？"))
        self.say("", 204)
        self.assertEqual(self.call(path="/v1/voice")[0], 204)
        self.assertIsNone(self.say(" "))
        self.say("再见。", 204)
        self.assertEqual(len(self.gateway.history), 1)
        api.assert_not_called()

    @patch("server.OpenAIChat._request", side_effect=server.ModelError("服务忙"))
    def test_failure_keeps_microphone_turn_without_replaying(self, api):
        self.assertIn("再说", self.say("给我讲个故事"))
        self.assertFalse(self.gateway.history)
        self.assertIn("小羊", self.say("你叫什么名字？"))
        api.assert_called_once()

    @patch("server.OpenAIChat._request")
    def test_text_unaffected(self, api):
        answer = "第一句。第二句。第三句。"
        api.return_value = {"choices": [{"message": {"content": answer}}]}
        status, data = self.call("你好".encode())
        self.assertEqual((status, json.loads(data)["reply"]), (200, answer))
        self.assertEqual(api.call_args.args[0]["max_completion_tokens"], 256)
        self.assertEqual(server.backend(echo=True)([], "你好", spoken=True), "你好")

    def test_limits_and_exact_matching(self):
        self.assertFalse(dialogue.finished("我不想说再见"))
        self.assertTrue(dialogue.finished("再见，小羊！"))
        self.assertLessEqual(len(dialogue.short_reply("羊" * 160)), 48)
        self.assertEqual(dialogue.short_reply("**可以呀！**来聊聊吧。多余。"), "可以呀！来聊聊吧。")
