"""线灵 CLI 入口（阶段 1 骨架）。

子命令按里程碑逐步落地：
    rule  —— 阶段 2 (W2) 规则生成
    plan  —— 阶段 3 (W3) 布线规划
    route —— 阶段 4 (W4) 辅助布线
    check —— 阶段 4 (W4) 规则校验
"""
from __future__ import annotations

import argparse
import sys

from . import __version__

_STUB = "尚未实现（计划 {phase} 交付）。当前为阶段 1 骨架，见 README「目标验收表」。"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="xianling",
        description="线灵 XianLing — 嘉立创EDA 的布线决策层：规则生成 → 布线规划 → 辅助布线。",
    )
    p.add_argument("--version", action="version", version=f"xianling {__version__}")
    sub = p.add_subparsers(dest="command", metavar="<command>")

    # rule
    r = sub.add_parser("rule", help="规则生成：网表 + 电流表 + 工艺档位 → rules.json")
    r.add_argument("netlist", help="网表 JSON（pcb_Net.getNetlist 解析结果）")
    r.add_argument("--board", help="板快照 board.json（可选，用于层/板框信息）")
    r.add_argument("--process", default="jlc-2layer", help="工艺档位名（默认 jlc-2layer）")
    r.add_argument("-o", "--out", default="rules.json", help="输出 rules.json 路径")
    r.set_defaults(phase="阶段 2 / W2")

    # plan
    pl = sub.add_parser("plan", help="智能规划：rules.json + 板快照 → plan.json + playbook")
    pl.add_argument("rules", help="rules.json")
    pl.add_argument("--board", required=True, help="板快照 board.json")
    pl.add_argument("-o", "--out", default="plan.json", help="输出 plan.json 路径")
    pl.add_argument("--emit-playbook", metavar="PATH", help="同时输出可 --dry-run 的 playbook")
    pl.add_argument("--dry-run", action="store_true", help="只校验输入，不写文件")
    pl.set_defaults(phase="阶段 3 / W3")

    # route
    rt = sub.add_parser("route", help="辅助布线：plan.json → 逐段落笔 + 回读 + 账本 + 校验")
    rt.add_argument("plan", help="plan.json")
    rt.add_argument("--project", help=".eprj3 工程路径（提供则打开临时会话执行）")
    rt.add_argument("--session", help="复用已打开的会话 id（与 --project 二选一）")
    rt.add_argument("--dry-run", action="store_true", help="只打印将执行的步骤，不落笔")
    rt.set_defaults(phase="阶段 4 / W4")

    # check
    ck = sub.add_parser("check", help="规则校验：对板快照做检查，四态输出 PASS/WARN/FAIL/UNKNOWN")
    ck.add_argument("snapshot", help="板快照 board.json")
    ck.add_argument("--min-severity", default="WARN", choices=["INFO", "WARN", "FAIL", "UNKNOWN"])
    ck.add_argument("--json", action="store_true", help="输出 JSON")
    ck.set_defaults(phase="阶段 4 / W4")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    print(f"xianling {args.command}: " + _STUB.format(phase=args.phase), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
