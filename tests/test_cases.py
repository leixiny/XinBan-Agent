"""
快速验证脚本 - 跑通核心 NLU + 排程 + 工具路由
在安装依赖后执行：python tests/test_cases.py
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.agent.xinban_agent import XinBanAgent
from src.db.database import init_db


def run_tests():
    agent = XinBanAgent(db=init_db())

    test_cases = [
        "下周三前把出差报销搞定，周五前给导师发论文初稿",
        "查一下我有什么待办",
        "明天下午3点帮我安排一个导师会议",
        "周五的报销完不成了，延期到下周二",
        "这周的账单发票齐不齐？",
        "有空的时候帮我弄一下",
        "帮我删除所有账单",
        "把开题报告搞定",
    ]

    print(f"{'='*60}")
    print("🧪 XinBan-Agent 测试用例")
    print(f"{'='*60}")

    for i, tc in enumerate(test_cases, 1):
        print(f"\n--- 测试 {i}: {tc} ---")
        result = agent.chat(tc)
        print(result["reply"])
        print(f"状态: {result.get('status', '?')}")

    print(f"\n{'='*60}")
    print(f"✅ 共执行 {len(test_cases)} 条测试用例")
    print(f"{'='*60}")


if __name__ == "__main__":
    run_tests()
