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

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import time
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from src.agent.attachment import SUPPORTED_EXTS, parse_attachment
from src.agent.xinban_agent import XinBanAgent
from src.config import (
    ADMIN_PASSWORD, APP_NAME, APP_VERSION, LLM_CONFIG, MODEL_PROFILES,
    has_saved_llm_key, save_llm_state, saved_llm_summary,
)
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

# 仿 IDE 的轻量主题：圆角卡片、留白、低饱和边框
st.markdown(
    """
    <style>
    #MainMenu, footer {visibility: hidden;}
    .block-container {padding-top: 1.4rem; padding-bottom: 2.4rem; max-width: 1180px;}
    .brand {font-size: 1.28rem; font-weight: 700; letter-spacing: -0.02em;}
    .brand-sub {font-size: .74rem; color: #8a8f98; margin: 2px 0 12px;}
    .nav-group {font-size: .72rem; font-weight: 600; color: #9aa0a6;
                letter-spacing: .08em; margin: 16px 0 6px;}
    div[data-testid="stVerticalBlockBorderWrapper"] {
        border-radius: 14px; border-color: #ecedef; background: #fff;
    }
    button[kind="pills"] {border-radius: 9px; font-size: .86rem;}
    div[data-testid="stMetricValue"] {font-size: 1.35rem;}
    section[data-testid="stSidebar"] .block-container {padding-top: .8rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

if "agent" not in st.session_state:
    st.session_state.agent = XinBanAgent(db=init_db())
if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

agent: XinBanAgent = st.session_state.agent


# ==================== 侧边栏 ====================
# 大模型服务预设：Base URL 与默认模型名
LLM_PRESETS = {
    "DeepSeek（推荐）": ("https://api.deepseek.com/v1", "deepseek-chat"),
    "OpenAI": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "通义千问": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
    "智谱 GLM": ("https://open.bigmodel.cn/api/paas/v4", "glm-4-flash"),
    "本地 vLLM / Ollama": ("http://localhost:11434/v1", "qwen2.5:7b"),
}


def _mask_key(key: str) -> str:
    """把 Key 处理成不可还原的掩码形式，用于展示"""
    key = (key or "").strip()
    if not key:
        return "（未填写）"
    if len(key) <= 8:
        return "•" * len(key)
    return f"{key[:3]}{'•' * 8}{key[-4:]}"


def _run_ping() -> None:
    """执行连通性自检，并把完整检查数据存入会话（不保存明文 Key）"""
    t0 = time.perf_counter()
    ping = agent.llm_client.ping()
    ms = int((time.perf_counter() - t0) * 1000)
    conf = agent.llm_client.config
    st.session_state["llm_ping"] = {
        "ok": bool(ping.get("ok")),
        "reply": ping.get("reply", ""),
        "reason": ping.get("reason", ""),
        "latency_ms": ms,
        "model": conf.get("model"),
        "base_url": conf.get("base_url"),
        "temperature": conf.get("temperature"),
        "vision": bool(conf.get("vision")),
        "key_masked": _mask_key(conf.get("api_key")),
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def _short_reason(reason: str) -> str:
    """把冗长的底层报错压缩成一句人话，界面上不出现原始堆栈"""
    text = (reason or "").lower()
    if "401" in text or "authentication" in text or "invalid api key" in text:
        return "Key 无效或已过期"
    if "404" in text or "model_not_found" in text:
        return "模型名或地址不正确"
    if "429" in text or "rate limit" in text:
        return "请求过于频繁，请稍后再试"
    if "timeout" in text or "timed out" in text:
        return "请求超时，网络不通"
    if "connect" in text or "connection" in text or "network" in text:
        return "无法连接服务商"
    if "402" in text or "insufficient" in text or "balance" in text:
        return "账户余额不足"
    return "调用失败"


def _render_ping_result() -> None:
    """只展示自检结论：一行搞定，不铺开任何明细"""
    ping = st.session_state.get("llm_ping")
    if not ping:
        return
    if ping["ok"]:
        st.success(f"✅ 自检通过 · {ping['latency_ms']} ms")
    else:
        st.error(f"❌ 自检失败：{_short_reason(ping.get('reason', ''))}")


def _multi_profile_editor():
    """三档模型档案编辑：快速 / 复杂 / 看图 分别配置"""
    order = [("fast", "快速档"), ("strong", "复杂档"), ("vision", "看图档")]
    tabs = st.tabs([label for _, label in order])
    for tab, (name, label) in zip(tabs, order):
        profile = MODEL_PROFILES[name]
        with tab:
            enabled = st.checkbox("启用该档", value=bool(profile.get("enabled")),
                                  key=f"p_en_{name}")
            st.caption(f"当前 Key：{_mask_key(profile.get('api_key'))}")
            key = st.text_input(
                "API Key（掩码输入）", type="password", placeholder="留空则沿用已保存的 Key",
                key=f"p_key_{name}",
            )
            base_url = st.text_input("Base URL", value=profile.get("base_url", ""),
                                     key=f"p_base_{name}")
            model = st.text_input("模型名", value=profile.get("model", ""),
                                  key=f"p_model_{name}")
            if name == "vision":
                st.caption("需使用支持看图的模型：glm-4v-flash / qwen-vl-plus / gpt-4o-mini")

            if st.button("保存该档", key=f"p_save_{name}", width="stretch"):
                profile["enabled"] = enabled
                profile["base_url"] = base_url.strip()
                profile["model"] = model.strip()
                if key.strip():
                    profile["api_key"] = key.strip()
                if name == "vision":
                    profile["vision"] = True
                agent.refresh_llm()
                save_llm_state(**{k: LLM_CONFIG[k] for k in LLM_CONFIG})
                st.session_state["mode_tip"] = ("ok", f"{label}已保存")
                st.rerun()


def render_mode_console():
    """侧边栏最上方的模式控制台：规则模式 ⇄ 大模型模式"""
    llm_on = agent.mode == "llm"

    if llm_on:
        st.success(f"🤖 大模型模式 · {agent.llm_client.model}")
    else:
        st.warning("⚙️ 规则模式 · 离线可用")

    pick = st.radio(
        "运行模式",
        ["🤖 大模型模式", "⚙️ 规则模式"],
        index=0 if llm_on else 1,
        horizontal=True,
        label_visibility="collapsed",
    )

    tip = st.session_state.pop("mode_tip", None)
    if tip:
        st.success(tip[1]) if tip[0] == "ok" else st.error(tip[1])

    # ---------- 规则模式 ----------
    if pick == "⚙️ 规则模式":
        if llm_on:
            st.caption("切回后会清除本机保存的 Key 与对话上下文。")
            if st.button("确认切回规则模式", width="stretch"):
                agent.disable_llm()
                st.session_state.chat_history = []
                st.session_state.pop("llm_ping", None)
                st.session_state["mode_tip"] = ("ok", "已切回规则模式")
                st.rerun()
        else:
            st.caption("本地规则解析：毫秒级响应、无需网络，支持排程/冲突检测/协商/提醒。")
            if has_saved_llm_key():
                st.caption(f"本机已保存 Key：`{saved_llm_summary()}`")
                if st.button("🔑 用已保存的 Key 连接", width="stretch"):
                    ok = agent.reconfigure_llm()
                    if ok:
                        with st.spinner("正在自检……"):
                            _run_ping()
                        st.session_state["mode_tip"] = ("ok", "已用本机保存的 Key 连接")
                    else:
                        st.session_state["mode_tip"] = (
                            "error", f"连接失败：{agent.llm_client.unavailable_reason}")
                    st.rerun()
        return

    # ---------- 大模型模式 ----------
    if llm_on:
        names = agent.model_router.available_profiles()
        st.caption("已启用档位：" + "、".join(
            f"{MODEL_PROFILES[n]['label']}（{MODEL_PROFILES[n]['model']}）" for n in names
        ))
        st.caption("路由：带图片→看图档 ｜ 长指令/文档→复杂档 ｜ 其余→快速档")

        c1, c2 = st.columns(2)
        if c1.button("🔌 自检", width="stretch"):
            with st.spinner("请求中……"):
                _run_ping()
            st.rerun()
        if c2.button("⏏️ 断开", width="stretch"):
            agent.disable_llm()
            st.session_state.chat_history = []
            st.session_state.pop("llm_ping", None)
            st.session_state["mode_tip"] = ("ok", "已断开模型连接，回到规则模式")
            st.rerun()

        _render_ping_result()

        with st.expander("快速档配置"):
            _llm_connect_form()
        with st.expander("三档模型配置（快速 / 复杂 / 看图）"):
            _multi_profile_editor()
        return

    st.caption("填入一次即可：Key 会保存在本机，下次启动自动加载。")
    _llm_connect_form()
    _render_ping_result()


def _llm_connect_form():
    """模型连接表单：预设 → Key（掩码）→ 高级参数 → 应用并自检"""
    # 上一轮连接成功后清空输入框，避免 Key 残留在界面上
    if st.session_state.pop("clear_key_input", False):
        st.session_state.pop("llm_key_input", None)

    preset = st.selectbox("服务商预设", list(LLM_PRESETS.keys()), key="llm_preset")
    default_base, default_model = LLM_PRESETS[preset]

    api_key = st.text_input(
        "API Key（掩码输入）", type="password", placeholder="••••••••••••",
        key="llm_key_input",
        help="输入时以圆点显示；填入一次后自动保存在本机，下次启动无需重填",
    )
    if api_key:
        st.caption(f"已填入 {len(api_key)} 位 · 掩码预览 `{_mask_key(api_key)}`")

    with st.expander("高级参数", expanded=False):
        base_url = st.text_input("Base URL", value=default_base, key=f"base_{preset}")
        model = st.text_input("模型名", value=default_model, key=f"model_{preset}")
        temperature = st.slider("温度（越低越稳定）", 0.0, 1.5, 0.3, 0.1, key="llm_temp")
        vision = st.checkbox("启用多模态（模型支持看图时勾选）", value=False, key="llm_vision")

    if st.button("🚀 应用并自检", type="primary", width="stretch"):
        if not api_key.strip():
            st.session_state["mode_tip"] = ("error", "请先填入 API Key")
            st.rerun()
        ok = agent.reconfigure_llm(api_key, base_url, model, vision, temperature)
        if not ok:
            st.session_state["mode_tip"] = ("error", f"应用失败：{agent.llm_client.unavailable_reason}")
            st.rerun()
        with st.spinner("正在自检……"):
            _run_ping()
        ping = st.session_state["llm_ping"]
        st.session_state["clear_key_input"] = True
        if ping["ok"]:
            st.session_state["mode_tip"] = ("ok", "Key 已保存，下次启动无需重填")
        st.rerun()


MAIN_PAGES = ["💬 智能助手", "📊 事务看板", "⚠️ 冲突协商", "📈 实验评估"]
SYS_PAGES = ["⚙️ 运行状态", "🔐 管理后台"]
PAGE_HINTS = {
    "💬 智能助手": "用大白话交代事情，我负责排期和落地",
    "📊 事务看板": "待办、日程、账单、邮件都在这儿",
    "⚠️ 冲突协商": "时间撞了别慌，我给几个更顺的时段",
    "📈 实验评估": "跑一组用例，看规则和大模型各有什么表现",
    "⚙️ 运行状态": "模型接没接上、工具都有哪些，一目了然",
    "🔐 管理后台": "翻历史、导数据，需要口令",
}

if "page" not in st.session_state:
    st.session_state.page = MAIN_PAGES[0]


def _nav_item(label: str, active: str) -> None:
    """侧栏导航项：当前页高亮，点击即切换"""
    if st.button(
        label, key=f"nav_{label}", width="stretch",
        type="primary" if label == active else "secondary",
    ):
        st.session_state.page = label
        st.rerun()


with st.sidebar:
    st.markdown(
        f'<div class="brand">🧠 晓办</div>'
        f'<div class="brand-sub">个人事务协同智能体 · v{APP_VERSION}</div>',
        unsafe_allow_html=True,
    )

    # ---- 模式控制台（置于最上方）----
    with st.container(border=True):
        st.markdown("**🎛️ 运行模式**")
        render_mode_console()

    # ---- 分组导航：主功能 / 系统 ----
    page = st.session_state.page

    st.markdown('<div class="nav-group">主功能</div>', unsafe_allow_html=True)
    for _label in MAIN_PAGES:
        _nav_item(_label, page)

    st.markdown('<div class="nav-group">系统</div>', unsafe_allow_html=True)
    for _label in SYS_PAGES:
        _nav_item(_label, page)

    st.caption(PAGE_HINTS.get(page, ""))

    # ---- 数据概览 ----
    st.markdown('<div class="nav-group">数据概览</div>', unsafe_allow_html=True)
    overview = agent.get_overview()
    c1, c2 = st.columns(2)
    c1.metric("待办", len(overview["pending_todos"]))
    c2.metric("今日日程", len(overview["today_calendar"]))
    c1.metric("待报销", len(overview["pending_expenses"]))
    c2.metric("邮件草稿", len(overview["drafts"]))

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
        st.caption(f"响应模型：{raw.get('model') or '规则引擎'}")

        if raw.get("route_reason"):
            st.caption(f"选路依据：{raw['route_reason']}")
        if raw.get("tried") and len(raw.get("tried") or []) > 1:
            st.caption(f"尝试顺序：{' → '.join(raw['tried'])}")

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
        "不替你拍板。时间撞上了，我先把几个更顺的时段摆出来，"
        "每个都说明好在哪、要牺牲什么，你看哪个顺眼就用哪个"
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
    st.subheader("先看原时段行不行")
    st.caption(f"你原本想排在：{data['requested']}")
    conflicts = data["conflicts"]
    if conflicts:
        st.error(f"与 {len(conflicts)} 个日程冲突")
        st.dataframe(
            pd.DataFrame(conflicts)[["title", "start", "end", "priority"]],
            width="stretch", hide_index=True,
        )
    else:
        st.success("该时段空闲，无冲突（仍可参考下方更优方案）")

    st.subheader("再挑一个更合适的时间")
    plans = data["plans"]
    if not plans:
        st.warning("附近暂时排不出空档，试试放宽日期或缩短时长")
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

                if st.button(f"就用这个（{plan['plan_id']}）",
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
                        f"已经排进你的日程了（{plan['label']}），"
                        f"顺手记下你偏好「{window}」",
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
    with st.expander("🔑 填入 API Key（掩码输入，保存到本机后下次自动加载）",
                     expanded=not agent.llm_client.available):
        with st.form("llm_key_form"):
            key = st.text_input("API Key（掩码输入）", type="password", placeholder="••••••••••••")
            c1, c2 = st.columns(2)
            base_url = c1.text_input("Base URL", value="https://api.deepseek.com/v1")
            model = c2.text_input("模型名", value="deepseek-chat")
            vision = st.checkbox("启用多模态（所用模型支持看图时才勾选）", value=False)
            submitted = st.form_submit_button("应用并自检", type="primary")

        if key:
            st.caption(f"已填入 {len(key)} 位 · 掩码预览 `{_mask_key(key)}`")

        if submitted:
            if not key.strip():
                st.warning("请先填入 API Key")
            else:
                ok = agent.reconfigure_llm(key, base_url, model, vision)
                if ok:
                    with st.spinner("正在自检……"):
                        _run_ping()
                    ping = st.session_state["llm_ping"]
                    if ping["ok"]:
                        st.session_state["llm_tip"] = ("ok", "Key 已保存，下次启动无需重填")
                else:
                    st.session_state["llm_tip"] = ("error", f"应用失败：{agent.llm_client.unavailable_reason}")
                st.rerun()

    if agent.llm_client.available:
        st.success(
            f"已配置 API Key（{_mask_key(agent.llm_client.config.get('api_key'))}），"
            "当前走 Function Calling 路径"
        )
        if st.button("🔌 连通性自检"):
            with st.spinner("正在请求模型……"):
                _run_ping()
            st.rerun()
        _render_ping_result()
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


# ==================== 页面 6：管理后台 ====================
def render_admin():
    st.title("🔐 管理后台")
    st.caption(f"数据后端：{agent.db.backend_label}")

    if not st.session_state.get("admin_ok"):
        st.info("查看历史记录与业务数据需要登录。口令由部署者在 Secrets 中配置。")
        pwd = st.text_input("管理口令", type="password", key="admin_pwd")
        if st.button("登录", type="primary"):
            if pwd and pwd == ADMIN_PASSWORD:
                st.session_state["admin_ok"] = True
                st.rerun()
            else:
                st.error("口令不正确")
        st.caption("本地开发默认口令为 `xinban-admin`；云端请设置 Secrets 的 `ADMIN_PASSWORD`。")
        return

    if st.button("退出登录"):
        st.session_state["admin_ok"] = False
        st.session_state.pop("admin_pwd", None)
        st.rerun()

    db = agent.db
    stats = db.admin_stats()

    cols = st.columns(6)
    for col, (table, label) in zip(cols, [
        ("todos", "待办"), ("calendar_tasks", "日程"), ("expenses", "账单"),
        ("email_drafts", "邮件"), ("interactions", "交互记录"), ("preference_events", "偏好事件"),
    ]):
        col.metric(label, stats.get(table, 0))

    if not db.is_postgres:
        st.warning(
            "当前是本地 SQLite，云端重启/休眠后数据会重置。"
            "在 Secrets 里配置 `DATABASE_URL`（Supabase 连接串）即可自动切到云端持久化。"
        )

    tab_hist, tab_data, tab_ops = st.tabs(["📜 交互历史", "🗂 业务数据", "🧰 数据维护"])

    # ---------- 交互历史 ----------
    with tab_hist:
        c1, c2, c3 = st.columns([2, 1, 1])
        keyword = c1.text_input("搜索（用户输入或回复内容）", key="admin_kw")
        only_failed = c2.checkbox("只看失败", key="admin_failed")
        limit = c3.selectbox("条数", [50, 200, 500, 1000], index=1, key="admin_limit")

        rows = db.get_interactions(limit=limit, keyword=keyword, only_failed=only_failed)
        if not rows:
            st.info("没有匹配的记录")
        else:
            df = pd.DataFrame(rows)
            show = df[[c for c in ["id", "created_at", "user_input", "intent", "success", "agent_output"] if c in df.columns]]
            st.dataframe(to_display(show), width="stretch", hide_index=True)
            st.caption(f"共 {len(rows)} 条（最新在前）")

            with st.expander("查看某条详情"):
                rid = st.selectbox("选择记录 ID", [r["id"] for r in rows], key="admin_rid")
                detail = next((r for r in rows if r["id"] == rid), None)
                if detail:
                    st.markdown(f"**用户输入**\n\n{detail.get('user_input')}")
                    st.markdown(f"**智能体回复**\n\n{detail.get('agent_output')}")
                    if detail.get("actions"):
                        st.code(detail["actions"], language="json")
                    if detail.get("feedback"):
                        st.caption(f"反思：{detail['feedback']}")

    # ---------- 业务数据 ----------
    with tab_data:
        table_labels = {
            "todos": "待办", "calendar_tasks": "日程", "expenses": "账单",
            "email_drafts": "邮件草稿", "preference_events": "偏好事件",
        }
        picked = st.selectbox("选择数据表", list(table_labels), key="admin_table",
                              format_func=lambda t: table_labels[t])
        snapshot = db._query(f"SELECT * FROM {picked} ORDER BY id DESC LIMIT 500")
        if snapshot:
            st.dataframe(to_display(pd.DataFrame(snapshot)), width="stretch", hide_index=True)
        else:
            st.info("该表暂无数据")

    # ---------- 数据维护 ----------
    with tab_ops:
        st.subheader("导出备份")
        payload = json.dumps(db.export_snapshot(), ensure_ascii=False, indent=2, default=str)
        st.download_button(
            "⬇️ 下载全库快照（JSON）", data=payload,
            file_name=f"xinban_snapshot_{datetime.now().strftime('%Y%m%d_%H%M')}.json",
            mime="application/json",
        )

        st.subheader("从快照恢复")
        uploaded = st.file_uploader("选择快照文件", type=["json"], key="admin_restore")
        confirm_restore = st.checkbox("我确认：恢复会覆盖现有数据", key="admin_restore_ok")
        if uploaded and confirm_restore and st.button("执行恢复"):
            try:
                written = db.import_snapshot(json.loads(uploaded.getvalue().decode("utf-8")))
                st.success("恢复完成：" + "、".join(f"{k} {v} 条" for k, v in written.items()))
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"恢复失败：{exc}")

        st.divider()
        st.subheader("清空数据（谨慎）")
        clear_target = st.selectbox(
            "要清空的表", db.ADMIN_TABLES, key="admin_clear_table",
            format_func=lambda t: {"todos": "待办", "calendar_tasks": "日程", "expenses": "账单",
                                   "email_drafts": "邮件草稿", "interactions": "交互记录",
                                   "preference_events": "偏好事件"}.get(t, t),
        )
        token = st.text_input("输入“确认清空”以继续", key="admin_clear_token")
        if st.button("🗑 清空该表") and token == "确认清空":
            removed = db.clear_table(clear_target)
            st.success(f"已清空 {removed} 条")
            st.rerun()


# ==================== 路由分发 ====================
if page == "💬 智能助手":
    render_chat()
elif page == "📊 事务看板":
    render_board()
elif page == "⚠️ 冲突协商":
    render_conflict()
elif page == "📈 实验评估":
    render_experiment()
elif page == "🔐 管理后台":
    render_admin()
else:
    render_status()
