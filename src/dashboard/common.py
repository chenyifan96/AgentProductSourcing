"""双界面公共件：合规横幅（FR-E7）与结果库连接。"""

from __future__ import annotations

import streamlit as st

BANNER_CSS = (
    "background:#fff3cd;border:1.5px solid #ffc107;padding:0.6rem 1rem;"
    "border-radius:8px;font-weight:700;text-align:center;font-size:1.05rem"
)


def banner() -> None:
    st.markdown(f'<div style="{BANNER_CSS}">⚠️ 模拟数据 · 无真实交易（仅信息采集与分析演示）</div>',
                unsafe_allow_html=True)


def open_storage(db_path: str):
    """每次脚本重跑新开连接：Streamlit 每次交互换线程执行脚本，
    缓存的 sqlite 连接跨线程使用会抛 ProgrammingError（实测踩坑）。"""
    from src.storage import Storage

    sto = Storage(db_path)
    sto.init_schema()
    return sto
