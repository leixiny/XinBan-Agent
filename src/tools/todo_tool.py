"""
待办工具 - 管理待办事项（todo / task）
"""

from typing import List, Dict, Optional
from src.db.database import Database


class TodoTool:
    """待办事项工具"""

    name = "todo"
    description = "管理待办清单：创建任务、更新状态、查询清单"

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()

    def available_tools(self) -> List[Dict]:
        return [
            {
                "name": "todo_add",
                "description": "创建一条新的待办事项",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "content": {"type": "string", "description": "待办内容"},
                        "deadline": {"type": "string", "description": "截止日期时间 ISO 格式"},
                        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                        "category": {"type": "string", "enum": ["report", "email", "expense", "general"]},
                        "source_intent": {"type": "string", "description": "原始用户指令"}
                    },
                    "required": ["content"]
                }
            },
            {
                "name": "todo_update",
                "description": "更新待办状态或属性",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "todo_id": {"type": "integer"},
                        "status": {"type": "string", "enum": ["pending", "done", "cancelled"]},
                        "deadline": {"type": "string"},
                        "priority": {"type": "string"}
                    },
                    "required": ["todo_id"]
                }
            },
            {
                "name": "todo_list",
                "description": "查询待办清单",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["pending", "done", "cancelled"]},
                        "category": {"type": "string"}
                    }
                }
            }
        ]

    def add(self, content: str, deadline: Optional[str] = None,
            priority: str = "medium", category: str = "general",
            source_intent: Optional[str] = None) -> Dict:
        todo_id = self.db.add_todo(
            content=content, deadline=deadline, priority=priority,
            category=category, source_intent=source_intent
        )
        return {"success": True, "todo_id": todo_id, "message": f"已创建待办：{content}"}

    def update(self, todo_id: int, **kwargs) -> Dict:
        self.db.update_todo(todo_id, **kwargs)
        return {"success": True, "message": f"待办 #{todo_id} 已更新"}

    def list(self, status: Optional[str] = None,
             category: Optional[str] = None) -> List[Dict]:
        return self.db.get_todos(status=status, category=category)
