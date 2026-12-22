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
            return "检测到图片 → 视觉模型识别，再由文本模型调用工具执行"
        if attachment_context or len(user_input or "") > HEAVY_INPUT_CHARS:
            return "长指令/含文档正文 → 优先复杂任务模型"
        return "短指令 → 优先响应速度"

    # ==================== 视觉转写 ====================
    def describe_images(self, user_input: str,
                        images: List[Dict[str, Any]]) -> str:
        """
        用视觉模型把图片转写成结构化文字（不带工具）

        原因：部分视觉模型不支持函数调用，直接把 tools 传过去会静默忽略，
        导致"能看图但不能办事"。这里先转写，再交给文本模型执行工具。
        """
        client = self.build_client("vision")
        instruction = (
            "你是文档与图片识别助手。请把图片中的信息转写为结构化中文文本，包含：\n"
            "1) 图片类型（发票/收据/截图/表格/文档/照片等）\n"
            "2) 关键字段：金额、日期、发票号或单据编号、人名、机构、事项名称\n"
            "3) 与用户指令相关的要点\n"
            "只输出识别到的内容，不要解释、不要推测看不清的部分。"
        )
        if user_input.strip():
            instruction += f"\n用户意图（仅用于聚焦提取重点）：{user_input.strip()}"

        content: List[Dict[str, Any]] = [{"type": "text", "text": instruction}]
        for img in images:
            if img.get("data_url"):
                content.append({"type": "image_url", "image_url": {"url": img["data_url"]}})

        result = client.chat(
            messages=[
                {"role": "system", "content": "你是严谨的图片文字识别助手，只陈述看到的内容。"},
                {"role": "user", "content": content},
            ],
            tools=None,          # 关键：不传工具，避免模型因不支持而忽略
            temperature=0.1,
        )
        return (result.get("content") or "").strip()

    # ==================== 执行 ====================
    def run(self, user_input: str, history: List[Dict[str, str]],
            context: str, attachment_context: str,
            images: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        """
        按计划依次尝试各档位，返回首个成功结果；全部失败则抛出汇总异常。

        带图片时采用两段式：
          1) 视觉档把图片转写成文字（不带工具）
          2) 文本档带着转写结果 + 工具定义去执行真正的操作
        """
        images = images or []
        order = self.plan(user_input, images, attachment_context)
        if not order:
            raise RuntimeError("没有可用的大模型档位（请检查 Key 与启用状态）")

        errors: List[str] = []
        tried: List[str] = []
        vision_model: Optional[str] = None
        vision_text = ""

        # 第一段：视觉转写
        if images and order[0] == "vision":
            tried.append("vision")
            try:
                vision_text = self.describe_images(user_input, images)
                if vision_text:
                    vision_model = MODEL_PROFILES["vision"].get("model")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"vision({MODEL_PROFILES['vision'].get('model')}): {exc}")

        # 组装给执行档的上下文
        extra: List[str] = []
        if attachment_context:
            extra.append(attachment_context)
        if vision_text:
            extra.append(f"【图片识别结果】\n{vision_text}")
        elif images:
            extra.append("【提示】本次未能识别用户上传的图片内容，回答时不得假设图片里的信息，"
                         "并明确告知用户图片未被识别。")
        exec_context = "\n\n".join(extra)

        text_profiles = [n for n in order if n != "vision"]

        # 第二段：文本档带工具执行
        for name in text_profiles:
            tried.append(name)
            agent = LLMAgent(
                self.tool_router, self.build_client(name), safety_check=self.safety_check
            )
            try:
                result = agent.run(
                    user_input,
                    history=history,
                    context=context,
                    attachment_context=exec_context,
                    images=None,
                )
                exec_model = MODEL_PROFILES[name].get("model")
                result["profile"] = "vision" if vision_model else name
                result["model"] = (
                    f"{vision_model} + {exec_model}" if vision_model else exec_model
                )
                result["route_reason"] = self.route_reason(user_input, images, attachment_context)
                result["tried"] = list(tried)
                return result
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{name}({MODEL_PROFILES[name].get('model')}): {exc}")

        # 只配置了视觉档：直接返回转写结果
        if vision_text:
            return {
                "reply": (
                    f"📷 图片内容识别如下：\n\n{vision_text}\n\n"
                    "（当前只配置了视觉模型，未配置可执行工具的文本模型，"
                    "以上仅为识别结果，未创建任何事务）"
                ),
                "tool_calls": [],
                "steps": 1,
                "mode": "llm",
                "profile": "vision",
                "model": vision_model,
                "route_reason": self.route_reason(user_input, images, attachment_context),
                "tried": tried,
            }

        raise RuntimeError("；".join(errors))

