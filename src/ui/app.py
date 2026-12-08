"""
Streamlit 前端 - 晓办 XinBan-Agent 交互界面
字段保持英文 snake_case（与数据库一致），展示层做中文映射（经验教训）
"""

import sys
from pathlib import Path

# 确保项目根目录在 sys.path 中
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import streamlit as st
import pandas as pd
from datetime import datetime

from src.agent.xinban_agent import XinBanAgent
from src.db.database import init_db

# ==================== 中文映射表（展示层专用）====================
PRIORITY_CN = {"high": "高 🔴", "medium": "中 🟡", "low": "低 🟢"}
STATUS_CN = {"pending": "待办", "done": "已完成", "cancelled": "已取消", "draft": "草稿"}
CATEGORY_CN = {
    "general": "通用", "report": "报告/论文", "email": "邮件",
    "expense": "报销/账单", "meeting": "会议", "deadline": "截止"
}

PRIORITY_COLOR = {"high": "🔴", "medium": "🟡", "low": "🟢"}


def to_display(df: pd.DataFrame) -> pd.DataFrame:
    """把英文字段 DataFrame 转换为中文展示 DataFrame"""
    if df.empty:
        return df
    rename_map = {
        "id": "ID",
        "title": "标题", "content": "内容",
        "description": "描述",
        "start_time": "开始", "end_time": "结束",
        "deadline": "截止时间",
        "priority": "优先级", "status": "状态",
        "category": "类别",
        "source_intent": "来源意图",
        "created_at": "创建时间", "updated_at": "更新时间",
        "to_addr": "收件人", "subject": "主题",
        "body": "正文",
        "amount": "金额", "date": "消费日期",
        "invoice_no": "发票号", "note": "备注"
    }
    df = df.rename(columns=rename_map)
    # 映射枚举值
    for col, mapping in [("优先级", PRIORITY_CN), ("状态", STATUS_CN), ("类别", CATEGORY_CN)]:
        if col in df.columns:
            df[col] = df[col].map(lambda x: mapping.get(x, x))
    return df


# ==================== 页面配置 ====================
st.set_page_config(
    page_title="晓办 XinBan-Agent",
    page_icon="🧠",
    layout="wide"
)

# 初始化（只做一次）
if "agent" not in st.session_state:
    st.session_state.agent = XinBanAgent(db=init_db())
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

agent: XinBanAgent = st.session_state.agent


# ==================== 侧边栏：概览 ====================
with st.sidebar:
    st.header("🧠 晓办 · XinBan-Agent")
    st.caption(f"个人事务协同智能体  \nAI Agent 课程大作业")
    st.divider()

    overview = agent.get_overview()

    st.subheader("📋 待办清单")
    todos_df = pd.DataFrame(overview["pending_todos"])
    if not todos_df.empty:
        st.dataframe(to_display(todos_df[["id", "content", "deadline", "priority", "category"]]),
                     use_container_width=True, hide_index=True)
    else:
        st.info("暂无待办 ✨")

    st.divider()
    st.subheader("📅 今日日程")
    cal_df = pd.DataFrame(overview["today_calendar"])
    if not cal_df.empty:
        st.dataframe(to_display(cal_df[["id", "title", "start_time", "end_time", "priority"]]),
                     use_container_width=True, hide_index=True)
    else:
        st.info("今天没有日程 🗓️")

    st.divider()
    st.subheader("💰 待报销")
    exp_df = pd.DataFrame(overview["pending_expenses"])
    if not exp_df.empty:
        st.dataframe(to_display(exp_df[["id", "title", "amount", "date", "invoice_no"]]),
                     use_container_width=True, hide_index=True)
    else:
        st.info("没有待报销的账单")


# ==================== 主区：聊天界面 ====================
st.title("🧠 晓办 · 个人事务协同智能体")
st.caption("用自然语言下达指令，我会帮你安排日程、创建待办、起草邮件、整理报销")

# 预设示例
with st.expander("💡 试试这些示例指令"):
    examples = [
        "下周三前把出差报销搞定，周五前给导师发论文初稿",
        "查一下我有什么待办",
        "明天下午3点帮我安排一个导师会议",
        "周五的报销完不成了，延期到下周二",
        "这周的账单发票齐不齐？",
    ]
    for ex in examples:
        if st.button(ex, key=f"ex_{ex}"):
            st.session_state.chat_history.append({"role": "user", "content": ex})
            with st.spinner("思考中..."):
                result = agent.chat(ex)
            st.session_state.chat_history.append({"role": "assistant", "content": result["reply"], "raw": result})
            st.rerun()

st.divider()

# 聊天记录展示
for msg in st.session_state.chat_history:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])
        if msg["role"] == "assistant" and "raw" in msg:
            with st.expander("🔍 详细信息（执行追踪）"):
                raw = msg["raw"]
                st.write("**意图解析**:", raw.get("intent"))
                st.write("**工具调用链**:", raw.get("actions"))
                if raw.get("execution_results"):
                    st.write("**执行结果**:", raw.get("execution_results"))
                if raw.get("reflection"):
                    st.write("**反思**:", raw.get("reflection"))

# 输入框
if prompt := st.chat_input("告诉我你想安排什么... 例如：下周三前报销"):
    st.session_state.chat_history.append({"role": "user", "content": prompt})
    with st.spinner("思考中..."):
        result = agent.chat(prompt)
    st.session_state.chat_history.append(
        {"role": "assistant", "content": result["reply"], "raw": result}
    )
    st.rerun()


# ==================== 底部：数据管理 Tab ====================
st.divider()
tab1, tab2, tab3 = st.tabs(["📋 所有待办", "📅 所有日程", "📊 历史交互"])

with tab1:
    all_todos = pd.DataFrame(agent.db.get_todos())
    if not all_todos.empty:
        st.dataframe(to_display(all_todos), use_container_width=True, hide_index=True)
    else:
        st.info("暂无数据")

with tab2:
    all_cal = pd.DataFrame(agent.db.get_calendar_tasks())
    if not all_cal.empty:
        st.dataframe(to_display(all_cal), use_container_width=True, hide_index=True)
    else:
        st.info("暂无数据")

with tab3:
    interactions = pd.DataFrame(agent.db.get_recent_interactions(limit=50))
    if not interactions.empty:
        st.dataframe(to_display(interactions), use_container_width=True, hide_index=True)
    else:
        st.info("暂无交互历史")
