"""
XinBan-Agent 全局配置管理
从 .env 文件读取环境变量，提供类型安全的配置访问
"""

import os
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

# ===== 应用信息 =====
APP_NAME = os.getenv("APP_NAME", "晓办 XinBan-Agent")
APP_VERSION = os.getenv("APP_VERSION", "0.1.0")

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
