"""
NLU - 自然语言理解模块
解析用户输入，识别意图、实体、时间、优先级
支持规则匹配 + LLM 两种模式（LLM 未配置时降级为规则）
"""

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field, asdict


@dataclass
class ParsedIntent:
    """解析后的意图结构化结果"""
    raw_text: str                     # 原始输入
    intent: str = "unknown"           # 意图类型: create_task / query / update / cancel / unknown
    confidence: float = 0.0           # 置信度 0-1
    tasks: List[Dict[str, Any]] = field(default_factory=list)  # 解析出的结构化任务列表
    needs_clarification: bool = False  # 是否需要追问澄清
    clarification_question: str = ""  # 如果需要追问，问题是什么

    def to_dict(self) -> Dict:
        return asdict(self)


class NLUParser:
    """自然语言解析器"""

    # ===== 时间识别正则 =====
    TIME_PATTERNS = [
        # "下周三" / "本周五" / "下周"
        (r'(下|本)(周(一|二|三|四|五|六|日|天))', 'weekday'),
        (r'(\d+)\s*天之后', 'days_after'),
        (r'(\d+)\s*小时之后', 'hours_after'),
        # 具体日期
        (r'(\d{1,2})月(\d{1,2})[日号]', 'date_cn'),
        (r'(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})[日号]?', 'date_iso'),
        # 时间段
        (r'(\d{1,2}):(\d{2})', 'time_hhmm'),
        # 相对时间
        (r'明天', 'tomorrow'),
        (r'后天', 'day_after_tomorrow'),
        (r'今天', 'today'),
        (r'年底前', 'end_of_year'),
        (r'有空的时候', 'fuzzy'),
    ]

    # ===== 关键词 → 意图映射 =====
    KEYWORD_INTENT_MAP = {
        "create_task": [
            "帮我", "给我", "把", "处理", "搞定", "准备", "做一下", "弄一下",
            "提交", "发送", "发", "安排", "记一下"
        ],
        "query": [
            "查一下", "看看", "多少", "有没有", "齐不齐", "列出来", "汇总", "统计",
            "我有什么", "我还有", "待办", "清单", "吗", "是不是"
        ],
        "update": [
            "延期", "改到", "调整", "提前", "取消", "不用了", "完成了", "好了"
        ],
        "expense": [
            "报销", "账单", "发票", "钱", "花费", "差旅费"
        ],
        "email": [
            "邮件", "发邮件", "发消息", "回复", "给.*发"
        ],
    }

    # ===== 类别映射 =====
    CATEGORY_MAP = {
        "报销": "expense",
        "账单": "expense",
        "发票": "expense",
        "差旅费": "expense",
        "论文": "report",
        "报告": "report",
        "开题": "report",
        "答辩": "report",
        "材料": "general",
        "会议": "meeting",
        "邮件": "email",
        "初稿": "report",
    }

    # ===== 优先级关键词 =====
    PRIORITY_KEYWORDS = {
        "high": ["紧急", "马上", "立刻", "必须", "一定", "尽快", "很重要"],
        "low": ["有空", "方便", "有空的时候", "不急"]
    }

    def parse(self, text: str) -> ParsedIntent:
        """主入口：解析用户输入"""
        text = text.strip()

        # 1. 判断意图类型
        intent = self._detect_intent(text)

        # 2. 提取时间
        deadlines = self._extract_deadlines(text)

        # 3. 检测是否需要澄清
        clarification = self._needs_clarification(text, intent, deadlines)
        if clarification.needs_clarification:
            return clarification

        # 4. 结构化任务
        tasks = self._extract_tasks(text, intent, deadlines)

        # 5. 计算置信度
        confidence = self._calc_confidence(intent, tasks, deadlines)

        return ParsedIntent(
            raw_text=text,
            intent=intent,
            confidence=confidence,
            tasks=tasks,
            needs_clarification=False
        )

    # ==================== 内部方法 ====================
    def _detect_intent(self, text: str) -> str:
        scores: Dict[str, int] = {}
        for intent_type, keywords in self.KEYWORD_INTENT_MAP.items():
            for kw in keywords:
                if re.search(kw, text):
                    scores[intent_type] = scores.get(intent_type, 0) + 1

        if not scores:
            return "unknown"

        # 取最高分的意图
        max_score = max(scores.values())
        top_intents = [k for k, v in scores.items() if v == max_score]

        # query / expense / email / update 意图优先级高于 create_task
        # （因为带问号/查看性质的不会是"创建"）
        high_priority = ["query", "expense", "email", "update"]
        for hp in high_priority:
            if hp in top_intents:
                return hp

        return top_intents[0]

    def _extract_deadlines(self, text: str) -> List[str]:
        """提取截止时间，返回 ISO 格式时间字符串列表"""
        deadlines = []
        now = datetime.now()
        today = now.date()

        # 下N天
        for m in re.finditer(r'(\d+)\s*天之后', text):
            days = int(m.group(1))
            d = today + timedelta(days=days)
            deadlines.append(f"{d.isoformat()}T18:00")

        # 星期几
        weekday_map = {'一': 1, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '日': 7, '天': 7}
        for m in re.finditer(r'(下|本)周(一|二|三|四|五|六|日|天)', text):
            prefix = m.group(1)
            weekday = weekday_map[m.group(2)]
            delta = (weekday - today.weekday()) % 7
            if prefix == "下":
                delta += 7
            if delta == 0:
                delta = 7 if prefix == "下" else 0
            d = today + timedelta(days=delta)
            deadlines.append(f"{d.isoformat()}T18:00")

        # 明天/后天
        if "明天" in text:
            d = today + timedelta(days=1)
            deadlines.append(f"{d.isoformat()}T18:00")
        if "后天" in text:
            d = today + timedelta(days=2)
            deadlines.append(f"{d.isoformat()}T18:00")

        # 具体日期
        for m in re.finditer(r'(\d{1,2})月(\d{1,2})[日号]', text):
            month, day = int(m.group(1)), int(m.group(2))
            try:
                d = datetime(today.year, month, day).date()
                if d < today:
                    d = d.replace(year=today.year + 1)
                deadlines.append(f"{d.isoformat()}T18:00")
            except ValueError:
                pass

        return deadlines

    def _detect_priority(self, text: str) -> str:
        for p, kws in self.PRIORITY_KEYWORDS.items():
            for kw in kws:
                if kw in text:
                    return p
        return "medium"

    def _detect_category(self, text: str) -> str:
        for kw, cat in self.CATEGORY_MAP.items():
            if kw in text:
                return cat
        return "general"

    def _extract_tasks(self, text: str, intent: str, deadlines: List[str]) -> List[Dict]:
        """将自然语言拆分为结构化任务"""
        tasks = []

        # 简单策略：按连接词拆分多个子任务
        connectors = r'[，,；;、并且同时还]'
        parts = re.split(connectors, text)

        priority = self._detect_priority(text)

        if len(parts) == 1 or len(deadlines) == 0:
            # 单任务
            category = self._detect_category(text)
            deadline = deadlines[0] if deadlines else None
            tasks.append({
                "content": text,
                "intent": intent,
                "category": category,
                "priority": priority,
                "deadline": deadline,
                "raw_text": text
            })
        else:
            # 多任务：尝试一对多匹配
            # 先看每个 part 里有没有独立的时间词
            time_word_in_part = [
                any(re.search(p, p_text) for p in [r'下周', r'明天', r'后天', r'\d+月'])
                for p_text in parts
            ]

            for i, part in enumerate(parts):
                part = part.strip()
                if not part:
                    continue

                if time_word_in_part[i]:
                    # 本部分自带时间
                    part_deadline = self._extract_deadlines(part)
                    dl = part_deadline[0] if part_deadline else deadlines[min(i, len(deadlines) - 1)]
                elif i < len(deadlines):
                    dl = deadlines[i]
                else:
                    dl = deadlines[-1]

                category = self._detect_category(part)
                tasks.append({
                    "content": part,
                    "intent": intent,
                    "category": category,
                    "priority": priority,
                    "deadline": dl,
                    "raw_text": part
                })

        return tasks

    def _needs_clarification(self, text: str, intent: str, deadlines: List[str]) -> ParsedIntent:
        """不确定性推理：判断是否需要追问澄清"""
        # 查询/更新/查看类意图一般不需要澄清
        if intent in ("query", "update", "expense", "email"):
            return ParsedIntent(raw_text=text)

        # 模糊时间 → 追问
        if re.search(r'有空的时候|方便的时候|有时间', text) and intent in ("create_task", "unknown"):
            return ParsedIntent(
                raw_text=text,
                intent=intent,
                confidence=0.3,
                needs_clarification=True,
                clarification_question="你提到「有空的时候」，能具体说明是哪件事、最晚什么时候完成吗？"
            )

        # 无时间 + 任务模糊 → 追问
        if not deadlines and intent in ("create_task",):
            if len(text) < 8 or not re.search(r'[，，。；;\n]', text):
                return ParsedIntent(
                    raw_text=text,
                    intent=intent,
                    confidence=0.4,
                    needs_clarification=True,
                    clarification_question=f"我理解你想安排一件事，但缺少时间信息。能补充一下吗？"
                )

        return ParsedIntent(raw_text=text)

    def _calc_confidence(self, intent: str, tasks: List[Dict], deadlines: List[str]) -> float:
        """计算解析置信度"""
        if intent == "unknown":
            return 0.2
        score = 0.5  # 基础分
        score += 0.1 if deadlines else 0       # 有时间 +10%
        score += 0.1 if tasks else 0           # 有任务 +10%
        if len(tasks) >= 2:
            score += 0.1  # 多任务解析 +10%
        return min(score, 0.95)
