import json
import os
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from unittest.mock import ANY, Mock, patch

import main
from agent.provider import AzureChat, ModelError
from agent.remote import RemoteChat
from gateway import create_app, make_app

TOKEN = "t" * 40
MESSAGE = {"name": "咩咩", "history": [], "text": "我今天上班好累啊。"}


def post(app, payload, token=TOKEN):
    body = json.dumps(payload).encode()
    response = Mock()
    result = app({
        "PATH_INFO": "/v1/chat", "REQUEST_METHOD": "POST",
        "CONTENT_TYPE": "application/json", "CONTENT_LENGTH": str(len(body)),
        "HTTP_AUTHORIZATION": f"Bearer {token}", "wsgi.input": BytesIO(body),
    }, response)
    return int(response.call_args.args[0].split()[0]), json.loads(b"".join(result))


class GatewayTest(unittest.TestCase):
    @patch("agent.provider.HTTPSConnection")
    def test_azure_deployment_and_conversation(self, https):
        with patch.dict(os.environ, {
            "LAMB_PROVIDER": "azure", "LAMB_DEVICE_TOKEN": TOKEN,
            "AZURE_OPENAI_RESOURCE": "test-resource", "AZURE_OPENAI_API_KEY": "test-key",
            "AZURE_OPENAI_DEPLOYMENT": "my-deployment",
        }, clear=True):
            app = create_app()
        conn = https.return_value
        response = conn.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"choices":[{"message":{"content":"ok"}}]}'
        history = [["你好", "你好呀"]]
        self.assertEqual(post(app, dict(MESSAGE, history=history)), (200, {"reply": "ok"}))
        https.assert_called_once_with("test-resource.openai.azure.com", timeout=30, context=ANY)
        method, path, body, headers = conn.request.call_args.args
        self.assertEqual((method, path), ("POST", "/openai/v1/chat/completions"))
        self.assertEqual(headers["api-key"], "test-key")
        self.assertNotIn(TOKEN, str(headers))
        data = json.loads(body)
        self.assertEqual(data["model"], "my-deployment")
        self.assertEqual(data["max_completion_tokens"], 256)
        self.assertNotIn("enable_thinking", data)
        self.assertEqual([m["role"] for m in data["messages"]],
                         ["system", "user", "assistant", "user"])
        self.assertIn("咩咩", data["messages"][0]["content"])

    def test_limits_and_device_auth_before_model(self):
        backend = Mock()
        backend.generate.return_value = "好"
        app = make_app(backend, TOKEN, limit=1)
        self.assertEqual(post(app, MESSAGE, token="wrong")[0], 401)
        for fields in [{"model": "another"}, {"text": "a"*501}, {"name": "a\nb"},
                       {"history": [["a", "b"]]*4}, {"history": [{"role": "system"}]}]:
            self.assertEqual(post(app, dict(MESSAGE, **fields))[0], 400)
        backend.generate.assert_not_called()
        self.assertEqual(post(app, MESSAGE)[0], 200)
        self.assertEqual(post(app, MESSAGE)[0], 429)
        backend.generate.assert_called_once()

    def test_no_provider_fallback_or_raw_errors(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(ModelError):
            create_app()
        with self.assertRaises(ModelError):
            AzureChat(resource="other.example.org", deployment="model", api_key="key")
        with patch.dict(os.environ, {
            "LAMB_PROVIDER": "qwen", "LAMB_DEVICE_TOKEN": TOKEN,
            "DASHSCOPE_API_KEY": "test-key", "DASHSCOPE_WORKSPACE_ID": "ws-test",
        }, clear=True), patch("agent.provider.QwenChat.generate", side_effect=ModelError("secret")):
            self.assertEqual(post(create_app(), MESSAGE), (502, {}))

    @patch("agent.remote.HTTPSConnection")
    def test_client_local_commands_and_history(self, https):
        for url in ("http://remote.example.org", "https://user:pass@example.org", "https://a/b"):
            with self.assertRaises(ModelError):
                RemoteChat(url, TOKEN)
        client = RemoteChat("https://robot.example.org", TOKEN)
        response = https.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"reply":"ok"}'
        client("/name 咩咩 hi")
        self.assertEqual(client("咩咩"), "hi")
        https.assert_not_called()
        client("今天好累")
        client("明天还有演讲")
        request = https.return_value.request
        self.assertEqual(json.loads(request.call_args.args[2])["history"], [["今天好累", "ok"]])
        client.clear()
        client("你好")
        self.assertEqual(json.loads(request.call_args.args[2])["history"], [])
        self.assertNotIn("api-key", request.call_args.args[3])

    @patch("agent.provider.HTTPSConnection")
    def test_personal_cloud_prompt_cancel(self, https):
        with patch.dict(os.environ, {}, clear=True), patch("sys.argv", ["main.py", "--cloud"]), \
                patch("sys.stdin.isatty", return_value=True), patch("getpass.getpass", return_value="test-key"), \
                patch("builtins.input", side_effect=["ws-test", "取消"]), redirect_stdout(StringIO()) as out:
            self.assertEqual(main.main(), 0)
        self.assertNotIn("test-key", out.getvalue())
        https.assert_not_called()
