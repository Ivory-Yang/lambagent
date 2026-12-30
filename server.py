"""ESP32-S3 的局域网 HTTPS 入口。处理单设备文字和语音，原有 JSON 网关独立运行。"""

import argparse
import secrets
import ssl
import threading
import time
from collections import deque
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agent.openai_chat import MODEL, OpenAIChat, developer_key
from agent.personality import Identity, SETTINGS
from agent.provider import HISTORY_TURNS, ModelError
from agent.styles import DEFAULT, quick_reply
from voice import board, dialogue
from memory.manager import Memory, Turn
from protocol import PORT, PRIVATE, encode, lan_ip, message, server_ip, token

WAKE_MODE = "xiao-yang-v1"


def backend(echo=False, *, identity=None):
    if echo:
        return lambda history, text, *, spoken=False: text
    identity = identity or Identity(SETTINGS)
    model = OpenAIChat(api_key=developer_key())

    def answer(history, text, *, spoken=False, memories=()):
        options = {"memories": memories} if memories else {}
        personality = identity.styles.current
        if personality != DEFAULT:
            options["personality"] = personality
        if spoken or personality != DEFAULT:
            direct = quick_reply(text, identity, personality)
            if direct is not None:
                return direct
        if spoken:
            reply = model.generate(identity.name, history, text, spoken=True, **options)
            return dialogue.short_reply(reply)
        if text.rstrip("，,。.!！?？～~").strip() == identity.name:
            return identity.greeting
        return model.generate(identity.name, history, text, **options)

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
        standby = (status == 200 and self.path == "/v1/health"
                   and self.headers.get("X-Lamb-Standby") == "v6.3")
        if standby and self.server.wake:
            self.send_header("X-Lamb-Wake", WAKE_MODE)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)
        if standby and self.server.voice:
            self.server.board_seen(standby=True)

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
            self.server.board_seen(start=True)
            print("小羊已识别到唤醒词，听到高提示音后请说话。", flush=True)
            return self.reply(204)
        if self.path == "/v1/voice" and self.server.voice:
            self.server.board_seen(start=True)
            print("按键语音已连接，听到高提示音后请说话。", flush=True)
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
                srv.board_seen()
                print(f"收到 {size / (2 * board.RATE):.1f} 秒主板录音，正在本机听写。", flush=True)
                transcript = " ".join(board.transcribe(raw).split())
                if dialogue.finished(transcript):
                    srv.take_retry()
                    if srv.memory:
                        srv.memory.reset()
                    print("已结束这次语音对话。", flush=True)
                    return self.reply(204)
                if not any(c.isalnum() for c in transcript):
                    if srv.take_retry() and srv.wake:
                        # v6.2 treats 204 as the end. A short silent PCM buffer lets
                        # it sound the normal listening cue once without extra speech.
                        print("没听清，听到提示音后可再说一次。", flush=True)
                        return self.send_body(200, bytes(board.RATE // 5), board.MIME)
                    print("没有听清，已回到待机。", flush=True)
                    return self.reply(204)
                print("听写完成，正在准备回答。", flush=True)
                text = message(transcript)
            else:
                text = message(raw.decode("utf-8"))
            now = time.monotonic()
            if now - srv.last > 600 or text == "/clear":
                srv.history.clear()
                if srv.memory:
                    srv.memory.reset()
            if text == "/clear":
                if voice:
                    return self.send_body(200, board.synthesize("已清空本轮对话。"), board.MIME)
                return self.reply(200, reply="已清空本轮对话。")
            if now - srv.last < 1:
                return self.reply(429)
            srv.last = now
            try:
                generate = srv.voice_generate if voice and srv.voice_generate else srv.generate
                control = (srv.identity.style_command(text, srv.memory, spoken=voice)
                           if srv.identity else None)
                if control is not None:
                    turn = Turn(reply=control)
                else:
                    turn = srv.memory.prepare(text, srv.history, spoken=voice) if srv.memory else None
                if turn and turn.reply is not None:
                    answer = turn.reply
                else:
                    options = {"memories": turn.memories} if turn and turn.memories else {}
                    answer = generate(list(srv.history), text, **options)
                if not isinstance(answer, str) or not answer.strip() or len(encode(dict(reply=answer))) >= 4096:
                    return self.reply(502)
            except ModelError as exc:
                if not voice or not srv.take_retry():
                    raise
                print(str(exc), flush=True)
                # One local recovery turn. Never resend a failed model request.
                pcm = board.synthesize("刚才没连上。你可以再说一次。")
                return self.send_body(200, pcm, board.MIME)
            except UnicodeError:
                return self.reply(502)
            if voice:
                pcm = board.synthesize(answer)
                self.send_body(200, pcm, board.MIME)
                if turn is None or turn.keep:
                    srv.history.append((text, answer))
                print(f"已向小羊发送 {len(pcm) / (2 * board.RATE):.1f} 秒语音。", flush=True)
                return
            if turn is None or turn.keep:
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
    def __init__(self, generate, ip, port=PORT, *, voice=False, wake=False,
                 voice_generate=None, memory=None, identity=None):
        self.identity = identity
        self.memory = memory
        self.wake = wake
        self.voice = voice or wake
        self.voice_generate = voice_generate
        self.status_lock = threading.Lock()
        self.retry_available = False
        self.last_seen = None
        self.wait_since = time.monotonic()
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

    def take_retry(self):
        # One retry per authenticated wake/BOOT session, never per HTTP request.
        with self.status_lock:
            available = self.retry_available
            self.retry_available = False
            return available

    def board_seen(self, *, standby=False, start=False):
        if start and self.memory:
            # A new wake must not confirm a deletion from a previous conversation.
            with self.lock:
                self.memory.reset()
        # 只使用鉴权成功的设备请求判断在线状态，Mac 自检不算主板上线。
        with self.status_lock:
            if start:
                self.retry_available = True
            first = self.last_seen is None
            self.last_seen = time.monotonic()
            self.wait_since = None
        if first and standby:
            action = "稍等一秒后喊「小羊」" if self.wake else "短按 BOOT"
            print(f"已连接小羊，{action}。听到高提示音后再说问题。", flush=True)

    def service_actions(self):
        if not self.voice:
            return
        now = time.monotonic()
        with self.status_lock:
            if self.wait_since is not None and now - self.wait_since >= 20:
                self.wait_since = None
                print("还没收到语音主板的请求。请确认小羊已通电、与 Mac 同网。"
                      "也可短按 BOOT，或用 USB 连接后运行 ./lamb --ping。", flush=True)
            # 对话期间固件会暂停心跳，给录音、推理和播放留足时间。
            if self.last_seen is not None and now - self.last_seen >= 150 and not self.lock.locked():
                self.last_seen = None
                print("小羊暂时没有回应，正在等待重新连接。", flush=True)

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
    parser.add_argument("--wake", action="store_true", help="启用主板本地「小羊」唤醒（v6.3）")
    args = parser.parse_args()
    if args.wake:
        args.voice = True
    if args.voice:
        from voice.stt import prepare
        prepare()
        if args.wake:
            print("待机时主板持续在本地识别「小羊」，不上传待机声音。按 Ctrl+C 关停服务。")
            print("说「再见」或按 BOOT 可退出当前对话，随后继续等待唤醒。")
        else:
            print("按键模式，待机时不监听唤醒词。短按 BOOT 开始，再按一次结束。")
        print("v6.3.2 每轮高提示音后等待 5 秒，未检测到说话就结束本次对话。")
        if not args.echo:
            print("简短对话已开启。常用问候由本机回应，其他问题会自动发送给 OpenAI。")
    ip = server_ip()
    if not args.echo:
        print(f"小羊 · OpenAI {MODEL}，仅限支持地区。姓名、喜好和聊天要点自动保存在这台 Mac。设备消息、相关记忆、昵称、性格及最近 3 轮对话将发送给 OpenAI，可能计费。")
        if input("输入 OPENAI 确认，其他输入取消：").strip() != "OPENAI":
            return
    identity = None if args.echo else Identity(SETTINGS)
    generate = backend(args.echo, identity=identity)
    with Gateway(generate, ip, voice=args.voice, wake=args.wake, identity=identity,
                 memory=None if args.echo else Memory(SETTINGS.with_name("memory.sqlite3")),
                 voice_generate=partial(generate, spoken=True)) as server:
        print("小羊 HTTPS 服务已启动", server.server_address, "回显测试" if args.echo else f"OpenAI {MODEL}", flush=True)
        if args.voice:
            print("等待小羊连接，请保持 Mac 唤醒。", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ModelError) as exc:
        raise SystemExit(f"服务启动失败，请检查局域网地址、配对文件和模型配置。{exc}") from None
