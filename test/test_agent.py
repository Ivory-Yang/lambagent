import unittest

from agent.loop import run_loop


class AgentLoopTest(unittest.TestCase):
    def test_one_reply_per_message(self):
        messages = iter(["  你好  ", "   ", "还在吗？", None])
        replies = []

        def receive():
            return next(messages)

        def reply(text):
            return f"收到：{text}"

        run_loop(receive, reply, replies.append)
        self.assertEqual(replies, ["收到：你好", "收到：还在吗？"])


if __name__ == "__main__":
    unittest.main()
