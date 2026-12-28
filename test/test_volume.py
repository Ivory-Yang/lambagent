"""USB volume commands do not require Wi-Fi, a microphone or audio playback."""
import contextlib
import io
import unittest
from unittest.mock import patch

import robot
from test_link import SerialStub


class VolumeTest(unittest.TestCase):
    def invoke(self, port, *args):
        output = io.StringIO()
        with patch.object(robot, "connect", return_value=contextlib.nullcontext(port)), \
                patch("sys.argv", ["robot.py", "--volume", *args]), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            robot.main()
        return output.getvalue()

    def test_read_and_set(self):
        for args, expected in [((), "VOLUME"), (("5",), "VOLUME 5"), (("100",), "VOLUME 100")]:
            value = args[0] if args else "10"
            port = SerialStub("LAMB READY d4eee4 v6.1", "LAMB UNCONFIGURED", "LAMB VOLUME " + value)
            self.assertIn(value + "%", self.invoke(port, *args))
            self.assertEqual(port.sent, [(expected + "\n").encode()])

    def test_wrong_firmware_or_bad_argument(self):
        for args in [(), ("-1",), ("0",), ("101",), ("2.5",), ("5\nTALK",)]:
            port = SerialStub("LAMB READY d4eee4 v6", "LAMB CONNECTING")
            with self.assertRaises(SystemExit):
                self.invoke(port, *args)
            self.assertFalse(port.sent)

    def test_mismatch_or_write_error(self):
        for reply in ["VOLUME 20", "FAIL volume"]:
            port = SerialStub("LAMB READY d4eee4 v6.1", "LAMB ONLINE", "LAMB " + reply)
            with self.assertRaises(SystemExit):
                self.invoke(port, "10")
