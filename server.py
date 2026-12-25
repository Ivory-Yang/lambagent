"""ESP32-S3 的局域网 HTTPS 入口。处理单设备文字和语音，原有 JSON 网关独立运行。"""

import argparse
import secrets
import ssl
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent.openai_chat import MODEL, OpenAIChat, developer_key
from agent.personality import Identity, SETTINGS
from agent.provider import HISTORY_TURNS, ModelError
from voice import board
from protocol import PORT, PRIVATE, encode, lan_ip, message, server_ip, token

WAKE_MODE = "mie-mie-v1"


def backend(echo=False):
    if echo:
        return lambda history, text: text
    identity = Identity(SETTINGS)
    model = OpenAIChat(api_key=developer_key())
    def answer(history, text):
        if text.rstrip("，,。.!！?？～~").strip() == identity.name:
            return identity.greeting
        return model.generate(identity.name, history, text)

    return answer


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 不记录请求路径、内容或设备凭据。

    def reply(self, status, **data):
        body = encode(data) if data else b""
        self.send_body(status, body, "application/json; charset=utf-8")

    def send_body(self, status, body, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        if (status == 200 and self.path == "/v1/health" and self.server.wake
                and self.headers.get("X-Lamb-Standby") == "v6"):
            self.send_header("X-Lamb-Wake", WAKE_MODE)
            if not self.server.announced:
                self.server.announced = True
                print("已连接小羊，稍等一秒后喊「咩咩」。听到高提示音后再说问题。", flush=True)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def allowed(self):
        auth = self.headers.get_all("Authorization", [])
        if len(auth) != 1 or not auth[0].isascii() or not secrets.compare_digest(auth[0], self.server.auth):
            self.reply(401)
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        if self.path == "/v1/wake" and self.server.wake:
            if self.headers.get("X-Lamb-Trigger") != WAKE_MODE:
                return self.reply(400)
            print("小羊已识别到唤醒词。", flush=True)
            return self.reply(204)
        if self.path == "/v1/voice" and self.server.voice:
            return self.reply(204)
        if self.path != "/v1/health":
            return self.reply(404)
        self.reply(200, ok=True)

    def do_POST(self):
        if not self.allowed():
            return
        srv = self.server
        voice = self.path == "/v1/voice" and srv.voice
        if voice and "X-Lamb-Trigger" in self.headers:
            if not srv.wake or self.headers.get("X-Lamb-Trigger") != WAKE_MODE:
                return self.reply(403)
        if not voice and self.path != "/v1/chat":
            return self.reply(404)
        mime = board.MIME if voice else "text/plain"
        if self.headers.get_content_type() != mime:
            return self.reply(415)
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not lengths[0].isdigit():
            return self.reply(400)
        if len(lengths[0]) > 6 or not lengths[0].isascii():
            return self.reply(413)
        size = int(lengths[0])
        if not 0 < size <= (board.MAX_INPUT_BYTES if voice else 1024):
            return self.reply(413)
        if voice and (size % 2 or size < 320):
            return self.reply(400)
        raw = self.rfile.read(size)
        if len(raw) != size:
            return self.reply(400)
        if not srv.lock.acquire(False):
            return self.reply(429)
        try:
            if voice:
                print("收到主板语音，正在本机听写。", flush=True)
                transcript = board.transcribe(raw)
                if not transcript or transcript.rstrip("，。！？!? ") in ("结束对话", "停止对话", "再见"):
                    return self.reply(204)
                text = message(" ".join(transcript.split()))
            else:
                text = message(raw.decode("utf-8"))
            now = time.monotonic()
            if now - srv.last > 600 or text == "/clear":
                srv.history.clear()
            if text == "/clear":
                if voice:
                    return self.send_body(200, board.synthesize("已清空本轮对话。"), board.MIME)
                return self.reply(200, reply="已清空本轮对话。")
            if now - srv.last < 1:
                return self.reply(429)
            srv.last = now
            try:
                answer = srv.generate(list(srv.history), text)
                if not isinstance(answer, str) or not answer.strip() or len(encode(dict(reply=answer))) >= 4096:
                    return self.reply(502)
            except UnicodeError:
                return self.reply(502)
            if voice:
                pcm = board.synthesize(answer)
                srv.history.append((text, answer))
                print("已返回主板语音。", flush=True)
                return self.send_body(200, pcm, board.MIME)
            srv.history.append((text, answer))
            self.reply(200, reply=answer)
        except ValueError:
            return self.reply(400)
        except ModelError as exc:
            print(str(exc), flush=True)
            return self.reply(503)
        finally:
            srv.lock.release()


class Gateway(ThreadingHTTPServer):
    # TLS 握手在有超时的工作线程内完成，单个慢连接不会阻塞心跳。
    def __init__(self, generate, ip, port=PORT, *, voice=False, wake=False):
        self.wake = wake
        self.announced = False
        self.voice = voice or wake
        if ip != "127.0.0.1":
            ip = lan_ip(ip)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self.tls.load_cert_chain(PRIVATE / "server.pem", PRIVATE / "server.key")
        self.auth = "Bearer " + token()
        self.generate = generate
        self.history = deque(maxlen=HISTORY_TURNS)
        self.last = float("-inf")
        self.lock = threading.Lock()
        self.slots = threading.BoundedSemaphore(6)
        super().__init__((ip, port), Handler)

    def process_request(self, request, addr):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, addr)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, addr):
        try:
            request.settimeout(8)
            with self.tls.wrap_socket(request, server_side=True) as conn:
                self.finish_request(conn, addr)
        except OSError:
            pass
        finally:
            request.close()
            self.slots.release()


def main():
    parser = argparse.ArgumentParser(description="小羊局域网 HTTPS 服务")
    parser.add_argument("--echo", action="store_true", help="只回显文字，不加载模型")
    parser.add_argument("--voice", action="store_true", help="按键语音模式（v5 或 v6）")
    parser.add_argument("--wake", action="store_true", help="启用主板本地咩咩唤醒（v6）")
    args = parser.parse_args()
    if args.wake:
        args.voice = True
    if args.voice:
        from voice.stt import prepare
        prepare()
        if args.wake:
            print("待机时主板持续在本地识别「咩咩」，不上传待机声音。按 Ctrl+C 关停服务。")
            print("说「再见」、静音约 8 秒或按 BOOT 可退出当前对话，随后继续等待唤醒。")
        else:
            print("按一下 BOOT，听到提示音后说话。再次按下可结束。Mac 本机听写和合成。")
        if not args.echo:
            print("每轮听写结果会自动发送给 OpenAI，无需逐句确认。")
    ip = server_ip()
    if not args.echo:
        print(f"小羊 · OpenAI {MODEL}，仅限支持地区。设备消息、昵称及最近 3 轮对话将发送给 OpenAI，可能计费。")
        if input("输入 OPENAI 确认，其他输入取消：").strip() != "OPENAI":
            return
    with Gateway(backend(args.echo), ip, voice=args.voice, wake=args.wake) as server:
        print("小羊 HTTPS 服务已启动", server.server_address, "回显测试" if args.echo else f"OpenAI {MODEL}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ModelError) as exc:
        raise SystemExit(f"服务启动失败，请检查局域网地址、配对文件和模型配置。{exc}") from None
