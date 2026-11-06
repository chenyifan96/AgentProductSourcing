"""DeepSeek 客户端（真实调用，OpenAI 兼容协议）。

设计要点：
- 密钥仅从环境变量读取（NFR-7），支持 .env 文件；绝不硬编码、不落日志
- temperature=0（NFR-5 确定性）
- chat_json：解析失败/接口异常 → 重试 ≤2 → 保守降级返回 None，绝不抛出中断管线（FR-W5）
- 每次调用 token/成本入账（NFR-3，支撑 FR-W7 成本汇报）
- transport 可注入：边界行为测试离线复现（真实客户端是默认实现，非两阶段）
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from src.config import get_config

_DEFAULT_RETRIES = 2  # 重试上限（总尝试 = 1 + retries）


class LLMConfigError(RuntimeError):
    """配置缺陷（如缺少 API Key）——初始化阶段可判定的错误。"""


@dataclass
class ChatResult:
    content: str
    prompt_tokens: int
    completion_tokens: int


def _load_env_file(path: str | Path) -> dict[str, str]:
    """极简 .env 解析：KEY=VALUE 行；已存在的环境变量不覆盖。"""
    env_file = Path(path)
    if not env_file.exists():
        return {}
    loaded: dict[str, str] = {}
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


class LLMClient:
    """DeepSeek OpenAI 兼容客户端：JSON 模式 + 重试降级 + 成本记账。"""

    def __init__(self, config: dict | None = None, transport: Callable[[dict], ChatResult | dict] | None = None,
                 env_file: str | Path = ".env", retry_backoff: float = 0.5,
                 budget_override: float | None = None):
        cfg = (config or get_config())["llm"]
        self.base_url = cfg["base_url"]
        self.api_key_env = cfg["api_key_env"]
        self.judge_model = cfg["judge_model"]
        self.extract_model = cfg["extract_model"]
        self.temperature = float(cfg.get("temperature", 0.0))
        self.pricing = {m: (float(v["in"]), float(v["out"]))
                        for m, v in cfg.get("pricing", {}).items()}
        self.budget = float(budget_override if budget_override is not None else cfg.get("budget_per_run", 10.0))
        self._env_file = env_file
        self._retry_backoff = retry_backoff
        # transport(kwargs) -> {"content", "prompt_tokens", "completion_tokens"}；None=真实 OpenAI SDK
        self._transport = transport or self._openai_transport
        # 记账
        self.cost_log: list[dict] = []
        self.degraded_count = 0
        self._loaded_env: dict[str, str] | None = None

    # ---------- 密钥 ----------

    def _resolve_api_key(self) -> str:
        if self._loaded_env is None:
            self._loaded_env = _load_env_file(self._env_file)
        key = os.environ.get(self.api_key_env)
        if not key:
            raise LLMConfigError(
                f"缺少 API Key：请设置环境变量 {self.api_key_env}（或写入 {self._env_file}）"
            )
        return key

    # ---------- 真实 transport ----------

    def _openai_transport(self, kwargs: dict) -> dict:
        from openai import OpenAI  # 延迟导入：离线测试不依赖网络

        client = OpenAI(api_key=self._resolve_api_key(), base_url=self.base_url)
        resp = client.chat.completions.create(**kwargs)
        usage = resp.usage
        return {
            "content": resp.choices[0].message.content or "",
            "prompt_tokens": getattr(usage, "prompt_tokens", 0) or 0,
            "completion_tokens": getattr(usage, "completion_tokens", 0) or 0,
        }

    # ---------- 对外 API ----------

    def chat_json(self, messages: list[dict], model: str | None = None,
                  retries: int = _DEFAULT_RETRIES) -> dict | None:
        """请求 JSON 输出并解析。全部尝试失败 → 记降级并返回 None（不抛出）。"""
        kwargs = {
            "model": model or self.extract_model,
            "messages": self._ensure_json_hint(messages),
            "temperature": self.temperature,
            "response_format": {"type": "json_object"},
        }
        last_error = ""
        for attempt in range(1 + retries):
            try:
                result = self._transport(kwargs)
                content = result["content"]
                self._record(model=kwargs["model"], result=result, ok=True)
                parsed = self._parse_json(content)
                if isinstance(parsed, dict):
                    return parsed
                last_error = f"non_dict_json: {content[:60]!r}"
            except Exception as e:  # noqa: BLE001 — 接口/解析失败统一走重试降级
                last_error = f"{type(e).__name__}: {e}"
                self._record(model=kwargs["model"], result=None, ok=False, error=last_error)
            if attempt < retries and self._retry_backoff:
                time.sleep(self._retry_backoff)
        self.degraded_count += 1
        return None

    # ---------- 内部 ----------

    @staticmethod
    def _ensure_json_hint(messages: list[dict]) -> list[dict]:
        """DeepSeek json_object 模式要求 prompt 含 'json' 字样，否则 400——自动兜底。"""
        if any("json" in str(m.get("content", "")).lower() for m in messages):
            return list(messages)
        return [{"role": "system", "content": "Output valid JSON only."}, *messages]

    @staticmethod
    def _parse_json(content: str):
        """容忍 ```json 围栏与前后噪声文本。"""
        content = content.strip()
        fenced = re.search(r"```(?:json)?\s*(.+?)\s*```", content, re.DOTALL)
        if fenced:
            content = fenced.group(1)
        try:
            return json.loads(content)
        except ValueError:
            brace = re.search(r"\{.*\}", content, re.DOTALL)
            return json.loads(brace.group(0)) if brace else None

    def _record(self, model: str, result: dict | None, ok: bool, error: str = "") -> None:
        pt = (result or {}).get("prompt_tokens", 0)
        ct = (result or {}).get("completion_tokens", 0)
        price_in, price_out = self.pricing.get(model, (0.0, 0.0))
        cost = pt / 1e6 * price_in + ct / 1e6 * price_out
        self.cost_log.append({
            "model": model, "prompt_tokens": pt, "completion_tokens": ct,
            "cost": round(cost, 6), "ok": ok, "error": error,
        })

    @property
    def cost_total(self) -> float:
        return round(sum(e["cost"] for e in self.cost_log), 6)

    @property
    def over_budget(self) -> bool:
        return self.cost_total > self.budget

    @property
    def calls(self) -> int:
        return len(self.cost_log)
