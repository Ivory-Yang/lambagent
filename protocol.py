"""Shared wire limits and LAN configuration for the single Lamb device."""
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import json
import os
import re

HOME = Path(__file__).resolve().parent
# 复用这台 Mac 上已配对的证书和令牌，避免把私钥复制到 Git 项目。
PRIVATE = Path(os.environ.get("LAMB_PRIVATE_DIR", HOME / ".private")).expanduser()
if "LAMB_PRIVATE_DIR" not in os.environ and not PRIVATE.exists():
    PRIVATE = Path.home() / "Documents" / "ChatGPT" / "小羊机器人" / ".private"
PORT = 18443
LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def lan_ip(value):
    ip = IPv4Address(value)
    if not any(ip in subnet for subnet in LAN):
        raise ValueError("需要局域网 IPv4 地址")
    return str(ip)


def token():
    secret = (PRIVATE / "token").read_text(encoding="ascii")
    if not re.fullmatch("[0-9a-f]{64}", secret):
        raise ValueError("设备令牌格式无效")
    return secret


def server_ip():
    return lan_ip((PRIVATE / "ip").read_text(encoding="ascii").strip())


def message(text):
    if not text.isprintable() or not text.strip():
        raise ValueError("请发送一行非空文字。")
    text = text.strip()
    if len(text) > 500 or len(text.encode()) > 1024:
        raise ValueError("每次最多 500 个字符，UTF-8 编码不超过 1024 字节。")
    return text


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
