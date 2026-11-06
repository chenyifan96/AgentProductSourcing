"""四层匹配漏斗（FR-M1~M6）：粗召回 → 向量精排 → 属性硬约束 → LLM 终审 → 置信度路由。

层级即成本阶梯：便宜的算法扛量（召回/精排/否决），贵的智能扛准（LLM 终审批量调用）。
LLM 终审支持 transport 注入——确定性单测离线复现；真实 DeepSeek 是默认实现。
"""

from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor

from src.config import get_config
from src.llm import LLMClient
from src.matching.rules import attr_conflict, attr_similarity, build_attrs, color_only_diff, fuse, route
from src.models import MatchPair, Product
from src.retrieval import build_indexes, hamming_distance, unpack_vec

JUDGE_BATCH_SIZE = 16

_JUDGE_SYSTEM = (
    "你是电商同款判定专家。对给出的每一对商品A/B判断是否为同一款商品。\n"
    "判定规则：\n"
    "- 容量/型号/数量/材质任一不同 → different\n"
    "- 仅颜色不同 → same（同款多色）\n"
    "- 品牌不同但规格完全一致 → similar（疑似仿品/白牌）\n"
    "- 图片相似但规格无法确认 → confidence ≤ 0.7\n"
    '仅输出 JSON：{"results": [{"pair_id", "verdict": "same|similar|different", '
    '"confidence": 0-1, "reason"}]}'
)


class MatchFunnel:
    def __init__(self, products: list[Product], config: dict | None = None,
                 llm: LLMClient | None = None):
        self.products = products
        self.cfg = (config or get_config())["match"]
        self.llm = llm or LLMClient()
        self.by_id = {p.product_id: p for p in products}
        self._attrs = {p.product_id: build_attrs(p.specs) for p in products}
        # 嵌入缺失时现算（幂等，已有 emb 会重算覆盖同值）
        self.img_idx, self.txt_idx = build_indexes(products)

    # ---------- 对外 ----------

    def run(self) -> list[MatchPair]:
        candidates = self._candidates()
        pairs: list[MatchPair] = []
        to_judge: list[tuple[str, str]] = []
        for src, dst in candidates:
            pair = self._score_pair(src, dst)
            pairs.append(pair)
            # 第 2 层向量精排的相似度门槛 + 第 3 层属性硬否决（FR-M2：无视相似分高低）
            conflict, field = attr_conflict(self._attrs[src], self._attrs[dst])
            if conflict:
                pair.verdict, pair.status = "different", "rejected"
                pair.judge_reason = f"硬约束否决：{field} 冲突（{self._attrs[src].get(field)} vs {self._attrs[dst].get(field)}）"
                pair.confidence = 1.0
            elif pair.sim_final is not None and pair.sim_final >= self.cfg["recall"]["sim_final_min"]:
                to_judge.append((src, dst))
            else:
                pair.status = "dropped"
                pair.judge_reason = f"sim_final={pair.sim_final if pair.sim_final is not None else 'N/A'} 低于阈值 {self.cfg['recall']['sim_final_min']}"
        self._judge_and_route(to_judge, pairs)
        pairs.sort(key=lambda p: (p.src_id, p.dst_id))
        return pairs

    # ---------- 内部：召回 / 评分 / 终审 ----------

    def _candidates(self) -> list[tuple[str, str]]:
        """第 1 层粗召回：类目 ∪ 向量 top-K ∪ pHash 近邻；仅保留跨平台无序对。

        src=低价侧、dst=高价侧（套利方向），价格相等按 id 序保证确定性。
        类目并集保证同品类跨平台全覆盖——后续否决层零成本分离不同规格组合。
        """
        top_k = self.cfg["recall"]["top_k"]
        pair_set: set[tuple[str, str]] = set()
        by_category: dict[str, list[Product]] = {}
        for p in self.products:
            if p.category:
                by_category.setdefault(p.category, []).append(p)
        for p in self.products:
            neighbor_ids: list[str] = []
            neighbor_ids += [i for i, _ in self.txt_idx.search(unpack_vec(p.txt_emb, 1024), k=top_k + 1, exclude=p.product_id)]
            if p.img_emb is not None:
                neighbor_ids += [i for i, _ in self.img_idx.search(unpack_vec(p.img_emb, 512), k=top_k + 1, exclude=p.product_id)]
            if p.phash:
                neighbor_ids += [
                    q.product_id for q in self.products
                    if q.phash and q.product_id != p.product_id
                    and hamming_distance(p.phash, q.phash) <= self.cfg["recall"]["phash_hamming_max"]
                ]
            neighbor_ids += [q.product_id for q in by_category.get(p.category, [])]  # 类目召回
            for nid in set(neighbor_ids):
                q = self.by_id[nid]
                if q.platform == p.platform:
                    continue  # 只做跨平台匹配
                pair_set.add(self._order(p, q))
        return sorted(pair_set)

    @staticmethod
    def _order(p: Product, q: Product) -> tuple[str, str]:
        if (p.price, p.product_id) <= (q.price, q.product_id):
            return p.product_id, q.product_id
        return q.product_id, p.product_id

    def _score_pair(self, src: str, dst: str) -> MatchPair:
        """第 2 层向量精排：图/文余弦 + 属性一致性 → 加权融合（FR-M1）。"""
        a, b = self.by_id[src], self.by_id[dst]
        sim_img = self._dot(a.img_emb, b.img_emb, 512)
        sim_txt = self._dot(a.txt_emb, b.txt_emb, 1024)
        sim_attr = attr_similarity(self._attrs[src], self._attrs[dst])
        return MatchPair(
            pair_id=f"{src}::{dst}", src_id=src, dst_id=dst,
            sim_img=sim_img, sim_txt=sim_txt, sim_attr=sim_attr,
            sim_final=fuse(sim_img, sim_txt, sim_attr, self.cfg["weights"]),
            status="pending",
        )

    @staticmethod
    def _dot(blob_a: bytes | None, blob_b: bytes | None, dim: int) -> float | None:
        if not blob_a or not blob_b:
            return None
        va, vb = unpack_vec(blob_a, dim), unpack_vec(blob_b, dim)
        return max(0.0, sum(x * y for x, y in zip(va, vb)))

    def _judge_and_route(self, to_judge: list[tuple[str, str]], pairs: list[MatchPair]) -> None:
        """第 4 层 LLM 终审（批量并行，强模型）+ 第 5 层置信度路由。

        v4-pro 为推理模型（单次调用数十秒），批间无依赖 → 4 线程并行压墙钟时间；
        预算保护在派发前检查（并行窗口内可能小幅超出，属可接受守门语义）。
        """
        pair_map = {p.pair_id: p for p in pairs}
        batches = [to_judge[i:i + JUDGE_BATCH_SIZE]
                   for i in range(0, len(to_judge), JUDGE_BATCH_SIZE)]
        budget_ok = [not self.llm.over_budget] * len(batches)  # 派发前快照
        with ThreadPoolExecutor(max_workers=4) as pool:
            batch_results = list(pool.map(
                self._call_judge, [b for b, ok in zip(batches, budget_ok) if ok]
            ))
        result_iter = iter(batch_results)
        for batch, ok in zip(batches, budget_ok):
            results = next(result_iter) if ok else {}
            for src, dst in batch:
                p = pair_map[f"{src}::{dst}"]
                if not ok:
                    p.status, p.judge_reason = "dropped", "LLM 预算耗尽，未送终审"
                    continue
                verdict_info = results.get(f"{src}::{dst}")
                if verdict_info is None:
                    p.status, p.judge_reason = "dropped", "LLM 终审降级（无有效输出）"
                    continue
                p.verdict = verdict_info.get("verdict")
                p.confidence = self._clamp01(verdict_info.get("confidence"))
                p.judge_reason = str(verdict_info.get("reason") or "")
                if p.verdict == "same" and color_only_diff(self._attrs[src], self._attrs[dst]):
                    p.judge_reason = f"[同款多色] {p.judge_reason}"  # FR-M3
                p.status = route(p.verdict, p.confidence, self.cfg["routing"])

    def _call_judge(self, batch: list[tuple[str, str]]) -> dict:
        lines = []
        for src, dst in batch:
            a, b = self.by_id[src], self.by_id[dst]
            lines.append(
                f"pair_id={src}::{dst}\nA: {self._brief(a)}\nB: {self._brief(b)}"
            )
        doc = self.llm.chat_json(
            [{"role": "system", "content": _JUDGE_SYSTEM},
             {"role": "user", "content": "\n\n".join(lines)}],
            model=self.llm.judge_model,
        )
        if not doc:
            return {}
        results = doc.get("results", []) if isinstance(doc, dict) else doc
        out = {}
        for item in results:
            if isinstance(item, dict) and item.get("pair_id"):
                out[str(item["pair_id"])] = item
        return out

    @staticmethod
    def _brief(p: Product) -> str:
        specs = json.dumps(p.specs, ensure_ascii=False) if p.specs else "无"
        return json.dumps({"title": p.title, "price": p.price, "platform": p.platform,
                           "specs": json.loads(specs)}, ensure_ascii=False)

    @staticmethod
    def _clamp01(v) -> float | None:
        try:
            return max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return None
