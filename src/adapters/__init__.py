"""平台适配器包。"""

from src.adapters.base import (
    CollectResult,
    PlatformAdapter,
    RawListing,
    collect_all,
)
from src.adapters.mock import MockAdapter

__all__ = [
    "CollectResult",
    "PlatformAdapter",
    "RawListing",
    "collect_all",
    "MockAdapter",
]
