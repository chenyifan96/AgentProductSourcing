"""T8 利润计算引擎先行测试（FR-P1~P5）。

对应 test-plan：TC-P1-01、TC-P2-01/02、TC-P3-01/02、TC-P4-01/02、TC-P5-01。
纯确定性计算，无 LLM/网络；落库测试用临时 SQLite。
"""

from __future__ import annotations

import pytest

from src.models import MatchPair, Product, Seller
from src.profit import ProfitEngine
from src.storage import Storage


def _src(price: float) -> Product:
    return Product(product_id="pdd_0001", platform="pdd", title="采购侧",
                   price=price, seller=Seller(shop_name="店", sales_30d=500))


def _dst(price: float = 29.9, sales_30d: int = 1000) -> Product:
    return Product(product_id="taobao_0001", platform="taobao", title="销售侧",
                   price=price, seller=Seller(shop_name="店", sales_30d=sales_30d))


# ---------- TC-P1-01：全项成本精确值（逐项断言） ----------

class TestProfitFormula:
    def test_all_cost_items_exact(self):
        r = ProfitEngine().calculate(
            _src(19.9), _dst(), sell_price=39.9,
            commission_rate=0.006, payment_rate=0.01, ad_rate=0.05,
            packaging_cost=1.0, shipping_in=0.0, shipping_out=0.0,
        )
        items = {c.key: c.amount for c in r.cost_items}
        assert [c.key for c in r.cost_items] == [
            "purchase_price", "shipping_in", "shipping_out", "packaging",
            "commission", "payment", "ad",
        ]
        assert items["purchase_price"] == 19.9
        assert items["shipping_in"] == 0.0
        assert items["shipping_out"] == 0.0
        assert items["packaging"] == 1.0
        assert items["commission"] == pytest.approx(39.9 * 0.006)   # 0.2394
        assert items["payment"] == pytest.approx(39.9 * 0.01)       # 0.399
        assert items["ad"] == pytest.approx(39.9 * 0.05)            # 1.995
        total = 19.9 + 0 + 0 + 1.0 + 0.2394 + 0.399 + 1.995         # 23.5334
        assert r.total_cost == pytest.approx(total)
        assert r.gross_profit == pytest.approx(39.9 - total)        # 16.3666
        assert r.margin == pytest.approx((39.9 - total) / 39.9)
        # margin ≈ 0.4102 落在临界带 [5%, 40%] 之外 → 不触发敏感度（衔接 TC-P4-02）
        assert r.margin > 0.40
        assert r.detail["sensitivity"] is None


# ---------- TC-P2-01：中位数竞争力定价 ----------

class TestMedianPricing:
    def test_median_times_factor(self):
        r = ProfitEngine().calculate(_src(19.9), _dst(), sell_price_samples=[38, 42, 46])
        assert r.sell_price == pytest.approx(42 * 0.95)  # 39.9
        assert r.detail["median_samples"] == [38, 42, 46]
        assert r.detail["competitiveness_factor"] == pytest.approx(0.95)

    def test_explicit_sell_price_wins(self):
        r = ProfitEngine().calculate(_src(19.9), _dst(), sell_price=50.0,
                                     sell_price_samples=[38, 42, 46])
        assert r.sell_price == pytest.approx(50.0)

    def test_no_samples_fallback_dst_price(self):
        r = ProfitEngine().calculate(_src(19.9), _dst(price=40.0))
        assert r.sell_price == pytest.approx(40.0 * 0.95)


# ---------- TC-P3-01/02：假设值标记 ----------

class TestAssumptionFlag:
    def test_default_rates_flagged(self):
        """佣金率未显式提供 → 平台费率表默认 → assumption=True（FR-P3）。"""
        r = ProfitEngine().calculate(_src(19.9), _dst(), sell_price=39.9)
        a = {c.key: c.assumption for c in r.cost_items}
        assert a["commission"] is True
        assert a["payment"] is True
        assert a["ad"] is True
        assert a["packaging"] is True
        assert a["shipping_in"] is True
        assert a["shipping_out"] is True
        assert a["purchase_price"] is False  # 来自商品数据，非假设

    def test_explicit_rates_not_flagged(self):
        r = ProfitEngine().calculate(
            _src(19.9), _dst(), sell_price=39.9,
            commission_rate=0.006, payment_rate=0.01, ad_rate=0.05,
            packaging_cost=1.0, shipping_in=0.0, shipping_out=0.0,
        )
        assert all(c.assumption is False for c in r.cost_items)


# ---------- TC-P4-01/02：敏感度分析临界带 ----------

class TestSensitivityBand:
    def _calc(self, purchase: float, sell: float):
        return ProfitEngine().calculate(
            _src(purchase), _dst(), sell_price=sell,
            commission_rate=0.0, payment_rate=0.0, ad_rate=0.0,
            packaging_cost=0.0, shipping_in=0.0, shipping_out=0.0,
        )

    def test_margin_at_lower_bound_triggers(self):
        r = self._calc(purchase=95.0, sell=100.0)  # margin = 5% 恰在下界
        assert r.margin == pytest.approx(0.05)
        s = r.detail["sensitivity"]
        assert s is not None
        assert s["profit_ad_up"] == pytest.approx(100.0 * (1 - 0.02) - 95.0)   # 3.0
        assert s["profit_ad_down"] == pytest.approx(100.0 * 1.0 - 95.0)        # 费率 0 扰动后夹到 0
        assert s["profit_price_up"] == pytest.approx(110.0 - 95.0)             # 15.0
        assert s["profit_price_down"] == pytest.approx(90.0 - 95.0)            # -5.0
        assert s["fragility"] == "脆弱"  # 存在转负情景

    def test_margin_above_upper_band_no_sensitivity(self):
        r = self._calc(purchase=59.0, sell=100.0)  # margin = 41% 带外
        assert r.margin == pytest.approx(0.41)
        assert r.detail["sensitivity"] is None

    def test_robust_when_no_scenario_flips(self):
        r = self._calc(purchase=50.0, sell=100.0)  # margin = 50% 带外不触发；改构造带内稳健例
        r2 = ProfitEngine().calculate(
            _src(70.0), _dst(), sell_price=100.0,
            commission_rate=0.05, payment_rate=0.01, ad_rate=0.05,
            packaging_cost=1.0, shipping_in=0.0, shipping_out=0.0,
        )  # gross = 100−70−1−11 = 18 → margin 18% 带内；各扰动后仍为正
        s = r2.detail["sensitivity"]
        assert s is not None
        assert s["fragility"] == "稳健"


# ---------- TC-P5-01：月销估算口径 ----------

class TestMonthlySalesEst:
    def test_sales_formula_and_basis(self):
        r = ProfitEngine().calculate(
            _src(30.0), _dst(price=40.0, sales_30d=1000), sell_price=40.0,
            commission_rate=0.0, payment_rate=0.0, ad_rate=0.0,
            packaging_cost=0.0, shipping_in=0.0, shipping_out=0.0,
        )
        assert r.est_monthly_sales == 300                    # 1000 × 0.3
        assert r.detail["sales_basis"] == "30d×0.3"          # 口径写入明细（FR-P5）
        assert r.est_monthly_profit == pytest.approx(10.0 * 300)

    def test_missing_sales_history_zero(self):
        dst = Product(product_id="taobao_0001", platform="taobao", title="销售侧",
                      price=40.0, seller=None)  # 无卖家信息 → 销量不可得
        r = ProfitEngine().calculate(_src(19.9), dst, sell_price=40.0)
        assert r.est_monthly_sales == 0
        assert "缺失" in r.detail["sales_basis"]


# ---------- TC-P2-02：中位数样本随结果落库可取回 ----------

class TestPersistence:
    def test_median_sample_retained(self, tmp_path):
        eng = ProfitEngine()
        pair = MatchPair(pair_id="pdd_0001::taobao_0001", src_id="pdd_0001",
                         dst_id="taobao_0001", verdict="same", status="auto_confirmed")
        opp = eng.build_opportunity(pair, _src(19.9), _dst(),
                                    sell_price_samples=[38, 42, 46])
        assert opp.opp_id == "opp_pdd_0001::taobao_0001"
        assert opp.est_monthly_sales == 300

        st = Storage(tmp_path / "t.db")
        st.init_schema()
        st.upsert_opportunities([opp])
        got = st.get_opportunities()[0]
        assert got.profit_detail["median_samples"] == [38, 42, 46]
        assert got.profit_detail["sales_basis"] == "30d×0.3"
        by_key = {c.key: c for c in got.cost_items}
        assert by_key["commission"].assumption is True   # 假设标记落库往返保真
        assert by_key["purchase_price"].amount == 19.9
        st.close()
