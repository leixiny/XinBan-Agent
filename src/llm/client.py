"""
LLMClient - OpenAI 兼容协议的大模型客户端

设计要点：
1. 统一走 OpenAI 兼容接口，DeepSeek / 通义千问 / 智谱GLM / Kimi 等均可直接替换 base_url 使用
2. 未配置 API Key 时不报错，只标记为不可用，由上层自动降级到规则模式
3. 封装 tool_calls 的解析与回填格式，供 Agent 循环使用
"""

import json
from typing import Any, Dict, List, Optional

from src.config import LLM_CONFIG


class LLMClient:
    """OpenAI 兼容风格的大模型客户端"""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = dict(config or LLM_CONFIG)
        self._client = None
        self._error: Optional[str] = None
        self._init_client()

    # ==================== 初始化 ====================
    def _init_client(self) -> None:
        if not self.config.get("enabled", True):
            self._error = "已通过 LLM_ENABLED=false 显式关闭大模型（规则降级模式）"
            return

        api_key = str(self.config.get("api_key") or "").strip()

        # 占位符 / 空值 → 视为未配置，走降级模式
        if not api_key or api_key in ("placeholder-key",) or api_key.startswith("sk-your"):
            self._error = "未配置 LLM_API_KEY（当前为规则降级模式）"
            return

        try:
            from openai import OpenAI

            self._client = OpenAI(
                api_key=api_key,
                base_url=self.config.get("base_url"),
                timeout=float(self.config.get("timeout", 60)),
                max_retries=1,
            )
        except Exception as exc:  # noqa: BLE001
            self._error = f"LLM 客户端初始化失败：{exc}"

    # ==================== 状态 ====================
    @property
    def available(self) -> bool:
        """是否可用（已配置有效 Key 且客户端初始化成功）"""
        return self._client is not None

    @property
    def unavailable_reason(self) -> str:
        return self._error or ""

    @property
    def model(self) -> str:
        return str(self.config.get("model", ""))

    # ==================== 对话 ====================
    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        temperature: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        发起一次对话补全

        返回：
        {
            "content": str,                       # 文本回复（可能为空）
            "tool_calls": [                       # 模型请求调用的工具
                {"id": "...", "name": "...", "arguments": {...}}
            ],
            "assistant_message": {...}            # 可直接回填到 messages 的原始格式
        }
        """
        if not self.available:
            raise RuntimeError(self.unavailable_reason or "LLM 不可用")

        kwargs: Dict[str, Any] = {
            "model": self.config.get("model"),
            "messages": messages,
            "temperature": (
                self.config.get("temperature", 0.3)
                if temperature is None
                else temperature
            ),
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        response = self._client.chat.completions.create(**kwargs)
        message = response.choices[0].message

        content = message.content or ""
        raw_tool_calls = message.tool_calls or []

        tool_calls: List[Dict[str, Any]] = []
        assistant_tool_calls: List[Dict[str, Any]] = []

        for call in raw_tool_calls:
            raw_args = call.function.arguments or "{}"
            try:
                parsed_args = json.loads(raw_args)
            except json.JSONDecodeError:
                parsed_args = {}

            tool_calls.append(
                {
                    "id": call.id,
                    "name": call.function.name,
                    "arguments": parsed_args,
                    "raw_arguments": raw_args,
                }
            )
            assistant_tool_calls.append(
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.function.name,
                        "arguments": raw_args,
                    },
                }
            )

        assistant_message: Dict[str, Any] = {
            "role": "assistant",
            "content": content or None,
        }
        if assistant_tool_calls:
            assistant_message["tool_calls"] = assistant_tool_calls

        return {
            "content": content,
            "tool_calls": tool_calls,
            "assistant_message": assistant_message,
        }

    # ==================== 连通性自检 ====================
    def ping(self) -> Dict[str, Any]:
        """最小成本连通性测试，用于部署前自检"""
        if not self.available:
            return {"ok": False, "reason": self.unavailable_reason}

        try:
            result = self.chat(
                messages=[{"role": "user", "content": "回复两个字：正常"}],
                temperature=0.0,
            )
            return {"ok": True, "reply": result["content"][:50], "model": self.model}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "reason": str(exc)}
