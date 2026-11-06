"""T6 真实 DeepSeek API 冒烟（需环境变量 DEEP_SEEK_API_KEY；无密钥自动跳过）。

验证：连通性 / 两个模型名有效 / temperature=0 JSON 输出 / 成本入账（NFR-3/5/7）。
"""

from __future__ import annotations

import os

import pytest

pytestmark = [
    pytest.mark.llm,
    pytest.mark.skipif(not os.environ.get("DEEP_SEEK_API_KEY"),
                       reason="需要环境变量 DEEP_SEEK_API_KEY"),
]


def test_real_extract():
    from src.llm import SpecExtractor
    ext = SpecExtractor()
    out = ext.extract("膳魔师 500ml 316不锈钢 黑色保温杯 现货", specs_raw="容量:500ml;材质:316不锈钢")
    assert set(out).issuperset({"brand", "capacity", "material", "color"})
    assert out.get("capacity") == "500ml"
    assert out.get("brand") == "膳魔师"


def test_real_judge_model_json():
    from src.llm import LLMClient
    client = LLMClient()
    out = client.chat_json(
        [{"role": "user", "content": '返回 JSON：{"ok": true}，不要多余内容。'}],
        model=client.judge_model,
    )
    assert isinstance(out, dict) and out.get("ok") is True


def test_real_cost_logged():
    from src.llm import LLMClient
    client = LLMClient()
    client.chat_json([{"role": "user", "content": '返回 {"ok": 1}'}], model=client.extract_model)
    assert client.cost_total > 0
    assert all(e["prompt_tokens"] > 0 for e in client.cost_log)
