"""
ToolRouter - 工具路由与 Function Calling 编排
支持两种模式：
1. LLM Function Calling（动态决策）
2. 规则匹配路由（LLM 不可用时降级）
"""

from typing import Dict, List, Any, Optional, Callable
import json

from src.tools.calendar_tool import CalendarTool
from src.tools.todo_tool import TodoTool
from src.tools.email_tool import EmailTool
from src.tools.expense_tool import ExpenseTool


class ToolRouter:
    """工具路由器"""

    def __init__(self, db=None):
        self.calendar = CalendarTool(db=db)
        self.todo = TodoTool(db=db)
        self.email = EmailTool(db=db)
        self.expense = ExpenseTool(db=db)

        # 路由表：tool_name → (callable, available_tools_list)
        self.tools: Dict[str, Any] = {}
        self._register_tools()

    def _register_tools(self):
        """注册所有工具"""
        for tool_obj in [self.calendar, self.todo, self.email, self.expense]:
            # 收集每个工具暴露的所有可用方法
            for tool_def in tool_obj.available_tools():
                self.tools[tool_def["name"]] = {
                    "tool": tool_obj,
                    "name": tool_def["name"],
                    "description": tool_def["description"],
                    "parameters": tool_def["parameters"],
                }

    def get_all_tool_definitions(self) -> List[Dict]:
        """返回所有工具的定义列表（给 LLM Function Calling 用）"""
        return [
            {
                "type": "function",
                "function": {
                    "name": info["name"],
                    "description": info["description"],
                    "parameters": info["parameters"]
                }
            }
            for info in self.tools.values()
        ]

    # ==================== 路由执行 ====================
    def route_and_execute(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """根据 tool_name 找到对应工具并执行"""
        if tool_name not in self.tools:
            return {"success": False, "error": f"未知工具: {tool_name}"}

        info = self.tools[tool_name]
        tool_obj = info["tool"]

        try:
            result = self._dispatch_call(tool_name, tool_obj, arguments)
            return {"success": True, "tool": tool_name, "result": result}
        except Exception as e:
            return {"success": False, "tool": tool_name, "error": str(e)}

    def _dispatch_call(self, tool_name: str, tool_obj: Any, args: Dict) -> Any:
        """把 tool_name 映射到具体方法"""
        # calendar
        if tool_name == "calendar_add":
            return tool_obj.add(**{k: v for k, v in args.items() if k != "description"})
        elif tool_name == "calendar_query":
            return tool_obj.query(**args)
        elif tool_name == "calendar_conflict_check":
            return tool_obj.conflict_check(**args)

        # todo
        elif tool_name == "todo_add":
            return tool_obj.add(**args)
        elif tool_name == "todo_update":
            return tool_obj.update(**args)
        elif tool_name == "todo_list":
            return tool_obj.list(**args)

        # email
        elif tool_name == "email_draft":
            return tool_obj.draft(**args)
        elif tool_name == "email_list_drafts":
            return tool_obj.list_drafts(**args)

        # expense
        elif tool_name == "expense_add":
            return tool_obj.add(**args)
        elif tool_name == "expense_list":
            return tool_obj.list(**args)
        elif tool_name == "expense_checklist":
            return tool_obj.checklist(**args)

        else:
            raise ValueError(f"未实现的工具: {tool_name}")

    # ==================== 规则路由（LLM 不可用时的降级）====================
    def rule_based_route(self, parsed_intent: Dict) -> List[Dict]:
        """
        根据 NLU 解析结果，用规则匹配出应该调用的工具链
        返回：[ {"tool": tool_name, "args": {...}}, ... ]
        """
        actions = []
        tasks = parsed_intent.get("tasks", [])
        intent = parsed_intent.get("intent", "unknown")

        if intent == "query":
            # 查询类 → 根据关键词路由
            text = parsed_intent.get("raw_text", "")
            if any(kw in text for kw in ["待办", "清单", "任务"]):
                actions.append({"tool": "todo_list", "args": {}})
            if any(kw in text for kw in ["日历", "日程", "会议"]):
                actions.append({"tool": "calendar_query", "args": {}})
            if any(kw in text for kw in ["报销", "账单", "发票"]):
                actions.append({"tool": "expense_list", "args": {}})
            if any(kw in text for kw in ["邮件", "草稿"]):
                actions.append({"tool": "email_list_drafts", "args": {}})

        elif intent == "create_task":
            # 创建类 → 为每个 task 生成对应工具调用
            for task in tasks:
                category = task.get("category", "general")
                content = task.get("content", "")
                deadline = task.get("deadline")
                priority = task.get("priority", "medium")

                if category == "expense" or "报销" in content or "账单" in content:
                    # 报销 → 先加 todo，再检查材料
                    actions.append({
                        "tool": "todo_add",
                        "args": {
                            "content": content, "deadline": deadline,
                            "priority": priority, "category": "expense"
                        }
                    })
                    actions.append({"tool": "expense_checklist", "args": {}})

                elif category == "email" or "邮件" in content or "发" in content:
                    # 邮件 → 加 todo，起草邮件
                    actions.append({
                        "tool": "todo_add",
                        "args": {
                            "content": content, "deadline": deadline,
                            "priority": priority, "category": "email"
                        }
                    })
                    actions.append({
                        "tool": "email_draft",
                        "args": {
                            "to_addr": "导师", "subject": content[:30],
                            "body": f"（此处为自动起草的邮件草稿，主题：{content}）",
                            "source_task": content
                        }
                    })

                elif category == "meeting" or "会议" in content:
                    # 会议 → 加 calendar
                    actions.append({
                        "tool": "calendar_add",
                        "args": {
                            "title": content,
                            "start_time": deadline.replace("T18:00", "T09:00") if deadline else "",
                            "end_time": deadline.replace("T18:00", "T10:00") if deadline else "",
                            "priority": priority, "category": "meeting"
                        }
                    })

                else:
                    # 通用 → 加 todo + calendar
                    actions.append({
                        "tool": "todo_add",
                        "args": {
                            "content": content, "deadline": deadline,
                            "priority": priority, "category": category
                        }
                    })

                    if deadline:
                        # 估算开始时间（截止当天下午）
                        start_time = deadline.replace("T18:00", "T14:00")
                        actions.append({
                            "tool": "calendar_add",
                            "args": {
                                "title": content,
                                "start_time": start_time,
                                "end_time": deadline,
                                "priority": priority, "category": "deadline"
                            }
                        })

        elif intent == "update":
            text = parsed_intent.get("raw_text", "")
            if "延期" in text or "改到" in text:
                # 简单处理：标记第一条待办为已更新
                todos = self.todo.list(status="pending")
                if todos:
                    actions.append({
                        "tool": "todo_update",
                        "args": {"todo_id": todos[0]["id"], "status": "pending"}  # 实际逻辑更复杂
                    })

        return actions

    def execute_tool_chain(self, actions: List[Dict]) -> List[Dict]:
        """顺序执行一串工具调用"""
        results = []
        for action in actions:
            result = self.route_and_execute(action["tool"], action["args"])
            results.append(result)
        return results
