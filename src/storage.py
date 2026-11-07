"""SQLite 存储层：product / match_pair / opportunity 三表 DAO（技术方案第 6 章）。

相对方案 SQL 的两处增量：
- product 增加 extra 列（4.1 Product Schema 含平台附加信息，第 6 章表结构遗漏）；
- product 增加标注列 gt_group_id / gt_tags（FR-M7/M8 评测需要，由模拟数据生成器写入）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from src.models import CostItem, MatchPair, Opportunity, Product, Seller

_SCHEMA = """
CREATE TABLE IF NOT EXISTS product (
  product_id  TEXT PRIMARY KEY,
  platform    TEXT NOT NULL,
  title       TEXT NOT NULL,
  price       REAL NOT NULL,
  images      TEXT,
  specs       TEXT,
  seller      TEXT,
  category    TEXT,
  extra       TEXT,
  source      TEXT,
  crawl_time  TIMESTAMP,
  img_emb     BLOB,
  txt_emb     BLOB,
  phash       TEXT,
  gt_group_id TEXT,
  gt_tags     TEXT
);
CREATE TABLE IF NOT EXISTS match_pair (
  pair_id      TEXT PRIMARY KEY,
  src_id       TEXT NOT NULL,
  dst_id       TEXT NOT NULL,
  sim_img      REAL, sim_txt REAL, sim_attr REAL,
  sim_final    REAL,
  verdict      TEXT,
  confidence   REAL,
  judge_reason TEXT,
  status       TEXT
);
CREATE TABLE IF NOT EXISTS opportunity (
  opp_id             TEXT PRIMARY KEY,
  pair_id            TEXT NOT NULL,
  src_product_id     TEXT NOT NULL,
  dst_product_id     TEXT NOT NULL,
  sell_price         REAL,
  cost_items         TEXT,
  gross_profit       REAL,
  margin             REAL,
  est_monthly_sales  INTEGER,
  est_monthly_profit REAL,
  profit_detail      TEXT,
  risk_score         REAL,
  risk_detail        TEXT,
  score              REAL,
  score_factors      TEXT,
  strategy_detail    TEXT,
  strategy           TEXT,
  plan_md            TEXT,
  created_at         TIMESTAMP
);
CREATE TABLE IF NOT EXISTS eval_run (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TIMESTAMP,
  seed       INTEGER,
  metrics    TEXT,
  ablation   TEXT,
  grid       TEXT
);
CREATE TABLE IF NOT EXISTS review_annotation (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  pair_id    TEXT NOT NULL,
  verdict    TEXT NOT NULL,               -- same | different（人工判定）
  annotator  TEXT DEFAULT 'human',
  created_at TIMESTAMP
);
"""


def _dumps(x) -> str | None:
    return json.dumps(x, ensure_ascii=False) if x is not None else None


def _loads(s: str | None):
    return json.loads(s) if s else None


class Storage:
    def __init__(self, path: Path | str):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row

    def init_schema(self) -> None:
        self.conn.executescript(_SCHEMA)
        # 轻量迁移：T8 profit_detail / T10 strategy_detail（老库补列，幂等）
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(opportunity)")}
        for col in ("profit_detail", "strategy_detail"):
            if col not in cols:
                self.conn.execute(f"ALTER TABLE opportunity ADD COLUMN {col} TEXT")
        self.conn.commit()

    def reset_products(self, products: list[Product]) -> None:
        """快照语义：清空 product 表后全量写入（一次评测运行对应一份完整数据集）。

        防 upsert 残留：不同 seed/limit 的运行若只 upsert，孤儿行会污染 GT 标注
        与指标复算（T11 验收时实测 430 集合残留 7 行 → F1 0.951 被复算成 0.085）。
        """
        self.conn.execute("DELETE FROM product")
        self.conn.commit()
        self.upsert_products(products)

    def clear_pairs(self) -> None:
        """清空 match_pair（与 reset_products 配套的快照语义，全量重跑前调用）。"""
        self.conn.execute("DELETE FROM match_pair")
        self.conn.commit()

    # ---------- product ----------

    def upsert_products(self, products: list[Product]) -> None:
        for p in products:
            self.conn.execute(
                """INSERT INTO product (product_id, platform, title, price, images, specs,
                                        seller, category, extra, source, crawl_time,
                                        img_emb, txt_emb, phash, gt_group_id, gt_tags)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(product_id) DO UPDATE SET
                     platform=excluded.platform, title=excluded.title, price=excluded.price,
                     images=excluded.images, specs=excluded.specs, seller=excluded.seller,
                     category=excluded.category, extra=excluded.extra, source=excluded.source,
                     crawl_time=excluded.crawl_time, img_emb=excluded.img_emb,
                     txt_emb=excluded.txt_emb, phash=excluded.phash,
                     gt_group_id=excluded.gt_group_id, gt_tags=excluded.gt_tags""",
                (
                    p.product_id, p.platform, p.title, p.price,
                    _dumps(p.images), _dumps(p.specs),
                    _dumps(p.seller.__dict__) if p.seller else None,
                    p.category, _dumps(p.extra), p.source, p.crawl_time,
                    p.img_emb, p.txt_emb, p.phash, p.gt_group_id, _dumps(p.gt_tags),
                ),
            )
        self.conn.commit()

    def get_products(
        self, platform: str | None = None, category: str | None = None
    ) -> list[Product]:
        q, args = "SELECT * FROM product WHERE 1=1", []
        if platform:
            q += " AND platform=?"
            args.append(platform)
        if category:
            q += " AND category=?"
            args.append(category)
        return [self._row_to_product(r) for r in self.conn.execute(q, args)]

    @staticmethod
    def _row_to_product(r: sqlite3.Row) -> Product:
        seller_raw = _loads(r["seller"])
        return Product(
            product_id=r["product_id"], platform=r["platform"], title=r["title"],
            price=r["price"], images=_loads(r["images"]) or [],
            specs=_loads(r["specs"]),
            seller=Seller(**seller_raw) if seller_raw else None,
            category=r["category"] or "", extra=_loads(r["extra"]) or {},
            source=r["source"] or "mock", crawl_time=r["crawl_time"] or "",
            phash=r["phash"], img_emb=r["img_emb"], txt_emb=r["txt_emb"],
            gt_group_id=r["gt_group_id"], gt_tags=_loads(r["gt_tags"]) or [],
        )

    # ---------- match_pair ----------

    def upsert_pairs(self, pairs: list[MatchPair]) -> None:
        for m in pairs:
            self.conn.execute(
                """INSERT INTO match_pair (pair_id, src_id, dst_id, sim_img, sim_txt,
                                           sim_attr, sim_final, verdict, confidence,
                                           judge_reason, status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(pair_id) DO UPDATE SET
                     src_id=excluded.src_id, dst_id=excluded.dst_id,
                     sim_img=excluded.sim_img, sim_txt=excluded.sim_txt,
                     sim_attr=excluded.sim_attr, sim_final=excluded.sim_final,
                     verdict=excluded.verdict, confidence=excluded.confidence,
                     judge_reason=excluded.judge_reason, status=excluded.status""",
                (m.pair_id, m.src_id, m.dst_id, m.sim_img, m.sim_txt, m.sim_attr,
                 m.sim_final, m.verdict, m.confidence, m.judge_reason, m.status),
            )
        self.conn.commit()

    def get_pairs(self, status: str | None = None) -> list[MatchPair]:
        q, args = "SELECT * FROM match_pair", []
        if status:
            q += " WHERE status=?"
            args.append(status)
        return [
            MatchPair(
                pair_id=r["pair_id"], src_id=r["src_id"], dst_id=r["dst_id"],
                sim_img=r["sim_img"], sim_txt=r["sim_txt"], sim_attr=r["sim_attr"],
                sim_final=r["sim_final"], verdict=r["verdict"],
                confidence=r["confidence"], judge_reason=r["judge_reason"],
                status=r["status"] or "pending",
            )
            for r in self.conn.execute(q, args)
        ]

    # ---------- eval_run（FR-M7/M8：评测结果入库供 Dashboard 匹配页消费） ----------

    # ---------- HITL 人工复核（FR-W6/M5，T16） ----------

    def apply_review(self, pair_id: str, confirm: bool) -> None:
        """复核裁决单事务生效：改状态 + 写标注 + 否决删机会（榜单联动）。

        仅 review_queue 状态可裁决（防重复/越权改写已终态对）。
        """
        from datetime import datetime

        r = self.conn.execute("SELECT status FROM match_pair WHERE pair_id=?",
                              (pair_id,)).fetchone()
        if r is None:
            raise KeyError(f"匹配对不存在: {pair_id}")
        if r["status"] != "review_queue":
            raise ValueError(f"仅复核队列中的对可裁决，当前状态: {r['status']}")

        new_status = "confirmed" if confirm else "rejected"
        verdict = "same" if confirm else "different"
        self.conn.execute("UPDATE match_pair SET status=? WHERE pair_id=?",
                          (new_status, pair_id))
        self.conn.execute(
            "INSERT INTO review_annotation (pair_id, verdict, annotator, created_at)"
            " VALUES (?,?,?,?)",
            (pair_id, verdict, "human",
             datetime.now().isoformat(timespec="seconds")))
        if not confirm:
            # 依赖该对的机会立即出榜（FR-W6 后续推荐结果随之生效）
            self.conn.execute("DELETE FROM opportunity WHERE pair_id=?", (pair_id,))
        self.conn.commit()

    def get_annotations(self) -> list[dict]:
        """人工标注集：供权重调参/Prompt 迭代的回归评估（FR-W6）。"""
        rows = self.conn.execute(
            "SELECT pair_id, verdict, annotator, created_at FROM review_annotation"
            " ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def insert_eval_run(self, metrics: dict, ablation: dict | None = None,
                        grid: dict | None = None, seed: int | None = None) -> int:
        from datetime import datetime
        cur = self.conn.execute(
            "INSERT INTO eval_run (created_at, seed, metrics, ablation, grid)"
            " VALUES (?,?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), seed,
             _dumps(metrics), _dumps(ablation), _dumps(grid)),
        )
        self.conn.commit()
        return cur.lastrowid

    def get_latest_eval(self) -> dict | None:
        r = self.conn.execute(
            "SELECT * FROM eval_run ORDER BY id DESC LIMIT 1").fetchone()
        if r is None:
            return None
        return {"id": r["id"], "created_at": r["created_at"], "seed": r["seed"],
                "metrics": _loads(r["metrics"]), "ablation": _loads(r["ablation"]),
                "grid": _loads(r["grid"])}

    # ---------- opportunity ----------

    def upsert_opportunities(self, opps: list[Opportunity]) -> None:
        for o in opps:
            self.conn.execute(
                """INSERT INTO opportunity (opp_id, pair_id, src_product_id, dst_product_id,
                                            sell_price, cost_items, gross_profit, margin,
                                            est_monthly_sales, est_monthly_profit,
                                            profit_detail,
                                            risk_score, risk_detail, score, score_factors,
                                            strategy_detail,
                                            strategy, plan_md, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(opp_id) DO UPDATE SET
                     pair_id=excluded.pair_id, src_product_id=excluded.src_product_id,
                     dst_product_id=excluded.dst_product_id, sell_price=excluded.sell_price,
                     cost_items=excluded.cost_items, gross_profit=excluded.gross_profit,
                     margin=excluded.margin,
                     est_monthly_sales=excluded.est_monthly_sales,
                     est_monthly_profit=excluded.est_monthly_profit,
                     profit_detail=excluded.profit_detail,
                     risk_score=excluded.risk_score, risk_detail=excluded.risk_detail,
                     score=excluded.score, score_factors=excluded.score_factors,
                     strategy_detail=excluded.strategy_detail,
                     strategy=excluded.strategy, plan_md=excluded.plan_md,
                     created_at=excluded.created_at""",
                (o.opp_id, o.pair_id, o.src_product_id, o.dst_product_id,
                 o.sell_price,
                 _dumps([c.__dict__ for c in o.cost_items]),
                 o.gross_profit, o.margin, o.est_monthly_sales, o.est_monthly_profit,
                 _dumps(o.profit_detail),
                 o.risk_score, _dumps(o.risk_detail), o.score, _dumps(o.score_factors),
                 _dumps(o.strategy_detail),
                 o.strategy, o.plan_md, o.created_at),
            )
        self.conn.commit()

    def get_opportunities(self, top_n: int | None = None) -> list[Opportunity]:
        q = "SELECT * FROM opportunity ORDER BY score DESC"
        if top_n:
            q += " LIMIT ?"
            rows = self.conn.execute(q, (top_n,)).fetchall()
        else:
            rows = self.conn.execute(q).fetchall()
        return [self._row_to_opportunity(r) for r in rows]

    @staticmethod
    def _row_to_opportunity(r: sqlite3.Row) -> Opportunity:
        items_raw = _loads(r["cost_items"]) or []
        return Opportunity(
            opp_id=r["opp_id"], pair_id=r["pair_id"],
            src_product_id=r["src_product_id"], dst_product_id=r["dst_product_id"],
            sell_price=r["sell_price"],
            cost_items=[CostItem(**c) for c in items_raw],
            gross_profit=r["gross_profit"], margin=r["margin"],
            est_monthly_sales=r["est_monthly_sales"],
            est_monthly_profit=r["est_monthly_profit"],
            profit_detail=_loads(r["profit_detail"]) or {},
            risk_score=r["risk_score"], risk_detail=_loads(r["risk_detail"]) or {},
            score=r["score"], score_factors=_loads(r["score_factors"]) or {},
            strategy_detail=_loads(r["strategy_detail"]) or {},
            strategy=r["strategy"] or "", plan_md=r["plan_md"],
            created_at=r["created_at"] or "",
        )

    def close(self) -> None:
        self.conn.close()
