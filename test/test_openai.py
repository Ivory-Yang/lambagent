import json
import os
import ssl
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import ANY, patch

import main
from agent.openai_chat import OpenAIChat, developer_key
from agent.provider import ModelError, tls_context
from gateway import create_app

FAKE = "sk-" + "x" * 42


class OpenAITest(unittest.TestCase):
    @patch("agent.provider.HTTPSConnection")
    def test_only_official_api_and_limited_completion(self, https):
        model = OpenAIChat(api_key=FAKE)
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"choices":[{"message":{"content":"hello"}}]}'
        self.assertEqual(model("你好"), "hello")
        https.assert_called_once_with("api.openai.com", timeout=30, context=ANY)
        method, path, body, headers = conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/v1/chat/completions"))
        self.assertEqual(headers["Authorization"], f"Bearer {FAKE}")
        self.assertNotIn(FAKE.encode(), body)
        data = json.loads(body)
        self.assertFalse(data["store"])
        self.assertEqual(data["max_completion_tokens"], 256)
        self.assertEqual(data["model"], "gpt-5.4-mini")
        self.assertNotIn("enable_thinking", data)

    @patch("agent.provider.HTTPSConnection")
    def test_no_retry_or_secret_output(self, https):
        model = OpenAIChat(api_key=FAKE)
        response = https.return_value.getresponse.return_value
        response.status = 429
        response.read.return_value = FAKE.encode()
        with self.assertRaisesRegex(ModelError, "额度") as error:
            model("测试")
        self.assertNotIn(FAKE, str(error.exception))
        https.return_value.request.assert_called_once()
        self.assertFalse(model._history)

    @patch("agent.provider.HTTPSConnection")
    def test_cancel_before_request(self, https):
        with patch("main.developer_key", return_value=FAKE), patch("sys.argv", ["main.py", "--openai"]), \
                patch("builtins.input", return_value="取消"), redirect_stdout(StringIO()) as out:
            self.assertEqual(main.main(), 0)
        self.assertNotIn(FAKE, out.getvalue())
        https.assert_not_called()

    @patch("agent.openai_chat.sys.platform", "darwin")
    @patch("agent.openai_chat.subprocess.run")
    def test_keychain_and_server_are_separate(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = FAKE.encode()
        with patch.dict(os.environ, {"LAMB_PROVIDER": "openai", "LAMB_DEVICE_TOKEN": "t"*40}, clear=True):
            self.assertEqual(developer_key(), FAKE)
            with self.assertRaises(ModelError):
                create_app()
            os.environ["OPENAI_API_KEY"] = FAKE
            self.assertTrue(callable(create_app()))
            self.assertEqual(run.call_count, 1)

    def test_certificate_checks_remain_active(self):
        context = tls_context()
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    @patch("agent.provider.HTTPSConnection")
    def test_tls_error_is_not_reported_as_invalid_json(self, https):
        https.return_value.request.side_effect = ssl.SSLCertVerificationError()
        with self.assertRaisesRegex(ModelError, "证书"):
            OpenAIChat(api_key=FAKE)("你好")
