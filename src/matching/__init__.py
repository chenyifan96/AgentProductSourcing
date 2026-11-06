"""匹配模块：四层漏斗 + 确定性规则 + 评测。"""

from src.matching.evaluate import evaluate
from src.matching.funnel import MatchFunnel
from src.matching.rules import (
    attr_conflict,
    attr_similarity,
    build_attrs,
    color_only_diff,
    fuse,
    normalize_attr_value,
    route,
)

__all__ = [
    "MatchFunnel",
    "evaluate",
    "attr_conflict",
    "attr_similarity",
    "build_attrs",
    "color_only_diff",
    "fuse",
    "normalize_attr_value",
    "route",
]
