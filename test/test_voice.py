import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

import main
from agent.openai_chat import OpenAIChat
from voice import stt, tts


class VoiceTest(unittest.TestCase):
    @patch("voice.stt.listen", side_effect=["", "我想跳过", "小杨你好"])
    def test_review_before_sending(self, listen):
        with patch("builtins.input", side_effect=["", "", "/skip", "", "小羊你好"]), redirect_stdout(StringIO()):
            self.assertEqual(stt.read_voice(builtin=True), "小羊你好")
        self.assertEqual(listen.call_count, 3)
        listen.assert_called_with(builtin=True)

    @patch("voice.stt.listen", return_value="不用发送")
    def test_exit_review(self, listen):
        with patch("builtins.input", side_effect=["", "/exit"]), redirect_stdout(StringIO()):
            self.assertIsNone(stt.read_voice())

    @patch("main.developer_key", return_value="")
    @patch("voice.stt.prepare")
    @patch("agent.provider.HTTPSConnection")
    def test_missing_key_does_not_start_recording_or_fallback(self, https, prepare, key):
        with patch("sys.argv", ["main.py", "--voice"]), patch("builtins.input", return_value="OPENAI"), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()) as err:
            self.assertEqual(main.main(), 1)
        self.assertIn("OpenAI", err.getvalue())
        key.assert_called_once()
        https.assert_not_called()
        prepare.assert_not_called()

    @patch("voice.stt.prepare")
    @patch("voice.stt.listen", return_value="我今天上班好累啊。")
    @patch("voice.tts.speak")
    @patch("main.developer_key", return_value="sk-" + "z"*40)
    @patch("main.SETTINGS", None)
    @patch.object(OpenAIChat, "_request")
    def test_openai_only_sees_text(self, request, key, speak, listen, prepare):
        request.return_value = {"choices": [{"message": {"content": "辛苦了，先休息一下。"}}]}
        with patch("sys.argv", ["main.py", "--voice", "--builtin"]), redirect_stdout(StringIO()), \
                patch("builtins.input", side_effect=["OPENAI", "", "", "/exit"]):
            self.assertEqual(main.main(), 0)
        request.assert_called_once()
        payload = request.call_args.args[0]
        self.assertEqual(payload["model"], "gpt-5.4-mini")
        self.assertEqual(payload["messages"][-1]["content"], listen.return_value)
        self.assertTrue(all(isinstance(x["content"], str) for x in payload["messages"]))
        speak.assert_called_once_with("辛苦了，先休息一下。", builtin=True)
        listen.assert_called_once_with(builtin=True)

    @patch("voice.stt.prepare")
    @patch("voice.stt.listen", return_value="你好")
    @patch("voice.tts.speak")
    @patch("main.developer_key")
    def test_device_test_does_not_use_key(self, key, speak, listen, prepare):
        with patch("sys.argv", ["main.py", "--voice-test"]), redirect_stdout(StringIO()), \
                patch("builtins.input", return_value=""):
            self.assertEqual(main.main(), 0)
        key.assert_not_called()
        self.assertEqual(speak.call_count, 2)

    @patch("voice.tts.subprocess.check_output", return_value="72\n")
    @patch("voice.tts.subprocess.run")
    def test_say_uses_stdin_not_arguments(self, run, device):
        with patch.dict("os.environ", OPENAI_API_KEY="test-key"):
            tts.speak("你好[[slnc 0]]", builtin=True)
        self.assertEqual(run.call_args.args[0][-2:], ["-a", "72"])
        self.assertNotIn("你好", str(run.call_args.args))
        self.assertNotIn("[[", run.call_args.kwargs["input"])
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])

    @patch("main.developer_key")
    @patch("voice.tts.speak")
    @patch("voice.stt.listen")
    @patch("voice.stt.prepare")
    @patch("voice.tts.silent_test")
    def test_silent_mode_skips_devices_and_openai(self, test_audio, prepare, listen, speak, key):
        with patch("sys.argv", ["main.py", "--voice-test", "--silent"]):
            self.assertEqual(main.main(), 0)
        test_audio.assert_called_once()
        listen.assert_not_called()
        speak.assert_not_called()
        key.assert_not_called()
