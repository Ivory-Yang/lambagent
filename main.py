"""小羊的终端入口。运行 python3 main.py 开始本地对话。"""

import argparse
import os
import sys
from typing import Optional

from agent.local import local_chat
from agent.loop import run_loop
from agent.provider import CLOUD_MODEL, ModelError, QwenChat, echo_reply


def read_message() -> Optional[str]:
    text = input("你：")
    if text.strip() == "/exit":
        return None
    return text


def show_reply(text: str) -> None:
    print(f"小羊：{text}")


def chat(reply):
    def respond(text):
        if text == "/clear" and isinstance(reply, QwenChat):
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
    args = parser.parse_args()

    try:
        if args.echo:
            print("小羊 · 复述测试（输入 /exit 退出）")
            chat(echo_reply)
        elif args.cloud:
            model = QwenChat(
                workspace=os.getenv("DASHSCOPE_WORKSPACE_ID", "").strip(),
                api_key=os.getenv("DASHSCOPE_API_KEY", "").strip(),
            )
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
