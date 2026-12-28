"""Paired board protocol tests. No microphone, speaker or paid calls."""
import time
import unittest
from unittest.mock import Mock, patch
import protocol
import server
from voice import board
import test_link


class BoardVoice(test_link.LocalGateway, unittest.TestCase):

    def audio(self, body=None, mime=board.MIME, token="a"):
        return self.call(body, auth=True if token == "a" else "wrong",
                         path="/v1/voice", mime=mime, include_type=True)

    def test_disabled_and_auth(self):
        self.assertEqual(self.audio()[0], 404)
        self.assertEqual(self.audio(bytes(320))[0], 404)
        self.gateway.voice = True
        self.assertEqual(self.audio()[0], 204)
        self.assertEqual(self.audio(token="b")[0], 401)
        self.assertEqual(self.audio(bytes(320), token="b")[0], 401)

    @patch("voice.board.transcribe")
    def test_bad_pcm(self, recognize):
        self.gateway.voice = True
        for n in (0, 300, 321):
            self.assertIn(self.audio(bytes(n))[0], (400, 413))
        self.assertEqual(self.audio(bytes(320), "text/plain")[0], 415)
        recognize.assert_not_called()

    @patch("voice.board.synthesize", return_value=b"\x01\x00"*320)
    @patch("voice.board.transcribe", return_value="今天很开心。")
    def test_round_trip(self, recognize, speak):
        self.gateway.voice = True
        self.gateway.last = time.monotonic() - 3
        self.gateway.history.append(("前一轮", "好的"))
        self.gateway.generate = Mock(return_value="真好呀。")
        data = bytes(32000)
        self.assertEqual(self.audio(data), (200, speak.return_value, board.MIME))
        recognize.assert_called_once_with(data)
        self.gateway.generate.assert_called_once_with([("前一轮","好的")], recognize.return_value)
        speak.assert_called_once_with("真好呀。")
        self.assertEqual(self.gateway.history[-1], ("今天很开心。", "真好呀。"))

    @patch("voice.board.transcribe", side_effect=["", "再见。", "结束对话！"])
    def test_stop_and_silence(self, recognize):
        self.gateway.voice = True
        self.gateway.generate = Mock()
        for _ in range(3):
            self.assertEqual(self.audio(bytes(320))[0], 204)
        self.gateway.generate.assert_not_called()

    @patch("server.SETTINGS", None)
    @patch("server.developer_key", return_value="sk-" + "a" * 40)
    @patch("server.OpenAIChat._request")
    @patch("voice.board.transcribe", return_value="请讲一个月亮的故事")
    @patch("voice.board.synthesize", return_value=b"\x02\x00" * 1600)
    def test_board_sends_only_text_to_ai(self, synth, hear, api, key):
        self.gateway.voice = True
        self.gateway.generate = server.backend()
        api.return_value = {"choices": [{"message": {"content": "月亮睡着了。"}}]}
        pcm = b"\x18\x00" * 16000
        self.assertEqual(self.audio(pcm), (200, synth.return_value, board.MIME))
        hear.assert_called_once_with(pcm)
        api.assert_called_once()
        payload = api.call_args.args[0]
        self.assertEqual(payload["messages"][-1], {"role": "user", "content": hear.return_value})
        self.assertTrue(all(isinstance(m["content"], str) for m in payload["messages"]))
        self.assertFalse(payload["store"])
        synth.assert_called_once_with("月亮睡着了。")

    @patch("voice.board.transcribe", side_effect=board.ModelError("听写失败"))
    def test_unavailable(self, recognize):
        self.gateway.voice = True
        self.assertEqual(self.audio(bytes(320))[0], 503)
        self.assertFalse(self.gateway.history)


class BoardImage(unittest.TestCase):
    def test_image(self):
        image = protocol.HOME / "release/lamb_v5.bin"
        if not image.exists():
            self.skipTest("请先运行 build_firmware.sh")
        data = image.read_bytes()
        self.assertLessEqual(len(data), 0x100000)
        for expected in (b"LAMB READY d4eee4 v5", b"/v1/voice",
                         board.MIME.encode(), (protocol.HOME/"firmware/main/ca.pem").read_bytes()):
            self.assertIn(expected, data)
