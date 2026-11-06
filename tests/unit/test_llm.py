"""T6 LLM 客户端与属性抽取先行测试（FR-W5 降级重试 / NFR-3 成本 / NFR-7 密钥 / FR-A4 不猜测）。

对应 test-plan：TC-W5-01（注入假响应的边界行为）。
约定：边界行为测试全部离线——transport 注入假响应；真实 API 冒烟在 test_llm_smoke.py。
"""

from __future__ import annotations

import json

import pytest

from src.llm import SPEC_FIELDS, LLMClient, SpecExtractor


def _fake_transport(responses: list, capture: list | None = None):
    """按序弹出 responses（str 或 Exception）；capture 记录每次请求 kwargs。"""
    queue = list(responses)

    def transport(kwargs: dict) -> dict:
        if capture is not None:
            capture.append(kwargs)
        item = queue.pop(0) if queue else responses[-1]
        if isinstance(item, Exception):
            raise item
        return {"content": item, "prompt_tokens": 1000, "completion_tokens": 500}

    return transport


MSGS = [{"role": "user", "content": "测试"}]


# ---------- JSON 解析 / 重试 / 降级（TC-W5-01） ----------

class TestChatJson:
    def test_parse_success(self):
        client = LLMClient(transport=_fake_transport(['{"brand": "膳魔师"}']))
        assert client.chat_json(MSGS, model="deepseek-flash") == {"brand": "膳魔师"}
        assert client.calls == 1

    def test_fenced_json_parsed(self):
        fenced = "```json\n{\"brand\": \"倍思\"}\n```"
        client = LLMClient(transport=_fake_transport([fenced]))
        assert client.chat_json(MSGS, model="deepseek-flash") == {"brand": "倍思"}

    def test_retry_then_success(self):
        client = LLMClient(transport=_fake_transport(["不是JSON", "{bad", '{"ok": 1}']), retry_backoff=0)
        assert client.chat_json(MSGS, model="deepseek-flash") == {"ok": 1}
        assert client.calls == 3  # 1 次原始 + 2 次重试

    def test_all_bad_degrades_to_none(self):
        client = LLMClient(transport=_fake_transport(["garbage"] * 5), retry_backoff=0)
        result = client.chat_json(MSGS, model="deepseek-flash")
        assert result is None
        assert client.calls == 3  # 重试上限 ≤2
        assert client.degraded_count == 1

    def test_api_exception_retried_then_degrades(self):
        client = LLMClient(transport=_fake_transport([RuntimeError("rate_limited")] * 5), retry_backoff=0)
        assert client.chat_json(MSGS, model="deepseek-flash") is None
        assert client.calls == 3
        assert client.degraded_count == 1

    def test_non_dict_json_degrades(self):
        client = LLMClient(transport=_fake_transport(['["a", "b"]'] * 5), retry_backoff=0)
        assert client.chat_json(MSGS, model="deepseek-flash") is None


# ---------- 请求构造：温度 0 / 模型名（NFR-5） ----------

class TestRequestBuild:
    def test_temperature_zero_and_model(self):
        capture: list = []
        client = LLMClient(transport=_fake_transport(['{"x": 1}'], capture))
        client.chat_json(MSGS, model="deepseek-flash")
        assert capture[0]["model"] == "deepseek-flash"
        assert capture[0]["temperature"] == 0.0
        assert capture[0]["response_format"] == {"type": "json_object"}

    def test_json_hint_injected_when_missing(self):
        """DeepSeek json_object 模式要求 prompt 含 'json'——无则自动补 system 提示。"""
        capture: list = []
        client = LLMClient(transport=_fake_transport(['{"x": 1}'], capture))
        client.chat_json(MSGS, model="deepseek-flash")
        assert any("json" in m["content"].lower() for m in capture[0]["messages"])

        capture2: list = []
        client2 = LLMClient(transport=_fake_transport(['{"x": 1}'], capture2))
        client2.chat_json([{"role": "user", "content": "返回 JSON {a:1}"}], model="deepseek-flash")
        assert len(capture2[0]["messages"]) == 1  # 已含 json → 不注入


# ---------- 成本记录（NFR-3，支撑 FR-W7） ----------

class TestCostAccounting:
    def test_cost_recorded_per_call(self):
        # config 默认牌价：flash in ¥1.0/M、out ¥2.0/M → (1000/1e6)*1 + (500/1e6)*2 = 0.002
        client = LLMClient(transport=_fake_transport(['{"a": 1}']))
        client.chat_json(MSGS, model="deepseek-flash")
        entry = client.cost_log[-1]
        assert entry["model"] == "deepseek-flash"
        assert entry["prompt_tokens"] == 1000 and entry["completion_tokens"] == 500
        assert entry["cost"] == pytest.approx(0.002)
        assert client.cost_total == pytest.approx(0.002)

    def test_degraded_call_still_costs(self):
        client = LLMClient(transport=_fake_transport(["bad"] * 4), retry_backoff=0)
        client.chat_json(MSGS, model="deepseek-flash")
        assert len(client.cost_log) == 3  # 每次尝试都入账
        assert all(e["cost"] > 0 for e in client.cost_log)

    def test_budget_exceeded_flag(self):
        client = LLMClient(transport=_fake_transport(['{"a": 1}']), budget_override=0.001)
        client.chat_json(MSGS, model="deepseek-flash")
        assert client.over_budget is True


# ---------- 密钥：仅环境变量 + .env（NFR-7） ----------

class TestApiKey:
    def test_env_var_used(self, monkeypatch):
        monkeypatch.setenv("DEEP_SEEK_API_KEY", "sk-test-123")
        client = LLMClient(env_file="/nonexistent/.env")
        assert client._resolve_api_key() == "sk-test-123"

    def test_dotenv_loaded(self, monkeypatch, tmp_path):
        env_file = tmp_path / ".env"
        env_file.write_text("DEEP_SEEK_API_KEY=sk-from-dotenv\n")
        monkeypatch.delenv("DEEP_SEEK_API_KEY", raising=False)
        client = LLMClient(env_file=str(env_file))
        assert client._resolve_api_key() == "sk-from-dotenv"

    def test_env_takes_precedence_over_dotenv(self, monkeypatch, tmp_path):
        env_file = tmp_path / ".env"
        env_file.write_text("DEEP_SEEK_API_KEY=sk-from-dotenv\n")
        monkeypatch.setenv("DEEP_SEEK_API_KEY", sk := "sk-from-env")
        client = LLMClient(env_file=str(env_file))
        assert client._resolve_api_key() == sk

    def test_missing_key_raises_config_error(self, monkeypatch):
        monkeypatch.delenv("DEEP_SEEK_API_KEY", raising=False)
        client = LLMClient(env_file="/nonexistent/.env")
        from src.llm import LLMConfigError
        with pytest.raises(LLMConfigError):
            client._resolve_api_key()


# ---------- SpecExtractor（FR-M1 属性信号 / FR-A4 不猜测） ----------

GOOD = json.dumps({"brand": None, "model": " XYZ-1 ", "capacity": "500ml",
                   "color": "", "material": "316不锈钢", "quantity": 2,
                   "style": None, "extra_key": "dropped"}, ensure_ascii=False)


class TestSpecExtractor:
    def test_extract_normalizes(self):
        ext = SpecExtractor(client=LLMClient(transport=_fake_transport([GOOD])))
        out = ext.extract("保温杯标题", specs_raw="容量:500ml")
        assert set(out) == set(SPEC_FIELDS)
        assert out["model"] == "XYZ-1"        # 去空格
        assert out["quantity"] == "2"         # 数字 → 字符串
        assert out["brand"] is None           # null 保留
        assert out["color"] is None           # 空串 → null
        assert "extra_key" not in out         # 未知字段丢弃

    def test_extract_missing_keys_filled_null(self):
        ext = SpecExtractor(client=LLMClient(transport=_fake_transport(['{"brand": "倍思"}'])))
        out = ext.extract("数据线", specs_raw="")
        assert out["brand"] == "倍思"
        assert all(out[k] is None for k in SPEC_FIELDS if k != "brand")

    def test_extract_prompt_no_guess(self):
        ext = SpecExtractor()
        messages = ext.build_messages("标题", "规格")
        system_user = " ".join(m["content"] for m in messages)
        assert "不要猜测" in system_user
        assert "null" in system_user
        assert "标题" in system_user and "规格" in system_user

    def test_extract_degrades_to_all_null(self):
        ext = SpecExtractor(client=LLMClient(transport=_fake_transport(["bad"] * 4), retry_backoff=0))
        out = ext.extract("模糊标题 无信息")
        assert set(out) == set(SPEC_FIELDS) and all(v is None for v in out.values())
        assert ext.degraded_count == 1

    def test_extract_cached_by_title(self):
        """同标题重复抽取不重复计费（成本控制）。"""
        ext = SpecExtractor(client=LLMClient(transport=_fake_transport([GOOD])))
        a = ext.extract("同一标题", specs_raw="s")
        b = ext.extract("同一标题", specs_raw="s")
        assert a == b
        assert ext.client.calls == 1
