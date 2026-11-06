"""配置加载器（NFR-2：全部阈值/权重/费率/模型档位外部配置化）。

优先级（低→高）：随库 config/config.yaml → 用户 YAML 文件(path) → overrides 字典。
加载后对最终配置做完整性校验（必需段 + 关键不变量），非法配置抛 ConfigError。
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = _PROJECT_ROOT / "config" / "config.yaml"

REQUIRED_SECTIONS = ("match", "profit", "risk", "strategy", "agent", "quality", "demo", "llm")


class ConfigError(Exception):
    """配置缺失或非法。"""


def _deep_merge(base: dict, override: dict) -> dict:
    """递归合并：override 覆盖 base，同级其余键保留。"""
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _read_yaml(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except FileNotFoundError as e:
        raise ConfigError(f"配置文件不存在: {path}") from e
    except yaml.YAMLError as e:
        raise ConfigError(f"配置文件 YAML 语法错误: {path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件顶层必须是映射（key: value）: {path}")
    return data


def _validate(cfg: dict) -> None:
    """校验必需段与关键不变量，错误信息可定位到配置路径。"""
    for sec in REQUIRED_SECTIONS:
        if sec not in cfg:
            raise ConfigError(f"缺少必需配置段: {sec}")

    m = cfg["match"]
    w = m.get("weights", {})
    if abs(sum(w.get(k, 0) for k in ("img", "txt", "attr")) - 1.0) > 1e-9:
        raise ConfigError(f"match.weights 三权重之和必须为 1.0，当前: {w}")
    r = m.get("routing", {})
    if not 0 < r.get("review_min", 0) < r.get("auto_confirm", 1) <= 1:
        raise ConfigError(f"match.routing 需满足 0 < review_min < auto_confirm <= 1，当前: {r}")
    band = m.get("trap_margin_band", [])
    if len(band) != 2 or band[0] >= band[1]:
        raise ConfigError(f"match.trap_margin_band 必须为升序二元组，当前: {band}")

    rk = cfg["risk"]
    rw = rk.get("weights", {})
    if abs(sum(rw.get(k, 0) for k in ("brand", "price", "seller")) - 1.0) > 1e-9:
        raise ConfigError(f"risk.weights 三权重之和必须为 1.0，当前: {rw}")
    if not 0 < rk.get("veto_threshold", 0) <= 1:
        raise ConfigError(f"risk.veto_threshold 必须在 (0, 1]，当前: {rk.get('veto_threshold')}")
    gb = rk.get("grade_bands", {})
    if not 0 <= gb.get("low", 0) < gb.get("high", 1) <= 1:
        raise ConfigError(f"risk.grade_bands 需满足 0 <= low < high <= 1，当前: {gb}")


def load_config(
    path: Path | str | None = None, overrides: dict | None = None
) -> dict[str, Any]:
    """加载配置：默认 ← 用户 YAML(path) ← overrides 深合并，返回校验后的新副本。"""
    cfg = _read_yaml(DEFAULT_CONFIG_PATH)
    if path is not None:
        cfg = _deep_merge(cfg, _read_yaml(Path(path)))
    if overrides:
        cfg = _deep_merge(cfg, overrides)
    _validate(cfg)
    return cfg


_cached: dict[str, Any] | None = None


def get_config() -> dict[str, Any]:
    """运行时配置入口（首次加载后缓存）；测试请显式用 load_config。"""
    global _cached
    if _cached is None:
        _cached = load_config()
    return _cached
