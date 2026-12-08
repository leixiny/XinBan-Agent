"""
日历工具 - 模拟日历/日程管理接口
对外暴露标准的 add / query / update / delete 方法
"""

from datetime import datetime, timedelta
from typing import List, Dict, Optional
from src.db.database import Database


class CalendarTool:
    """日历/日程工具"""

    name = "calendar"
    description = "管理日历日程：创建会议、查询冲突、更新事件"

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()

    # ===== 工具方法（供 ToolRouter 调用）=====
    def available_tools(self) -> List[Dict]:
        """返回可供 Function Calling 使用的工具定义"""
        return [
            {
                "name": "calendar_add",
                "description": "创建一条新的日历日程",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "日程标题"},
                        "start_time": {"type": "string", "description": "开始时间 ISO 格式，如 2026-12-10T14:00"},
                        "end_time": {"type": "string", "description": "结束时间 ISO 格式"},
                        "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                        "category": {"type": "string", "enum": ["meeting", "deadline", "travel", "general"]},
                        "description": {"type": "string"}
                    },
                    "required": ["title", "start_time", "end_time"]
                }
            },
            {
                "name": "calendar_query",
                "description": "查询时间范围内的日程",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "start_date": {"type": "string", "description": "起始日期 YYYY-MM-DD"},
                        "end_date": {"type": "string", "description": "结束日期 YYYY-MM-DD"},
                        "status": {"type": "string", "enum": ["pending", "done", "cancelled"]}
                    }
                }
            },
            {
                "name": "calendar_conflict_check",
                "description": "检查给定时间段是否与已有日程冲突",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "start_time": {"type": "string"},
                        "end_time": {"type": "string"},
                        "exclude_id": {"type": "integer", "description": "排除的日程ID（更新场景用）"}
                    },
                    "required": ["start_time", "end_time"]
                }
            }
        ]

    # ===== 实际执行 =====
    def add(self, title: str, start_time: str, end_time: str,
            priority: str = "medium", category: str = "general",
            description: str = "") -> Dict:
        task_id = self.db.add_calendar_task(
            title=title, start_time=start_time, end_time=end_time,
            priority=priority, category=category, description=description
        )
        return {"success": True, "task_id": task_id, "message": f"已创建日历事件：{title}"}

    def query(self, start_date: Optional[str] = None,
              end_date: Optional[str] = None,
              status: Optional[str] = None) -> List[Dict]:
        return self.db.get_calendar_tasks(start_date, end_date, status)

    def conflict_check(self, start_time: str, end_time: str,
                       exclude_id: Optional[int] = None) -> List[Dict]:
        """检查时间段冲突，返回冲突的日程列表"""
        all_tasks = self.db.get_calendar_tasks()
        conflicts = []
        for task in all_tasks:
            if exclude_id and task["id"] == exclude_id:
                continue
            if task["status"] == "cancelled":
                continue
            # 时间段重叠判断
            if not (end_time <= task["start_time"] or start_time >= task["end_time"]):
                conflicts.append(task)
        return conflicts
