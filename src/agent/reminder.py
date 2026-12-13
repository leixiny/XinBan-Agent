"""
ReminderEngine - 临期主动提醒与延期链识别
1. 扫描待办：已逾期 / 3 天内到期
2. 识别「连续延期」模式（postpone_count ≥ 2），给出拆解建议
课程知识单元：规则推理 + 行为模式识别
"""

from datetime import datetime
from typing import Any, Dict, List, Optional


class ReminderEngine:
    """主动提醒引擎"""

    CATEGORY_TIPS = {
        "report": "先列出提纲与已有材料，把「写完」拆成「先写 300 字」",
        "expense": "先把发票拍照归档，再统一提交，避免反复找票据",
        "email": "先拟 3 行正文把邮件发出去，细节后续补充",
        "meeting": "先确认时间和议程，材料可在会前 30 分钟准备",
        "general": "先完成最小可交付版本，再迭代完善",
    }

    def __init__(self, db, now: Optional[datetime] = None):
        self.db = db
        self._now_override = now

    def _now(self) -> datetime:
        return self._now_override or datetime.now()

    # ==================== 建议生成 ====================
    def _advice(self, todo: Dict[str, Any], days_left: float,
                postpone_count: int) -> str:
        if postpone_count >= 4:
            return (f"已连续延期 {postpone_count} 次：建议今天明确二选一——"
                    "要么拆成 3 个 ≤30 分钟的小步骤立即开始，要么正式降级/放弃该任务。")
        if postpone_count >= 2:
            base = self.CATEGORY_TIPS.get(todo.get("category", "general"),
                                          self.CATEGORY_TIPS["general"])
            return f"已连续延期 {postpone_count} 次，说明任务颗粒度偏大：{base}。"
        if days_left < 0:
            return (f"已逾期 {abs(days_left):.0f} 天：今天先完成最小可交付版本，"
                    "完成后立即标记完成，避免拖成连续延期。")
        return "建议在截止前预留一个 30 分钟的专注时间块。"

    # ==================== 扫描 ====================
    def scan(self, due_within_days: int = 3,
             chain_threshold: int = 2) -> Dict[str, Any]:
        """
        返回：
        {
          "overdue": [...], "due_soon": [...], "delay_chains": [...],
          "summary": str, "has_risk": bool, "scanned_at": iso
        }
        """
        now = self._now()
        overdue: List[Dict[str, Any]] = []
        due_soon: List[Dict[str, Any]] = []
        chains: List[Dict[str, Any]] = []

        for todo in self.db.get_todos(status="pending"):
            deadline_str = todo.get("deadline")
            if not deadline_str:
                continue
            try:
                deadline = datetime.fromisoformat(deadline_str)
            except ValueError:
                continue

            days_left = (deadline - now).total_seconds() / 86400
            postpone_count = int(todo.get("postpone_count") or 0)
            item = {
                **todo,
                "days_left": round(days_left, 1),
                "deadline_short": deadline.strftime("%m-%d %H:%M"),
                "postpone_count": postpone_count,
                "advice": self._advice(todo, days_left, postpone_count),
            }

            if days_left < 0:
                item["urgency"] = "overdue"
                overdue.append(item)
            elif days_left <= due_within_days:
                item["urgency"] = "due_soon"
                due_soon.append(item)

            if postpone_count >= chain_threshold:
                chains.append({**item, "chain_level": min(postpone_count, 5)})

        overdue.sort(key=lambda x: x["days_left"])
        due_soon.sort(key=lambda x: x["days_left"])
        chains.sort(key=lambda x: (-x["postpone_count"], x["days_left"]))

        return {
            "overdue": overdue,
            "due_soon": due_soon,
            "delay_chains": chains,
            "summary": self._summary(overdue, due_soon, chains),
            "has_risk": bool(overdue or due_soon or chains),
            "scanned_at": now.isoformat(timespec="minutes"),
        }

    @staticmethod
    def _summary(overdue: List[Dict], due_soon: List[Dict],
                 chains: List[Dict]) -> str:
        if not (overdue or due_soon or chains):
            return "✅ 暂无临期或延期风险，节奏正常。"

        parts = []
        if overdue:
            parts.append(f"{len(overdue)} 条已逾期（最久 {abs(overdue[0]['days_left']):.0f} 天）")
        if due_soon:
            parts.append(f"{len(due_soon)} 条 3 天内到期")
        if chains:
            parts.append(f"{len(chains)} 条存在连续延期（最多 {chains[0]['postpone_count']} 次）")
        return "⏰ 主动提醒：" + "，".join(parts) + "。"
