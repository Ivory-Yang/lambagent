import contextlib
import io
import json
import socket
import ssl
import subprocess
import tempfile
from pathlib import Path
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

import protocol
import robot
import server


class LocalGateway:
    @classmethod
    def setUpClass(cls):
        # A fresh test certificate avoids any access to the paired server's key.
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder = Path(tmp.name)
        config = cls.folder / "test.cnf"
        config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\n"
                          "[dn]\n[ext]\nsubjectAltName=DNS:lamb.local\n")
        subprocess.run(["openssl", "req", "-new", "-x509", "-nodes", "-days", "1",
                        "-newkey", "rsa:2048", "-keyout", "server.key", "-out", "server.pem",
                        "-subj", "/CN=lamb.local", "-config", str(config)],
                       cwd=cls.folder, check=True, capture_output=True)

    def setUp(self):
        # No shared chat state or production token, and no LAN listener.
        with patch.object(server, "PRIVATE", self.folder), patch.object(server, "token", return_value="a"*64):
            self.gateway=server.Gateway(lambda history,text: text, "127.0.0.1", 0)
        self.addCleanup(self.gateway.server_close)
        worker=threading.Thread(target=self.gateway.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(self.gateway.shutdown)
        self.ctx=ssl.create_default_context(cafile=self.folder/"server.pem")

    def call(self, body=None, auth=True, hostname="lamb.local", *, path=None,
             mime="text/plain; charset=utf-8", include_type=False):
        with socket.create_connection(self.gateway.server_address,timeout=3) as raw:
            with self.ctx.wrap_socket(raw,server_hostname=hostname) as tls:
                client=HTTPConnection("lamb.local")
                client.sock=tls
                headers={"Content-Type":mime}
                if auth: headers["Authorization"]="Bearer "+("a" if auth is True else "b")*64
                if body is None: client.request("GET",path or "/v1/health",headers=headers)
                else: client.request("POST",path or "/v1/chat",body,headers)
                response=client.getresponse()
                result = response.status, response.read()
                return (*result, response.getheader("Content-Type")) if include_type else result


class GatewayTests(LocalGateway, unittest.TestCase):
    def test_tls_and_token(self):
        self.assertEqual(self.call(),(200,b'{"ok":true}'))
        self.assertEqual(self.call(auth=False)[0],401)
        self.assertEqual(self.call(auth="wrong")[0],401)
        self.assertEqual(self.call(b"hi",auth=False)[0],401)
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.call(hostname="wrong.invalid")

    def test_utf8_history_and_clear(self):
        text='你好，小羊！'
        status,raw=self.call(text.encode())
        self.assertEqual(status,200)
        self.assertEqual(json.loads(raw),{"reply":text})
        self.assertEqual(self.call(b"again")[0],429)
        self.assertEqual(list(self.gateway.history),[(text,text)])
        self.assertEqual(self.call(b"/clear")[0],200)
        self.assertFalse(self.gateway.history)

    def test_limits(self):
        for body,status in [(b"x"*1025,413),(b"x"*501,400),(b"\xff",400),
                            (b"abc\nPING",400),(b"   ",400),(b"",413)]:
            self.assertEqual(self.call(body)[0],status)
        self.gateway.generate=lambda history,text: "羊"*1400
        self.assertEqual(self.call(b"hi")[0],502)
        self.assertFalse(self.gateway.history)

    def test_busy_and_failure(self):
        with self.gateway.lock:
            self.assertEqual(self.call(b"hi")[0],429)
            self.assertEqual(self.call()[0],200)
        def broken(history,text):
            raise server.ModelError
        self.gateway.generate=broken
        self.assertEqual(self.call(b"hi")[0],503)
        self.assertFalse(self.gateway.history)


class SerialStub:
    def __init__(self,*lines):
        self.lines=iter(lines)
        self.sent=[]
    def read_until(self,*args):
        return (next(self.lines)+"\r\n").encode()
    def write(self,data):
        self.sent.append(data)
    def flush(self):
        pass


class ConsoleTests(unittest.TestCase):
    @unittest.skipUnless((protocol.HOME/"release/lamb_v4.bin").is_file(), "请先编译固件")
    def test_firmware_matches_ca_and_partition(self):
        image=(protocol.HOME/"release/lamb_v4.bin").read_bytes()
        self.assertLessEqual(len(image),0x100000)
        self.assertTrue((protocol.HOME/"firmware/main/ca.pem").read_bytes() in image)
        self.assertIn(b"LAMB READY d4eee4 v4",image)

    def test_console_time_sync_and_ping(self):
        port = SerialStub("LAMB READY d4eee4 v4", "LAMB CONNECTING", "LAMB ONLINE",
                          "LAMB TIME_OK", "LAMB ONLINE", "LAMB HEARTBEAT OK", "LAMB SERVER OK")
        with patch.object(robot, "connect", return_value=contextlib.nullcontext(port)), \
                patch("sys.argv", ["robot.py", "--ping"]), patch("time.time", return_value=1800000000), \
                contextlib.redirect_stdout(io.StringIO()):
            robot.main()
        self.assertEqual(port.sent, [b"TIME 1800000000\n", b"STATUS\n", b"PING\n"])

    def test_wrong_board_receives_no_credentials(self):
        port = SerialStub("LAMB READY 000000 v4")
        with patch.object(robot, "connect", return_value=contextlib.nullcontext(port)), \
                patch("sys.argv", ["robot.py", "--pair"]), self.assertRaises(SystemExit):
            robot.main()
        self.assertFalse(port.sent)

    def test_chat(self):
        s=SerialStub('ESP ROM','LAMB HEARTBEAT FAIL http=401 err=0',
                     'LAMB REPLY {"reply":"我听到了。"}')
        self.assertEqual(robot.chat(s,'小羊你好'),'我听到了。')
        self.assertEqual(s.sent,['CHAT 小羊你好\n'.encode()])

    def test_bad_input_never_written(self):
        s=SerialStub()
        for text in (' ','你好\nRECONNECT','\0','羊'*342,'a'*501):
            with self.assertRaises(ValueError): robot.chat(s,text)
        self.assertEqual(s.sent,[])

    def test_pair_and_ping(self):
        s=SerialStub('LAMB PAIRED','LAMB HEARTBEAT OK','LAMB SERVER OK')
        output=io.StringIO()
        with patch.object(robot,'token',return_value='b'*64), patch.object(robot,'server_ip',return_value='192.168.0.2'), contextlib.redirect_stdout(output):
            robot.pair(s)
            robot.ping(s)
        self.assertEqual(s.sent,[b'PAIR 192.168.0.2 '+b'b'*64+b'\n',b'PING\n'])
        self.assertNotIn('b'*64,output.getvalue())
        self.assertIn('SERVER OK',output.getvalue())

    def test_reject_unexpected_data(self):
        for response in ['NO_TIME','NO_LINK','NO_SERVER','FAIL chat http=503 err=0','BUSY',
                         'REPLY {}','REPLY {"reply":"\\u001b[2J"}','REPLY invalid']:
            with self.assertRaises(SystemExit): robot.chat(SerialStub('LAMB '+response),'你好')

    def test_reject_non_lan(self):
        for address in ['0.0.0.0','127.0.0.1','8.8.8.8','172.32.0.1','224.0.0.1']:
            with self.assertRaises(ValueError): protocol.lan_ip(address)
