import json
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

import main
from agent.openai_chat import OpenAIChat
from agent.provider import HISTORY_TURNS, MAX_INPUT, ModelError

KEY = "sk-" + "x"*40


def complete(connection, answer):
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps(
        {"choices": [{"message": {"content": answer}}]}
    ).encode()


class ProviderTest(unittest.TestCase):
    @patch("agent.provider.HTTPSConnection")
    def test_history_limit_and_new_session(self, https):
        conn = https.return_value
        complete(conn, "好")
        model = OpenAIChat(api_key=KEY)
        for i in range(HISTORY_TURNS + 2):
            model(str(i))
        data = json.loads(conn.request.call_args.args[2])
        self.assertEqual(len(data["messages"]), 2 * HISTORY_TURNS + 2)
        self.assertEqual(data["messages"][1]["content"], "1")
        OpenAIChat(api_key=KEY)("新会话")
        self.assertEqual(len(json.loads(conn.request.call_args.args[2])["messages"]), 2)
        conn.request.side_effect = TimeoutError()
        with self.assertRaises(ModelError):
            model("超时")

    @patch("agent.provider.HTTPSConnection")
    def test_no_request_on_bad_config_or_long_input(self, https):
        for key in ("", "test", KEY + "\ninvalid"):
            with self.assertRaises(ModelError):
                OpenAIChat(api_key=key)
        with self.assertRaises(ModelError):
            OpenAIChat(api_key=KEY)("哈" * (MAX_INPUT + 1))
        https.assert_not_called()

    @patch("agent.provider.HTTPSConnection")
    def test_no_retries_history_or_secrets_on_failure(self, https):
        model = OpenAIChat(api_key=KEY)
        conn = https.return_value
        response = conn.getresponse.return_value
        for status, raw, message in [
            (403, b"secret", "密钥"),
            (401, b"secret", "密钥"),
            (429, b"secret", "频繁"),
            (500, b"secret", "500"),
            (200, b"secret", "解析"),
            (200, b'{"choices":[]}', "格式"),
            (200, b'{"choices":[{"message":{"content":null}}]}', "文字"),
        ]:
            with self.subTest(status=status, raw=raw):
                conn.reset_mock()
                response.status = status
                response.read.return_value = raw
                with self.assertRaisesRegex(ModelError, message) as error:
                    model("不要保留")
                self.assertNotIn("secret", str(error.exception))
                conn.request.assert_called_once()
                conn.close.assert_called_once()
                self.assertEqual(len(json.loads(conn.request.call_args.args[2])["messages"]), 2)

    @patch("agent.provider.HTTPSConnection")
    @patch("main.developer_key", return_value=KEY)
    @patch("main.SETTINGS", None)
    def test_default_requires_confirmation_and_clear_stays_local(self, key, https):
        with patch("sys.argv", ["main.py"]), redirect_stdout(StringIO()):
            with patch("builtins.input", return_value="取消"):
                self.assertEqual(main.main(), 0)
            https.assert_not_called()
            key.assert_not_called()
            complete(https.return_value, "你好")
            with patch("builtins.input", side_effect=["OPENAI", "你好", "/model 2", "/clear", "第二次", "/exit"]):
                self.assertEqual(main.main(), 0)
            requests = https.return_value.request
            self.assertEqual(requests.call_count, 2)
            self.assertEqual(len(json.loads(requests.call_args.args[2])["messages"]), 2)


if __name__ == "__main__":
    unittest.main()
