import os
import unittest
from unittest.mock import patch

from agent.local import local_chat
from agent.provider import ModelError


class LocalServerTest(unittest.TestCase):
    @patch.dict(os.environ, DASHSCOPE_API_KEY="cloud-secret")
    @patch("agent.local.Path.is_file", return_value=True)
    @patch("agent.local.socket.socket")
    @patch("agent.local.subprocess.Popen")
    @patch("agent.local.HTTPConnection")
    def test_loopback_only_and_cleanup(self, http, popen, sock, is_file):
        listener = sock.return_value.__enter__.return_value
        listener.getsockname.return_value = ("127.0.0.1", 32123)
        process = popen.return_value
        process.poll.return_value = None
        http.return_value.getresponse.return_value.status = 200
        with local_chat() as model:
            listener.bind.assert_called_once_with(("127.0.0.1", 0))
            self.assertEqual(model.port, 32123)
            args = popen.call_args.args[0]
            self.assertIn("--offline", args)
            self.assertEqual(args[args.index("--host") + 1], "127.0.0.1")
            self.assertNotIn("DASHSCOPE_API_KEY", popen.call_args.kwargs["env"])
            process.terminate.assert_not_called()
        process.terminate.assert_called_once()
        process.wait.assert_called_once()

    @patch("agent.local.Path.is_file", return_value=True)
    @patch("agent.local.socket.socket")
    @patch("agent.local.subprocess.Popen")
    @patch("agent.local._wait_for_server", side_effect=ModelError("超时"))
    def test_shutdown_on_startup_error(self, wait, popen, sock, is_file):
        process = popen.return_value
        process.poll.return_value = None
        with self.assertRaisesRegex(ModelError, "超时"):
            with local_chat():
                self.fail("启动失败后不能进入对话")
        process.terminate.assert_called_once()
        process.wait.assert_called_once()
