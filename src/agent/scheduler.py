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

    @staticmethod
    def window_of(dt: datetime) -> str:
        """把时刻归到偏好时间窗，用于展示与偏好学习"""
        h = dt.hour
        if 5 <= h < 12:
            return "上午"
        if 12 <= h < 17:
            return "下午"
        if 17 <= h < 20:
            return "傍晚"
        return "夜间"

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
                                max_results: int = 5,
                                learned_weights: Optional[Dict[str, float]] = None) -> List[ScheduleSlot]:
        """
        用 A* 搜索在 target_date 附近找无冲突的候选时段
        duration_minutes: 需要的时长
        learned_weights: 偏好学习得到的「时间窗 → 加权分」映射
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
                score = self._score_slot(cursor, slot_end, preferred, learned_weights)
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
                    preferred: Optional[str] = None,
                    learned_weights: Optional[Dict[str, float]] = None) -> float:
        """给候选时段打偏好分（基础偏好窗 + 用户显式偏好 + 学习权重）"""
        score = 0.0
        mid_hour = (start.hour + end.hour) / 2

        for window in self.PREFERRED_WINDOWS:
            if window["start_h"] <= mid_hour <= window["end_h"]:
                score += window["score"]
                if preferred and window["name"] == preferred:
                    score += 50  # 用户偏好额外加分

        # 偏好学习：用户历史采纳该时间窗越多，权重越高
        if learned_weights:
            score += learned_weights.get(self.window_of(start), 0.0)

        # 周末稍微扣分（假设工作日）
        if start.weekday() >= 5:
            score -= 20

        return score

    # ==================== 多方案冲突协商 ====================
    def _has_tight_buffer(self, start: datetime, end: datetime,
                          existing_tasks: List[Dict], minutes: int = 15) -> bool:
        """判断候选时段前后是否紧邻其他日程（缓冲不足）"""
        for task in existing_tasks:
            try:
                t_start = datetime.fromisoformat(task["start_time"])
                t_end = datetime.fromisoformat(task["end_time"])
            except (KeyError, ValueError):
                continue
            if t_end <= start and (start - t_end) <= timedelta(minutes=minutes):
                return True
            if t_start >= end and (t_start - end) <= timedelta(minutes=minutes):
                return True
        return False

    def _plan_dimensions(self, start: datetime, end: datetime,
                         window: str, existing_tasks: List[Dict],
                         priority: str, deadline: Optional[datetime],
                         dependency_deadline: Optional[datetime],
                         learned_weights: Optional[Dict[str, float]]) -> Tuple[Dict[str, int], int]:
        """计算一个候选方案的四个维度分（0-100）与冲突数"""
        # 维度一：时间偏好（基础窗分值 + 学习加成）
        base = {"上午": 100, "下午": 100, "傍晚": 72, "夜间": 45}.get(window, 50)
        bonus = (learned_weights or {}).get(window, 0.0)
        pref = max(0, min(100, base + bonus))

        # 维度二：截止匹配（是否赶得上截止时间，且不过早/过晚）
        if deadline is not None:
            slack_days = (deadline - end).total_seconds() / 86400
            if slack_days < 0:
                match = 0
            elif slack_days <= 1:
                match = 95
            elif slack_days <= 3:
                match = 90
            else:
                match = 75
            if priority == "high" and slack_days > 1:
                match -= 10   # 高优先级不宜拖到最后
            if priority == "low" and slack_days < 1:
                match -= 10   # 低优先级不必挤占临近时段
        else:
            match = 80
        match = max(0, min(100, match))

        # 维度三：冲突风险
        conflicts = self.detect_conflict(start, end, existing_tasks)
        risk = max(0, 100 - len(conflicts) * 60)
        if not conflicts and self._has_tight_buffer(start, end, existing_tasks):
            risk = 80

        # 维度四：依赖满足（前置任务截止后才安排当前任务）
        if dependency_deadline is not None:
            dep = 100 if start >= dependency_deadline else 55
        else:
            dep = 90

        dims = {
            "时间偏好": int(round(pref)),
            "截止匹配": int(round(match)),
            "冲突风险": int(round(risk)),
            "依赖满足": int(dep),
        }
        return dims, len(conflicts)

    def build_negotiation_plans(self, target_date: datetime, duration_minutes: int,
                                existing_tasks: List[Dict], priority: str = "medium",
                                deadline: Optional[datetime] = None,
                                dependency_deadline: Optional[datetime] = None,
                                learned_weights: Optional[Dict[str, float]] = None,
                                max_plans: int = 3) -> List[Dict[str, Any]]:
        """
        多方案冲突协商：不直接替用户决定，而是输出 2-3 个有明确权衡的候选方案
        - 按「日期 + 时间窗」分组去重，保证方案之间是可感知的不同选择
        - 每个方案给出四维打分、推荐理由与取舍说明
        """
        candidates: List[Dict[str, Any]] = []

        for day_offset in range(-1, 4):
            day = (target_date + timedelta(days=day_offset)).replace(
                hour=0, minute=0, second=0, microsecond=0)
            cursor = day + timedelta(hours=8)
            day_end = day + timedelta(hours=22)

            while cursor + timedelta(minutes=duration_minutes) <= day_end:
                slot_end = cursor + timedelta(minutes=duration_minutes)
                window = self.window_of(cursor)
                dims, conflict_count = self._plan_dimensions(
                    cursor, slot_end, window, existing_tasks,
                    priority, deadline, dependency_deadline, learned_weights)
                total = (dims["时间偏好"] * 0.35 + dims["截止匹配"] * 0.25 +
                         dims["冲突风险"] * 0.30 + dims["依赖满足"] * 0.10)
                candidates.append({
                    "start": cursor, "end": slot_end, "day_offset": day_offset,
                    "window": window, "dims": dims, "total": total,
                    "conflicts": conflict_count,
                })
                cursor += timedelta(minutes=30)

        if not candidates:
            return []

        # 同一 (日期, 时间窗) 只保留综合分最高的一个，保证方案彼此可区分
        best_by_group: Dict[Tuple, Dict[str, Any]] = {}
        for cand in candidates:
            key = (cand["start"].date(), cand["window"])
            if key not in best_by_group or cand["total"] > best_by_group[key]["total"]:
                best_by_group[key] = cand

        ranked = sorted(best_by_group.values(), key=lambda c: c["total"], reverse=True)

        plans = []
        for idx, cand in enumerate(ranked[:max_plans]):
            plan_id = "ABC"[idx] if idx < 3 else str(idx + 1)
            start, end, dims = cand["start"], cand["end"], cand["dims"]
            weekday_cn = "一二三四五六日"[start.weekday()]

            reasons, tradeoffs = [], []
            if dims["时间偏好"] >= 95:
                reasons.append(f"位于{cand['window']}高效时段，精力更集中")
            elif dims["时间偏好"] < 70:
                tradeoffs.append(f"{cand['window']}时段并非你状态最好的时间窗")

            learned_bonus = (learned_weights or {}).get(cand["window"], 0.0)
            if learned_bonus > 5:
                reasons.append(f"与你近期偏好一致（{cand['window']} 学习权重 +{learned_bonus:.0f}）")

            if cand["conflicts"] == 0:
                reasons.append("与现有日程完全不冲突")
            else:
                tradeoffs.append(f"与 {cand['conflicts']} 个已有日程重叠，需要另行调整")

            if dims["冲突风险"] == 80 and cand["conflicts"] == 0:
                tradeoffs.append("前后日程间隔不足 15 分钟，缓冲偏紧")

            if dims["截止匹配"] >= 90:
                reasons.append("距截止时间留有合适缓冲")
            elif dims["截止匹配"] == 0:
                tradeoffs.append("该时段已晚于任务截止时间")
            elif deadline is not None and (deadline - end).total_seconds() / 86400 > 3:
                tradeoffs.append("安排得比较早，若中途有变化需要重新调整")

            if dims["依赖满足"] < 100:
                tradeoffs.append("前置依赖任务可能尚未完成，需等待")

            if cand["day_offset"] < 0:
                tradeoffs.append("该时间早于目标日期，属于提前安排")
            if start.weekday() >= 5:
                tradeoffs.append("落在周末，若是工作事务需确认是否合适")

            if not reasons:
                reasons.append("综合评分最高的可行时段")
            if not tradeoffs:
                tradeoffs.append("暂无明显取舍")

            plans.append({
                "plan_id": plan_id,
                "label": f"方案 {plan_id}｜{start.strftime('%m-%d')} 周{weekday_cn} "
                         f"{cand['window']} {start.strftime('%H:%M')}–{end.strftime('%H:%M')}",
                "start": start.isoformat(timespec="minutes"),
                "end": end.isoformat(timespec="minutes"),
                "score": round(cand["total"], 1),
                "dimensions": dims,
                "reasons": reasons,
                "tradeoffs": tradeoffs,
                "recommended": idx == 0,
                "window": cand["window"],
            })

        return plans

    # ==================== 批量任务排程 ====================
    def batch_schedule(self, tasks: List[Dict],
                       existing_tasks: List[Dict],
                       learned_weights: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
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
                    existing_tasks=existing_tasks + scheduled,
                    learned_weights=learned_weights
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
