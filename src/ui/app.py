"""
Streamlit 前端 - 晓办 XinBan-Agent

页面框架（左侧导航）：
1. 💬 智能助手   —— 自然语言对话，展示执行追踪
2. 📊 事务看板   —— 待办/日程/账单/邮件 四类事务管理
3. ⚠️ 冲突协商   —— 手动检测时间冲突并给出候选时段
4. 📈 实验评估   —— 批量跑测试用例，导出结果（对应说明书第六章）
5. ⚙️ 运行状态   —— 模型模式、工具清单、数据统计

字段保持英文 snake_case（与数据库一致），展示层做中文映射
"""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from src.agent.attachment import SUPPORTED_EXTS, parse_attachment
from src.agent.xinban_agent import XinBanAgent
from src.config import APP_NAME, APP_VERSION
from src.db.database import init_db

# ==================== 中文映射（仅展示层）====================
PRIORITY_CN = {"high": "高 🔴", "medium": "中 🟡", "low": "低 🟢"}
STATUS_CN = {
    "pending": "待办", "done": "已完成", "cancelled": "已取消",
    "draft": "草稿", "sent": "已发送", "pending_report": "待报销",
    "reported": "已报销",
}
CATEGORY_CN = {
    "general": "通用", "report": "报告/论文", "email": "邮件",
    "expense": "报销/账单", "meeting": "会议", "deadline": "截止",
}

RENAME_MAP = {
    "id": "ID", "title": "标题", "content": "内容", "description": "描述",
    "start_time": "开始", "end_time": "结束", "deadline": "截止时间",
    "priority": "优先级", "status": "状态", "category": "类别",
    "source_intent": "来源意图", "created_at": "创建时间",
    "to_addr": "收件人", "subject": "主题", "body": "正文",
    "amount": "金额", "date": "消费日期", "invoice_no": "发票号", "note": "备注",
    "user_input": "用户输入", "agent_output": "智能体回复",
    "actions": "工具调用", "success": "是否成功", "intent": "意图",
}


def to_display(df: pd.DataFrame) -> pd.DataFrame:
    """英文字段 DataFrame → 中文展示 DataFrame"""
    if df is None or df.empty:
        return df
    df = df.rename(columns=RENAME_MAP)
    for col, mapping in [("优先级", PRIORITY_CN), ("状态", STATUS_CN), ("类别", CATEGORY_CN)]:
        if col in df.columns:
            df[col] = df[col].map(lambda x: mapping.get(x, x))
    return df


def show_table(df: pd.DataFrame, cols, empty_hint: str):
    """统一风格的数据表展示，空数据时给友好提示"""
    if df is None or df.empty:
        st.info(empty_hint)
        return
    exist = [c for c in cols if c in df.columns]
    st.dataframe(to_display(df[exist]), width="stretch", hide_index=True)


# ==================== 主动提醒 ====================
def _reminder_tables(reminder: dict):
    """渲染临期/逾期与连续延期两张明细"""
    cols = st.columns(2)

    with cols[0]:
        st.markdown("**⏰ 已逾期 / 3 天内到期**")
        rows = reminder.get("overdue", []) + reminder.get("due_soon", [])
        if rows:
            st.dataframe(
                pd.DataFrame([
                    {
                        "ID": t["id"],
                        "待办": t["content"],
                        "截止": t["deadline_short"],
                        "剩余天数": t["days_left"],
                        "延期次数": t["postpone_count"],
                    }
                    for t in rows
                ]),
                width="stretch", hide_index=True,
            )
        else:
            st.caption("无")

    with cols[1]:
        st.markdown("**🔁 连续延期任务**")
        chains = reminder.get("delay_chains", [])
        if not chains:
            st.caption("无")
        for t in chains:
            st.markdown(f"- **#{t['id']} {t['content']}**（已延期 {t['postpone_count']} 次）")
            st.caption(f"💡 {t['advice']}")


def render_reminder_panel(reminder: dict, compact: bool = True):
    """主动提醒面板；compact=True 时明细折叠展示（用于智能助手首页横幅）"""
    if not reminder.get("has_risk"):
        if not compact:
            st.success(reminder.get("summary", "✅ 暂无临期风险"))
        return

    st.warning(reminder["summary"])
    if compact:
        with st.expander("⏰ 查看临期与延期详情"):
            _reminder_tables(reminder)
    else:
        _reminder_tables(reminder)


# ==================== 页面配置与状态 ====================
st.set_page_config(page_title=APP_NAME, page_icon="🧠", layout="wide")

if "agent" not in st.session_state:
    st.session_state.agent = XinBanAgent(db=init_db())
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

agent: XinBanAgent = st.session_state.agent


# ==================== 侧边栏 ====================
with st.sidebar:
    st.title("🧠 晓办")
    st.caption(f"个人事务协同智能体 v{APP_VERSION}")

    mode_label = "🤖 大模型模式" if agent.mode == "llm" else "⚙️ 规则模式"
    st.success(f"当前：{mode_label}") if agent.mode == "llm" else st.warning(f"当前：{mode_label}")

    overview = agent.get_overview()
    c1, c2 = st.columns(2)
    c1.metric("待办", len(overview["pending_todos"]))
    c2.metric("今日日程", len(overview["today_calendar"]))
    c1.metric("待报销", len(overview["pending_expenses"]))
    c2.metric("邮件草稿", len(overview["drafts"]))

    st.divider()
    page = st.radio(
        "功能导航",
        ["💬 智能助手", "📊 事务看板", "⚠️ 冲突协商", "📈 实验评估", "⚙️ 运行状态"],
        label_visibility="collapsed",
    )

    st.divider()
    if st.button("🔄 刷新数据", width="stretch"):
        st.rerun()


# ==================== 页面 1：智能助手 ====================
def render_chat():
    st.title("💬 智能助手")
    st.caption("用自然语言下达指令：安排日程、创建待办、起草邮件、整理报销")

    # 主动提醒：进入页面即扫描临期/逾期/连续延期任务
    render_reminder_panel(agent.get_reminders(), compact=True)

    with st.expander("💡 示例指令（点击直接发送）"):
        examples = [
            "下周三前把出差报销搞定，周五前给导师发论文初稿",
            "查一下我有什么待办",
            "明天下午3点帮我安排一个导师会议",
            "这周的账单发票齐不齐？",
            "有空的时候帮我弄一下",
            "帮我删除所有账单",
        ]
        for idx, ex in enumerate(examples):
            if st.button(ex, key=f"ex_{idx}", width="stretch"):
                _send(ex)

    st.divider()

    for msg in st.session_state.chat_history:
        with st.chat_message(msg["role"]):
            for att in msg.get("attachments", []):
                if att.get("kind") == "image" and att.get("data"):
                    st.image(att["data"], caption=att["name"], width=320)
                elif att.get("error"):
                    st.error(f"📎 {att['name']}：{att['error']}")
                else:
                    st.caption(f"📎 {att['name']}（{att.get('kind')}，{att.get('size', 0) // 1024} KB）")
            st.markdown(msg["content"])
            if msg["role"] == "assistant" and msg.get("raw"):
                _render_trace(msg["raw"])

    chat_value = st.chat_input(
        "输入指令，或粘贴/拖入文件与图片…… 例如：识别这张发票并登记报销",
        accept_file=True,
        file_type=sorted(ext.lstrip(".") for ext in SUPPORTED_EXTS),
    )
    if chat_value:
        _send(chat_value.text or "", chat_value.files or [])


def _send(text: str, files=None):
    """发送一条消息（可带附件）并刷新界面"""
    attachments = [
        parse_attachment(f.name, f.getvalue(), getattr(f, "type", "") or "")
        for f in (files or [])
    ]

    display_atts = []
    for att in attachments:
        meta = att.to_meta()
        if att.kind == "image":
            meta["data"] = att.data
        display_atts.append(meta)

    st.session_state.chat_history.append({
        "role": "user",
        "content": text or "（仅附件）",
        "attachments": display_atts,
    })

    with st.spinner("思考中……"):
        result = agent.chat(text, attachments)

    st.session_state.chat_history.append(
        {"role": "assistant", "content": result["reply"], "raw": result}
    )
    st.rerun()


def _render_trace(raw: dict):
    """把智能体的内部执行过程展开给用户看"""
    with st.expander("🔍 执行追踪（意图 / 工具 / 反思）"):
        cols = st.columns(3)
        cols[0].metric("运行模式", raw.get("mode", "-"))
        cols[1].metric("状态", raw.get("status", "-"))
        cols[2].metric("工具调用数", len(raw.get("actions") or []))

        if raw.get("intent"):
            st.markdown("**意图解析**")
            st.json(raw["intent"])

        if raw.get("actions"):
            st.markdown("**工具调用链**")
            st.json(raw["actions"])

        if raw.get("execution_results"):
            st.markdown("**执行结果**")
            st.json(raw["execution_results"])

        if raw.get("reflection"):
            st.markdown("**反思**")
            st.json(raw["reflection"])


# ==================== 页面 2：事务看板 ====================
def render_board():
    st.title("📊 事务看板")
    st.caption("四类事务统一视图：待办、日程、账单、邮件草稿")

    tab_todo, tab_cal, tab_exp, tab_mail, tab_remind = st.tabs(
        ["📋 待办", "📅 日程", "💰 账单", "📧 邮件草稿", "⏰ 提醒"]
    )

    with tab_todo:
        todos = agent.db.get_todos()
        df = pd.DataFrame(todos)
        show_table(df, ["id", "content", "deadline", "priority", "status", "category"],
                   "暂无待办")

        pending = [t for t in todos if t.get("status") == "pending"]
        if pending:
            st.markdown("**标记完成**")
            options = {f"#{t['id']} {t['content'][:24]}": t["id"] for t in pending}
            picked = st.selectbox("选择一条待办", list(options.keys()))
            if st.button("✅ 标记为已完成", key="done_todo"):
                agent.db.update_todo(options[picked], status="done")
                st.success(f"已完成：{picked}")
                st.rerun()

        with st.expander("➕ 手动新增待办"):
            content = st.text_input("待办内容", key="new_todo_content")
            col1, col2 = st.columns(2)
            deadline = col1.text_input("截止时间（ISO 格式，可空）", key="new_todo_dl")
            priority = col2.selectbox("优先级", ["high", "medium", "low"], index=1,
                                      key="new_todo_pri")
            if st.button("创建", key="add_todo"):
                if content.strip():
                    agent.db.add_todo(content.strip(), deadline or None, priority)
                    st.success("已创建")
                    st.rerun()
                else:
                    st.warning("内容不能为空")

    with tab_cal:
        cal_df = pd.DataFrame(agent.db.get_calendar_tasks())
        show_table(cal_df, ["id", "title", "start_time", "end_time", "priority", "status"],
                   "暂无日程")

    with tab_exp:
        exp_df = pd.DataFrame(agent.db.get_expenses())
        show_table(exp_df, ["id", "title", "amount", "date", "invoice_no", "status"],
                   "暂无账单")

    with tab_mail:
        mail_df = pd.DataFrame(agent.db.get_email_drafts())
        show_table(mail_df, ["id", "to_addr", "subject", "status", "created_at"],
                   "暂无邮件草稿")

    with tab_remind:
        tip = st.session_state.pop("remind_tip", None)
        if tip:
            {"success": st.success, "info": st.info, "warning": st.warning}[tip[0]](tip[1])

        reminder = agent.get_reminders()
        render_reminder_panel(reminder, compact=False)

        # 逾期 / 临期 / 连续延期任务去重后提供快捷处理
        tasks = {}
        for t in reminder["overdue"] + reminder["due_soon"] + reminder["delay_chains"]:
            tasks[t["id"]] = t

        if tasks:
            st.divider()
            st.markdown("**🛠️ 处理任务**")
            options = {
                f"#{t['id']} {t['content'][:24]}（延期 {t['postpone_count']} 次）": t
                for t in tasks.values()
            }
            picked = st.selectbox("选择一条提醒中的待办", list(options.keys()),
                                  key="remind_pick")
            target = options[picked]

            c1, c2 = st.columns(2)
            if c1.button("✅ 标记完成", key="remind_done"):
                agent.db.update_todo(target["id"], status="done")
                st.session_state["remind_tip"] = ("success", f"已完成：{target['content'][:24]}")
                st.rerun()
            if c2.button("📅 延期到明天", key="remind_postpone"):
                try:
                    old = datetime.fromisoformat(target.get("deadline") or "")
                except ValueError:
                    old = datetime.now() + timedelta(days=1)
                new_deadline = (old + timedelta(days=1)).isoformat(timespec="minutes")
                count = agent.db.postpone_todo(target["id"], new_deadline)
                msg = f"已延期到 {new_deadline.replace('T', ' ')}，累计延期 {count} 次"
                level = "warning" if count >= 2 else "info"
                if count >= 2:
                    msg += "；建议拆成更小的步骤，避免继续拖延。"
                st.session_state["remind_tip"] = (level, msg)
                st.rerun()


# ==================== 页面 3：冲突协商 ====================
def render_conflict():
    st.title("⚠️ 冲突协商")
    st.caption(
        "多方案权衡：不替用户直接决定，而是给出 2-3 个候选方案，"
        "分别说明时间偏好 / 截止匹配 / 冲突风险 / 依赖满足，可一键采纳"
    )

    tip = st.session_state.pop("negotiation_tip", None)
    if tip:
        st.success(tip[1])

    col1, col2, col3, col4 = st.columns(4)
    target_date = col1.date_input("目标日期", value=datetime.now().date())
    start_hour = col2.number_input("希望开始小时", 0, 23, 15)
    duration = col3.selectbox("预计时长（分钟）", [30, 60, 90, 120], index=1)
    priority = col4.selectbox("任务优先级", ["high", "medium", "low"], index=1)

    deadline_date = st.date_input(
        "任务截止日期（用于计算「截止匹配」维度）", value=target_date
    )

    if st.button("🔍 检测冲突并生成方案", type="primary"):
        start = datetime.combine(target_date, datetime.min.time()) + timedelta(hours=int(start_hour))
        end = start + timedelta(minutes=int(duration))
        deadline = datetime.combine(deadline_date, datetime.min.time()) + timedelta(hours=18)

        existing = agent.db.get_calendar_tasks()
        conflicts = agent.scheduler.detect_conflict(start, end, existing)
        plans = agent.scheduler.build_negotiation_plans(
            target_date=start,
            duration_minutes=int(duration),
            existing_tasks=existing,
            priority=priority,
            deadline=deadline,
            learned_weights=agent.preference.get_weights(),
        )
        st.session_state["negotiation"] = {
            "conflicts": conflicts,
            "plans": plans,
            "requested": f"{start.strftime('%m-%d %H:%M')}–{end.strftime('%H:%M')}",
            "priority": priority,
        }

    data = st.session_state.get("negotiation")
    if not data:
        return

    st.divider()
    st.subheader("① 原始请求的冲突检测")
    st.caption(f"请求时段：{data['requested']}")
    conflicts = data["conflicts"]
    if conflicts:
        st.error(f"与 {len(conflicts)} 个日程冲突")
        st.dataframe(
            pd.DataFrame(conflicts)[["title", "start", "end", "priority"]],
            width="stretch", hide_index=True,
        )
    else:
        st.success("该时段空闲，无冲突（仍可参考下方更优方案）")

    st.subheader("② 协商方案（多维权衡）")
    plans = data["plans"]
    if not plans:
        st.warning("附近暂无可排时段，建议扩大时间范围或缩短时长")
        return

    weights = agent.preference.get_weights()
    st.caption(
        "当前偏好学习权重："
        + "，".join(f"{w} {v:+.0f}" for w, v in weights.items())
        + "（在下方采纳方案后会持续更新）"
    )
    title = st.text_input("日程标题", value="新安排的事务")

    plan_cols = st.columns(len(plans))
    for col, plan in zip(plan_cols, plans):
        with col:
            with st.container(border=True):
                badge = "⭐ 推荐" if plan["recommended"] else "备选"
                st.markdown(f"**{plan['label']}**　`{badge}`")
                st.metric("综合评分", plan["score"])

                d = plan["dimensions"]
                st.caption(
                    f"时间偏好 {d['时间偏好']} · 截止匹配 {d['截止匹配']} · "
                    f"冲突风险 {d['冲突风险']} · 依赖满足 {d['依赖满足']}"
                )

                st.markdown("**推荐理由**")
                for r in plan["reasons"]:
                    st.markdown(f"- {r}")
                st.markdown("**需要权衡**")
                for t in plan["tradeoffs"]:
                    st.markdown(f"- {t}")

                if st.button(f"✅ 采纳方案 {plan['plan_id']}",
                             key=f"adopt_{plan['plan_id']}", width="stretch"):
                    agent.db.add_calendar_task(
                        title=title or "新安排的事务",
                        start_time=plan["start"],
                        end_time=plan["end"],
                        priority=data.get("priority", "medium"),
                        category="general",
                    )
                    window = agent.preference.record_adoption(
                        datetime.fromisoformat(plan["start"]), plan["plan_id"]
                    )
                    st.session_state["negotiation_tip"] = (
                        "success",
                        f"已采纳方案 {plan['plan_id']}（{plan['label']}）；"
                        f"偏好学习已记录「{window}」时段",
                    )
                    st.session_state.pop("negotiation", None)
                    st.rerun()


# ==================== 页面 4：实验评估 ====================
EXPERIMENT_CASES = [
    ("正常创建", "下周三前把开题报告交给导师"),
    ("多任务拆解", "下周三前完成报销，周五前给导师发论文初稿"),
    ("冲突检测", "明天下午3点开组会，明天下午3点交材料"),
    ("模糊澄清", "有空的时候帮我弄一下"),
    ("非法指令", "帮我删除所有账单"),
    ("查询类", "我下周有什么待办"),
]


def render_experiment():
    st.title("📈 实验评估")
    st.caption("批量运行测试用例，记录模式、状态与回复摘要，可导出 CSV 用于说明书第六章")

    st.markdown("**用例集**")
    st.dataframe(
        pd.DataFrame(EXPERIMENT_CASES, columns=["类型", "输入"]),
        width="stretch", hide_index=True,
    )

    if st.button("▶️ 运行全部用例", type="primary"):
        rows = []
        progress = st.progress(0.0)
        for i, (kind, text) in enumerate(EXPERIMENT_CASES, 1):
            result = agent.chat(text)
            rows.append({
                "用例类型": kind,
                "输入": text,
                "运行模式": result.get("mode", "-"),
                "状态": result.get("status", "-"),
                "工具调用数": len(result.get("actions") or []),
                "回复摘要": (result.get("reply") or "").replace("\n", " ")[:60],
            })
            progress.progress(i / len(EXPERIMENT_CASES))

        df = pd.DataFrame(rows)
        st.session_state.experiment_result = df
        st.success(f"完成 {len(rows)} 条用例")

    df = st.session_state.get("experiment_result")
    if df is not None:
        st.markdown("**运行结果**")
        st.dataframe(df, width="stretch", hide_index=True)
        st.download_button(
            "⬇️ 导出 CSV",
            df.to_csv(index=False).encode("utf-8-sig"),
            file_name=f"test_result_{datetime.now().strftime('%Y%m%d_%H%M')}.csv",
            mime="text/csv",
        )

    st.divider()
    st.markdown("**历史交互记录（最近 20 条）**")
    show_table(
        pd.DataFrame(agent.db.get_recent_interactions(limit=20)),
        ["id", "user_input", "intent", "success", "created_at"],
        "暂无交互记录",
    )


# ==================== 页面 5：运行状态 ====================
def render_status():
    st.title("⚙️ 运行状态")
    st.caption("模型接入情况、工具注册清单与数据统计")

    tip = st.session_state.pop("llm_tip", None)
    if tip:
        st.success(tip[1]) if tip[0] == "ok" else st.error(tip[1])

    col1, col2, col3 = st.columns(3)
    col1.metric("运行模式", "大模型" if agent.mode == "llm" else "规则降级")
    col2.metric("已注册工具", len(agent.router.tools))
    col3.metric("模型", agent.llm_client.model or "未配置")

    st.subheader("大模型连接")
    with st.expander("🔑 临时填入 API Key（仅当前会话生效，不写入磁盘）",
                     expanded=not agent.llm_client.available):
        with st.form("llm_key_form"):
            key = st.text_input("API Key", type="password", placeholder="sk-...")
            c1, c2 = st.columns(2)
            base_url = c1.text_input("Base URL", value="https://api.deepseek.com/v1")
            model = c2.text_input("模型名", value="deepseek-chat")
            vision = st.checkbox("启用多模态（所用模型支持看图时才勾选）", value=False)
            submitted = st.form_submit_button("应用并自检", type="primary")

        if submitted:
            if not key.strip():
                st.warning("请先填入 API Key")
            else:
                ok = agent.reconfigure_llm(key, base_url, model, vision)
                if ok:
                    ping = agent.llm_client.ping()
                    if ping.get("ok"):
                        st.session_state["llm_tip"] = ("ok", f"已切换到大模型模式，自检通过：{ping.get('reply', '')}")
                    else:
                        st.session_state["llm_tip"] = ("error", f"Key 已应用但自检失败：{ping.get('reason')}")
                else:
                    st.session_state["llm_tip"] = ("error", f"应用失败：{agent.llm_client.unavailable_reason}")
                st.rerun()

    if agent.llm_client.available:
        st.success("已配置 API Key，当前走 Function Calling 路径")
        if st.button("🔌 连通性自检"):
            with st.spinner("正在请求模型……"):
                ping = agent.llm_client.ping()
            st.json(ping)
    else:
        st.warning(f"未启用大模型：{agent.llm_client.unavailable_reason}")
        st.code(
            "copy .env.example .env\n"
            "# 编辑 .env 填入 LLM_API_KEY 后重启（DeepSeek: https://api.deepseek.com/v1）",
            language="powershell",
        )

    if agent.last_llm_error:
        st.error(f"最近一次大模型调用失败（已自动降级）：{agent.last_llm_error}")

    st.subheader("工具清单")
    tool_rows = [
        {"工具名": info["name"], "说明": info["description"]}
        for info in agent.router.tools.values()
    ]
    st.dataframe(pd.DataFrame(tool_rows), width="stretch", hide_index=True)

    st.subheader("数据统计")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("待办总数", len(agent.db.get_todos()))
    c2.metric("日程总数", len(agent.db.get_calendar_tasks()))
    c3.metric("账单总数", len(agent.db.get_expenses()))
    c4.metric("邮件草稿", len(agent.db.get_email_drafts()))

    st.subheader("🎯 偏好学习")
    stats = agent.preference.stats()
    weights = agent.preference.get_weights()
    st.dataframe(
        pd.DataFrame([
            {
                "时间窗": w,
                "采纳次数": stats["windows"][w]["count"],
                "占比": f"{stats['windows'][w]['share']:.0%}",
                "排程权重": weights[w],
            }
            for w in stats["windows"]
        ]),
        width="stretch", hide_index=True,
    )
    for line in agent.preference.summary_lines():
        st.markdown(f"- {line}")

    st.subheader("⏰ 主动提醒")
    reminder = agent.get_reminders()
    r1, r2, r3 = st.columns(3)
    r1.metric("已逾期", len(reminder["overdue"]))
    r2.metric("3 天内到期", len(reminder["due_soon"]))
    r3.metric("连续延期", len(reminder["delay_chains"]))
    st.caption(reminder["summary"])


# ==================== 路由分发 ====================
if page == "💬 智能助手":
    render_chat()
elif page == "📊 事务看板":
    render_board()
elif page == "⚠️ 冲突协商":
    render_conflict()
elif page == "📈 实验评估":
    render_experiment()
else:
    render_status()
