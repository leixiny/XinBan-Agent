"""
账单工具 - 管理个人账单与报销材料
"""

from typing import List, Dict, Optional
from src.db.database import Database


class ExpenseTool:
    """账单/报销工具"""

    name = "expense"
    description = "管理账单：记录消费、核对报销材料、统计预算"

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()

    def available_tools(self) -> List[Dict]:
        return [
            {
                "name": "expense_add",
                "description": "添加一条账单记录",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "description": "费用名称"},
                        "amount": {"type": "number", "description": "金额（元）"},
                        "date": {"type": "string", "description": "消费日期 YYYY-MM-DD"},
                        "category": {"type": "string", "enum": ["travel", "meal", "supply", "other"]},
                        "invoice_no": {"type": "string", "description": "发票号（可选）"},
                        "todo_id": {"type": "integer"}
                    },
                    "required": ["title", "amount", "date"]
                }
            },
            {
                "name": "expense_list",
                "description": "查询账单记录",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string"},
                        "from_date": {"type": "string"},
                        "to_date": {"type": "string"}
                    }
                }
            },
            {
                "name": "expense_checklist",
                "description": "检查报销材料完整性（发票号是否齐全）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "description": "待检查的报销状态"}
                    }
                }
            }
        ]

    def add(self, title: str, amount: float, date: str,
            category: str = "other", invoice_no: Optional[str] = None,
            todo_id: Optional[int] = None) -> Dict:
        expense_id = self.db.add_expense(
            title=title, amount=amount, date=date,
            category=category, invoice_no=invoice_no, todo_id=todo_id
        )
        return {"success": True, "expense_id": expense_id,
                "message": f"已记录账单：{title} ¥{amount}"}

    def list(self, status: Optional[str] = None,
             from_date: Optional[str] = None,
             to_date: Optional[str] = None) -> List[Dict]:
        return self.db.get_expenses(status=status, from_date=from_date, to_date=to_date)

    def checklist(self, status: str = "pending_report") -> Dict:
        """检查报销材料完整性"""
        expenses = self.db.get_expenses(status=status)
        missing_invoice = [e for e in expenses if not e.get("invoice_no")]
        total = sum(e["amount"] for e in expenses)
        return {
            "total_expenses": len(expenses),
            "total_amount": round(total, 2),
            "missing_invoice_count": len(missing_invoice),
            "missing_items": [
                {"title": e["title"], "date": e["date"], "amount": e["amount"]}
                for e in missing_invoice
            ],
            "complete": len(missing_invoice) == 0,
            "message": (
                f"共 {len(expenses)} 笔账单，合计 ¥{total:.2f}，"
                f"{'全部发票齐全 ✅' if not missing_invoice else f'有 {len(missing_invoice)} 笔缺发票 ⚠️'}"
            )
        }
