"""小羊的终端入口。使用 OpenAI 官方 API。"""

import argparse
import os
import sys
from typing import Optional

from agent.loop import run_loop
from agent.openai_chat import MODEL as OPENAI_MODEL, OpenAIChat, developer_key
from agent.personality import Identity, SETTINGS
from agent.provider import ChatSession, ModelError, echo_reply
from agent.remote import RemoteChat
from agent.styles import DEFAULT, Personalities, STYLES, VOICES
from memory.manager import Memory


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
            if SETTINGS is not None:
                reply.memory = Memory(SETTINGS.with_name("memory.sqlite3"))
                reply.voice_mode = voice
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ModelError("无法读取 .local/identity.json，请检查昵称和回应设置。") from exc
        print(f"我叫{reply.identity.name}，当前性格是{reply.identity.styles.current}。输入 /personality 查看性格，/name 查看改名用法。")

    def show_reply(text: str) -> None:
        name = reply.identity.name if isinstance(reply, ChatSession) else "小羊"
        print(f"{name}：{text}", flush=True)
        if voice:
            try:
                style = reply.identity.styles.current if isinstance(reply, ChatSession) else DEFAULT
                if style == DEFAULT:
                    speak(text, builtin=builtin)
                else:
                    speak(text, builtin=builtin, personality=style)
            except ModelError as exc:
                print(exc)

    def respond(text):
        if isinstance(reply, ChatSession) and text.lower().startswith("/model"):
            return f"小羊只使用 OpenAI {OPENAI_MODEL}。"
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


def manage_personality():
    styles = Personalities(SETTINGS.with_name("personality.json"))
    options = {str(i): name for i, name in enumerate(STYLES, 1)}
    print(styles.status())
    for number, name in options.items():
        print(f"{number}  {name}　{VOICES[name][0]}　{STYLES[name].hello[0]}")
    print("输入编号或性格名称即可切换。输入 /exit 退出。")

    def manage(text):
        return styles.respond(text) or styles.select(options.get(text, text))

    run_loop(read_message, manage, print)


def manage_memory():
    memory = Memory(SETTINGS.with_name("memory.sqlite3"))
    styles = Personalities(SETTINGS.with_name("personality.json"))
    print("本地记忆管理。输入 /bond 查看熟悉度，/memories 查看，/remember 内容 添加，/forget 编号 删除，/exit 退出。")
    print(memory.prepare("/memories", []).reply)

    def manage(text):
        if len(text) > 500:
            return "请控制在 500 字以内。"
        if not text.startswith(("/memories", "/forget", "/remember", "/address", "/bond")) and text not in (
                "确认删除", "取消", "下一页", "查看记忆", "清空记忆", "查看熟悉度", "重置熟悉度", "恢复默认称呼"):
            return "请使用 /memories、/remember 或 /forget。"
        return memory.prepare(text, [], personality=styles.current).reply or "请检查命令。"

    run_loop(read_message, manage, print)


def main() -> int:
    parser = argparse.ArgumentParser(description="小羊只使用 OpenAI 官方 API，云端需确认。")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--personality", action="store_true", help="在本机查看和切换性格，无需 API")
    modes.add_argument("--memory", action="store_true", help="在本机查看、添加或删除记忆，无需 API")
    modes.add_argument("--echo", action="store_true", help="只复述输入，无需模型")
    modes.add_argument("--server", action="store_true", help="通过自有网关调用 OpenAI，可能计费")
    modes.add_argument("--openai", action="store_true", help="使用 OpenAI 官方 API（默认）")
    modes.add_argument("--voice-test", action="store_true", help="离线测试麦克风、中文听写和扬声器")
    parser.add_argument("--voice", action="store_true", help="Mac 本机听写和朗读，转写文字发给 OpenAI")
    parser.add_argument("--builtin", action="store_true", help="指定 Mac 内置麦克风和扬声器")
    parser.add_argument("--silent", action="store_true", help="配合 --voice-test 使用固定样本，不录音、不外放")
    args = parser.parse_args()
    if args.silent and not args.voice_test:
        parser.error("--silent 只能配合 --voice-test 使用")
    if args.builtin and not (args.voice or args.voice_test):
        parser.error("--builtin 需配合 --voice 或 --voice-test 使用")
    if args.voice and (args.echo or args.server or args.voice_test or args.memory or args.personality):
        parser.error("--voice 不可配合 --personality、--memory、--echo、--server 或 --voice-test")

    try:
        if args.personality:
            manage_personality()
        elif args.memory:
            manage_memory()
        elif args.voice_test:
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
        elif args.server:
            url = os.getenv("LAMB_SERVER_URL", "").strip()
            model = RemoteChat(url, os.getenv("LAMB_DEVICE_TOKEN", "").strip())
            print(f"小羊 · 机器人服务 {url}（/clear 清空上下文，/exit 退出）")
            print("姓名、喜好和聊天要点自动保存在本机。普通对话会发送相关记忆、昵称、性格、熟悉阶段、相处设置、本轮输入和最近 3 轮对话给自有网关和 OpenAI，可能计费。")
            if input("输入 SERVER 确认，其他输入取消：").strip() != "SERVER":
                return 0
            chat(model)
        else:
            print(f"小羊 · OpenAI {OPENAI_MODEL}（/clear 清空上下文，/exit 退出）")
            print("仅限支持地区。姓名、喜好和聊天要点自动保存在本机。相关记忆、昵称、性格、熟悉阶段、相处设置、当前输入和最近 3 轮对话将发送给 OpenAI，消耗额度或计费。")
            if args.voice:
                print("听写和朗读都在本机完成，转写经你确认后发送。")
            if input("输入 OPENAI 确认，其他输入取消：").strip() != "OPENAI":
                return 0
            model = OpenAIChat(api_key=developer_key())
            chat(model, voice=args.voice, builtin=args.builtin)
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
