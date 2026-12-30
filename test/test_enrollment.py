"""USB enrollment protocol. No real board or audio devices."""
import contextlib
import io
import unittest
from unittest.mock import patch

import robot
from test_link import SerialStub


class EnrollmentTest(unittest.TestCase):
    def port(self, *replies, version="v6.3"):
        return SerialStub("LAMB READY d4eee4 " + version, "LAMB UNCONFIGURED",
                          *("LAMB " + line for line in replies))

    def invoke(self, port, *args):
        output = io.StringIO()
        with patch.object(robot, "connect", return_value=contextlib.nullcontext(port)), \
                patch("sys.argv", ["robot.py", *args]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            robot.main()
        return output.getvalue()

    def test_learn_with_volume_and_retry(self):
        port = self.port("VOLUME 5", "LEARN_WAIT", "WAKE_LEVEL 9", "LEARN_READY",
                         "LEARN_SAMPLE 1", "WAKE_CHECK 2", "LEARN_RETRY", "LEARN_SAMPLE 2",
                         "LEARN_SAMPLE 3", "LEARN_SAVED")
        output = self.invoke(port, "--volume", "5", "--learn-wake")
        self.assertEqual(port.sent, [b"VOLUME 5\n", b"LEARN\n"])
        for prompt in ("5%", "小羊", "BOOT", "1/3", "重说", "2/3", "3/3", "已保存"):
            self.assertIn(prompt, output)
        self.assertNotIn("WAKE_", output)

    def test_sensitive_firmware_uses_generic_wake_without_learning(self):
        port = self.port("PROFILE 0", version="v6.3.1")
        self.assertIn("仅使用通用", self.invoke(port, "--wake-status"))
        self.assertEqual(port.sent, [b"LEARN_STATUS\n"])

    def test_status_and_forget(self):
        for arg, reply, command, output in [
                ("--wake-status", "PROFILE 0", b"LEARN_STATUS\n", "仅使用通用"),
                ("--wake-status", "PROFILE 1", b"LEARN_STATUS\n", "已保存"),
                ("--forget-wake", "LEARN_FORGOTTEN", b"FORGET_WAKE\n", "已删除")]:
            port = self.port(reply)
            self.assertIn(output, self.invoke(port, arg))
            self.assertEqual(port.sent, [command])

    def test_bad_status_or_forget_failure(self):
        for arg, reply in [("--wake-status", "PROFILE 42"), ("--forget-wake", "LEARN_ERROR storage")]:
            with self.assertRaises(SystemExit):
                self.invoke(self.port(reply), arg)

    def test_errors_before_and_after_button(self):
        for reply in ("BUSY", "LEARN_CANCELLED", "LEARN_TIMEOUT", "LEARN_ERROR inconsistent",
                      "LEARN_ERROR storage", "LEARN_ERROR audio", "LEARN_ERROR memory"):
            for prefix in [(), ("LEARN_WAIT",), ("LEARN_WAIT", "LEARN_READY")]:
                port = self.port(*prefix, reply)
                with self.assertRaises(SystemExit):
                    self.invoke(port, "--learn-wake")
                self.assertEqual(port.sent, [b"LEARN\n"])

    def test_keyboard_interrupt_stops_learning(self):
        port = self.port()
        with patch.object(robot, "wait", side_effect=[robot.WAKE_VERSION, "UNCONFIGURED",
                                                      "LEARN_WAIT", KeyboardInterrupt]), \
                self.assertRaises(SystemExit) as caught:
            self.invoke(port, "--learn-wake")
        self.assertEqual(caught.exception.code, 130)
        self.assertEqual(port.sent, [b"LEARN\n", b"STOP\n"])

    def test_incompatible_options_and_older_versions_never_write(self):
        for args in [("--learn-wake", "--wake-status"), ("--learn-wake", "--talk"),
                     ("--forget-wake", "--pair"), ("--wake-status", "--ping"),
                     ("--learn-wake", "--wifi", "example"), ("--forget-wake", "--volume", "5")]:
            port = self.port()
            with self.assertRaises(SystemExit):
                self.invoke(port, *args)
            self.assertFalse(port.sent)
        for version in ("v4", "v5", "v6", "v6.1", "v6.2"):
            port = self.port(version=version)
            with self.assertRaisesRegex(SystemExit, "v6.3"):
                self.invoke(port, "--volume", "5", "--learn-wake")
            self.assertFalse(port.sent)
