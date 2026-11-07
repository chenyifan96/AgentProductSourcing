"""Dashboard 启动：python -m src.dashboard [quality]。

无参 → 产品界面（8501）；`quality` → 质量界面（8502）（FR-E4 v1.1 双入口）。
"""

from __future__ import annotations

import sys
from streamlit.web import cli as stcli


def main() -> None:
    args = sys.argv[1:]
    which = "quality" if args and args[0] == "quality" else "product"
    if which == "quality":
        args = args[1:]  # 吃掉子命令本身，其余参数透传 streamlit
    app = {"product": "src/dashboard/app.py",
           "quality": "src/dashboard/quality_app.py"}[which]
    port = {"product": "8501", "quality": "8502"}[which]
    sys.argv = ["streamlit", "run", app,
                "--server.port", port, "--server.headless", "true", *args]
    sys.exit(stcli.main())


if __name__ == "__main__":
    main()
