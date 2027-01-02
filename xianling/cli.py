"""线灵 CLI 入口。

子命令按里程碑逐步落地：
    rule  —— 阶段 2 (W2) 规则生成（已实现：网络类识别 + 叠层/载流/差分阻抗 → rules.json）
    annotate —— 原理图标注（已实现：功能分区名 + 差分阻抗/布线优先级/禁布区/电路提醒）
    plan  —— 阶段 3 (W3) 布线规划（已实现：phases/keepouts/tips/steps + playbook）
    route —— 阶段 4 (W4) 辅助布线（已实现：按 plan 逐段落笔 + 回读 + 账本 + 回退重试 + 续跑 + 收尾门禁）
    check —— 阶段 4 (W4) 规则合规校验（已实现：四态 PASS/WARN/FAIL/UNKNOWN，缺数据报 UNKNOWN）
    mcp   —— 阶段 5 (W5) MCP 服务（已实现：xianling/mcp_server.py，7 tools + 3 resources，stdio）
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
    rt = sub.add_parser("route", help="辅助布线：plan.json → 逐段落笔（每步回读/账本/回退重试/续跑）+ 收尾门禁")
    rt.add_argument("plan", help="plan.json")
    rt.add_argument("--rules", help="rules.json（按网络类取线宽/差分过孔；与 plan.rulesDigest 核对）")
    rt.add_argument("--project", help="工程文件 .eprj3/.eprj2 或包含它的目录（打开 headless 会话执行；实验请用临时副本）")
    rt.add_argument("--session", help="复用已打开的会话 id（与 --project 二选一；不关闭用户会话）")
    rt.add_argument("--board", help="工程里的板名（如「线灵梁山」，多块板时用；默认当前聚焦的板 / 仅一块板时唯一板）")
    rt.add_argument("--pcb", help="工程内 PCB 文档名（与 --board 二选一；两者都给须指向同一块板）")
    rt.add_argument("--paths", metavar="PATH", help="落板级路径点覆盖 JSON（人工微调 waypoints/vias，按步序号）")
    rt.add_argument("-o", "--out", default="journal.json", help="输出账本 journal.json")
    rt.add_argument("--resume", action="store_true", help="从 --out 账本续跑（先核对画布与账本一致，再从下一步继续）")
    rt.add_argument("--max-retries", type=int, default=2, help="单动作失败重试次数（默认 2）")
    rt.add_argument("--on-error", choices=["stop", "continue"], default="stop", help="失败时停手或继续后续步骤（默认 stop）")
    rt.add_argument("--stop-after", type=int, metavar="N", help="完成 N 步后停手（模拟中断，退出码 3），用于验证 --resume 续跑")
    rt.add_argument("--dry-run", action="store_true", help="只打印将执行的动作，不落笔、不写账本")
    rt.add_argument("--check-out", metavar="PATH", help="把收尾门禁里的离线合规检查报告写到该路径")
    rt.add_argument("--apply-rules", metavar="RULES", help="落笔前先把 rules.json 写回工程（需 --project）")
    rt.add_argument("--cli", help="lceda-pro 可执行文件路径（默认自动探测）")
    rt.set_defaults(phase="阶段 4 / W4")

    # check
    ck = sub.add_parser("check", help="规则合规校验：对板快照四态输出 PASS/WARN/FAIL/UNKNOWN（缺数据报 UNKNOWN，不算通过）")
    ck.add_argument("snapshot", help="板快照 board.json")
    ck.add_argument("--rules", help="rules.json（供电线太细/差分/禁布区/去耦等规则合规项）")
    ck.add_argument("--drc", metavar="PATH", help="原生 DRC 结果 JSON（drc.json / pcb_Drc.check 原始返回 / route 账本 gates）")
    ck.add_argument("--journal", metavar="PATH", help="route 账本 journal.json（取其中 gates 的原生 DRC 结果）")
    ck.add_argument("--check-rules", help="校验规则表（默认 rules/check_rules.json）")
    ck.add_argument("--plan-rules", help="规划规则表（默认 rules/plan_rules.json，用于禁布区/去耦阈值）")
    ck.add_argument("--min-severity", default="WARN", choices=["PASS", "INFO", "WARN", "UNKNOWN", "FAIL"],
                    help="终端明细打印门槛（默认 WARN；汇总行始终打印）")
    ck.add_argument("--json", action="store_true", help="输出 JSON")
    ck.add_argument("-o", "--out", metavar="PATH", help="把校验报告写到该 JSON 文件")
    ck.set_defaults(phase="阶段 4 / W4")

    # boards —— 已有工程：找板（工程树里的板子 → 原理图 / PCB 文档）
    bd = sub.add_parser("boards", help="找板：列出已有工程里的板子（板名 → 原理图 / PCB 文档 / 当前聚焦板）")
    bd.add_argument("project", nargs="?", help="工程文件 .eprj3/.eprj2 或包含它的目录（与 --session 二选一）")
    bd.add_argument("--session", help="已打开的 EDA 会话 id（只读，不切换你正在看的文档）")
    bd.add_argument("--json", action="store_true", help="输出 JSON（boards/0.1）")
    bd.add_argument("--cli", help="lceda-pro 可执行文件路径（默认自动探测）")
    bd.set_defaults(phase="阶段 4+ / 已有工程")

    # snap —— 已有工程：读板快照 + 网表（给 rule/plan/check/route 用）
    sn = sub.add_parser("snap", help="读板：从已有工程/会话导出 board.json + netlist.json（找板 → 读快照）")
    sn.add_argument("--project", help="工程文件或目录（headless 临时打开，用完即关）")
    sn.add_argument("--session", help="已打开的会话 id（不关闭；需要时切到目标板）")
    sn.add_argument("--board", help="板名（多块板时用；默认当前聚焦的板 / 唯一板）")
    sn.add_argument("--pcb", help="PCB 文档名（与 --board 二选一）")
    sn.add_argument("-o", "--out", default="board.json", help="板快照输出路径（默认 board.json）")
    sn.add_argument("--netlist", metavar="PATH", help="网表输出路径（pcb_Net.getNetlist；给 --rule 用）")
    sn.add_argument("--cli", help="lceda-pro 可执行文件路径（默认自动探测）")
    sn.set_defaults(phase="阶段 4+ / 已有工程")

    # reuse —— 已有工程：复用同工程参照板（逐脚同网表）的摆放 + 走线 + 过孔 + 铺铜
    ru = sub.add_parser("reuse", help="复用：同工程里有逐脚同网表的参照板 → 把它的摆放/走线/过孔/铺铜移植到目标板（默认只校验，--apply 才落笔）")
    ru.add_argument("--project", help="工程文件或目录（headless 临时打开，用完即关）")
    ru.add_argument("--session", help="已打开的会话 id（不关闭；会切到参照板读取再切回目标板）")
    ru.add_argument("--board", help="目标板名（默认当前聚焦的板 / 唯一板）")
    ru.add_argument("--pcb", help="目标 PCB 文档名（与 --board 二选一）")
    ru.add_argument("--from", dest="from_ref", metavar="REF", help="参照板：板名或 PCB 文档名（不给则自动在同工程其它板里找“逐脚同网表且有铜”的）")
    ru.add_argument("--apply", action="store_true", help="真正落笔（默认只校验 + 打印计划，不改画布）")
    ru.add_argument("--clean", action="store_true", help="目标板已有铜时先删后建（清理目标板现有走线/过孔/铺铜；需配合 --apply）")
    ru.add_argument("--chunk", type=int, default=60, help="批量建线每批条数（默认 60）")
    ru.add_argument("--report", metavar="PATH", help="复用报告 JSON 输出路径")
    ru.add_argument("--json", action="store_true", help="把报告 JSON 打印到 stdout")
    ru.add_argument("--cli", help="lceda-pro 可执行文件路径（默认自动探测）")
    ru.set_defaults(phase="阶段 4+ / 已有工程")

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


def _write_text(path: str | Path, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _cmd_route(args: argparse.Namespace) -> int:
    from .journal import dumps_journal, load_journal
    from .plan import PlanError
    from .route import (
        EdaBackend,
        RouteError,
        SimBackend,
        dumps_paths,
        load_paths,
        prepare_steps,
        run_route,
    )

    try:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8")) if args.rules else None
        paths = None
        if args.paths:
            paths = load_paths(json.loads(Path(args.paths).read_text(encoding="utf-8")))
        prepared = prepare_steps(plan, rules, paths)
    except (RouteError, FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"xianling route: 错误：{e}", file=sys.stderr)
        return 1

    if args.dry_run:
        print(f"route: dry-run（不落笔） plan {plan.get('planVersion')} / {len(prepared)} 步")
        for prep in prepared:
            if prep["kind"] == "route":
                extra = ""
                if prep["paths_overridden"]:
                    extra += " [paths覆盖]"
                if prep["detours"]:
                    extra += f" [禁布绕行 {len(prep['detours'])} 处]"
                if prep["diag_count"]:
                    extra += f" [非45°斜段 {prep['diag_count']}]"
                print(f"  step {prep['seq']:>2} {prep['kind']:<6} {prep['net']:<8} {prep['phase']:<3} "
                      f"L{prep['layer']} W{prep['width']:g} -> {len(prep['ops'])} 段{extra}")
            elif prep["kind"] == "via":
                stub = "短桩+过孔" if prep["stub"] else "过孔"
                print(f"  step {prep['seq']:>2} {prep['kind']:<6} {prep['net']:<8} {prep['phase']:<3} "
                      f"{stub} -> ({prep['to'][0]:g},{prep['to'][1]:g}) {prep['via']['drill_mil']:g}/{prep['via']['diameter_mil']:g} L{prep['layer']}")
            elif prep["kind"] == "pour":
                b = prep["boundary"]
                print(f"  step {prep['seq']:>2} {prep['kind']:<6} {prep['net']:<8} {prep['phase']:<3} "
                      f"L{prep['layer']} {prep['name']} 范围 [{b[0]:g},{b[1]:g}]-[{b[2]:g},{b[3]:g}]")
            else:
                print(f"  step {prep['seq']:>2} {prep['kind']:<6} 收尾门禁（飞线/DRC/等长/回读/合规检查/目检）")
        return 0

    if args.project and args.session:
        print("xianling route: --project 与 --session 只能二选一", file=sys.stderr)
        return 2
    if args.apply_rules and not args.project:
        print("xianling route: --apply-rules 需要同时给 --project", file=sys.stderr)
        return 2
    if args.resume and not Path(args.out).exists():
        print(f"xianling route: --resume 需要已有账本：{args.out}", file=sys.stderr)
        return 2

    session = None
    backend = None
    cli_path = args.cli
    try:
        if args.apply_rules:
            from .writeback import WritebackError, apply_writeback, build_writeback_plan
            rdoc = json.loads(Path(args.apply_rules).read_text(encoding="utf-8"))
            wb_plan = build_writeback_plan(rdoc)
            wb = apply_writeback(wb_plan, args.project, cli=args.cli)
            if not wb.get("ok"):
                print(f"xianling route: --apply-rules 写回失败：{wb.get('error')}", file=sys.stderr)
                return 1
            print(f"apply-rules: 已把 {args.apply_rules} 写回工程（回读校验通过）")

        if args.project or args.session:
            from .eda import Cli, EdaError, EdaSession, resolve_cli
            from .project import ProjectError, locate_project
            exe = resolve_cli(cli_path)
            if not exe:
                print("xianling route: 找不到 lceda-pro 可执行文件，请用 --cli 指定", file=sys.stderr)
                return 2
            cli = Cli(exe)
            try:
                if args.project:
                    session = EdaSession.open_project(cli, locate_project(args.project), pcb=args.pcb, board=args.board)
                else:
                    session = EdaSession.attach(cli, args.session, pcb=args.pcb, board=args.board)
            except ProjectError as e:
                print(f"xianling route: 找板失败：{e}", file=sys.stderr)
                return 2
            except EdaError as e:
                print(f"xianling route: 打开工程/会话失败：{e}", file=sys.stderr)
                return 1
            backend = EdaBackend(session)
            mode = "eda"
            where = (f"板「{session.board_name}」/ PCB「{session.pcb_name}」 @ {args.project}" if args.project
                     else f"板「{session.board_name}」/ PCB「{session.pcb_name}」 @ session:{args.session}")
        else:
            backend = SimBackend()
            mode = "sim"
            where = "sim（内存画布演练，未连接 EDA；真实落板请给 --project 或 --session）"

        resume_journal = load_journal(args.out) if args.resume else None
        journal = run_route(plan, rules, backend, paths=paths, max_retries=max(0, int(args.max_retries)),
                            on_error=args.on_error, stop_after=args.stop_after,
                            resume_journal=resume_journal, project=(args.project if args.project else None),
                            mode=mode)
    except (RouteError, PlanError, FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"xianling route: 错误：{e}", file=sys.stderr)
        return 1
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass

    _write_text(args.out, dumps_journal(journal))
    gates = journal.get("gates") or {}
    if args.check_out and (gates.get("offline_check") or {}).get("report"):
        _write_text(args.check_out, dumps_paths(gates["offline_check"]["report"]))

    steps = journal["steps"]
    done = [s for s in steps if s["status"] == "done"]
    failed = [s for s in steps if s["status"] == "failed"]
    rounds = journal["rounds"]
    ok_rounds = [r for r in rounds if r["status"] == "ok"]
    retries = sum(s["actions"]["retries"] for s in steps)
    rollbacks = sum(s["actions"]["rollbacks"] for s in steps)
    print(f"route: plan {len(prepared)} 步 -> {args.out}（backend={mode}，{where}）")
    for s in steps:
        a = s["actions"]
        extra = f"，重试 {a['retries']}" if a["retries"] else ""
        extra += f"，回退 {a['rollbacks']}" if a["rollbacks"] else ""
        extra += f"，先删后画删 {a['deleted']}" if a["deleted"] else ""
        if s["status"] == "done":
            print(f"  step {s['seq']:>2} {s['kind']:<6} {s['net'] or '-':<8} {s['phase']:<3} 完成："
                  f"线 {a['lines']} / 孔 {a['vias']} / 铜 {a['pours']}{extra}")
        else:
            print(f"  step {s['seq']:>2} {s['kind']:<6} {s['net'] or '-':<8} {s['phase']:<3} 失败：{s.get('error')}{extra}")
    fin = journal.get("final") or {}
    rec = fin.get("reconcile") or {}
    print(f"rounds: {len(rounds)}（ok {len(ok_rounds)} / failed {len(rounds) - len(ok_rounds)}）；重试 {retries}；回退 {rollbacks}")
    print(f"final: lines {fin.get('lineCount')} / vias {fin.get('viaCount')} / pours {fin.get('pourCount')}；"
          f"对账 {'OK' if rec.get('ok') else 'FAIL'}（账本 {rec.get('ledgerIds')} id ↔ 画布 {rec.get('actualIds')} id，"
          f"切段豁免 {rec.get('resplit_total')}，missing {len(rec.get('missing') or [])}，unexpected {len(rec.get('unexpected') or [])}）")
    if gates:
        gl = " | ".join(f"{k} {gates[k]['status']}" for k in
                        ("ratlines", "drc", "net_length", "readback", "offline_check", "manual") if k in gates)
        print("gates: " + gl)
        ng = gates.get("net_length") or {}
        for row in ng.get("pairs") or []:
            print(f"  net_length {row['pair']}: P={row.get('p')} N={row.get('n')} Δ={row.get('delta_mil')}mil -> {row['status']}")
        oc = gates.get("offline_check") or {}
        if oc.get("status") in ("WARN", "FAIL", "UNKNOWN"):
            for it in oc.get("items") or []:
                print(f"  check [{it['status']}] {it['rule_id']}: {it['message']}")
    print(f"result: {'OK' if journal['ok'] else ('INTERRUPTED（可 --resume 续跑）' if journal.get('interrupted') and not failed else 'FAILED')}"
          f"（步骤 {len(done)}/{len(prepared)} 完成）")
    if journal["ok"]:
        return 0
    if args.stop_after is not None and not failed:
        return 3
    return 1


def _cmd_boards(args: argparse.Namespace) -> int:
    """找板：列出一个已有工程（或已开会话）里的板子：板名 → 原理图 / PCB 文档 / 当前聚焦板。"""
    from .eda import Cli, EdaError, EdaSession, resolve_cli
    from .project import ProjectError, listing_text, locate_project

    if args.project and args.session:
        print("xianling boards: 工程路径与 --session 只能二选一", file=sys.stderr)
        return 2
    if not args.project and not args.session:
        print("xianling boards: 需要给工程路径（.eprj3/.eprj2 或目录）或 --session <id>", file=sys.stderr)
        return 2
    exe = resolve_cli(args.cli)
    if not exe:
        print("xianling boards: 找不到 lceda-pro 可执行文件，请用 --cli 指定", file=sys.stderr)
        return 2
    cli = Cli(exe)
    tmp_session = None
    try:
        if args.session:
            listing = EdaSession.probe_listing(cli, args.session)
        else:
            project = locate_project(args.project)
            doc = cli.raw("doctor", timeout=40)
            val = doc.get("value", {}) if doc.get("ok") else {}
            if not (doc.get("ok") and val.get("connected") and val.get("versionMatch")):
                raise EdaError(f"客户端桥未就绪：connected={val.get('connected')} versionMatch={val.get('versionMatch')}")
            env = cli.raw("open", "--path", project, "--headless", "true", timeout=300)
            if not env.get("ok"):
                raise EdaError(f"open 失败：{json.dumps(env, ensure_ascii=False)[:300]}")
            tmp_session = env["value"]["sessionId"]
            listing = EdaSession.probe_listing(cli, tmp_session)
    except ProjectError as e:
        print(f"xianling boards: {e}", file=sys.stderr)
        return 2
    except EdaError as e:
        print(f"xianling boards: {e}", file=sys.stderr)
        return 1
    finally:
        if tmp_session:
            try:
                cli.raw("session", "close", "--session", tmp_session, "--destroy", timeout=60)
            except Exception:
                pass
        cli.close()
    if args.json:
        print(json.dumps(listing, ensure_ascii=False, indent=1))
    else:
        print(listing_text(listing))
    return 0


def _cmd_snap(args: argparse.Namespace) -> int:
    """读板：从已有工程/会话导出板快照 board.json（+ 可选网表 netlist.json）。"""
    from datetime import datetime

    from .eda import Cli, EdaError, EdaSession, resolve_cli
    from .project import ProjectError, locate_project

    if bool(args.project) == bool(args.session):
        print("xianling snap: --project 与 --session 必须给一个且只给一个", file=sys.stderr)
        return 2
    exe = resolve_cli(args.cli)
    if not exe:
        print("xianling snap: 找不到 lceda-pro 可执行文件，请用 --cli 指定", file=sys.stderr)
        return 2
    cli = Cli(exe)
    session = None
    proj_file = ""
    try:
        if args.project:
            proj_file = locate_project(args.project)
            session = EdaSession.open_project(cli, proj_file, pcb=args.pcb, board=args.board)
        else:
            session = EdaSession.attach(cli, args.session, pcb=args.pcb, board=args.board)
        snap = session.snapshot()
        netlist = session.netlist() if args.netlist else None
        meta = {"projectFile": Path(proj_file).name if proj_file else (session.project_info or {}).get("friendlyName", ""),
                "board": session.board_name or "", "pcb": session.pcb_name or "",
                "collectedAt": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        where = proj_file or f"session:{args.session}"
    except ProjectError as e:
        print(f"xianling snap: {e}", file=sys.stderr)
        return 2
    except EdaError as e:
        print(f"xianling snap: {e}", file=sys.stderr)
        return 1
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        cli.close()

    doc = {"source": meta, "note": "xianling snap 从已有工程/会话只读回读（板快照；只读，不改画布）。",
           "board": snap["board"]}
    _write_text(args.out, json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    if args.netlist:
        _write_text(args.netlist, json.dumps(netlist, ensure_ascii=False, indent=1) + "\n")
    b = snap["board"]
    pads = [p for c in b["components"] for p in c["pads"]]
    pads_xy = [p for p in pads if isinstance(p.get("x"), (int, float)) and isinstance(p.get("y"), (int, float))]
    print(f"snap: 板「{meta['board']}」→ PCB「{meta['pcb']}」（{where}）")
    print(f"  board -> {args.out}：器件 {len(b['components'])} / 焊盘 {len(pads)}（带坐标 {len(pads_xy)}）/ "
          f"网络 {len(b['nets'])} / 走线 {len(b['lines'])} / 过孔 {len(b['vias'])} / 板框 {len(b['outlines'])}")
    if args.netlist:
        nl = netlist["netlist"]
        print(f"  netlist -> {args.netlist}：器件 {len(nl.get('components') or {})}")
    return 0


def _cmd_reuse(args: argparse.Namespace) -> int:
    """复用：同工程参照板（逐脚同网表）的摆放 + 走线 + 过孔 + 铺铜 → 目标板。"""
    from .eda import Cli, EdaError, EdaSession, resolve_cli
    from .project import ProjectError, locate_project, select_board
    from .reuse import ReuseError, report_text, run_reuse

    if bool(args.project) == bool(args.session):
        print("xianling reuse: --project 与 --session 必须给一个且只给一个", file=sys.stderr)
        return 2
    exe = resolve_cli(args.cli)
    if not exe:
        print("xianling reuse: 找不到 lceda-pro 可执行文件，请用 --cli 指定", file=sys.stderr)
        return 2
    cli = Cli(exe)
    session = None
    try:
        if args.project:
            proj_file = locate_project(args.project)
            session = EdaSession.open_project(cli, proj_file, pcb=args.pcb, board=args.board)
        else:
            proj_file = ""
            session = EdaSession.attach(cli, args.session, pcb=args.pcb, board=args.board)
        listing = session.probe_listing(cli, session.session)
        target = select_board(listing, board=args.board, pcb=args.pcb)
        print(f"reuse: 目标 板「{target['board']}」→ PCB「{target['pcb']['name']}」"
              f"（{proj_file or f'session:{args.session}'}；依据 {target['how']}）")
        report = run_reuse(session, target, ref=args.from_ref, apply=bool(args.apply),
                           clean=bool(args.clean), chunk=int(args.chunk), log=print)
    except ProjectError as e:
        print(f"xianling reuse: 找板失败：{e}", file=sys.stderr)
        return 2
    except ReuseError as e:
        print(f"xianling reuse: {e}", file=sys.stderr)
        return 1
    except EdaError as e:
        print(f"xianling reuse: EDA 交互失败：{e}", file=sys.stderr)
        return 1
    finally:
        if session is not None:
            try:
                session.close()
            except Exception:
                pass
        cli.close()

    if args.report:
        _write_text(args.report, json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(report_text(report))
        if args.report:
            print(f"  report -> {args.report}")
        if not args.apply:
            print("  （dry-run：未改画布；确认无误加 --apply 落笔）")
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    from .check import CheckError, load_check_rules, report_text, run_checks
    from .plan import load_plan_rules

    try:
        snapshot = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8")) if args.rules else None
        drc = None
        if args.drc:
            drc = json.loads(Path(args.drc).read_text(encoding="utf-8"))
            if isinstance(drc, dict) and "groups" not in drc and "violations" not in drc and "leaves" not in drc:
                drc = drc.get("drc", drc)
        if args.journal and drc is None:
            jr = json.loads(Path(args.journal).read_text(encoding="utf-8"))
            g = (jr.get("gates") or {}).get("drc")
            if g is not None:
                drc = {"violations": g.get("violations") if g.get("violations") is not None else -1,
                       "details": g.get("leaves") or []}
                if g.get("status") == "UNKNOWN":
                    drc = None
        cr = load_check_rules(args.check_rules)
        pr = load_plan_rules(args.plan_rules) if args.plan_rules else None
        report = run_checks(snapshot, rules=rules, drc=drc, check_rules=cr, plan_rules=pr)
    except (CheckError, FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"xianling check: 错误：{e}", file=sys.stderr)
        return 2

    if args.out:
        _write_text(args.out, json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        print(report_text(report, args.min_severity))
    if args.out and not args.json:
        print(f"report: {args.out}")
    if report["overall"] == "FAIL":
        return 1
    if report["overall"] == "UNKNOWN":
        return 3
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
    if args.command == "route":
        return _cmd_route(args)
    if args.command == "check":
        return _cmd_check(args)
    if args.command == "boards":
        return _cmd_boards(args)
    if args.command == "snap":
        return _cmd_snap(args)
    if args.command == "reuse":
        return _cmd_reuse(args)
    if args.command == "mcp":
        from .mcp_server import main as mcp_main

        return mcp_main(["--transport", args.transport, "--port", str(args.port)])
    print(f"xianling {args.command}: " + _STUB.format(phase=args.phase), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
