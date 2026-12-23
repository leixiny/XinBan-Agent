"""
数据库封装：本地 SQLite / 云端 PostgreSQL（Supabase）双后端

设计要点：
1. 未配置 DATABASE_URL 时走本地 SQLite，单机开发零依赖
2. 配置 DATABASE_URL 后走 PostgreSQL，数据落到云端，重启/休眠/重新部署都不丢
3. 对上层保持一致：SQL 里的 ? 占位符、lastrowid 语义由适配层翻译，DAO 代码无需改动
"""

import re
import sqlite3
from pathlib import Path
from datetime import datetime, date
from typing import List, Dict, Optional, Any
from contextlib import contextmanager

import src.config as app_config
from src.config import get_db_path

try:  # PostgreSQL 驱动为可选依赖，未安装时自动只用 SQLite
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:  # pragma: no cover
    psycopg2 = None
    RealDictCursor = None


def _to_pg_sql(sql: str) -> str:
    """SQLite 写法 → PostgreSQL 写法（占位符、日期函数、保留字）"""
    sql = sql.replace("?", "%s")
    sql = re.sub(r"\bdate\(\s*(\w+)\s*\)", r"(\1)::date", sql)
    # window 是 PostgreSQL 保留字，作为列名时必须加双引号
    sql = sql.replace("preference_events (window,", 'preference_events ("window",')
    return sql


def _to_pg_ddl(sql: str) -> str:
    """建表语句的方言转换：自增主键、浮点类型、时间戳默认值、保留字列名"""
    sql = sql.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "SERIAL PRIMARY KEY")
    sql = sql.replace(" REAL ", " DOUBLE PRECISION ")
    sql = sql.replace("TEXT DEFAULT CURRENT_TIMESTAMP", "TIMESTAMP DEFAULT CURRENT_TIMESTAMP")
    sql = re.sub(r"\bwindow(\s+)TEXT", r'"window"\1TEXT', sql)
    return sql


class _PGCursor:
    """模拟 sqlite3.Cursor 的最小接口（fetchall / fetchone / lastrowid）"""

    def __init__(self, cur):
        self._cur = cur
        self.lastrowid: Optional[int] = None
        self._rows: List[Dict[str, Any]] = []

    def execute(self, sql: str, params: tuple = ()) -> "_PGCursor":
        head = sql.lstrip().upper()
        if head.startswith("CREATE") or head.startswith("ALTER"):
            sql = _to_pg_ddl(sql)
        sql = _to_pg_sql(sql).rstrip().rstrip(";")

        is_insert = head.startswith("INSERT")
        if is_insert and "RETURNING" not in sql.upper():
            sql += " RETURNING id"

        self._cur.execute(sql, params)
        if self._cur.description:
            self._rows = self._cur.fetchall()
            if is_insert and self._rows:
                self.lastrowid = self._rows[0].get("id")
        return self

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None


class _PGConnection:
    """模拟 sqlite3.Connection 的最小接口（execute + 事务由外层控制）"""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql: str, params: tuple = ()) -> _PGCursor:
        cur = self._conn.cursor(cursor_factory=RealDictCursor)
        return _PGCursor(cur).execute(sql, params)


class Database:
    """数据库管理器（SQLite / PostgreSQL 自适应）"""

    def __init__(self, db_path: Optional[Path] = None):
        dsn = (app_config.DATABASE_URL or "").strip()
        self.dsn = dsn
        self.is_postgres = bool(dsn) and psycopg2 is not None
        self.db_path = db_path or get_db_path()
        self._init_schema()

    @property
    def backend_label(self) -> str:
        if self.is_postgres:
            return "PostgreSQL（云端持久化）"
        if (app_config.DATABASE_URL or "").strip() and psycopg2 is None:
            return "SQLite（已配置数据库地址但缺少 psycopg2，已降级）"
        return "SQLite（本地文件）"

    @contextmanager
    def _connect(self):
        """上下文管理器：安全地获取连接并提交/回滚"""
        if self.is_postgres:
            conn = psycopg2.connect(self.dsn)
            try:
                yield _PGConnection(conn)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
            return

        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ==================== 表结构 ====================
    def _init_schema(self):
        """初始化数据库表"""
        with self._connect() as conn:
            # 日程表（日历）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS calendar_tasks (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    title       TEXT NOT NULL,
                    description TEXT,
                    start_time  TEXT NOT NULL,    -- ISO 格式: '2026-12-10T09:00'
                    end_time    TEXT NOT NULL,
                    priority    TEXT DEFAULT 'medium',  -- high / medium / low
                    status      TEXT DEFAULT 'pending',  -- pending / done / cancelled
                    category    TEXT DEFAULT 'general', -- meeting / deadline / travel / general
                    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at  TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 待办表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS todos (
                    id           INTEGER PRIMARY KEY AUTOINCREMENT,
                    content      TEXT NOT NULL,
                    source_intent TEXT,         -- 原始用户指令（可选）
                    deadline     TEXT,          -- ISO 格式日期
                    priority     TEXT DEFAULT 'medium',
                    status       TEXT DEFAULT 'pending',
                    category     TEXT DEFAULT 'general', -- report / email / expense / general
                    depends_on   INTEGER,       -- 依赖的上一个 todo id
                    result_ref   TEXT,          -- 执行结果引用（如邮件ID、账单ID）
                    created_at   TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at   TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (depends_on) REFERENCES todos(id)
                )
            """)

            # 邮件草稿表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS email_drafts (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    to_addr     TEXT NOT NULL,
                    subject     TEXT NOT NULL,
                    body        TEXT,
                    status      TEXT DEFAULT 'draft',  -- draft / sent / discarded
                    source_task TEXT,                    -- 触发此邮件的原始指令
                    created_at  TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 账单表
            conn.execute("""
                CREATE TABLE IF NOT EXISTS expenses (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    title       TEXT NOT NULL,
                    amount      REAL NOT NULL,
                    category    TEXT,                    -- travel / meal / supply / other
                    date        TEXT NOT NULL,            -- YYYY-MM-DD
                    invoice_no  TEXT,                     -- 发票号
                    status      TEXT DEFAULT 'pending_report', -- pending_report / reported / reimbursed
                    todo_id     INTEGER,                 -- 关联的待办
                    note        TEXT,
                    created_at  TEXT DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (todo_id) REFERENCES todos(id)
                )
            """)

            # 交互记忆表（用于反思）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS interactions (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_input  TEXT NOT NULL,
                    agent_output TEXT,
                    intent      TEXT,                     -- 解析出的意图
                    actions     TEXT,                     -- 执行的工具调用（JSON）
                    success     INTEGER DEFAULT 1,        -- 0=失败 1=成功
                    feedback    TEXT,                     -- 反思/改进点
                    created_at  TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 偏好学习事件表（记录用户采纳的时段，用于调整排程权重）
            conn.execute("""
                CREATE TABLE IF NOT EXISTS preference_events (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    window      TEXT NOT NULL,            -- 上午 / 下午 / 傍晚 / 夜间
                    weekday     INTEGER,                  -- 0=周一 ... 6=周日
                    start_hour  INTEGER,
                    event       TEXT DEFAULT 'adopt',     -- adopt:<方案ID> / manual
                    created_at  TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # 轻量迁移：老库补上延期计数字段（SQLite 不支持 ADD COLUMN IF NOT EXISTS）
            try:
                conn.execute("ALTER TABLE todos ADD COLUMN postpone_count INTEGER DEFAULT 0")
            except Exception:  # 列已存在：SQLite 与 PG 报错类型不同，统一忽略
                pass

    # ==================== 通用 CRUD 辅助 ====================
    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._connect() as conn:
            return conn.execute(sql, params)

    def _query(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(row) for row in rows]

    # ==================== Calendar ====================
    def add_calendar_task(self, title: str, start_time: str, end_time: str,
                          description: str = "", priority: str = "medium",
                          category: str = "general") -> int:
        cur = self._execute(
            "INSERT INTO calendar_tasks (title, description, start_time, end_time, priority, category) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (title, description, start_time, end_time, priority, category)
        )
        return cur.lastrowid

    def get_calendar_tasks(self, start_date: Optional[str] = None,
                           end_date: Optional[str] = None,
                           status: Optional[str] = None) -> List[Dict]:
        sql = "SELECT * FROM calendar_tasks WHERE 1=1"
        params = []
        if start_date:
            sql += " AND date(start_time) >= ?"
            params.append(start_date)
        if end_date:
            sql += " AND date(end_time) <= ?"
            params.append(end_date)
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY start_time ASC"
        return self._query(sql, tuple(params))

    def update_calendar_task(self, task_id: int, **kwargs):
        fields = ", ".join(f"{k} = ?" for k in kwargs)
        values = list(kwargs.values()) + [task_id]
        self._execute(f"UPDATE calendar_tasks SET {fields}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", values)

    # ==================== Todos ====================
    def add_todo(self, content: str, deadline: Optional[str] = None,
                 priority: str = "medium", category: str = "general",
                 source_intent: Optional[str] = None, depends_on: Optional[int] = None) -> int:
        cur = self._execute(
            "INSERT INTO todos (content, deadline, priority, category, source_intent, depends_on) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (content, deadline, priority, category, source_intent, depends_on)
        )
        return cur.lastrowid

    def get_todos(self, status: Optional[str] = None,
                  category: Optional[str] = None,
                  from_deadline: Optional[str] = None) -> List[Dict]:
        sql = "SELECT * FROM todos WHERE 1=1"
        params = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if category:
            sql += " AND category = ?"
            params.append(category)
        if from_deadline:
            sql += " AND deadline >= ?"
            params.append(from_deadline)
        sql += " ORDER BY CASE priority WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, deadline ASC"
        return self._query(sql, tuple(params))

    def update_todo(self, todo_id: int, **kwargs):
        fields = ", ".join(f"{k} = ?" for k in kwargs)
        values = list(kwargs.values()) + [todo_id]
        self._execute(f"UPDATE todos SET {fields}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", values)

    def postpone_todo(self, todo_id: int, new_deadline: str) -> int:
        """延期一条待办：更新截止时间并累加延期次数，返回累计延期次数"""
        self._execute(
            "UPDATE todos SET deadline = ?, postpone_count = COALESCE(postpone_count, 0) + 1, "
            "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_deadline, todo_id)
        )
        rows = self._query("SELECT postpone_count FROM todos WHERE id = ?", (todo_id,))
        return int(rows[0]["postpone_count"] or 0) if rows else 0

    # ==================== Email Drafts ====================
    def add_email_draft(self, to_addr: str, subject: str, body: str,
                        source_task: Optional[str] = None) -> int:
        cur = self._execute(
            "INSERT INTO email_drafts (to_addr, subject, body, source_task) VALUES (?, ?, ?, ?)",
            (to_addr, subject, body, source_task)
        )
        return cur.lastrowid

    def get_email_drafts(self, status: Optional[str] = None) -> List[Dict]:
        sql = "SELECT * FROM email_drafts WHERE 1=1"
        params = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC"
        return self._query(sql, tuple(params))

    # ==================== Expenses ====================
    def add_expense(self, title: str, amount: float, date: str,
                    category: str = "other", invoice_no: Optional[str] = None,
                    todo_id: Optional[int] = None, note: str = "") -> int:
        cur = self._execute(
            "INSERT INTO expenses (title, amount, date, category, invoice_no, todo_id, note) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, amount, date, category, invoice_no, todo_id, note)
        )
        return cur.lastrowid

    def get_expenses(self, status: Optional[str] = None,
                     from_date: Optional[str] = None,
                     to_date: Optional[str] = None) -> List[Dict]:
        sql = "SELECT * FROM expenses WHERE 1=1"
        params = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if from_date:
            sql += " AND date >= ?"
            params.append(from_date)
        if to_date:
            sql += " AND date <= ?"
            params.append(to_date)
        sql += " ORDER BY date DESC"
        return self._query(sql, tuple(params))

    # ==================== Interactions (Memory) ====================
    def log_interaction(self, user_input: str, agent_output: str,
                        intent: str = "", actions: str = "",
                        success: bool = True, feedback: str = "") -> int:
        cur = self._execute(
            "INSERT INTO interactions (user_input, agent_output, intent, actions, success, feedback) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_input, agent_output, intent, actions, 1 if success else 0, feedback)
        )
        return cur.lastrowid

    def get_recent_interactions(self, limit: int = 20) -> List[Dict]:
        return self._query(
            "SELECT * FROM interactions ORDER BY created_at DESC LIMIT ?",
            (limit,)
        )

    # ==================== Preference Events（偏好学习）====================
    def log_preference_event(self, window: str, weekday: Optional[int] = None,
                             start_hour: Optional[int] = None,
                             event: str = "adopt") -> int:
        cur = self._execute(
            "INSERT INTO preference_events (window, weekday, start_hour, event) "
            "VALUES (?, ?, ?, ?)",
            (window, weekday, start_hour, event)
        )
        return cur.lastrowid

    def get_preference_events(self, limit: int = 500) -> List[Dict]:
        return self._query(
            "SELECT * FROM preference_events ORDER BY created_at DESC LIMIT ?",
            (limit,)
        )


    # ==================== 管理后台 ====================
    ADMIN_TABLES = ["calendar_tasks", "todos", "email_drafts",
                    "expenses", "interactions", "preference_events"]

    def admin_stats(self) -> Dict[str, int]:
        """各表行数，用于后台概览"""
        stats = {}
        for table in self.ADMIN_TABLES:
            rows = self._query(f"SELECT COUNT(*) AS n FROM {table}")
            stats[table] = int(rows[0]["n"]) if rows else 0
        return stats

    def get_interactions(self, limit: int = 200, keyword: str = "",
                         only_failed: bool = False) -> List[Dict]:
        """后台用：带关键词与失败筛选的交互历史"""
        sql = "SELECT * FROM interactions WHERE 1=1"
        params: List[Any] = []
        if keyword:
            sql += " AND (user_input LIKE ? OR agent_output LIKE ?)"
            params.extend([f"%{keyword}%", f"%{keyword}%"])
        if only_failed:
            sql += " AND success = 0"
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        return self._query(sql, tuple(params))

    def export_snapshot(self) -> Dict[str, List[Dict]]:
        """导出全库快照（JSON 可序列化），用于备份与迁移"""
        snapshot: Dict[str, List[Dict]] = {}
        for table in self.ADMIN_TABLES:
            snapshot[table] = self._query(f"SELECT * FROM {table} ORDER BY id ASC")
        return snapshot

    def clear_table(self, table: str) -> int:
        """清空指定表（表白名单校验，防止拼接注入）"""
        if table not in self.ADMIN_TABLES:
            raise ValueError(f"不允许操作的表：{table}")
        before = self.admin_stats().get(table, 0)
        self._execute(f"DELETE FROM {table}")
        return before

    def import_snapshot(self, snapshot: Dict[str, List[Dict]]) -> Dict[str, int]:
        """导入快照（先清空再写入），返回各表写入行数"""
        written: Dict[str, int] = {}
        for table, rows in snapshot.items():
            if table not in self.ADMIN_TABLES or not isinstance(rows, list):
                continue
            self.clear_table(table)
            count = 0
            for row in rows:
                cols = [k for k in row if k != "id"]
                if not cols:
                    continue
                placeholders = ", ".join("?" for _ in cols)
                sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders})"
                try:
                    self._execute(sql, tuple(row[c] for c in cols))
                    count += 1
                except Exception:  # noqa: BLE001  单行失败不影响整体
                    continue
            written[table] = count
        return written


def init_db():
    """公开入口：初始化数据库"""
    db = Database()
    # 验证表已创建
    if db.is_postgres:
        db._query("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        print(f"✅ 数据库初始化完成（云端）: {db.backend_label}")
    else:
        db._query("SELECT name FROM sqlite_master WHERE type='table'")
        print(f"✅ 数据库初始化完成: {db.db_path}")
    return db
