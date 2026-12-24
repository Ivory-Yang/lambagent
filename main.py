"""小羊的终端入口。运行 python3 main.py 开始本地对话。"""

import argparse
import getpass
import os
import sys
from typing import Optional

from agent.local import local_chat
from agent.loop import run_loop
from agent.openai_chat import OpenAIChat, developer_key
from agent.personality import Identity, SETTINGS
from agent.provider import CLOUD_MODEL, ChatSession, ModelError, QwenChat, echo_reply
from agent.remote import RemoteChat


def read_message() -> Optional[str]:
    text = input("你：")
    if text.strip() == "/exit":
        return None
    return text


def chat(reply):
    if isinstance(reply, ChatSession):
        try:
            reply.identity = Identity(SETTINGS)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ModelError("无法读取 .local/identity.json，请检查昵称和回应设置。") from exc
        print(f"我叫{reply.identity.name}。输入 /name 查看改名用法。")

    def show_reply(text: str) -> None:
        name = reply.identity.name if isinstance(reply, ChatSession) else "小羊"
        print(f"{name}：{text}")

    def respond(text):
        if text == "/clear" and isinstance(reply, ChatSession):
            reply.clear()
            return "本次会话的上下文已清空。"
        try:
            return reply(text)
        except ModelError as exc:
            return f"（{exc}）"

    run_loop(receive=read_message, reply=respond, send=show_reply)


def main() -> int:
    parser = argparse.ArgumentParser(description="小羊默认在本机运行千问，不调用云端。")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--echo", action="store_true", help="只复述输入，无需模型")
    modes.add_argument("--cloud", action="store_true", help="使用百炼北京区，会上传对话，可能计费")
    modes.add_argument("--server", action="store_true", help="通过自有云服务器聊天，可能计费")
    modes.add_argument("--openai", action="store_true", help="使用官方 OpenAI API，消耗 API 额度")
    args = parser.parse_args()

    try:
        if args.echo:
            print("小羊 · 复述测试（输入 /exit 退出）")
            chat(echo_reply)
        elif args.openai:
            model = OpenAIChat(api_key=developer_key())
            print(f"小羊 · OpenAI {model.model}（/clear 清空上下文，/exit 退出）")
            print("请仅在支持的地区使用。昵称、当前输入和最近 3 轮对话将发送给 OpenAI，消耗额度或计费。")
            if input("输入 OPENAI 确认，其他输入取消：").strip() != "OPENAI":
                return 0
            chat(model)
        elif args.server:
            url = os.getenv("LAMB_SERVER_URL", "").strip()
            model = RemoteChat(url, os.getenv("LAMB_DEVICE_TOKEN", "").strip())
            print(f"小羊 · 机器人服务 {url}（/clear 清空上下文，/exit 退出）")
            print("普通对话会发送昵称、本轮输入和最近 3 轮对话给服务器和配置的模型，可能计费。")
            if input("输入 SERVER 确认，其他输入取消：").strip() != "SERVER":
                return 0
            chat(model)
        elif args.cloud:
            workspace = os.getenv("DASHSCOPE_WORKSPACE_ID", "").strip()
            key = os.getenv("DASHSCOPE_API_KEY", "").strip()
            if sys.stdin.isatty() and not (workspace and key):
                print("个人云端试用 · 使用阿里云百炼北京区，凭据不会写入文件。")
                workspace = workspace or input("北京区 Workspace ID（回车取消）：").strip()
                if not workspace:
                    return 0
                key = key or getpass.getpass("北京区 API Key（隐藏输入）：").strip()
            model = QwenChat(workspace=workspace, api_key=key)
            print(f"小羊 · 百炼北京区 {CLOUD_MODEL}（/clear 清空上下文，/exit 退出）")
            print("将发送对话到百炼，可能产生费用。请先核实免费额度及“免费额度用完即停”状态。")
            if input("输入 QWEN 确认使用云端，其他输入取消：").strip() != "QWEN":
                return 0
            chat(model)
        else:
            print("小羊 · 正在本机加载千问…", flush=True)
            with local_chat() as model:
                print("本地模式，无云端调用费（/clear 清空上下文，/exit 退出）")
                chat(model)
    except (EOFError, KeyboardInterrupt):
        print()
    except ModelError as exc:
        print(exc, file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"本地服务无法启动（{exc.strerror}）。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
