"""风险评估引擎（FR-R 组）。"""

from src.risk.engine import RiskEngine, composite, grade, veto_check
from src.risk.lexicon import ALL_TERMS, BRAND_LEXICON, find_brand_hit, iter_brand_hits

__all__ = ["RiskEngine", "composite", "grade", "veto_check",
           "BRAND_LEXICON", "ALL_TERMS", "find_brand_hit", "iter_brand_hits"]
