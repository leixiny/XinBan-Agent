"""
PreferenceLearner - 偏好学习
记录用户对候选时段方案的采纳行为，反过来调整排程器的偏好权重
课程知识单元：机器学习（在线统计学习 / 权重更新）
"""

from datetime import datetime
from typing import Dict, List

WINDOW_NAMES = ["上午", "下午", "傍晚", "夜间"]


class PreferenceLearner:
    """用采纳记录做增量式权重学习（无监督频率统计）"""

    def __init__(self, db):
        self.db = db

    @staticmethod
    def window_of(dt: datetime) -> str:
        h = dt.hour
        if 5 <= h < 12:
            return "上午"
        if 12 <= h < 17:
            return "下午"
        if 17 <= h < 20:
            return "傍晚"
        return "夜间"

    # ==================== 行为记录 ====================
    def record_adoption(self, start_dt: datetime, plan_id: str = "-") -> str:
        """用户采纳了某个候选方案"""
        window = self.window_of(start_dt)
        self.db.log_preference_event(
            window=window,
            weekday=start_dt.weekday(),
            start_hour=start_dt.hour,
            event=f"adopt:{plan_id}",
        )
        return window

    def record_manual(self, start_dt: datetime) -> str:
        """用户手工指定时间（比采纳方案更能反映真实偏好）"""
        window = self.window_of(start_dt)
        self.db.log_preference_event(
            window=window,
            weekday=start_dt.weekday(),
            start_hour=start_dt.hour,
            event="manual",
        )
        return window

    # ==================== 权重计算 ====================
    def stats(self) -> Dict:
        """各时间窗的采纳次数与占比"""
        events = self.db.get_preference_events(limit=500)
        total = len(events)
        counts = {w: 0 for w in WINDOW_NAMES}
        for e in events:
            w = e.get("window")
            if w in counts:
                counts[w] += 1

        return {
            "total": total,
            "windows": {
                w: {
                    "count": counts[w],
                    "share": round(counts[w] / total, 3) if total else 0.0,
                }
                for w in WINDOW_NAMES
            },
        }

    def get_weights(self) -> Dict[str, float]:
        """
        时间窗 → 排程加权分（范围约 -20 ~ +40）
        基线：四个时间窗均分 25%，高于基线加分、低于基线扣分
        """
        stats = self.stats()
        total = stats["total"]
        if total == 0:
            return {w: 0.0 for w in WINDOW_NAMES}

        weights = {}
        for w in WINDOW_NAMES:
            share = float(stats["windows"][w]["share"])
            bonus = (share - 0.25) * 80
            weights[w] = round(max(-20.0, min(40.0, bonus)), 1)
        return weights

    def summary_lines(self) -> List[str]:
        """给用户看的学习结果说明"""
        stats = self.stats()
        total = stats["total"]
        if total == 0:
            return ["尚无采纳记录：在「冲突协商」页采纳任一方案后，系统会逐步学习你的时间偏好。"]

        lines = [f"已学习 {total} 次采纳行为："]
        for w in WINDOW_NAMES:
            count = stats["windows"][w]["count"]
            if count:
                share = float(stats["windows"][w]["share"])
                lines.append(f"  {w}：{count} 次（{share:.0%}）")

        top = max(WINDOW_NAMES, key=lambda w: stats["windows"][w]["count"])
        if stats["windows"][top]["count"] > total / 4:
            lines.append(f"→ 当前更偏好「{top}」时段，排程会优先考虑。")
        return lines
