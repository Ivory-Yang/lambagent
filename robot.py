"""通过 USB 配置网络、配对和发送文字。Wi-Fi 密码只在交互终端中读取。"""

import argparse
import getpass
import json
import re
import sys
import time

from protocol import message, server_ip, token

READY = "READY d4eee4 v4"
STATES = {"UNCONFIGURED", "ONLINE", "CONNECTING"}
ERRORS = {
    "NO_LINK": "Wi-Fi 已断开，请等待重连。",
    "NO_TIME": "主板还没有校时，请检查 Mac 时间。",
    "NO_SERVER": "尚未设置服务器，请先运行 ./lamb --pair。",
    "INVALID": "主板未接受命令。",
    "BUSY": "主板正在处理上一条请求，请稍后再试。",
}
HTTP_ERRORS = {
    "401": "设备令牌不匹配，请重新配对。",
    "429": "服务器忙，请稍后再试。",
    "502": "回复异常或超过主板接收上限。",
    "503": "服务器已连接，但模型暂不可用。",
}


def connect():
    import serial
    from serial.tools import list_ports

    devices = [p.device for p in list_ports.comports()
               if (p.vid, p.pid) == (6790, 29987) and "/cu." in p.device]
    if len(devices) != 1:
        raise SystemExit("请只连接一块小羊 USB 串口板。")
    port = serial.Serial(baudrate=115200, timeout=0.4, write_timeout=3, exclusive=True)
    port.dtr = port.rts = False
    port.port = devices[0]
    port.open()
    return port


def send(port, command):
    port.write(command + b"\n")
    port.flush()


def wait(port, kinds, seconds=10):
    end = time.monotonic() + seconds
    hello_at = time.monotonic() + 3
    while time.monotonic() < end:
        if "READY" in kinds and time.monotonic() >= hello_at:
            send(port, b"HELLO")
            hello_at = time.monotonic() + 2
        line = port.read_until(b"\n", 8192)
        if not line.startswith(b"LAMB ") or not line.endswith(b"\n"):
            continue
        try:
            msg = line[5:].rstrip(b"\r\n").decode()
        except UnicodeError:
            continue
        kind = msg.partition(" ")[0]
        if kind == "WRONG_BOARD":
            raise SystemExit("主板身份不符。")
        if kind == "READY" and "READY" not in kinds:
            raise SystemExit("主板已重启，请重新连接。")
        if kind in STATES | {"OFFLINE", "PAIRED", "SERVER"} and re.fullmatch(r"[A-Za-z0-9 .=_-]+", msg):
            print(msg, flush=True)
        if kind in kinds:
            return msg
    raise SystemExit("主板响应超时，请检查串口和供电。")


def request(port, command, expected, seconds):
    send(port, command)
    response = wait(port, {expected, "FAIL", *ERRORS}, seconds)
    kind = response.partition(" ")[0]
    if kind in ERRORS:
        raise SystemExit(ERRORS[kind])
    if kind == "FAIL":
        code = re.search(r"http=(\d+)", response)
        if code and code[1] in HTTP_ERRORS:
            raise SystemExit(HTTP_ERRORS[code[1]])
        raise SystemExit("请求失败，请检查服务器、局域网地址、时间和证书。")
    return response


def provision(port, name, empty):
    ssid = name.encode()
    if not 1 <= len(ssid) <= 32 or b"\0" in ssid:
        raise SystemExit("网络名应为 1–32 字节。")
    if empty:
        send(port, b"CHECK " + ssid.hex().encode())
        found = wait(port, {"FOUND", "NOT_FOUND", "SCAN_ERROR"}, 15)
        if not found.startswith("FOUND "):
            raise SystemExit("未找到匹配的 2.4 GHz 网络。")
    if not sys.stdin.isatty():
        raise SystemExit("请在交互终端中配置 Wi-Fi。")
    password = getpass.getpass("Wi-Fi 密码（不回显） ").encode()
    if not 8 <= len(password) <= 63 or b"\0" in password:
        raise SystemExit("需要 8–63 字节的 WPA2/WPA3 个人网络密码。")
    command = b"SET " + ssid.hex().encode() + b" " + password.hex().encode()
    request(port, command, "ACCEPTED", 5)
    if "saved=1" not in wait(port, {"ONLINE"}, 45):
        raise SystemExit("未确认配置持久化。")


def pair(port):
    data = f"PAIR {server_ip()} {token()}".encode("ascii")
    if request(port, data, "PAIRED", 5) != "PAIRED":
        raise SystemExit("配对失败。")


def ping(port):
    if request(port, b"PING", "SERVER", 20) != "SERVER OK":
        raise SystemExit("服务器未确认连接。")


def chat(port, text):
    raw = request(port, b"CHAT " + message(text).encode(), "REPLY", 85)
    try:
        answer = json.loads(raw.removeprefix("REPLY "))["reply"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError()
        if any(not c.isprintable() and c not in "\n\t\r" for c in answer):
            raise ValueError()
        return answer.replace("\r", "")
    except (ValueError, KeyError, TypeError, RecursionError):
        raise SystemExit("服务器回复格式异常。") from None


def main():
    parser = argparse.ArgumentParser(description="小羊 v6 USB 控制台。默认只检查 Wi-Fi。")
    parser.add_argument("--wifi", metavar="SSID", help="配置 2.4 GHz Wi-Fi，密码在终端输入")
    parser.add_argument("--pair", action="store_true", help="通过 USB 写入服务器地址和令牌")
    parser.add_argument("--ping", action="store_true", help="让主板验证 HTTPS 服务")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--chat", metavar="TEXT", help="经主板发送一条测试消息")
    group.add_argument("--interactive", action="store_true", help="连续对话，/clear 清空，/exit 退出")
    group.add_argument("--talk", action="store_true", help="启动主板语音，等同按一下 BOOT")
    group.add_argument("--stop", action="store_true", help="停止主板语音")
    args = parser.parse_args()
    if args.chat is not None:
        message(args.chat)
    needs_link = args.ping or args.pair or args.chat is not None or args.interactive or args.talk
    with connect() as port:
        version = wait(port, {"READY"})
        if version not in (READY, "READY d4eee4 v5", "READY d4eee4 v6"):
            raise SystemExit("请检查主板身份和通信固件版本，当前控制台需要 v4、v5 或 v6。")
        status = wait(port, STATES)
        if (args.talk or args.stop) and version == READY:
            raise SystemExit("主板语音需要 v5 或以上固件。")
        if args.stop:
            request(port, b"STOP", "STOPPED", 5)
            return
        if needs_link or args.wifi:
            request(port, f"TIME {int(time.time())}".encode(), "TIME_OK", 5)
        if args.wifi:
            provision(port, args.wifi, status == "UNCONFIGURED")
        elif needs_link:
            # DHCP may have finished while waiting for TIME_OK.
            send(port, b"STATUS")
            status = wait(port, STATES)
            if status == "UNCONFIGURED":
                raise SystemExit("请先用 --wifi 配置网络。")
            if status == "CONNECTING":
                wait(port, {"ONLINE"}, 45)
        if args.pair:
            pair(port)
        if args.ping or args.pair or args.interactive:
            ping(port)
        if args.chat is not None:
            print("小羊：" + chat(port, args.chat))
        if args.talk:
            request(port, b"TALK", "LISTENING", 20)
            print("正在听。按 BOOT 或运行 ./lamb --stop 结束。")
        if args.interactive:
            while True:
                try:
                    line = input("你：")
                except (EOFError, KeyboardInterrupt):
                    break
                if line.strip() == "/exit":
                    break
                if line.strip():
                    try:
                        print("小羊：" + chat(port, line))
                    except ValueError as exc:
                        print(exc)


if __name__ == "__main__":
    try:
        main()
    except ModuleNotFoundError:
        raise SystemExit("串口需要 pyserial，请使用 ./lamb 或 ESP-IDF 的 Python 环境。")
    except FileNotFoundError:
        raise SystemExit("缺少配对文件，请检查 LAMB_PRIVATE_DIR。")
    except OSError:
        raise SystemExit("无法访问串口或配对文件，请检查连接和权限。")
    except ValueError as exc:
        raise SystemExit(str(exc))
