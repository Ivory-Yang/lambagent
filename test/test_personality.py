import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import main
from agent.personality import Identity
from agent.openai_chat import OpenAIChat


class IdentityTest(unittest.TestCase):
    def test_nickname_rules(self):
        for rule in (
            "你好 以后我叫你咩咩你就说hi",
            "你好，以后我叫你咩咩，你就说 hi。",
            "我叫你咩咩的时候你就回复“hi”",
            "/name 咩咩 hi",
        ):
            with self.subTest(rule=rule):
                identity = Identity()
                identity.respond(rule)
                self.assertEqual(identity.name, "咩咩")
                self.assertEqual(identity.respond("咩咩  　"), "hi")
                self.assertEqual(identity.respond("咩咩！"), "hi")
                self.assertEqual(identity.respond("你叫什么名字？"), "我叫咩咩。")
                for text in ("hi", "咩咩，讲个故事", "以后叫我小白", "我叫咩咩"):
                    self.assertIsNone(identity.respond(text))
                self.assertEqual(identity.name, "咩咩")

    def test_cli_restart_and_clear(self):
        with tempfile.TemporaryDirectory() as folder:
            config = Path(folder) / "identity.json"
            with patch("main.SETTINGS", config), patch.object(OpenAIChat, "_request") as request:
                result = StringIO()
                for session in (["你好 以后我叫你咩咩你就说hi", "/exit"],
                                ["/clear", "咩咩  ", "你叫什么名字？", "/exit"]):
                    with patch("builtins.input", side_effect=session), redirect_stdout(result):
                        main.chat(OpenAIChat(api_key="sk-" + "x"*40))
                self.assertIn("咩咩：hi", result.getvalue().splitlines())
                self.assertIn("咩咩：我叫咩咩。", result.getvalue().splitlines())
                request.assert_not_called()

    def test_chat_keeps_identity_without_sending_naming_request(self):
        chat = OpenAIChat(api_key="sk-" + "x"*40)
        with patch.object(chat, "_request") as request:
            request.return_value = {"choices": [{"message": {"content": "你好"}}]}
            chat("/name 咩咩 hi")
            self.assertEqual(chat("咩咩"), "hi")
            self.assertEqual(chat("咩咩，今天聊什么？"), "你好")
            request.assert_called_once()
            messages = request.call_args.args[0]["messages"]
            self.assertIn("咩咩", messages[0]["content"])
            self.assertEqual(len(messages), 2)
            chat("/name 小白")
            self.assertEqual(chat("小白"), "hi")
            self.assertEqual(chat("咩咩"), "你好")
