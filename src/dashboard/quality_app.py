"""质量界面（FR-E4 v1.1：评审/开发入口）——匹配质量 / Agent 运行轨迹。

启动：streamlit run src/dashboard/quality_app.py（或 python -m src.dashboard quality）
评委验收口径：F1/陷阱误判率是否达标、Agent 六节点怎么干活、成本多少。
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from src.dashboard import data as D
from src.dashboard.common import banner, open_storage

st.set_page_config(page_title="选品侦察 · 质量与观测（模拟数据）", page_icon="🔬", layout="wide")


def page_match(sto) -> None:
    ev = D.match_quality(sto)
    if not ev:
        st.info("结果库暂无评测记录——先运行 `python -m src.matching`（FR-M7/M8）")
        return
    m = ev.get("metrics", {})
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("F1", f"{m.get('f1', 0):.3f}")
    c2.metric("精确率", f"{m.get('precision', 0):.3f}")
    c3.metric("召回率", f"{m.get('recall', 0):.3f}")
    c4.metric("陷阱误判率", f"{m.get('trap_fpr', 0):.3f}")
    c5.metric("达标", "✅" if m.get("targets_met") else "❌")
    st.caption(f"目标：F1 ≥ {m.get('targets_detail', {}).get('f1_target', 0.85)}，"
               f"trap-FPR ≤ {m.get('targets_detail', {}).get('trap_fpr_max', 0.20)} · seed={ev.get('seed')}")

    ab = ev.get("ablation") or {}
    if ab:
        st.subheader("分信号召回（消融）")
        recalls = {k: (ab[k].get("recall", 0) if isinstance(ab[k], dict) else 0)
                   for k in ("text", "image", "phash", "category", "union")}
        st.bar_chart(pd.Series(recalls, name="GT 召回率"))
        st.caption("文本/类目承担主要召回；图像信号在无图数据集下无贡献（已如实披露）")

    st.subheader("评分四因子均值（机会榜是怎么算出来的）")
    st.bar_chart(pd.Series(D.score_factor_stats(sto), name="均值"))


def page_trace(sto) -> None:
    steps = D.latest_steps()
    if not steps:
        st.info("暂无运行轨迹——先运行 `python -m src.agent ...` 生成报告 JSON")
        return
    df = pd.DataFrame([{
        "节点": s.get("node"), "耗时(ms)": s.get("dur_ms"),
        "LLM 调用": len(s.get("llm_calls", [])),
        "LLM 成本(¥)": round(sum(e.get("cost", 0) for e in s.get("llm_calls", [])), 6),
        "异常": s.get("error") or "",
    } for s in steps])
    st.dataframe(df, width="stretch")
    tot_cost = df["LLM 成本(¥)"].sum()
    tot_ms = df["耗时(ms)"].sum()
    c1, c2, c3 = st.columns(3)
    c1.metric("节点数", len(df))
    c2.metric("总耗时", f"{tot_ms/1000:.1f}s")
    c3.metric("LLM 总成本", f"¥{tot_cost:.4f}")
    st.bar_chart(df.set_index("节点")["耗时(ms)"])


def main() -> None:
    banner()
    with st.sidebar:
        st.title("🔬 质量与观测")
        page = st.radio("视图", ["🎯 匹配质量", "🧭 运行轨迹"])
        db_path = st.text_input("结果库", value=D.DEFAULT_DB)

    sto = open_storage(db_path)
    try:
        if page == "🎯 匹配质量":
            page_match(sto)
        else:
            page_trace(sto)
    finally:
        sto.close()


if __name__ == "__main__":
    main()
