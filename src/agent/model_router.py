"""
ModelRouter - 多模型自动路由

三档档案（见 config.MODEL_PROFILES）：
- fast   响应优先：日常短指令，追求速度与成本
- strong 复杂任务：长文本、带文档正文、多任务混杂
- vision 看图优先：消息里带图片时

路由策略：先按请求特征选首选档位，失败（超时/401/参数错误）自动降级到其余可用档位，
全部失败由上层回落到规则模式。
"""

from typing import Any, Dict, List, Optional

from src.agent.llm_agent import LLMAgent
from src.config import LLM_CONFIG, MODEL_PROFILES
from src.llm.client import LLMClient

# 档位优先级：降级时按此顺序尝试其余档位
FALLBACK_ORDER = ["fast", "strong", "vision"]

# 超过该字数视为"复杂任务"，优先给 strong 档
HEAVY_INPUT_CHARS = 120


class ModelRouter:
    """按请求特征在多模型档案间自动选路"""

    def __init__(self, tool_router, safety_check=None):
        self.tool_router = tool_router
        self.safety_check = safety_check

    # ==================== 档案与客户端 ====================
    def build_client(self, name: str) -> LLMClient:
        """根据档案构建客户端；Key 缺省时回落到全局配置"""
        profile = MODEL_PROFILES.get(name, {})
        config = dict(LLM_CONFIG)
        for field in ("base_url", "model", "vision"):
            if profile.get(field) not in (None, ""):
                config[field] = profile[field]
        config["api_key"] = profile.get("api_key") or LLM_CONFIG.get("api_key")
        config["enabled"] = bool(profile.get("enabled", False))
        return LLMClient(config)

    def available_profiles(self) -> List[str]:
        """返回当前可用（已启用且有 Key）的档位名"""
        names = []
        for name, profile in MODEL_PROFILES.items():
            if not profile.get("enabled"):
                continue
            if self.build_client(name).available:
                names.append(name)
        return names

    @property
    def available(self) -> bool:
        return bool(self.available_profiles())

    @property
    def primary_model(self) -> str:
        """用于界面展示的主模型名"""
        names = self.available_profiles()
        name = "fast" if "fast" in names else (names[0] if names else "fast")
        return MODEL_PROFILES.get(name, {}).get("model", "-")

    # ==================== 选路 ====================
    def plan(self, user_input: str,
             images: Optional[List[Dict[str, Any]]] = None,
             attachment_context: Optional[str] = None) -> List[str]:
        """返回按优先级排列的档位尝试顺序"""
        available = self.available_profiles()
        if not available:
            return []

        has_image = bool(images)
        heavy = len(user_input or "") > HEAVY_INPUT_CHARS or bool(attachment_context)

        if has_image and "vision" in available:
            first = "vision"
        elif heavy and "strong" in available:
            first = "strong"
        elif "fast" in available:
            first = "fast"
        else:
            first = available[0]

        return [first] + [n for n in FALLBACK_ORDER if n in available and n != first]

    def route_reason(self, user_input: str,
                     images: Optional[List[Dict[str, Any]]] = None,
                     attachment_context: Optional[str] = None) -> str:
        """给界面用的一句话选路说明"""
        if images:
            return "检测到图片 → 优先视觉模型"
        if attachment_context or len(user_input or "") > HEAVY_INPUT_CHARS:
            return "长指令/含文档正文 → 优先复杂任务模型"
        return "短指令 → 优先响应速度"

    # ==================== 执行 ====================
    def run(self, user_input: str, history: List[Dict[str, str]],
            context: str, attachment_context: str,
            images: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        按计划依次尝试各档位，返回首个成功结果；全部失败则抛出汇总异常。
        成功结果额外带 profile / model / route_reason 字段，供界面展示。
        """
        order = self.plan(user_input, images, attachment_context)
        if not order:
            raise RuntimeError("没有可用的大模型档位（请检查 Key 与启用状态）")

        errors: List[str] = []
        for name in order:
            agent = LLMAgent(
                self.tool_router, self.build_client(name), safety_check=self.safety_check
            )
            try:
                result = agent.run(
                    user_input,
                    history=history,
                    context=context,
                    attachment_context=attachment_context,
                    images=images,
                )
                result["profile"] = name
                result["model"] = MODEL_PROFILES[name].get("model")
                result["route_reason"] = self.route_reason(user_input, images, attachment_context)
                result["tried"] = [n for n in order[: order.index(name) + 1]]
                return result
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}({MODEL_PROFILES[name].get('model')}): {exc}")

        raise RuntimeError("；".join(errors))
