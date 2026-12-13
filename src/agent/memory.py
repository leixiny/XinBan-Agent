"""
Memory - 记忆层（短期记忆 + 长期记忆 + 反思）
课程知识单元：机器学习 / RAG 检索
"""

from datetime import datetime, timedelta
from typing import List, Dict, Optional, Any


class MemoryLayer:
    """记忆管理器"""

    def __init__(self, db):
        self.db = db
        # 短期记忆：最近一次交互的上下文（进程内，轻量）
        self._short_term: List[Dict] = []
        self._short_term_max = 10

    # ==================== 短期记忆 ====================
    def push_short_term(self, entry: Dict):
        """推入一条短期记忆"""
        self._short_term.append({**entry, "timestamp": datetime.now().isoformat()})
        # 超过上限，丢弃最老的
        if len(self._short_term) > self._short_term_max:
            self._short_term = self._short_term[-self._short_term_max:]

    def get_short_term(self, last_n: int = 5) -> List[Dict]:
        """获取最近 n 条短期记忆"""
        return self._short_term[-last_n:]

    def clear_short_term(self):
        self._short_term = []

    # ==================== 长期记忆（持久化到数据库）====================
    def store_interaction(self, user_input: str, agent_output: str,
                          intent: str = "", actions: str = "",
                          success: bool = True, feedback: str = "") -> int:
        """记录一次完整交互"""
        mem_id = self.db.log_interaction(
            user_input=user_input,
            agent_output=agent_output,
            intent=intent,
            actions=actions,
            success=success,
            feedback=feedback
        )
        # 同时推入短期记忆
        self.push_short_term({
            "mem_id": mem_id,
            "user": user_input,
            "intent": intent,
            "success": success
        })
        return mem_id

    def retrieve_similar(self, query: str, limit: int = 5) -> List[Dict]:
        """
        RAG 风格检索：找历史上相似的交互
        这里做简单关键词匹配，完整版可用向量数据库
        """
        history = self.db.get_recent_interactions(limit=50)
        query_terms = set(query)

        scored = []
        for record in history:
            user_text = record.get("user_input", "")
            # Jaccard 相似度（字级别）
            record_terms = set(user_text)
            if not record_terms or not query_terms:
                continue
            similarity = len(query_terms & record_terms) / len(query_terms | record_terms)
            if similarity > 0.1:
                scored.append((similarity, record))

        scored.sort(key=lambda x: x[0], reverse=True)
        return [r for _, r in scored[:limit]]

    # ==================== 反思 ====================
    def reflect(self, last_result: Dict) -> Dict:
        """
        反思重检：分析上一步执行结果，提取改进点
        简化版：基于 success 字段 + 错误信息
        """
        reflection = {
            "success": last_result.get("success", False),
            "issues": [],
            "next_action": None
        }

        if not last_result.get("success"):
            error = last_result.get("error", "未知错误")
            reflection["issues"].append(error)

            # 常见错误处理策略
            if "unknown tool" in error.lower() or "未知工具" in error:
                reflection["next_action"] = "fallback_to_rule_based"
            elif "冲突" in error:
                reflection["next_action"] = "reschedule_with_alternatives"
            else:
                reflection["next_action"] = "ask_user_for_clarification"

        # 检查是否有未完成的待办 → 提醒
        pending_todos = self.db.get_todos(status="pending")
        if pending_todos:
            # 找 deadline 最近的
            urgents = [t for t in pending_todos if t.get("deadline")]
            if urgents:
                urgents.sort(key=lambda t: t.get("deadline", ""))
                try:
                    nearest_deadline = datetime.fromisoformat(urgents[0]["deadline"])
                    days_left = (nearest_deadline - datetime.now()).days
                    if days_left < 0:
                        reflection["issues"].append(
                            f"⏰ 待办「{urgents[0]['content'][:20]}」已逾期 {abs(days_left):.0f} 天，建议优先处理"
                        )
                    elif days_left <= 2:
                        reflection["issues"].append(
                            f"⚠️ 有紧急待办「{urgents[0]['content'][:20]}」还有 {days_left} 天"
                        )
                except ValueError:
                    pass

        return reflection

    # ==================== 个性化配置 ====================
    def get_user_preferences(self) -> Dict:
        """从历史交互中推断用户偏好"""
        history = self.db.get_recent_interactions(limit=30)

        prefs = {
            "preferred_hour": None,
            "frequent_categories": [],
            "conflict_tolerance": "medium"
        }

        # 统计高频类别
        cat_count: Dict[str, int] = {}
        for r in history:
            intent = r.get("intent", "")
            if intent and intent != "unknown":
                cat_count[intent] = cat_count.get(intent, 0) + 1

        prefs["frequent_categories"] = sorted(cat_count.keys(), key=cat_count.get, reverse=True)[:3]  # type: ignore[arg-type]

        return prefs
