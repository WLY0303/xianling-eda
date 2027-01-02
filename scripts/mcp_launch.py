#!/usr/bin/env python3
"""跨客户端 MCP 启动器（W5 · 客户端接入用）。

任何 MCP 客户端的配置都只需要：
    command = "python"
    args    = ["<仓库绝对路径>/scripts/mcp_launch.py"]

不需要设置 cwd / PYTHONPATH：本脚本按自身位置定位仓库根并插入 sys.path，然后转调
`xianling.mcp_server.main`（stdio）。也可以在命令行直接跑：

    python scripts/mcp_launch.py                 # = python -m xianling mcp --transport stdio
    python scripts/mcp_launch.py --help          # 看参数（--transport / --port）

需要可选依赖 mcp（pip install -e ".[mcp]" 或 pip install "mcp>=1.0"）；没装时打印提示并退出 2。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xianling.mcp_server import main as _mcp_main  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        args = ["--transport", "stdio"]
    return _mcp_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
