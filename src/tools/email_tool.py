"""
邮件工具 - 模拟邮件起草与管理（不真发）
"""

from typing import List, Dict, Optional
from src.db.database import Database


class EmailTool:
    """邮件草稿工具"""

    name = "email"
    description = "起草邮件、汇总待回复邮件、管理草稿"

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()

    def available_tools(self) -> List[Dict]:
        return [
            {
                "name": "email_draft",
                "description": "起草一封邮件草稿（不真发）",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "to_addr": {"type": "string", "description": "收件人（可模拟为姓名）"},
                        "subject": {"type": "string"},
                        "body": {"type": "string"},
                        "source_task": {"type": "string", "description": "触发此邮件的原始指令"}
                    },
                    "required": ["to_addr", "subject", "body"]
                }
            },
            {
                "name": "email_list_drafts",
                "description": "列出邮件草稿",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "status": {"type": "string", "enum": ["draft", "sent", "discarded"]}
                    }
                }
            }
        ]

    def draft(self, to_addr: str, subject: str, body: str,
              source_task: Optional[str] = None) -> Dict:
        draft_id = self.db.add_email_draft(
            to_addr=to_addr, subject=subject, body=body, source_task=source_task
        )
        return {
            "success": True,
            "draft_id": draft_id,
            "message": f"已起草邮件：主题「{subject}」→ {to_addr}（存为草稿，未发送）"
        }

    def list_drafts(self, status: Optional[str] = None) -> List[Dict]:
        return self.db.get_email_drafts(status=status)
