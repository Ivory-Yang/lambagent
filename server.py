"""ESP32-S3 的局域网 HTTPS 入口。仅处理单设备文字，原有 JSON 网关独立运行。"""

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
from protocol import PORT, PRIVATE, encode, lan_ip, message, server_ip, token


def backend(echo=False):
    if echo:
        return lambda history, text: text
    name = Identity(SETTINGS).name
    model = OpenAIChat(api_key=developer_key())
    return lambda history, text: model.generate(name, history, text)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 不记录请求路径、内容或设备凭据。

    def reply(self, status, **data):
        body = encode(data) if data else b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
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
        if self.path != "/v1/health":
            return self.reply(404)
        self.reply(200, ok=True)

    def do_POST(self):
        if not self.allowed():
            return
        if self.path != "/v1/chat":
            return self.reply(404)
        if self.headers.get_content_type() != "text/plain":
            return self.reply(415)
        lengths = self.headers.get_all("Content-Length", [])
        if "Transfer-Encoding" in self.headers or len(lengths) != 1 or not lengths[0].isdigit():
            return self.reply(400)
        if len(lengths[0]) > 4 or not lengths[0].isascii() or not 0 < int(lengths[0]) <= 1024:
            return self.reply(413)
        size = int(lengths[0])
        raw = self.rfile.read(size)
        if len(raw) != size:
            return self.reply(400)
        try:
            text = message(raw.decode("utf-8"))
        except ValueError:
            return self.reply(400)
        srv = self.server
        if not srv.lock.acquire(False):
            return self.reply(429)
        try:
            now = time.monotonic()
            if now - srv.last > 600 or text == "/clear":
                srv.history.clear()
            if text == "/clear":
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
            except ModelError:
                return self.reply(503)
            srv.history.append((text, answer))
            self.reply(200, reply=answer)
        finally:
            srv.lock.release()


class Gateway(ThreadingHTTPServer):
    # TLS 握手在有超时的工作线程内完成，单个慢连接不会阻塞心跳。
    def __init__(self, generate, ip, port=PORT):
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
    args = parser.parse_args()
    ip = server_ip()
    if not args.echo:
        print(f"小羊 · OpenAI {MODEL}，仅限支持地区。设备消息、昵称及最近 3 轮对话将发送给 OpenAI，可能计费。")
        if input("输入 OPENAI 确认，其他输入取消：").strip() != "OPENAI":
            return
    with Gateway(backend(args.echo), ip) as server:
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
