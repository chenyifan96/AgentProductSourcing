"""LLM 模块：DeepSeek 客户端与属性抽取。"""

from src.llm.client import ChatResult, LLMClient, LLMConfigError, _load_env_file
from src.llm.extractor import SPEC_FIELDS, SpecExtractor

__all__ = [
    "ChatResult",
    "LLMClient",
    "LLMConfigError",
    "SpecExtractor",
    "SPEC_FIELDS",
    "_load_env_file",
]
