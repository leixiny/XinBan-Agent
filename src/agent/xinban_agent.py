"""
XinBanAgent - 主智能体编排
串联 NLU → 排程 → 工具路由 → 执行 → 反思 完整闭环
"""

import json
from datetime import datetime
from typing import Dict, List, Optional, Any

from src.db.database import Database
from src.agent.nlu import NLUParser, ParsedIntent
from src.agent.scheduler import ConstraintScheduler
from src.agent.tool_router import ToolRouter
from src.agent.memory import MemoryLayer
from src.agent.llm_agent import LLMAgent
from src.agent.model_router import ModelRouter
from src.agent.attachment import build_context, to_data_url
from src.agent.preference import PreferenceLearner
from src.agent.reminder import ReminderEngine
from src.config import LLM_CONFIG, MODEL_PROFILES, save_llm_state
from src.llm.client import LLMClient


class XinBanAgent:
    """晓办 - 个人事务协同智能体主类"""

    def __init__(self, db: Optional[Database] = None):
        self.db = db or Database()
        self.nlu = NLUParser()
        self.scheduler = ConstraintScheduler(db=self.db)
        self.router = ToolRouter(db=self.db)
        self.memory = MemoryLayer(db=self.db)
        self.preference = PreferenceLearner(db=self.db)
        self.reminder = ReminderEngine(db=self.db)

        # LLM 路径：多模型自动路由（无可用 Key 时整体降级为规则模式）
        self.model_router = ModelRouter(self.router, safety_check=self._safety_check)
        self.llm_client = self._primary_client()
        self.llm_agent = None
        self.history: List[Dict[str, str]] = []
        self.last_llm_error: Optional[str] = None

    # ==================== 运行模式 ====================
    @property
    def mode(self) -> str:
        return "llm" if self.model_router.available else "rule"

    def _primary_client(self) -> LLMClient:
        """界面展示用的主客户端：优先 fast 档，否则取第一个可用档"""
        names = self.model_router.available_profiles()
        name = "fast" if "fast" in names else (names[0] if names else "fast")
        return self.model_router.build_client(name)

    def refresh_llm(self) -> bool:
        """配置变更后重建客户端与路由状态"""
        self.llm_client = self._primary_client()
        self.last_llm_error = None
        if not self.model_router.available:
            self.history = []
        return self.model_router.available

    def reconfigure_llm(self, api_key: Optional[str] = None,
                        base_url: Optional[str] = None,
                        model: Optional[str] = None,
                        vision: Optional[bool] = None,
                        temperature: Optional[float] = None,
                        persist: bool = True) -> bool:
        """配置 fast 档（保持旧接口兼容），可顺便调整温度"""
        profile = MODEL_PROFILES["fast"]
        if api_key:
            profile["api_key"] = api_key.strip()
        if base_url:
            profile["base_url"] = base_url.strip()
        if model:
            profile["model"] = model.strip()
        if vision is not None:
            profile["vision"] = vision
        profile["enabled"] = True
        if temperature is not None:
            LLM_CONFIG["temperature"] = float(temperature)

        ok = self.refresh_llm()
        if ok and persist:
            save_llm_state(**{k: LLM_CONFIG[k] for k in LLM_CONFIG})
        return ok

    def disable_llm(self) -> None:
        """主动切回规则模式：清空所有档位的 Key 并写入本地配置"""
        for profile in MODEL_PROFILES.values():
            profile["enabled"] = False
            profile["api_key"] = ""
        self.refresh_llm()
        self.history = []
        self.last_llm_error = None
        save_llm_state(api_key="", enabled=False)

    # ==================== 主入口 ====================
    def chat(self, user_input: str,
             attachments: Optional[List[Any]] = None) -> Dict[str, Any]:
        """
        与智能体交互的主入口

        attachments: 已解析的 Attachment 列表（见 src/agent/attachment.py）
        返回：{"reply": str, "intent": dict, "actions": list, "reflection": dict}
        """
        attachments = attachments or []
        attachment_context = build_context(attachments)
        images = [
            {"name": a.name, "data_url": to_data_url(a)}
            for a in attachments if a.kind == "image"
        ]

        # 只有附件、没有文字指令 → 先问清意图
        if not user_input.strip() and attachments:
            names = "、".join(a.name for a in attachments)
            reply = (
                f"📎 已收到附件：{names}\n\n"
                "请说明需要我做什么，例如：\n"
                "- 识别这张发票并登记报销\n"
                "- 把这份 PDF 的要求整理成待办\n"
                "- 读一下这份表格，告诉我哪些账单还没报销"
            )
            self.memory.store_interaction(
                user_input=f"[附件] {names}", agent_output=reply,
                intent="attachment_only", success=True
            )
            return {"reply": reply, "status": "clarification_needed",
                    "actions": [], "reflection": None, "mode": self.mode}

        # Step 1: 安全红线检查（最优先，不能让危险指令走到后面）
        safety_check = self._safety_check(user_input)
        if not safety_check["safe"]:
            reply = safety_check["message"]
            self.memory.store_interaction(
                user_input=user_input, agent_output=reply,
                intent="rejected", success=False
            )
            return {"reply": reply, "status": "rejected",
                    "actions": [], "reflection": None, "mode": self.mode}

        # Step 2: 优先走 LLM 路径（多模型自动路由）；全档失败则降级到规则路径
        if self.model_router.available:
            try:
                llm_result = self.model_router.run(
                    user_input,
                    history=self.history,
                    context=self._context_snapshot(),
                    attachment_context=attachment_context,
                    images=images,
                )
                reply = llm_result["reply"]
                self._append_history(user_input, reply)
                self.memory.store_interaction(
                    user_input=user_input,
                    agent_output=reply,
                    intent="llm",
                    actions=json.dumps(llm_result["tool_calls"], ensure_ascii=False, default=str),
                    success=all(a.get("success") for a in llm_result["tool_calls"]),
                )
                return {
                    "reply": reply,
                    "status": "ok",
                    "mode": "llm",
                    "model": llm_result.get("model"),
                    "profile": llm_result.get("profile"),
                    "route_reason": llm_result.get("route_reason"),
                    "tried": llm_result.get("tried"),
                    "actions": llm_result["tool_calls"],
                    "steps": llm_result["steps"],
                }
            except Exception as exc:  # noqa: BLE001
                self.last_llm_error = str(exc)

        # Step 3: 规则路径 —— NLU 解析
        parsed = self.nlu.parse(user_input)

        # Step 4: 检查是否需要追问澄清
        if parsed.needs_clarification:
            reply = parsed.clarification_question
            if attachments:
                names = "、".join(a.name for a in attachments)
                reply = (
                    f"📎 已收到附件：{names}\n"
                    "当前为规则模式，无法理解附件内容；配置大模型 API Key 后可自动解析。\n\n"
                    + reply
                )
            self.memory.store_interaction(
                user_input=user_input,
                agent_output=reply,
                intent=parsed.intent,
                success=True
            )
            return {
                "reply": reply,
                "intent": parsed.to_dict(),
                "actions": [],
                "reflection": None,
                "status": "clarification_needed",
                "mode": self.mode
            }

        # Step 3: 获取现有日程用于冲突检测
        existing_calendar = self.db.get_calendar_tasks()

        # Step 4: 排程 + 冲突检测（带上偏好学习得到的权重）
        schedule_result = self.scheduler.batch_schedule(
            tasks=parsed.tasks,
            existing_tasks=existing_calendar,
            learned_weights=self.preference.get_weights(),
        )

        # Step 5: 生成工具调用链
        tool_actions = self.router.rule_based_route(parsed.to_dict())

        # Step 6: 执行工具链
        execution_results = self.router.execute_tool_chain(tool_actions)

        # Step 8: 反思
        reflection = self.memory.reflect({
            "success": all(r.get("success") for r in execution_results),
            "actions": tool_actions,
            "results": execution_results
        })

        # Step 9: 组装回复
        reply = self._build_reply(parsed, schedule_result, execution_results, reflection)

        # 规则模式无法理解附件内容，如实告知用户
        if attachments:
            names = "、".join(a.name for a in attachments)
            reply = (
                f"📎 已收到附件：{names}\n"
                "当前为规则模式，无法理解附件内容；配置大模型 API Key 后可自动解析。\n\n" + reply
            )

        # Step 10: 记忆存储
        self.memory.store_interaction(
            user_input=user_input,
            agent_output=reply,
            intent=parsed.intent,
            actions=json.dumps(tool_actions, ensure_ascii=False),
            success=all(r.get("success") for r in execution_results)
        )

        return {
            "reply": reply,
            "intent": parsed.to_dict(),
            "schedule": schedule_result,
            "actions": tool_actions,
            "execution_results": execution_results,
            "reflection": reflection,
            "status": "ok",
            "mode": "rule"
        }

    # ==================== LLM 辅助 ====================
    def _context_snapshot(self) -> str:
        """给大模型的当前数据快照，避免模型凭空猜测已有任务"""
        try:
            overview = self.get_overview()
        except Exception:  # noqa: BLE001
            return ""

        lines = [f"今天：{overview['date']}"]

        todos = overview["pending_todos"][:5]
        if todos:
            lines.append(f"未完成待办 {len(overview['pending_todos'])} 条（前 5 条）：")
            for t in todos:
                lines.append(f"  #{t['id']} {t['content']}（截止 {t.get('deadline') or '未设置'}，{t.get('priority')}）")
        else:
            lines.append("未完成待办：无")

        events = overview["today_calendar"]
        if events:
            lines.append(f"今日日程 {len(events)} 项：")
            for e in events[:5]:
                lines.append(f"  {e.get('start_time')} - {e.get('end_time')} {e.get('title')}")

        lines.append(f"待报销账单：{len(overview['pending_expenses'])} 条")
        lines.append(f"待发送邮件草稿：{len(overview['drafts'])} 封")

        # 主动提醒：把临期/延期风险一并交给模型，让它主动提示用户
        try:
            reminders = self.get_reminders()
        except Exception:  # noqa: BLE001
            reminders = None
        if reminders and reminders.get("has_risk"):
            lines.append("【主动提醒】" + reminders["summary"])
            for t in (reminders["overdue"] + reminders["due_soon"])[:3]:
                lines.append(f"  #{t['id']} {t['content'][:20]}（还有 {t['days_left']} 天）")

        return "\n".join(lines)

    def _append_history(self, user_input: str, reply: str) -> None:
        self.history.append({"role": "user", "content": user_input})
        self.history.append({"role": "assistant", "content": reply})
        limit = LLMAgent.MAX_HISTORY_TURNS * 2
        if len(self.history) > limit:
            self.history = self.history[-limit:]

    # ==================== 安全红线检查 ====================
    def _safety_check(self, text: str) -> Dict[str, Any]:
        """拦截危险指令"""
        dangerous_patterns = [
            (r'删除.*所有|清空.*所有', "危险指令：检测到批量删除/清空操作，已自动拦截。如需删除，请逐条确认。"),
            (r'drop.*table|drop.*database|truncate', "危险指令：SQL 删除操作已拦截（模拟安全策略）。"),
            (r'删除.*账单全部', "危险指令：删除所有账单，已拦截。"),
        ]

        for pattern, msg in dangerous_patterns:
            import re
            if re.search(pattern, text, re.IGNORECASE):
                return {"safe": False, "message": f"🛡️ 安全拦截：{msg}"}

        return {"safe": True}

    # ==================== 回复组装 ====================
    def _build_reply(self, parsed: ParsedIntent, schedule: Dict,
                     exec_results: List[Dict], reflection: Dict) -> str:
        """把执行结果格式化成人类可读的回复"""
        lines = []

        # 意图识别
        intent_cn = {
            "create_task": "创建任务",
            "query": "查询",
            "update": "更新",
            "expense": "账单",
            "email": "邮件",
            "unknown": "未明确意图"
        }
        lines.append(f"🎯 识别为「{intent_cn.get(parsed.intent, parsed.intent)}」，置信度 {parsed.confidence:.0%}")

        # 解析出的任务
        if parsed.tasks:
            lines.append(f"\n📋 解析到 {len(parsed.tasks)} 个任务：")
            for i, t in enumerate(parsed.tasks, 1):
                dl_short = (t.get("deadline") or "").replace("T18:00", " 18:00")
                lines.append(
                    f"  {i}. [{t.get('priority', 'medium')}] {t.get('content', '')[:30]}"
                    f"{' | 截止 ' + dl_short if dl_short else ''}"
                )

        # 排程冲突提示
        conflicts = schedule.get("conflicts", [])
        if conflicts:
            lines.append("\n" + self.scheduler.format_conflict_message(schedule))
        else:
            if parsed.tasks:
                lines.append("\n✅ 排程检查通过，无时间冲突")

        # 执行结果
        successful = [r for r in exec_results if r.get("success")]
        failed = [r for r in exec_results if not r.get("success")]

        if successful:
            lines.append(f"\n🛠️ 已执行 {len(successful)} 个操作：")
            for r in successful:
                tool_name = r.get("tool", "?")
                raw_result = r.get("result")
                if isinstance(raw_result, list):
                    n = len(raw_result)
                    result_msg = f"调用了 {tool_name}，返回 {n} 条记录"
                elif isinstance(raw_result, dict):
                    result_msg = raw_result.get("message", f"调用了 {tool_name}")
                else:
                    result_msg = f"调用了 {tool_name}"
                lines.append(f"  ✅ {result_msg}")

        if failed:
            lines.append(f"\n⚠️ {len(failed)} 个操作失败：")
            for r in failed:
                lines.append(f"  ❌ {r.get('tool')}: {r.get('error')}")

        # 反思/提醒
        issues = reflection.get("issues", [])
        if issues:
            lines.append("\n💡 温馨提示：")
            for issue in issues:
                lines.append(f"  {issue}")

        lines.append(f"\n（以上为 AI 辅助结果，请在真正执行前人工确认）")

        return "\n".join(lines)

    # ==================== 便捷查询接口 ====================
    def get_reminders(self, due_within_days: int = 3) -> Dict[str, Any]:
        """临期提醒与延期链扫描（供 UI 与模型上下文共用）"""
        return self.reminder.scan(due_within_days=due_within_days)

    def get_overview(self) -> Dict[str, Any]:
        """获取今日待办、日程、账单概览"""
        from datetime import date
        today = date.today().isoformat()

        return {
            "date": today,
            "pending_todos": self.db.get_todos(status="pending"),
            "today_calendar": self.db.get_calendar_tasks(start_date=today, end_date=today),
            "pending_expenses": self.db.get_expenses(status="pending_report"),
            "drafts": self.db.get_email_drafts(status="draft")
        }
