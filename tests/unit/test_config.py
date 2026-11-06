"""T1 配置加载器单元测试。

覆盖用例：TC-N2-01（NFR-2 配置外置：改配置不要求改代码）。
docstring 首行标注 FR/TC 编号，供 spec→task→test 追溯。
"""

import textwrap

import pytest

from src.config import ConfigError, load_config


class TestDefaults:
    """默认配置与 spec 附录 A / 技术方案附录 B 逐值一致。"""

    def test_config_defaults(self):
        """NFR-2: config.yaml 默认值逐项等于 spec 附录 A（+plan 附录 B 实现参数）。"""
        cfg = load_config()

        # match（spec 附录 A / FR-M 组）
        assert cfg["match"]["weights"] == {"img": 0.4, "txt": 0.3, "attr": 0.3}
        assert cfg["match"]["recall"]["top_k"] == 5
        assert cfg["match"]["recall"]["sim_final_min"] == 0.55
        assert cfg["match"]["recall"]["phash_hamming_max"] == 10  # plan 附录 B
        assert cfg["match"]["routing"] == {"auto_confirm": 0.90, "review_min": 0.70}
        assert cfg["match"]["trap_margin_band"] == [0.5, 0.7]

        # profit（FR-P 组）
        p = cfg["profit"]
        assert p["competitiveness_factor"] == 0.95
        assert p["packaging_cost"] == 1.0
        assert p["ad_rate_default"] == 0.05
        assert p["payment_rate_default"] == 0.01
        assert p["new_seller_share"] == 0.3
        assert p["margin_critical_band"] == [0.05, 0.40]
        assert p["sensitivity"] == {"ad_rate_pp": 0.02, "sell_price_pct": 0.10}

        # risk（FR-R 组）
        r = cfg["risk"]
        assert r["weights"] == {"brand": 0.40, "price": 0.35, "seller": 0.25}
        assert r["veto_threshold"] == 0.8
        assert r["price"] == {"z_low": -2.0, "p5_floor": True, "cv_unstable": 0.3}
        assert r["grade_bands"] == {"low": 0.3, "high": 0.6}

        # strategy（FR-O3/O4/O5）
        assert cfg["strategy"]["stockpile"] == {
            "monthly_sales_min": 300,
            "cv_max": 0.2,
            "seller_risk_max": 0.3,
            "first_batch_weeks": 2,
        }
        assert cfg["strategy"]["dropship"] == {"seller_risk_max": 0.5}

        # agent / quality / demo / llm
        assert cfg["agent"]["max_recollect"] == 2
        assert cfg["agent"]["llm_retry"] == 2
        assert cfg["quality"]["f1_target"] == 0.85
        assert cfg["demo"]["min_products"] == 400
        assert cfg["demo"]["min_categories"] == 8
        assert cfg["llm"]["provider"] == "deepseek"
        assert cfg["llm"]["base_url"] == "https://api.deepseek.com"
        assert cfg["llm"]["api_key_env"] == "DEEP_SEEK_API_KEY"
        assert cfg["llm"]["judge_model"] == "deepseek-v4-pro"
        assert cfg["llm"]["extract_model"] == "deepseek-flash"
        assert cfg["llm"]["budget_per_run"] == 10.0


class TestOverride:
    """TC-N2-01: 修改配置（不改代码）即生效。"""

    def test_override_dict_deep_merge(self):
        """NFR-2/TC-N2-01: overrides 深合并，兄弟键与其他段保留默认。"""
        cfg = load_config(overrides={"profit": {"ad_rate_default": 0.08}})
        assert cfg["profit"]["ad_rate_default"] == 0.08
        assert cfg["profit"]["packaging_cost"] == 1.0  # 兄弟键不受影响
        assert cfg["match"]["routing"]["auto_confirm"] == 0.90  # 其他段不受影响

    def test_override_user_yaml_file(self, tmp_path):
        """NFR-2/TC-N2-01: 外部 YAML 部分覆盖，未覆盖键保留默认。"""
        user = tmp_path / "user.yaml"
        user.write_text(
            "match:\n  routing:\n    auto_confirm: 0.85\n",
            encoding="utf-8",
        )
        cfg = load_config(path=user)
        assert cfg["match"]["routing"]["auto_confirm"] == 0.85
        assert cfg["match"]["routing"]["review_min"] == 0.70

    def test_empty_user_file_equals_defaults(self, tmp_path):
        """NFR-2: 空用户文件 → 完全回退默认。"""
        empty = tmp_path / "empty.yaml"
        empty.write_text("", encoding="utf-8")
        assert load_config(path=empty) == load_config()


class TestValidation:
    """非法配置被拒绝，错误信息可定位。"""

    def test_match_weights_sum_invalid(self):
        """NFR-2: match.weights 和≠1 → ConfigError。"""
        with pytest.raises(ConfigError, match="match.weights"):
            load_config(
                overrides={"match": {"weights": {"img": 0.5, "txt": 0.3, "attr": 0.1}}}
            )

    def test_risk_weights_sum_invalid(self):
        """NFR-2: risk.weights 和≠1 → ConfigError。"""
        with pytest.raises(ConfigError, match="risk.weights"):
            load_config(
                overrides={"risk": {"weights": {"brand": 0.5, "price": 0.35, "seller": 0.1}}}
            )

    def test_routing_order_invalid(self):
        """NFR-2: review_min ≥ auto_confirm → ConfigError。"""
        with pytest.raises(ConfigError, match="routing"):
            load_config(
                overrides={"match": {"routing": {"auto_confirm": 0.7, "review_min": 0.8}}}
            )

    def test_veto_threshold_out_of_range(self):
        """NFR-2: veto_threshold 超出 (0,1] → ConfigError。"""
        with pytest.raises(ConfigError, match="veto_threshold"):
            load_config(overrides={"risk": {"veto_threshold": 1.2}})

    def test_grade_bands_invalid(self):
        """NFR-2: 等级带宽 low ≥ high → ConfigError。"""
        with pytest.raises(ConfigError, match="grade_bands"):
            load_config(overrides={"risk": {"grade_bands": {"low": 0.7, "high": 0.6}}})

    def test_trap_margin_band_invalid(self):
        """NFR-2: 补采触发带非升序二元组 → ConfigError。"""
        with pytest.raises(ConfigError, match="trap_margin_band"):
            load_config(overrides={"match": {"trap_margin_band": [0.7, 0.5]}})

    def test_missing_file(self, tmp_path):
        """NFR-2: 用户配置文件不存在 → ConfigError（而非静默忽略）。"""
        with pytest.raises(ConfigError, match="不存在"):
            load_config(path=tmp_path / "nope.yaml")
