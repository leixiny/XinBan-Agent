"""
CLI 入口 - 晓办 XinBan-Agent 命令行交互
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.agent.xinban_agent import XinBanAgent
from src.db.database import init_db


def main():
    print("=" * 50)
    print("🧠 晓办 XinBan-Agent · 个人事务协同智能体")
    print("输入指令与智能体交互，输入 quit 退出")
    print("=" * 50)

    agent = XinBanAgent(db=init_db())

    while True:
        try:
            user_input = input("\n👤 你：").strip()
            if user_input.lower() in ("quit", "exit", "q", "退出"):
                print("👋 再见！")
                break
            if not user_input:
                continue

            result = agent.chat(user_input)
            print(f"\n🤖 晓办：\n{result['reply']}")

        except (KeyboardInterrupt, EOFError):
            print("\n👋 再见！")
            break


if __name__ == "__main__":
    main()
