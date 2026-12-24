import json
import os
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import ANY, patch

import main
from agent.provider import CLOUD_MODEL, HISTORY_TURNS, MAX_INPUT, ModelError, QwenChat


def complete(connection, answer):
    response = connection.getresponse.return_value
    response.status = 200
    response.read.return_value = json.dumps(
        {"choices": [{"message": {"content": answer}}]}
    ).encode()


class ProviderTest(unittest.TestCase):
    @patch("agent.provider.HTTPSConnection")
    def test_beijing_request_and_conversation(self, https):
        model = QwenChat(workspace="llm-test", api_key="test-key")
        conn = https.return_value
        complete(conn, " 好呀！ ")
        self.assertEqual(model("我的绿萝叫豆包。"), "好呀！")
        complete(conn, "豆包")
        self.assertEqual(model("它叫什么？"), "豆包")
        https.assert_called_with("llm-test.cn-beijing.maas.aliyuncs.com", timeout=30, context=ANY)
        method, path, body, headers = conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/compatible-mode/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], "Bearer test-key")
        data = json.loads(body)
        self.assertEqual(data["model"], CLOUD_MODEL)
        self.assertFalse(data["enable_thinking"])
        self.assertFalse(data["stream"])
        self.assertEqual(data["max_tokens"], 160)
        self.assertEqual(data["messages"][0]["role"], "system")
        self.assertEqual(data["messages"][1:], [
            {"role": "user", "content": "我的绿萝叫豆包。"},
            {"role": "assistant", "content": "好呀！"},
            {"role": "user", "content": "它叫什么？"},
        ])

    @patch("agent.provider.HTTPSConnection")
    @patch("agent.provider.HTTPConnection")
    def test_local_isolation_and_history_limit(self, http, https):
        conn = http.return_value
        complete(conn, "好")
        model = QwenChat(port=12345)
        for i in range(HISTORY_TURNS + 2):
            model(str(i))
        http.assert_called_with("127.0.0.1", 12345, timeout=60)
        _, path, body, headers = conn.request.call_args.args
        self.assertEqual(path, "/v1/chat/completions")
        self.assertNotIn("Authorization", headers)
        data = json.loads(body)
        self.assertFalse(data["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(len(data["messages"]), 2 * HISTORY_TURNS + 2)
        self.assertEqual(data["messages"][1]["content"], "1")
        QwenChat(port=12345)("新会话")
        self.assertEqual(len(json.loads(conn.request.call_args.args[2])["messages"]), 2)
        conn.request.side_effect = TimeoutError()
        with self.assertRaises(ModelError):
            model("本地故障")
        https.assert_not_called()

    @patch("agent.provider.HTTPSConnection")
    def test_no_request_on_bad_config_or_long_input(self, https):
        for workspace, key in [("", "x"), ("abc.com", "x"), ("ws-test", ""), ("abc", "a\nb")]:
            with self.assertRaises(ModelError):
                QwenChat(workspace=workspace, api_key=key)
        with self.assertRaises(ModelError):
            QwenChat(workspace="ws-test", api_key="test")("哈" * (MAX_INPUT + 1))
        https.assert_not_called()

    @patch("agent.provider.HTTPSConnection")
    def test_no_retries_history_or_secrets_on_failure(self, https):
        model = QwenChat(workspace="ws-test", api_key="secret")
        conn = https.return_value
        response = conn.getresponse.return_value
        for status, raw, message in [
            (403, b'{"error":{"code":"AllocationQuota.FreeTierOnly"}}', "免费额度"),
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
    @patch.dict(os.environ, DASHSCOPE_API_KEY="test", DASHSCOPE_WORKSPACE_ID="ws-test")
    @patch("main.SETTINGS", None)
    def test_cloud_requires_confirmation_and_clear_stays_local(self, https):
        with patch("sys.argv", ["main.py", "--cloud"]), redirect_stdout(StringIO()):
            with patch("builtins.input", return_value="取消"):
                self.assertEqual(main.main(), 0)
            https.assert_not_called()
            complete(https.return_value, "你好")
            with patch("builtins.input", side_effect=["QWEN", "你好", "/clear", "第二次", "/exit"]):
                self.assertEqual(main.main(), 0)
            requests = https.return_value.request
            self.assertEqual(requests.call_count, 2)
            self.assertEqual(len(json.loads(requests.call_args.args[2])["messages"]), 2)


if __name__ == "__main__":
    unittest.main()
