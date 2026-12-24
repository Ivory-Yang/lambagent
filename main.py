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


def chat(reply, *, voice=False, builtin=False):
    if voice:
        from voice.stt import prepare, read_voice
        from voice.tts import speak
        prepare()

    if isinstance(reply, ChatSession):
        try:
            reply.identity = Identity(SETTINGS)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ModelError("无法读取 .local/identity.json，请检查昵称和回应设置。") from exc
        print(f"我叫{reply.identity.name}。输入 /name 查看改名用法。")

    def show_reply(text: str) -> None:
        name = reply.identity.name if isinstance(reply, ChatSession) else "小羊"
        print(f"{name}：{text}", flush=True)
        if voice:
            try:
                speak(text, builtin=builtin)
            except ModelError as exc:
                print(exc)

    def respond(text):
        if text == "/clear" and isinstance(reply, ChatSession):
            reply.clear()
            return "本次会话的上下文已清空。"
        try:
            return reply(text)
        except ModelError as exc:
            return f"（{exc}）"

    receive = read_message
    if voice:
        from functools import partial
        receive = partial(read_voice, builtin=builtin)
    run_loop(receive=receive, reply=respond, send=show_reply)


def main() -> int:
    parser = argparse.ArgumentParser(description="小羊默认在本机运行千问，不调用云端。")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--echo", action="store_true", help="只复述输入，无需模型")
    modes.add_argument("--cloud", action="store_true", help="使用百炼北京区，会上传对话，可能计费")
    modes.add_argument("--server", action="store_true", help="通过自有云服务器聊天，可能计费")
    modes.add_argument("--openai", action="store_true", help="使用官方 OpenAI API，消耗 API 额度")
    modes.add_argument("--voice-test", action="store_true", help="离线测试麦克风、中文听写和扬声器")
    parser.add_argument("--voice", action="store_true", help="Mac 本机听写和朗读，文字交给 OpenAI")
    parser.add_argument("--builtin", action="store_true", help="指定 Mac 内置麦克风和扬声器")
    parser.add_argument("--silent", action="store_true", help="配合 --voice-test 使用固定样本，不录音、不外放")
    args = parser.parse_args()
    if args.silent and not args.voice_test:
        parser.error("--silent 只能配合 --voice-test 使用")
    if args.builtin and not (args.voice or args.voice_test):
        parser.error("--builtin 需配合 --voice 或 --voice-test 使用")
    if args.voice and (args.cloud or args.echo or args.server or args.voice_test):
        parser.error("--voice 仅可单独使用或与 --openai 一起使用")

    try:
        if args.voice_test:
            from voice.stt import listen, prepare
            from voice.tts import speak
            prepare()
            if args.silent:
                from voice.tts import silent_test
                silent_test()
                return 0
            print("本地语音测试，不调用大模型。")
            speak("你好，我是小羊。请按回车，然后说一句话。", builtin=args.builtin)
            if input("回车开始录音，/exit 退出：").strip() == "/exit":
                return 0
            heard = listen(builtin=args.builtin)
            if not heard:
                print("没听清，请检查输入设备并重试。")
                return 1
            print(f"听到：{heard}")
            speak("我听到你说，" + heard, builtin=args.builtin)
        elif args.echo:
            print("小羊 · 复述测试（输入 /exit 退出）")
            chat(echo_reply)
        elif args.openai or args.voice:
            model = OpenAIChat(api_key=developer_key())
            print(f"小羊 · OpenAI {model.model}（/clear 清空上下文，/exit 退出）")
            print("请仅在支持的地区使用。昵称、当前输入和最近 3 轮对话将发送给 OpenAI，消耗额度或计费。")
            if args.voice:
                print("Mac 本地语音模式。原始录音不上传，转写经你确认后发送。")
            if input("输入 OPENAI 确认，其他输入取消：").strip() != "OPENAI":
                return 0
            chat(model, voice=args.voice, builtin=args.builtin)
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
