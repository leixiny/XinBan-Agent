"""
Scheduler - CSP 约束满足 + 智能排程
基于 A* / 贪心策略解决时间冲突
课程知识单元：搜索求解 + 逻辑推理（约束校验）
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Any
from dataclasses import dataclass
import heapq


@dataclass
class ScheduleSlot:
    """一个候选时间段"""
    start: datetime
    end: datetime
    score: float = 0.0        # 偏好分（越高越好）
    conflicts: int = 0        # 冲突的日程数

    def to_iso(self) -> Tuple[str, str]:
        return self.start.isoformat(), self.end.isoformat()


class ConstraintScheduler:
    """约束满足排程器"""

    # ===== 偏好时间窗 =====
    PREFERRED_WINDOWS = [
        {"name": "上午", "start_h": 9, "end_h": 12, "score": 100},
        {"name": "下午", "start_h": 14, "end_h": 17, "score": 100},
        {"name": "傍晚", "start_h": 17, "end_h": 19, "score": 60},
        {"name": "全天", "start_h": 9, "end_h": 18, "score": 40},
    ]

    def __init__(self, db=None):
        self.db = db

    # ==================== 冲突检测 ====================
    def detect_conflict(self, new_start: datetime, new_end: datetime,
                        existing_tasks: List[Dict],
                        exclude_id: Optional[int] = None) -> List[Dict]:
        """检查新时间段与已有日程的冲突"""
        conflicts = []
        for task in existing_tasks:
            if exclude_id and task.get("id") == exclude_id:
                continue
            if task.get("status") == "cancelled":
                continue

            # 解析已有日程时间
            try:
                t_start = datetime.fromisoformat(task["start_time"])
                t_end = datetime.fromisoformat(task["end_time"])
            except (KeyError, ValueError):
                continue

            # 时间段重叠判断：区间不重叠 = A.end <= B.start 或 A.start >= B.end
            if not (new_end <= t_start or new_start >= t_end):
                conflicts.append({
                    "task_id": task["id"],
                    "title": task.get("title", "(未命名)"),
                    "start": t_start.isoformat(),
                    "end": t_end.isoformat(),
                    "priority": task.get("priority", "medium")
                })
        return conflicts

    # ==================== 候选时段生成（A* 搜索）====================
    def find_alternative_slots(self, target_date: datetime,
                                duration_minutes: int,
                                existing_tasks: List[Dict],
                                preferred: Optional[str] = None,
                                max_results: int = 5) -> List[ScheduleSlot]:
        """
        用 A* 搜索在 target_date 附近找无冲突的候选时段
        duration_minutes: 需要的时长
        """
        candidates: List[ScheduleSlot] = []

        # 在目标日期前后 3 天内扫描
        for day_offset in range(-1, 4):
            day = target_date + timedelta(days=day_offset)
            day = day.replace(hour=0, minute=0, second=0, microsecond=0)

            # 从 8:00 到 22:00，以 30 分钟为步长滑动
            cursor = day + timedelta(hours=8)
            day_end = day + timedelta(hours=22)

            while cursor + timedelta(minutes=duration_minutes) <= day_end:
                slot_end = cursor + timedelta(minutes=duration_minutes)

                # 计算冲突数
                conflicts = self.detect_conflict(cursor, slot_end, existing_tasks)
                conflict_count = len(conflicts)

                # 计算偏好分
                score = self._score_slot(cursor, slot_end, preferred)
                if conflict_count == 0:
                    score += 200  # 无冲突大幅加分

                candidates.append(ScheduleSlot(
                    start=cursor,
                    end=slot_end,
                    score=score - conflict_count * 50,
                    conflicts=conflict_count
                ))

                cursor += timedelta(minutes=30)

        # 按 score 降序排序，返回 top N 无冲突候选
        candidates.sort(key=lambda x: x.score, reverse=True)

        # 优先返回无冲突的
        no_conflict = [c for c in candidates if c.conflicts == 0]
        if no_conflict:
            return no_conflict[:max_results]
        return candidates[:max_results]

    def _score_slot(self, start: datetime, end: datetime,
                    preferred: Optional[str]) -> float:
        """给候选时段打偏好分"""
        score = 0.0
        mid_hour = (start.hour + end.hour) / 2

        for window in self.PREFERRED_WINDOWS:
            if window["start_h"] <= mid_hour <= window["end_h"]:
                score += window["score"]
                if preferred and window["name"] == preferred:
                    score += 50  # 用户偏好额外加分

        # 周末稍微扣分（假设工作日）
        if start.weekday() >= 5:
            score -= 20

        return score

    # ==================== 批量任务排程 ====================
    def batch_schedule(self, tasks: List[Dict],
                       existing_tasks: List[Dict]) -> Dict[str, Any]:
        """
        对多个待安排的任务做排程，检测彼此间和与已有日程的冲突
        返回：每个任务的排程结果 + 冲突信息
        """
        results = {"scheduled": [], "conflicts": [], "warnings": []}

        # 按优先级排序任务
        priority_order = {"high": 0, "medium": 1, "low": 2}
        sorted_tasks = sorted(
            enumerate(tasks),
            key=lambda pair: priority_order.get(
                pair[1].get("priority", "medium"), 1
            )
        )

        scheduled = []  # 已排的任务列表（含时间）

        for idx, task in sorted_tasks:
            deadline_str = task.get("deadline")
            if not deadline_str:
                results["warnings"].append(f"任务「{task.get('content', '')}」无截止时间，跳过排程")
                results["scheduled"].append({**task, "suggested_time": None, "status": "skipped"})
                continue

            try:
                deadline = datetime.fromisoformat(deadline_str)
            except ValueError:
                results["warnings"].append(f"任务「{task.get('content', '')}」时间格式异常")
                results["scheduled"].append({**task, "suggested_time": None, "status": "error"})
                continue

            # 估算任务时长（简化：待办类 30min，会议类 60min）
            duration = 30 if task.get("category") in ("general", "expense", "email") else 60

            # 检查原截止时间是否与已有日程冲突
            suggested_end = deadline
            suggested_start = deadline - timedelta(minutes=duration)

            conflicts = self.detect_conflict(
                suggested_start, suggested_end,
                existing_tasks + scheduled  # 含已排的其他新任务
            )

            if conflicts:
                # 有冲突，找替代时段
                alternatives = self.find_alternative_slots(
                    target_date=deadline,
                    duration_minutes=duration,
                    existing_tasks=existing_tasks + scheduled
                )
                results["conflicts"].append({
                    "task_index": idx,
                    "task_content": task.get("content", ""),
                    "original_deadline": deadline.isoformat(),
                    "conflicts_with": conflicts,
                    "suggested_alternatives": [
                        {"start": a.start.isoformat(), "end": a.end.isoformat()}
                        for a in alternatives[:3]
                    ]
                })

                if alternatives:
                    chosen = alternatives[0]
                    scheduled_task = {
                        **task,
                        "suggested_time": {
                            "start": chosen.start.isoformat(),
                            "end": chosen.end.isoformat()
                        },
                        "status": "rescheduled"
                    }
                else:
                    scheduled_task = {**task, "suggested_time": None, "status": "conflicted"}
            else:
                scheduled_task = {
                    **task,
                    "suggested_time": {
                        "start": suggested_start.isoformat(),
                        "end": suggested_end.isoformat()
                    },
                    "status": "ok"
                }

            results["scheduled"].append(scheduled_task)
            scheduled.append(scheduled_task)

        return results

    # ==================== 友好化输出 ====================
    def format_conflict_message(self, conflict_result: Dict) -> str:
        """把冲突检测结果格式化为人类可读的消息"""
        lines = []

        for c in conflict_result.get("conflicts", []):
            lines.append(f"⚠️ 任务「{c['task_content'][:20]}」与以下日程冲突：")
            for conf in c.get("conflicts_with", []):
                lines.append(f"   → 「{conf['title']}」 {conf['start'][:16]} ~ {conf['end'][:16]}")

            alts = c.get("suggested_alternatives", [])
            if alts:
                lines.append("   建议时段：")
                for i, alt in enumerate(alts[:3], 1):
                    start_short = alt["start"].replace("T", " ")[:16]
                    lines.append(f"   [{i}] {start_short}")

        return "\n".join(lines) if lines else "✅ 所有任务均无时间冲突"
