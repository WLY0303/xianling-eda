"""线灵 CLI 入口。

子命令按里程碑逐步落地：
    rule  —— 阶段 2 (W2) 规则生成（已实现：网络类识别 + 叠层/载流/差分阻抗 → rules.json）
    annotate —— 原理图标注（已实现：功能分区名 + 差分阻抗/布线优先级/禁布区/电路提醒）
    plan  —— 阶段 3 (W3) 布线规划（已实现：phases/keepouts/tips/steps + playbook）
    route —— 阶段 4 (W4) 辅助布线
    check —— 阶段 4 (W4) 规则校验
    mcp   —— 阶段 5 (W5) MCP 服务
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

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
    r = sub.add_parser("rule", help="规则生成：网络类识别 + 叠层/载流/阻抗 → rules.json（可写回工程）")
    r.add_argument("netlist", help="网表 JSON（pcb_Net.getNetlist 解析结果）")
    r.add_argument("--board", help="板快照 board.json（可选，用于层/板框信息）")
    r.add_argument("--process", default="jlc-2layer", help="工艺档位名（兼容旧参数，默认 jlc-2layer）")
    r.add_argument("--stackup", help="叠层档位：jlc-2l-1.6 / jlc-4l-7628 / jlc-4l-3313（见 rules/stackups.json）")
    r.add_argument("--currents", help="每网络电流表 JSON（A）")
    r.add_argument("--targets", help="差分目标阻抗 JSON，如 {\"USB_DP\":90}")
    r.add_argument("--override", help="网络类人工覆盖 JSON")
    r.add_argument("--widths", help="显式线宽要求 JSON，如 {\"VCC\": 40}；低于工艺下限必须报错")
    r.add_argument("--write-back", action="store_true", help="把 rules 写回工程（网络类/设计规则/差分对）")
    r.add_argument("--project", help=".eprj3 工程路径（配合 --write-back）")
    r.add_argument("--dry-run", action="store_true", help="只预览写回内容，不改工程")
    r.add_argument("--report", metavar="PATH", help="把写回计划/报告写到该 JSON 文件")
    r.add_argument("--cli", help="lceda-pro 可执行文件路径（默认自动探测）")
    r.add_argument("-o", "--out", default="rules.json", help="输出 rules.json 路径")
    r.set_defaults(phase="阶段 2 / W2")

    # annotate
    an = sub.add_parser(
        "annotate",
        help="原理图标注：功能分区名 + 差分阻抗 / 布线优先级 / 禁布区 / 电路特殊提醒（annotations.json + EDA 脚本）",
    )
    an.add_argument("rules", help="rules.json")
    an.add_argument("--spec", required=True, help="标注规格 JSON（分区 / 标签位置 / 优先级 / 禁布区 / 电路提醒）")
    an.add_argument("--netlist", help="可选网表 JSON：校验分区 refs 位号都存在")
    an.add_argument("--emit-js", metavar="PATH", help="输出可在 lceda-pro invoke 运行的原理图标注脚本")
    an.add_argument("--no-clear", action="store_true", help="生成的 EDA 脚本不清空原理图页已有文本/矩形")
    an.add_argument("-o", "--out", default="annotations.json", help="输出 annotations.json 路径")
    an.set_defaults(phase="阶段 2 / W2（附属：原理图标注）")

    # plan
    pl = sub.add_parser("plan", help="智能规划：rules.json + 板快照 → plan.json（phases/keepouts/tips/steps）+ playbook")
    pl.add_argument("rules", help="rules.json")
    pl.add_argument("--board", required=True, help="板快照 board.json")
    pl.add_argument("-o", "--out", default="plan.json", help="输出 plan.json 路径")
    pl.add_argument("--emit-playbook", metavar="PATH", help="同时输出可 --dry-run 的 playbook（命令序列）")
    pl.add_argument("--phase-order", metavar="KEYS",
                    help="覆盖默认优先级顺序（逗号分隔，须为全排列）：默认 power,clock,diff,analog,signal,ground")
    pl.add_argument("--dry-run", action="store_true", help="只校验输入、plan 自检与 playbook dry-run，不写文件")
    pl.set_defaults(phase="阶段 3 / W3")

    # route
    rt = sub.add_parser("route", help="辅助布线：plan.json → 逐段落笔 + 回读 + 账本 + 校验")
    rt.add_argument("plan", help="plan.json")
    rt.add_argument("--project", help=".eprj3 工程路径（提供则打开临时会话执行）")
    rt.add_argument("--session", help="复用已打开的会话 id（与 --project 二选一）")
    rt.add_argument("--apply-rules", metavar="RULES", help="落笔前先把 rules.json 写回工程")
    rt.add_argument("--dry-run", action="store_true", help="只打印将执行的步骤，不落笔")
    rt.set_defaults(phase="阶段 4 / W4")

    # check
    ck = sub.add_parser("check", help="规则校验：对板快照做检查，四态输出 PASS/WARN/FAIL/UNKNOWN")
    ck.add_argument("snapshot", help="板快照 board.json")
    ck.add_argument("--rules", help="rules.json（校验供电线太细/差分/禁布区等规则合规项）")
    ck.add_argument("--min-severity", default="WARN", choices=["INFO", "WARN", "FAIL", "UNKNOWN"])
    ck.add_argument("--json", action="store_true", help="输出 JSON")
    ck.set_defaults(phase="阶段 4 / W4")

    # mcp（独立协议适配层，转发到上面四个子命令）
    mc = sub.add_parser("mcp", help="MCP 服务：把 rule/plan/route/check 暴露给 AI 工具（对话改板）")
    mc.add_argument("--transport", default="stdio", choices=["stdio", "sse"], help="传输方式（默认 stdio）")
    mc.add_argument("--port", type=int, default=8765, help="sse 模式端口")
    mc.set_defaults(phase="阶段 5 / W5（MCP）")

    return p


def _load_json_arg(value: str | None, name: str) -> dict:
    """参数既可以是 JSON 字符串，也可以是 JSON 文件路径。"""
    if not value:
        return {}
    text = value.strip()
    if text.startswith("{"):
        data = json.loads(text)
    else:
        p = Path(text)
        if not p.exists():
            raise FileNotFoundError(f"{name} 文件不存在：{value}")
        data = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{name} 必须是 JSON 对象（键→值）")
    return data


def _cmd_rule(args: argparse.Namespace) -> int:
    from .rulegen import RuleError, build_rules, summary

    stackup = args.stackup
    if not stackup:
        # 兼容旧 --process：只认 jlc-2layer → jlc-2l-1.6
        if args.process in ("jlc-2layer", "jlc-2l-1.6"):
            stackup = "jlc-2l-1.6"
        elif args.process in ("jlc-4layer", "jlc-4l-7628", "jlc-4l-3313"):
            stackup = "jlc-4l-7628" if args.process == "jlc-4layer" else args.process
        else:
            print(f"xianling rule: 未知工艺档位 {args.process!r}；请用 --stackup", file=sys.stderr)
            return 2

    try:
        netlist_data = json.loads(Path(args.netlist).read_text(encoding="utf-8"))
        currents = _load_json_arg(args.currents, "--currents")
        targets = _load_json_arg(args.targets, "--targets")
        overrides = _load_json_arg(args.override, "--override")
        widths = _load_json_arg(args.widths, "--widths")
        rules = build_rules(
            netlist_data,
            stackup,
            currents=currents,
            targets=targets,
            overrides=overrides,
            width_overrides=widths,
        )
    except (RuleError, FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"xianling rule: 错误：{e}", file=sys.stderr)
        return 1

    if args.write_back and not args.project:
        print("xianling rule: --write-back 需要同时指定 --project <.eprj3>", file=sys.stderr)
        return 2

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(rules, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    info = summary(rules)
    print(f"rules: {info['nets']} nets -> {out_path}")
    print("classes: " + ", ".join(f"{k}={v}" for k, v in sorted(info["classes"].items())))
    if info["diffPairs"]:
        print("diff pairs: " + ", ".join(info["diffPairs"]))

    if not args.write_back:
        if args.dry_run:
            print("xianling rule: --dry-run 只对 --write-back 生效，本次未写工程", file=sys.stderr)
        return 0

    from .writeback import (
        WritebackError,
        apply_writeback,
        build_report,
        build_writeback_plan,
        plan_lines,
    )

    try:
        plan = build_writeback_plan(rules)
    except WritebackError as e:
        print(f"xianling rule: 写回计划生成失败：{e}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"[write-back] dry-run（不修改工程）：{args.project}")
        for line in plan_lines(plan):
            print("  " + line)
        if args.report:
            rp = Path(args.report)
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text(
                json.dumps(build_report(plan, args.project, None, dry_run=True), ensure_ascii=False, indent=1) + "\n",
                encoding="utf-8",
            )
            print(f"report: {rp}")
        return 0

    print(f"[write-back] 工程：{args.project}")
    for line in plan_lines(plan):
        print("  " + line)
    try:
        result = apply_writeback(plan, args.project, cli=args.cli)
    except WritebackError as e:
        print(f"xianling rule: 写回失败：{e}", file=sys.stderr)
        return 1

    report = build_report(plan, args.project, result, dry_run=False)
    if args.report:
        rp = Path(args.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"report: {rp}")

    if not report["ok"]:
        if result.get("rolledBack"):
            steps = "、".join(result.get("rollback", {}).get("steps") or [])
            print(f"xianling rule: 写回失败，已回滚（{steps}）：{report.get('error')}", file=sys.stderr)
        else:
            print(f"xianling rule: 写回失败，回滚未确认：{report.get('error')}", file=sys.stderr)
        return 1

    checks = report["verification"]["checks"]
    print(f"[write-back] 回读校验：{sum(1 for c in checks if c['ok'])}/{len(checks)} 项通过")
    drc = report.get("drc") or {}
    if drc.get("checked"):
        print(f"[write-back] 飞线 {drc.get('ratlines')}，原生 DRC 违规 {drc.get('violations')}")
    print("[write-back] 完成：网络类/设计规则/差分对已写入并保存")
    return 0


def _cmd_annotate(args: argparse.Namespace) -> int:
    from .annotate import AnnotateError, build_annotations, emit_eda_js

    try:
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
        netlist = json.loads(Path(args.netlist).read_text(encoding="utf-8")) if args.netlist else None
        ann = build_annotations(rules, spec, netlist=netlist)
    except (AnnotateError, FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"xianling annotate: 错误：{e}", file=sys.stderr)
        return 1

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(ann, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    panel = ann["panel"]
    print(f"annotations: {len(ann['blocks'])} blocks, {len(ann['diffImpedance'])} diff pairs, "
          f"{len(ann['routePriority'])} priority phases, {len(ann['keepouts'])} keepouts, "
          f"{len(ann['circuitNotes'])} circuit notes, panel {len(panel['lines'])} lines -> {out_path}")
    for p in ann["diffImpedance"]:
        print(f"  diff {p['pair']}: W {p['width_mil']}mil / S {p['gap_mil']}mil -> {p['achieved_ohm']}ohm "
              f"(target {p['target_ohm']}ohm, {p.get('deviation_pct')}%)")

    if args.emit_js:
        js = emit_eda_js(ann, clear=not args.no_clear)
        jp = Path(args.emit_js)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(js, encoding="utf-8")
        print(f"eda script: {jp}")
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    from .plan import (
        PlanError,
        build_plan,
        build_playbook,
        dumps_plan,
        load_plan_rules,
        validate_plan,
        validate_playbook,
    )

    try:
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        board = json.loads(Path(args.board).read_text(encoding="utf-8"))
        plan = build_plan(rules, board, phase_order=args.phase_order)
        playbook = build_playbook(plan, rules, board)
        errs = validate_plan(plan, rules, board) + validate_playbook(playbook, plan, rules, board)
        if errs:
            raise PlanError("自检未通过：" + "；".join(errs[:6]) + (f"（共 {len(errs)} 条）" if len(errs) > 6 else ""))
    except (PlanError, FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"xianling plan: 错误：{e}", file=sys.stderr)
        return 1

    sm = plan["summary"]
    tag = "[dry-run] " if args.dry_run else ""
    if args.dry_run:
        print(f"xianling plan: {tag}校验通过（不写文件）")
    else:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(dumps_plan(plan))
        print(f"plan: {sm['nets']} nets -> {out_path}")
        if args.emit_playbook:
            pp = Path(args.emit_playbook)
            pp.parent.mkdir(parents=True, exist_ok=True)
            with open(pp, "w", encoding="utf-8", newline="\n") as f:
                f.write(dumps_plan(playbook))
            print(f"playbook: {len(playbook['ops'])} ops -> {pp}")

    print("phases: " + " | ".join(f"{p['id']} {p['key']} {p['count']}个" for p in plan["phases"]))
    print("keepouts: " + (", ".join(f"{k}={v}" for k, v in sm["keepouts_by_rule"].items()) or "0"))
    print("tips: {} (INFO {} / WARN {} / FAIL {})".format(
        sm["tips"], sm["tips_by_severity"]["INFO"], sm["tips_by_severity"]["WARN"], sm["tips_by_severity"]["FAIL"]))
    ch = sm["channels"]
    print(f"channels: checked {ch['checked']} (ok {ch['ok']} / tight {ch['tight']} / crowded {ch['crowded']})")
    print(f"via budget: {sm['via_budget_total']} vias; layer changes: {sm['layer_changes']}")
    print("steps: {} (route {} / via {} / pour {} / finish {}); playbook ops: {}".format(
        sm["steps"], sm["steps_by_kind"]["route"], sm["steps_by_kind"]["via"],
        sm["steps_by_kind"]["pour"], sm["steps_by_kind"]["finish"], len(playbook["ops"])))
    print(f"digests: rules {plan['rulesDigest']} / board {plan['boardDigest']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_help()
        return 0
    if args.command == "rule":
        return _cmd_rule(args)
    if args.command == "annotate":
        return _cmd_annotate(args)
    if args.command == "plan":
        return _cmd_plan(args)
    print(f"xianling {args.command}: " + _STUB.format(phase=args.phase), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
