"""Wake permission and isolation. Uses a local certificate, no external services."""
from http.client import HTTPConnection
import socket
import unittest
from unittest.mock import Mock, patch

import protocol
import server
import test_link
from voice import board


class WakeTests(test_link.LocalGateway, unittest.TestCase):
    def get(self, path, *, token="a", standby="v6.3", trigger=server.WAKE_MODE):
        with socket.create_connection(self.gateway.server_address, timeout=3) as raw:
            with self.ctx.wrap_socket(raw, server_hostname="lamb.local") as tls:
                client = HTTPConnection("lamb.local")
                client.sock = tls
                client.request("GET", path, headers={
                    "Authorization": "Bearer " + token*64,
                    "X-Lamb-Standby": standby,
                    "X-Lamb-Trigger": trigger,
                })
                response = client.getresponse()
                return response.status, response.getheader("X-Lamb-Wake"), response.read()

    def test_only_paired_board_sets_online_status(self):
        self.gateway.voice = self.gateway.wake = True
        self.assertEqual(self.get("/v1/health", token="b")[0], 401)
        self.assertEqual(self.call()[0], 200)  # Mac 自检
        self.assertIsNone(self.gateway.last_seen)
        self.gateway.wait_since -= 21
        self.gateway.service_actions()
        self.assertIsNone(self.gateway.wait_since)
        self.assertEqual(self.get("/v1/health")[0], 200)
        self.assertIsNotNone(self.gateway.last_seen)
        with self.gateway.lock:
            self.gateway.last_seen -= 151
            self.gateway.service_actions()
            self.assertIsNotNone(self.gateway.last_seen)
        self.gateway.service_actions()
        self.assertIsNone(self.gateway.last_seen)
        self.assertEqual(self.get("/v1/voice")[0], 204)
        self.assertIsNotNone(self.gateway.last_seen)

    def test_disabled_by_default_and_manual_mode(self):
        for voice in (False, True):
            self.gateway.voice = voice
            self.assertEqual(self.get("/v1/health"), (200, None, b'{"ok":true}'))
            self.assertEqual(self.get("/v1/wake")[0], 404)

    @patch("voice.board.transcribe")
    def test_wake_does_not_send_standby_audio_or_call_model(self, transcribe):
        self.gateway.wake = self.gateway.voice = True
        self.gateway.generate = Mock()
        self.assertEqual(self.get("/v1/health"), (200, "xiao-yang-v1", b'{"ok":true}'))
        for previous in ("v5", "v6"):
            self.assertIsNone(self.get("/v1/health", standby=previous)[1])
        self.assertEqual(self.get("/v1/wake", trigger="mie-mie-v1")[0], 400)
        self.assertEqual(self.get("/v1/wake"), (204, None, b""))
        self.assertEqual(self.call(bytes(3200), path="/v1/wake", mime=board.MIME)[0], 404)
        transcribe.assert_not_called()
        self.gateway.generate.assert_not_called()
        self.assertFalse(self.gateway.history)

    def test_auth_and_trigger(self):
        self.gateway.wake = self.gateway.voice = True
        for path in ("/v1/health", "/v1/wake"):
            self.assertEqual(self.get(path, token="b")[:2], (401, None))
        self.assertEqual(self.get("/v1/wake", trigger="unknown")[0], 400)

    @patch("voice.board.transcribe", return_value="你好")
    @patch("voice.board.synthesize", return_value=b"\x01\x00"*320)
    def test_triggered_speech_and_mode_change(self, synth, hear):
        self.gateway.voice = True
        self.gateway.generate = Mock(return_value="你好呀")
        for enabled, expected in ((False, 403), (True, 200)):
            self.gateway.wake = enabled
            with socket.create_connection(self.gateway.server_address, timeout=3) as raw:
                with self.ctx.wrap_socket(raw, server_hostname="lamb.local") as tls:
                    client = HTTPConnection("lamb.local")
                    client.sock = tls
                    client.request("POST", "/v1/voice", bytes(3200), headers={
                        "Authorization": "Bearer " + "a"*64,
                        "Content-Type": board.MIME,
                        "X-Lamb-Trigger": server.WAKE_MODE,
                    })
                    resp = client.getresponse()
                    self.assertEqual(resp.status, expected)
                    self.assertEqual(resp.read(), synth.return_value if enabled else b"")
        hear.assert_called_once_with(bytes(3200))
        self.gateway.generate.assert_called_once_with([], "你好")

    def test_v6_image(self):
        image = protocol.HOME / "release/lamb_v6_3_2.bin"
        if not image.is_file():
            self.skipTest("请先运行 build_firmware.sh")
        data = image.read_bytes()
        self.assertLessEqual(len(data), 0x100000)
        self.assertNotIn(b"mie-mie-v1", data)
        self.assertIn(b"xiao_yang", data)
        for expected in (b"LAMB READY d4eee4 v6.3.2", b"LAMB VOLUME %u", b"X-Lamb-Wake", b"X-Lamb-Trigger",
                         server.WAKE_MODE.encode(), b"LAMB WAKE_MATCH", b"LAMB WAKE_LEVEL", b"LAMB WAKE_LOCAL",
                         b"LAMB LEARN_SAVED", b"LAMB LEARN_READY", b"LAMB PROFILE %d", b"LAMB WAKE_SCORE",
                         (protocol.HOME / "firmware/main/ca.pem").read_bytes(),
                         (protocol.HOME / "firmware/main/wake_patterns.dat").read_bytes()):
            self.assertTrue(expected in data)
