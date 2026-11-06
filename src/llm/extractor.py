"""SpecExtractor：标题+规格 → 结构化属性（FR-M1 属性信号；FR-A4 缺失→null 不猜测）。

Prompt 对齐技术方案 4.2.4；用便宜模型（extract_model）批量跑；
失败降级 → 全 null 字段 + 计数，管线继续（FR-W5）。
"""

from __future__ import annotations

from src.llm.client import LLMClient

SPEC_FIELDS = ("brand", "model", "capacity", "color", "material", "quantity", "style")

_SYSTEM_PROMPT = (
    "你是电商商品信息结构化助手。从商品标题和规格描述中抽取以下字段，"
    "无法确定时填 null，不要猜测：\n"
    "brand(品牌), model(型号), capacity(容量), color(颜色), "
    "material(材质), quantity(数量/规格), style(款式关键词)\n"
    "仅输出 JSON。"
)


class SpecExtractor:
    def __init__(self, client: LLMClient | None = None):
        self.client = client or LLMClient()
        self.degraded_count = 0
        self._cache: dict[str, dict] = {}

    @staticmethod
    def build_messages(title: str, specs_raw: str = "") -> list[dict]:
        return [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": f"标题：{title}\n规格：{specs_raw or '无'}"},
        ]

    def extract(self, title: str, specs_raw: str = "") -> dict:
        """返回 {field: str|None}；同标题命中缓存（成本控制）。"""
        cache_key = f"{title}|{specs_raw}"
        if cache_key in self._cache:
            return dict(self._cache[cache_key])

        doc = self.client.chat_json(self.build_messages(title, specs_raw),
                                    model=self.client.extract_model)
        if doc is None:
            self.degraded_count += 1
            out = {f: None for f in SPEC_FIELDS}
        else:
            out = {f: self._normalize(doc.get(f)) for f in SPEC_FIELDS}
        self._cache[cache_key] = out
        return dict(out)

    @staticmethod
    def _normalize(value) -> str | None:
        """str → 去空格；空 → None；标量 → str；其余（list/dict）→ None。"""
        if value is None:
            return None
        if isinstance(value, str):
            value = value.strip()
            return value or None
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return str(value)
        return None
