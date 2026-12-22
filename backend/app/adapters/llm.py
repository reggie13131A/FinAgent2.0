"""模型适配器：可配置的 DeepSeek（OpenAI 兼容）入口；密钥只从服务端环境读取。"""
from __future__ import annotations

from typing import Any

from ..config import Settings


def llm_status(settings: Settings) -> dict[str, Any]:
    return {
        "provider": settings.llm_provider,
        "enabled": settings.llm_enabled,
        "model": settings.deepseek_model if settings.llm_enabled else None,
        "model_config_id": settings.model_config_id,
        "demo_offline_available": True,
        "note": "密钥只从服务端环境读取；DEMO 演示公司始终使用离线演示研究员（虚构材料）；真实公司需配置密钥后使用 DeepSeek。",
    }


def get_chat_model(settings: Settings) -> Any:
    """返回 ChatOpenAI 实例（DeepSeek 兼容接口）。未配置密钥时抛出明确错误。"""
    if not settings.llm_enabled:
        raise RuntimeError("未配置模型密钥（LLM_PROVIDER/DEEPSEEK_API_KEY）")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=settings.deepseek_model,
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        temperature=0,
        timeout=60,
        max_retries=0,
    )
