"""通过 USB 配置网络、配对和发送文字。Wi-Fi 密码只在交互终端中读取。"""

import argparse
import getpass
import json
import re
import sys
import time

from protocol import message, server_ip, token

READY = "READY d4eee4 v4"
WAKE_VERSION = "READY d4eee4 v6.3.2"
WAKE_VERSIONS = {"READY d4eee4 v6.3", "READY d4eee4 v6.3.1", WAKE_VERSION}
VOLUME_VERSIONS = {"READY d4eee4 v6.1", "READY d4eee4 v6.2", *WAKE_VERSIONS}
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
        if response == "FAIL volume":
            raise SystemExit("主板保存音量失败。")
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


LEARN_ERRORS = {
    "LEARN_ERROR inconsistent": "三次发音差别较大，请保持距离和语速一致，重新学习。",
    "LEARN_ERROR storage": "主板无法保存或删除唤醒特征，请检查存储空间。",
    "LEARN_ERROR audio": "主板麦克风采集失败，请检查连接。",
    "LEARN_ERROR memory": "主板可用内存不足，请重启后重试。",
    "LEARN_CANCELLED": "已取消学习。",
    "LEARN_TIMEOUT": "学习超时，请重新运行 ./lamb --learn-wake。",
}


def wake_response(port, expected, seconds=5):
    kinds = expected | {"LEARN_ERROR", "LEARN_CANCELLED", "LEARN_TIMEOUT", "BUSY", "INVALID"}
    msg = wait(port, kinds, seconds)
    if msg.partition(" ")[0] not in expected:
        raise SystemExit(LEARN_ERRORS.get(msg, ERRORS.get(msg, "主板未能完成唤醒设置。")))
    return msg


def learn_wake(port):
    try:
        send(port, b"LEARN")
        wake_response(port, {"LEARN_WAIT"})
        print("请在 5 分钟内短按一次 BOOT。按下后安静等 2 秒，距麦克风 15–25 厘米，"
              "连读「小羊」三遍，每遍间隔 2 秒，30 秒内完成。按 Ctrl+C 取消。", flush=True)
        print("学习时没有提示音。主板只保存量化特征，保留通用唤醒。", flush=True)
        wake_response(port, {"LEARN_READY"}, 310)
        print("开始学习，请按上述节奏说「小羊」。", flush=True)
        deadline = time.monotonic() + 40
        while True:
            msg = wake_response(port, {"LEARN_SAMPLE", "LEARN_RETRY", "LEARN_SAVED"},
                                deadline - time.monotonic())
            if msg == "LEARN_SAVED":
                print("已保存个人唤醒特征。", flush=True)
                return
            if msg == "LEARN_RETRY":
                print("这一遍没听清，请稍等 2 秒后重说「小羊」。", flush=True)
            elif re.fullmatch(r"LEARN_SAMPLE [123]", msg):
                print(f"已采集 {msg[-1]}/3 遍。", flush=True)
            else:
                raise SystemExit("主板学习响应无效，请用 ./lamb --wake-status 检查。")
    except KeyboardInterrupt:
        send(port, b"STOP")
        print("已发送取消学习命令。", flush=True)
        raise SystemExit(130) from None


def main():
    parser = argparse.ArgumentParser(description="小羊 v6.3.2 USB 控制台。默认只检查 Wi-Fi。")
    parser.add_argument("--wifi", metavar="SSID", help="配置 2.4 GHz Wi-Fi，密码在终端输入")
    parser.add_argument("--pair", action="store_true", help="通过 USB 写入服务器地址和令牌")
    parser.add_argument("--volume", nargs="?", const="read", metavar="1-100",
                        help="读取扬声器音量，或设置并保存相对音量（v6.1 及以上）")
    parser.add_argument("--ping", action="store_true", help="让主板验证 HTTPS 服务")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--chat", metavar="TEXT", help="经主板发送一条测试消息")
    group.add_argument("--interactive", action="store_true", help="连续对话，/clear 清空，/exit 退出")
    group.add_argument("--talk", action="store_true", help="启动主板语音，等同按一下 BOOT")
    group.add_argument("--stop", action="store_true", help="停止主板语音")
    group.add_argument("--learn-wake", action="store_true", help="在主板上学习三遍「小羊」（v6.3）")
    group.add_argument("--wake-status", action="store_true", help="查询是否已保存个人唤醒特征")
    group.add_argument("--forget-wake", action="store_true", help="删除个人唤醒特征，保留通用唤醒")
    args = parser.parse_args()
    wake_action = args.learn_wake or args.wake_status or args.forget_wake
    if wake_action and (args.wifi is not None or args.pair or args.ping or
                        (args.volume is not None and not args.learn_wake)):
        parser.error("唤醒设置请单独运行。学习时可同时指定 --volume。")
    if args.volume not in (None, "read") and not re.fullmatch(r"[1-9][0-9]?|100", args.volume):
        parser.error("音量范围为 1–100，省略数值可查询当前设置。")
    if args.chat is not None:
        message(args.chat)
    needs_link = args.ping or args.pair or args.chat is not None or args.interactive or args.talk
    with connect() as port:
        version = wait(port, {"READY"})
        if version not in {READY, "READY d4eee4 v5", "READY d4eee4 v6", *VOLUME_VERSIONS}:
            raise SystemExit("请检查主板身份和通信固件版本，当前控制台需要 v4、v5 或 v6。")
        if wake_action and version not in WAKE_VERSIONS:
            raise SystemExit("个人唤醒设置需要 v6.3 固件。")
        status = wait(port, STATES)
        if args.volume is not None:
            if version not in VOLUME_VERSIONS:
                raise SystemExit("调整音量需要 v6.1 或以上固件。")
            cmd = b"VOLUME" if args.volume == "read" else f"VOLUME {args.volume}".encode()
            result = request(port, cmd, "VOLUME", 5)
            if not re.fullmatch(r"VOLUME ([1-9][0-9]?|100)", result):
                raise SystemExit("主板音量响应无效。")
            level = result.split()[1]
            if args.volume not in ("read", level):
                raise SystemExit("主板音量与设置不一致。")
            print(f"小羊扬声器音量 {level}%（语音与提示音）", flush=True)
        if args.learn_wake:
            return learn_wake(port)
        if args.wake_status:
            send(port, b"LEARN_STATUS")
            status = wake_response(port, {"PROFILE"})
            if status not in {"PROFILE 0", "PROFILE 1"}:
                raise SystemExit("主板唤醒状态响应无效。")
            print("已保存个人唤醒特征。" if status == "PROFILE 1" else "仅使用通用唤醒。", flush=True)
            return
        if args.forget_wake:
            send(port, b"FORGET_WAKE")
            if wake_response(port, {"LEARN_FORGOTTEN"}) != "LEARN_FORGOTTEN":
                raise SystemExit("主板未确认删除。")
            print("已删除个人唤醒特征，保留通用唤醒。", flush=True)
            return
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
