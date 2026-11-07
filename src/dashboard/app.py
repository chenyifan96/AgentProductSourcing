"""产品界面（FR-E4 v1.1：使用者日常入口）——总览 / 机会榜 / 复核队列。

启动：streamlit run src/dashboard/app.py（或 python -m src.dashboard）
数据全部从结果库直读，无演示硬编码；复核页 T16 实装 HITL 回路。
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.dashboard import data as D
from src.dashboard.common import banner, open_storage

st.set_page_config(page_title="多平台选品侦察 · 模拟数据", page_icon="🔍", layout="wide")

_STRATEGY_BADGE = {
    "stockpile": "🟢 建议囤货：卖得稳、风险低，可以小批量先进货",
    "dropship": "🟡 建议代发：先不囤货，有单再让上家直发，试试水",
    "watch": "🔵 先观察：有点拿不准，放进监控，情况明朗再动手",
}

# 风险大白话：维度 → 用户能看懂的提醒（产品界面不暴露 z 值/词表命中这类工程细节）
_RISK_PLAIN = {
    "brand": "商品信息里带品牌词，卖这个有侵权/售假风险，建议避开或先核实授权",
    "price": "进货价明显低于同款行情，可能是假货或钓鱼链接，下单前务必核实",
    "seller": "上家店铺资质偏弱（新店/评分低/纠纷多），发货和售后可能不稳",
}


def _plain_risks(rd: dict) -> list[str]:
    """把三维风险翻译成大白话提醒；全部为 0 时给一颗定心丸。"""
    out = []
    for k in ("brand", "price", "seller"):
        if (rd.get(k) or {}).get("score", 0) > 0:
            out.append(_RISK_PLAIN[k])
    return out or ["没发现明显风险点（基于模拟数据）"]


def _purchase_cost(o) -> float:
    for c in o.cost_items:
        if c.key == "purchase_price":
            return c.amount
    return 0.0


def _risk_grade_cn(avg: float) -> str:
    return "偏低" if avg < 0.3 else ("中等" if avg < 0.6 else "偏高")


# ---------- 页面 ----------

def page_overview(sto) -> None:
    ov = D.overview(sto)
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("机会总数", ov["n_opportunities"])
    c2.metric("平均毛利率", f"{ov['avg_margin']*100:.1f}%")
    c3.metric("整体风险", _risk_grade_cn(ov["avg_risk"]))
    c4.metric("在看的商品", ov["n_products"])
    c5.metric("比过的商品对", ov["n_pairs"])

    st.subheader("分布")
    col = st.columns(3)
    for i, (title, hist) in enumerate([
            ("毛利率分布", ov["margin_hist"]),
            ("风险分分布", ov["risk_hist"]),
            ("综合评分分布", ov["score_hist"])]):
        with col[i]:
            st.caption(title)
            st.bar_chart(pd.Series(hist, name=title))

    st.subheader("玩法分布")
    sc = ov["strategy_counts"]
    st.bar_chart(pd.Series({k: v for k, v in sc.items() if v}, name="机会数"))
    st.caption("🟢 囤货 / 🟡 代发 / 🔵 观察")


def page_opportunities(sto, top_n: int) -> None:
    opps = D.opportunity_rows(sto, top_n=top_n)
    if not opps:
        st.info("结果库暂无机会——先运行 `python -m src.agent --keywords ... --seed 42`")
        return
    info = D.product_info(sto)
    for i, o in enumerate(opps, 1):
        src = info.get(o.src_product_id, {})
        dst = info.get(o.dst_product_id, {})
        with st.container(border=True):
            head = st.columns([5, 2, 2, 2])
            head[0].markdown(f"**{i}. {src.get('title', o.src_product_id)}**")
            head[0].caption(f"生意链路：{src.get('platform', '')} ¥{_purchase_cost(o):.1f} 进货"
                            f" → **{dst.get('platform', '')}** ¥{o.sell_price:.1f} 卖出")
            head[0].caption(f"去{dst.get('platform', '')}上架卖同款：{dst.get('title', o.dst_product_id)}")
            head[1].metric("推荐指数", f"{o.score*100:.0f}分")
            head[2].metric("一单赚", f"¥{o.gross_profit:.1f}")
            head[3].metric("月入预估", f"¥{o.est_monthly_profit:,.0f}")
            st.markdown(_STRATEGY_BADGE.get(o.strategy, o.strategy or "—"))

            with st.expander("查看详情：这一单的成本账 / 要注意什么 / 建议怎么做"):
                l, r = st.columns(2)
                with l:
                    st.markdown("**这一单的成本账**（标「预估」的是按行情估的）")
                    if o.cost_items:
                        st.table(pd.DataFrame([
                            {"花销项": c.label + ("（预估）" if c.assumption else ""),
                             "金额": f"¥{c.amount:.2f}"}
                            for c in o.cost_items]))
                        st.caption(f"卖出一单净赚 **¥{o.gross_profit:.2f}**"
                                   f"（约等于售价的 {o.margin*100:.0f}%）")
                with r:
                    st.markdown("**要注意什么**")
                    for tip in _plain_risks(o.risk_detail or {}):
                        st.markdown(f"- {tip}")

                ck = (o.strategy_detail or {}).get("checklist") or {}
                if ck:
                    st.markdown("**建议这样做**")
                    st.markdown(f"- **在哪卖**：上架到{dst.get('platform', '')}，定价 ¥{o.sell_price:.2f}")
                    for k, v in ck.items():
                        st.markdown(f"- **{k}**：{v}")


def page_review(sto) -> None:
    pairs = D.review_queue(sto)
    if not pairs:
        st.success("当前没有需要你确认的商品对——都处理完了 🎉")
        return
    st.caption(f"{len(pairs)} 对商品 Agent 拿不太准。你点「是同款」→ 对应机会保留在榜单；"
               f"点「不是」→ 立即从榜单撤下。你的判断会存下来，帮 Agent 下次判得更准。")
    info = D.product_info(sto)
    for p in pairs:
        src = info.get(p.src_id, {})
        dst = info.get(p.dst_id, {})
        with st.container(border=True):
            l, m, rr = st.columns([6, 4, 3])
            with l:
                st.markdown(f"🛒 **买**：{src.get('title', p.src_id)}")
                st.caption(f"{src.get('platform', '')} · ¥{src.get('price', 0):.1f}")
                st.markdown(f"💰 **卖**：{dst.get('title', p.dst_id)}")
                st.caption(f"{dst.get('platform', '')} · ¥{dst.get('price', 0):.1f}")
            with m:
                st.metric("Agent 的把握", f"{(p.confidence or 0) * 100:.0f}%")
                st.caption(f"Agent 倾向：{'同款' if p.verdict == 'same' else (p.verdict or '—')}"
                           f"｜依据：{p.judge_reason or '—'}")
            with rr:
                st.write("")
                b1, b2 = st.columns(2)
                if b1.button("✅ 是同款", key=f"ok::{p.pair_id}", type="primary"):
                    sto.apply_review(p.pair_id, confirm=True)
                    st.rerun()
                if b2.button("❌ 不是", key=f"no::{p.pair_id}"):
                    sto.apply_review(p.pair_id, confirm=False)
                    st.rerun()


# ---------- 主入口 ----------

def main() -> None:
    banner()
    with st.sidebar:
        st.title("🔍 选品侦察")
        page = st.radio("视图", ["📊 总览", "💰 机会榜", "👀 复核队列"])
        db_path = st.text_input("结果库", value=D.DEFAULT_DB)
        top_n = st.slider("Top-N", 5, 50, 20, key="topn")

    sto = open_storage(db_path)
    try:
        if page == "📊 总览":
            page_overview(sto)
        elif page == "💰 机会榜":
            page_opportunities(sto, top_n)
        else:
            page_review(sto)
    finally:
        sto.close()


if __name__ == "__main__":
    main()
