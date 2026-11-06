"""平台适配器抽象（FR-A1）与多平台采集聚合（FR-A2 故障隔离）。

PlatformAdapter 负责两件事：
- search   拿到平台原始 listing（字段形态各平台不同）
- normalize 将原始字段映射到统一 Product schema；不可修复的数据缺陷在此剔除并记录
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from src.models import Product


@dataclass
class RawListing:
    """平台原始条目：data 的键名与真实平台报文一致，模拟爬虫输出。"""

    platform: str
    data: dict


@dataclass
class CollectResult:
    """一次采集的结果：商品池 + 剔除清单 + 平台级故障（FR-A4 / FR-A2）。"""

    products: list[Product] = field(default_factory=list)
    failed_items: list[dict] = field(default_factory=list)  # {platform, native_id, reason}
    platform_errors: list[dict] = field(default_factory=list)  # {platform, error}


class PlatformAdapter(ABC):
    """三平台适配器统一接口；真实 API/爬虫实现遵循同一契约。"""

    platform: str

    @abstractmethod
    def search(self, query: str | None = None) -> list[RawListing]:
        """按关键词/类目检索，返回平台原始 listing 列表。"""

    @abstractmethod
    def normalize(self, listing: RawListing) -> tuple[Product | None, dict | None]:
        """归一化。返回 (product, None) 或 (None, failure)。"""


def collect_all(adapters: list[PlatformAdapter], query: str | None = None) -> CollectResult:
    """聚合多平台采集：单平台抛错只记录 platform_errors，不影响其余平台（FR-A2）。"""
    result = CollectResult()
    for ad in adapters:
        try:
            listings = ad.search(query)
        except Exception as e:  # noqa: BLE001 — 平台级故障需隔离而非中断
            result.platform_errors.append(
                {"platform": getattr(ad, "platform", "unknown"), "error": str(e)}
            )
            continue
        for listing in listings:
            product, failure = ad.normalize(listing)
            if product is None:
                result.failed_items.append(failure)
            else:
                result.products.append(product)
    return result
