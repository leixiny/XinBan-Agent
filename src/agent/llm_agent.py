"""
LLMAgent - 基于 Function Calling 的智能体循环

与 rule-based 路径的区别：
- 规则路径：NLU 关键词 → 固定工具链（确定性，但泛化差）
- LLM 路径：模型自主决定调哪个工具、传什么参数、调几轮（泛化强，可多步推理）

两条路径共用同一套 ToolRouter 和工具实现，保证"结果可复现"。
"""

import json
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from src.config import SYSTEM_PROMPT
from src.llm.client import LLMClient


class LLMAgent:
    """带工具调用能力的智能体循环"""

    MAX_STEPS = 6          # 最多几轮"模型思考 + 工具执行"
    MAX_HISTORY_TURNS = 6  # 保留最近几轮对话

    def __init__(
        self,
        router: Any,
        client: Optional[LLMClient] = None,
        safety_check: Optional[Callable[[str], Dict[str, Any]]] = None,
    ):
        self.router = router
        self.client = client or LLMClient()
        self.safety_check = safety_check

    # ==================== 主循环 ====================
    def run(
        self,
        user_input: str,
        history: Optional[List[Dict[str, str]]] = None,
        context: Optional[str] = None,
        attachment_context: Optional[str] = None,
        images: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        """
        执行一次完整的智能体循环

        返回：
        {
            "reply": str,              # 最终给用户的自然语言回复
            "tool_calls": [...],       # 实际执行过的工具调用及结果
            "steps": int,              # 循环轮数
            "mode": "llm"
        }
        """
        messages: List[Dict[str, Any]] = [
            {"role": "system", "content": self._build_system_prompt(context)}
        ]

        if history:
            messages.extend(history[-self.MAX_HISTORY_TURNS * 2:])

        messages.append({"role": "user", "content": self._build_user_content(
            user_input, attachment_context, images
        )})

        tools = self.router.get_all_tool_definitions()
        executed: List[Dict[str, Any]] = []

        for step in range(1, self.MAX_STEPS + 1):
            result = self.client.chat(messages=messages, tools=tools)
            messages.append(result["assistant_message"])

            # 没有工具调用 → 模型给出最终答复，结束循环
            if not result["tool_calls"]:
                return {
                    "reply": result["content"] or "（模型未返回内容）",
                    "tool_calls": executed,
                    "steps": step,
                    "mode": "llm",
                }

            # 逐个执行模型请求的工具，并把结果回填给模型
            for call in result["tool_calls"]:
                args = call["arguments"] or {}

                # 工具参数级安全校验：批量删除类操作直接拒绝，不落到执行层
                guard = self._guard_arguments(call["name"], args)
                if guard is not None:
                    exec_result = guard
                else:
                    exec_result = self.router.route_and_execute(call["name"], args)

                executed.append(
                    {
                        "tool": call["name"],
                        "args": args,
                        "success": exec_result.get("success", False),
                        "result": exec_result.get("result"),
                        "error": exec_result.get("error"),
                    }
                )

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": json.dumps(exec_result, ensure_ascii=False, default=str),
                    }
                )

        # 超出最大轮数，强制收尾
        return {
            "reply": "这个任务需要多轮操作，我先完成了前几步，请确认结果后继续。",
            "tool_calls": executed,
            "steps": self.MAX_STEPS,
            "mode": "llm",
        }

    # ==================== 提示词 ====================
    def _build_user_content(
        self,
        user_input: str,
        attachment_context: Optional[str],
        images: Optional[List[Dict[str, str]]],
    ) -> Any:
        """组装用户消息：纯文本，或（开启视觉时）文本 + 图片的 content 数组"""
        text = user_input or ""
        if attachment_context:
            text = f"{text}\n\n【用户上传的附件内容】\n{attachment_context}".strip()

        vision = bool(self.client.config.get("vision")) and images
        if not vision:
            return text

        content: List[Dict[str, Any]] = [{"type": "text", "text": text}]
        for img in images or []:
            url = img.get("data_url")
            if url:
                content.append({"type": "image_url", "image_url": {"url": url}})
        return content

    def _build_system_prompt(self, context: Optional[str]) -> str:
        now = datetime.now()
        weekday = "一二三四五六日"[now.weekday()]
        lines = [
            SYSTEM_PROMPT,
            "",
            "【当前时间】",
            f"{now.strftime('%Y-%m-%d %H:%M')}（星期{weekday}）",
            "所有相对时间（明天、下周三、三天后）都必须换算成具体日期再作为参数传入。",
            "",
            "【工作方式】",
            "1. 先判断用户意图是否需要调用工具；闲聊或询问能力时直接回答，不要调用工具",
            "2. 信息不足（缺时间、缺对象、指令模糊）时先追问，不要猜测后直接创建数据",
            "3. 需要多步操作时按依赖顺序调用工具，前一步结果作为后一步依据",
            "4. 涉及删除、批量修改、清空等危险操作时，先说明影响并要求用户确认",
            "5. 回复使用简洁中文，列出你实际做了什么，结尾提示用户复核",
            "6. 用户可能随消息上传附件，附件内容以【用户上传的附件内容】标注；若附件是报销单/发票，优先提取金额、日期、发票号再登记",
        ]

        if context:
            lines.extend(["", "【当前数据概览】", context])

        return "\n".join(lines)

    # ==================== 参数级安全校验 ====================
    def _guard_arguments(self, tool_name: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """拦截危险的工具参数，返回 None 表示放行"""
        if not self.safety_check:
            return None

        text = json.dumps(args, ensure_ascii=False)
        verdict = self.safety_check(text)
        if verdict.get("safe", True):
            return None

        return {
            "success": False,
            "tool": tool_name,
            "error": verdict.get("message", "参数未通过安全校验"),
        }
