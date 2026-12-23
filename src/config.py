"""
XinBan-Agent 全局配置管理
从 .env 文件读取环境变量，提供类型安全的配置访问
"""

import os
import json
from pathlib import Path
from dotenv import load_dotenv

# 加载 .env
load_dotenv()

# 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ===== 大模型配置 =====
LLM_CONFIG = {
    "api_key": os.getenv("LLM_API_KEY", "placeholder-key"),
    "base_url": os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1"),
    "model": os.getenv("LLM_MODEL", "deepseek-chat"),
    "temperature": float(os.getenv("LLM_TEMPERATURE", "0.3")),
    "timeout": float(os.getenv("LLM_TIMEOUT", "60")),
    "enabled": os.getenv("LLM_ENABLED", "true").lower() in ("1", "true", "yes"),
    "vision": os.getenv("LLM_VISION", "false").lower() in ("1", "true", "yes"),
}

# ===== 数据库 =====
_DB_PATH_ENV = os.getenv("DB_PATH", "./data/xinban.db")
DB_PATH = Path(_DB_PATH_ENV) if Path(_DB_PATH_ENV).is_absolute() else PROJECT_ROOT / _DB_PATH_ENV

# 云端持久化：配置后走 PostgreSQL（Supabase），未配置则用本地 SQLite
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

# 管理后台登录口令（云端从 Secrets 的 ADMIN_PASSWORD 覆盖）
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "xinban-admin")

# ===== 应用信息 =====
APP_NAME = os.getenv("APP_NAME", "晓办 XinBan-Agent")
APP_VERSION = os.getenv("APP_VERSION", "0.1.0")

# ===== 多模型档案（自动路由用）=====
# fast：日常短指令，追求响应速度；strong：长文本/多任务；vision：带图片
MODEL_PROFILES = {
    "fast": {
        "label": "响应优先", "base_url": LLM_CONFIG["base_url"],
        "model": LLM_CONFIG["model"], "api_key": "", "vision": False, "enabled": True,
    },
    "strong": {
        "label": "复杂任务", "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus", "api_key": "", "vision": False, "enabled": False,
    },
    "vision": {
        "label": "看图优先", "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4v-flash", "api_key": "", "vision": True, "enabled": False,
    },
}

# ===== 大模型配置本地持久化 =====
# 用户在界面上填入的 Key 会保存到该文件，下次启动自动加载，无需重复填写
LLM_STATE_PATH = PROJECT_ROOT / "data" / "llm_state.json"


def load_llm_state() -> dict:
    """读取本地保存的模型配置（含多模型档案），存在则覆盖默认值"""
    if not LLM_STATE_PATH.exists():
        return LLM_CONFIG
    try:
        saved = json.loads(LLM_STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return LLM_CONFIG
    if not isinstance(saved, dict):
        return LLM_CONFIG

    # 多模型档案
    profiles = saved.get("profiles")
    if isinstance(profiles, dict):
        for name, profile in profiles.items():
            if name in MODEL_PROFILES and isinstance(profile, dict):
                MODEL_PROFILES[name].update(profile)
    elif saved.get("api_key"):
        # 兼容旧版只存单个 Key 的情况：迁移到 fast 档案
        MODEL_PROFILES["fast"]["api_key"] = saved["api_key"]

    # 旧字段仍保留，作为单模型模式的默认值
    for key in LLM_CONFIG:
        if saved.get(key) not in (None, ""):
            LLM_CONFIG[key] = saved[key]
    return LLM_CONFIG


def save_llm_state(**overrides) -> None:
    """把当前模型配置（含多模型档案）写入本地文件，供下次启动自动加载"""
    state = dict(LLM_CONFIG)
    state.update({k: v for k, v in overrides.items() if k in LLM_CONFIG})
    state["profiles"] = MODEL_PROFILES
    LLM_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    LLM_STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    LLM_CONFIG.update({k: state[k] for k in LLM_CONFIG if k in state})


# 导入时即加载本地保存的配置；云端部署则以 Secrets 为准
load_llm_state()


def has_saved_llm_key() -> bool:
    """本机是否已保存可用的 Key（用于界面提示与一键连接）"""
    if any((p.get("api_key") or "").strip() for p in MODEL_PROFILES.values()):
        return True
    key = (LLM_CONFIG.get("api_key") or "").strip()
    return bool(key) and key != "placeholder-key" and bool(LLM_CONFIG.get("enabled"))


def saved_llm_summary() -> str:
    """返回保存配置的掩码摘要，不暴露明文 Key"""
    profile = MODEL_PROFILES["fast"]
    key = (profile.get("api_key") or LLM_CONFIG.get("api_key") or "").strip()
    masked = f"{key[:3]}••••{key[-4:]}" if len(key) > 8 else "••••"
    return f"{masked} · {profile.get('model')}"


def apply_secret_overrides() -> bool:
    """
    Streamlit Community Cloud 部署时，从 Secrets 注入模型配置

    Secrets 写法（TOML）：
        LLM_API_KEY = "sk-xxx"
        LLM_BASE_URL = "https://api.deepseek.com/v1"
        LLM_MODEL = "deepseek-chat"
        # 可选：视觉档
        VISION_API_KEY = "sk-yyy"
        VISION_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
        VISION_MODEL = "glm-4v-flash"
    """
    try:
        import streamlit as st
        if not st.runtime.exists():   # 非 Streamlit 运行环境（脚本/测试）直接跳过
            return False
        secrets = st.secrets
        # 数据与管理口令（与模型 Key 相互独立，缺失不影响）
        global DATABASE_URL, ADMIN_PASSWORD
        if secrets.get("DATABASE_URL"):
            DATABASE_URL = str(secrets.get("DATABASE_URL")).strip()
        if secrets.get("ADMIN_PASSWORD"):
            ADMIN_PASSWORD = str(secrets.get("ADMIN_PASSWORD")).strip()
        api_key = secrets.get("LLM_API_KEY")
    except Exception:  # noqa: BLE001  未配置 secrets 或运行环境不支持
        return False

    if not api_key:
        return False

    profile = MODEL_PROFILES["fast"]
    profile["api_key"] = str(api_key).strip()
    profile["enabled"] = True
    if secrets.get("LLM_BASE_URL"):
        profile["base_url"] = str(secrets.get("LLM_BASE_URL")).strip()
    if secrets.get("LLM_MODEL"):
        profile["model"] = str(secrets.get("LLM_MODEL")).strip()

    LLM_CONFIG["api_key"] = profile["api_key"]
    LLM_CONFIG["base_url"] = profile["base_url"]
    LLM_CONFIG["model"] = profile["model"]
    LLM_CONFIG["enabled"] = True

    vision_key = secrets.get("VISION_API_KEY")
    if vision_key:
        vision_profile = MODEL_PROFILES["vision"]
        vision_profile["api_key"] = str(vision_key).strip()
        vision_profile["enabled"] = True
        vision_profile["vision"] = True
        if secrets.get("VISION_BASE_URL"):
            vision_profile["base_url"] = str(secrets.get("VISION_BASE_URL")).strip()
        if secrets.get("VISION_MODEL"):
            vision_profile["model"] = str(secrets.get("VISION_MODEL")).strip()

    return True


# 云端部署：若配置了 Secrets，则覆盖本地配置（无 Secrets 时自动跳过）
apply_secret_overrides()


# ===== 系统提示词 =====
SYSTEM_PROMPT = """你是"晓办"，一个专业的个人事务协同智能体。
你的职责：
1. 解析用户的自然语言指令，识别意图、实体、时间、优先级
2. 将指令拆解为结构化任务
3. 检测任务之间的时间冲突并建议解决方案
4. 通过工具调用来完成实际操作

你管理三类工具：
- calendar: 日历/日程管理
- todo: 待办事项管理
- email: 邮件起草与汇总
- expense: 账单与报销管理

⚠️ 安全规则：
- 对模糊指令必须追问澄清，不能自作主张
- 对删除/批量操作等危险指令，先拦截再确认
- 输出使用中文"""


def get_db_path() -> Path:
    """返回数据库的绝对路径，自动创建目录"""
    db_dir = DB_PATH.parent
    db_dir.mkdir(parents=True, exist_ok=True)
    return DB_PATH
