"""线灵 MCP 服务层（W5）：把 rule / plan / check / route / 读板 / 写回 暴露成 MCP tools + resources。

定位：**只做协议适配**，每个 tool 内部调用与 CLI 相同的 Python 函数（不复制业务逻辑、不绕过校验）。
独立入口：`xianling-mcp`（pyproject script）或 `python -m xianling mcp --transport stdio`。

依赖：`mcp` Python SDK 为可选依赖（`pip install -e .[mcp]`）；不装不影响 CLI，只影响本模块。
兼容 mcp 2.x（`MCPServer`）与 1.x（`FastMCP`）。

工具（7 个）：
    xianling_read_board     读当前工程/文件：板快照 + 网表摘要
    xianling_classify_nets  网络类识别（电源/地/差分/时钟/模拟/普通 + 置信度 + 依据）
    xianling_rule           规则表（叠层/载流/差分阻抗）
    xianling_apply_rules    写回工程规则/网络类/差分对（写操作：必须 confirm=true 且 dry_run=false）
    xianling_plan           施工规划图 plan + playbook
    xianling_check          四态合规校验（PASS/WARN/FAIL/UNKNOWN）
    xianling_route          按 plan 逐段落笔（写操作：必须 confirm=true 且 dry_run=false）

资源（3 个）：
    xianling://stackups        叠层库 rules/stackups.json
    xianling://constraints     规则目录 rules/constraints.json
    xianling://netclass-rules  网络类识别规则 rules/netclass.json

安全边界：
- 写操作（xianling_apply_rules / xianling_route）默认 `dry_run=true, confirm=false`：只预览不落笔；
  真正写必须显式 `confirm=true` 且 `dry_run=false`；只给了 confirm 但 dry_run 仍为 true 时也只预览。
- 不调用自动布线（autoRouting）、不导出 DSN/SES、不改原理图、不改器件；
- 结论一律带 rule_id 或四态状态，不返回“感觉没问题”。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RULES_DIR = ROOT / "rules"

SERVER_NAME = "xianling"


class ToolInputError(ValueError):
    """工具入参错误（返回给调用方，不抛栈）。"""


# ---------------------------------------------------------------------------- 通用小工具


def _load_arg(arg: Any, name: str, *, allow_list: bool = False) -> Any:
    """入参既可以是 JSON 字符串（{...} / [...]），也可以是 JSON 文件路径。"""
    if isinstance(arg, (dict, list)):
        return arg
    if not isinstance(arg, str) or not arg.strip():
        raise ToolInputError(f"{name} 不能为空（给 JSON 字符串或 JSON 文件路径）")
    text = arg.strip()
    try:
        if text[0] in "{[":
            data = json.loads(text)
        else:
            p = Path(text)
            if not p.is_file():
                raise ToolInputError(f"{name} 文件不存在：{arg}")
            data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ToolInputError(f"{name} 不是合法 JSON：{e}") from e
    if isinstance(data, dict) and not allow_list:
        return data
    if isinstance(data, list):
        if allow_list:
            return data
        raise ToolInputError(f"{name} 必须是 JSON 对象或网表/规则文件")
    return data


def _load_mapping(arg: Any, name: str) -> dict:
    if arg is None or arg == "":
        return {}
    data = _load_arg(arg, name)
    if not isinstance(data, dict):
        raise ToolInputError(f"{name} 必须是 JSON 对象（键→值）")
    return data


def _unwrap_board(doc: Any) -> dict:
    if isinstance(doc, dict) and isinstance(doc.get("board"), dict):
        return doc["board"]
    return doc if isinstance(doc, dict) else {}


def _unwrap_netlist(doc: Any) -> dict:
    if isinstance(doc, dict) and isinstance(doc.get("netlist"), dict):
        return doc["netlist"]
    return doc if isinstance(doc, dict) else {}


def _board_summary(doc: Any) -> dict:
    b = _unwrap_board(doc)
    comps = b.get("components") or []
    pads = [p for c in comps for p in (c.get("pads") or [])]
    pads_xy = [p for p in pads if isinstance(p.get("x"), (int, float)) and isinstance(p.get("y"), (int, float))]
    lines = b.get("lines") or []
    vias = b.get("vias") or []
    outlines = b.get("outlines") or []
    nets = b.get("nets")
    if isinstance(nets, dict):
        names = sorted(k for k in nets.keys() if k)
    else:
        names = sorted({p.get("net") for p in pads if p.get("net")} | {l.get("net") for l in lines if l.get("net")})
    return {
        "project": (b.get("project") or {}).get("name") if isinstance(b.get("project"), dict) else None,
        "pcb": (b.get("pcb") or {}).get("name") if isinstance(b.get("pcb"), dict) else None,
        "components": len(comps),
        "pads": len(pads),
        "padsWithGeometry": len(pads_xy),
        "nets": len(names),
        "netNames": names[:60],
        "lines": len(lines),
        "vias": len(vias),
        "outlines": len(outlines),
        "designators": [c.get("designator") for c in comps][:80],
    }


def _netlist_summary(doc: Any) -> dict:
    from .netclass import extract_nets

    nl = _unwrap_netlist(doc)
    comps = nl.get("components")
    nets = extract_nets(nl)
    return {"components": len(comps) if hasattr(comps, "__len__") else 0,
            "nets": len(nets), "pins": sum(len(v) for v in nets.values()),
            "netNames": sorted(nets)[:60]}


def _write_json(path: str | Path, doc: Any) -> str:
    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    return str(p)


def _err(e: Exception) -> dict:
    return {"ok": False, "error": str(e), "errorType": type(e).__name__}


# ---------------------------------------------------------------------------- Tools（业务函数，CLI 复用同一套）


def tool_read_board(project: str | None = None, session: str | None = None, board: str | None = None,
                    pcb: str | None = None, board_file: str | None = None, netlist_file: str | None = None,
                    out_dir: str | None = None) -> dict:
    """读板：返回板快照 + 网表摘要（只读）。

    - 离线：给 board_file（board.json）与/或 netlist_file（netlist.json）；
    - 真实工程：给 project（.eprj3/.eprj2 或目录，headless 临时打开用完即关）或 session（已打开会话，不关闭）；
      多块板时用 board / pcb 指定；out_dir 非空时把 board.json / netlist.json 写到该目录。
    """
    try:
        if board_file or netlist_file:
            bdoc = _load_arg(board_file, "board_file") if board_file else None
            ndoc = _load_arg(netlist_file, "netlist_file") if netlist_file else None
            written = {}
            if out_dir:
                if bdoc is not None:
                    written["board"] = _write_json(Path(out_dir) / "board.json", bdoc)
                if ndoc is not None:
                    written["netlist"] = _write_json(Path(out_dir) / "netlist.json", ndoc)
            return {"ok": True, "mode": "files",
                    "board": _board_summary(bdoc) if bdoc is not None else None,
                    "netlist": _netlist_summary(ndoc) if ndoc is not None else None,
                    "written": written}
        if bool(project) == bool(session):
            raise ToolInputError("需要给 board_file/netlist_file，或 project 与 session 二选一")
        from .eda import Cli, EdaError, EdaSession, resolve_cli
        from .project import ProjectError, locate_project

        exe = resolve_cli(None)
        if not exe:
            raise ToolInputError("找不到 lceda-pro 可执行文件（未安装/未在 PATH）；离线请用 board_file/netlist_file")
        cli = Cli(exe)
        sess = None
        try:
            if project:
                sess = EdaSession.open_project(cli, locate_project(project), pcb=pcb, board=board)
            else:
                sess = EdaSession.attach(cli, session, pcb=pcb, board=board)
            snap = sess.snapshot()
            netlist = sess.netlist()
            meta = {"projectFile": Path(project).name if project else (sess.project_info or {}).get("friendlyName", ""),
                    "board": sess.board_name or "", "pcb": sess.pcb_name or ""}
        except (ProjectError, EdaError) as e:
            raise ToolInputError(f"读板失败：{e}") from e
        finally:
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass
            cli.close()
        bdoc = {"source": meta, "note": "xianling_read_board（MCP）只读回读；只读不改画布。", "board": snap["board"]}
        ndoc = netlist
        written = {}
        if out_dir:
            written["board"] = _write_json(Path(out_dir) / "board.json", bdoc)
            written["netlist"] = _write_json(Path(out_dir) / "netlist.json", ndoc)
        return {"ok": True, "mode": "eda", "meta": meta,
                "board": _board_summary(bdoc), "netlist": _netlist_summary(ndoc), "written": written}
    except Exception as e:  # noqa: BLE001
        return _err(e)


def tool_classify_nets(netlist: str, overrides: str | None = None) -> dict:
    """网络类识别：返回每网络 class / confidence / reason（差分带 pair/pair_role/peer）。"""
    try:
        from .netclass import classify, unwrap_netlist

        nl = unwrap_netlist(_load_arg(netlist, "netlist"))
        ov = _load_mapping(overrides, "overrides")
        res = classify(nl, overrides=ov or None)
        counts: dict[str, int] = {}
        for v in res.values():
            counts[v["class"]] = counts.get(v["class"], 0) + 1
        return {"ok": True, "nets": res, "counts": counts}
    except Exception as e:  # noqa: BLE001
        return _err(e)


def tool_rule(netlist: str, stackup: str = "jlc-2l-1.6", currents: str | None = None, targets: str | None = None,
              overrides: str | None = None, widths: str | None = None, out: str | None = None) -> dict:
    """生成规则表 rules.json：网络类识别 + IPC-2221 载流线宽 + 差分阻抗初值，每条带 rule_id 与来源。"""
    try:
        from .rulegen import build_rules, summary
        from .plan import digest

        nl = _load_arg(netlist, "netlist")
        rules = build_rules(nl, stackup, currents=_load_mapping(currents, "currents") or None,
                            targets=_load_mapping(targets, "targets") or None,
                            overrides=_load_mapping(overrides, "overrides") or None,
                            width_overrides=_load_mapping(widths, "widths") or None)
        path = _write_json(out, rules) if out else None
        return {"ok": True, "stackup": stackup, "summary": summary(rules), "rulesDigest": digest(rules),
                "out": path, "rules": rules}
    except Exception as e:  # noqa: BLE001
        return _err(e)


def tool_apply_rules(rules: str, project: str | None = None, dry_run: bool = True, confirm: bool = False,
                     report: str | None = None) -> dict:
    """把规则写回工程（网络类 / 设计规则条目 / 差分对）。写操作：必须 confirm=true 且 dry_run=false。"""
    try:
        from .plan import digest
        from .writeback import WritebackError, apply_writeback, build_report, build_writeback_plan, plan_lines

        rules_doc = _load_arg(rules, "rules")
        if not isinstance(rules_doc.get("rules"), list):
            raise ToolInputError("rules 需要是 rules.json（含 rules 数组）")
        wb_plan = build_writeback_plan(rules_doc)
        lines = plan_lines(wb_plan)
        will_write = bool(confirm) and not bool(dry_run)
        if not will_write:
            why = ("写操作默认演练：未写工程" if not confirm else "dry_run=true：即使 confirm=true 也只预览不写")
            rep = build_report(wb_plan, project or "<未给 project>", None, dry_run=True)
            path = _write_json(report, rep) if report else None
            return {"ok": True, "dryRun": True, "written": False, "confirm": bool(confirm), "project": project,
                    "rulesDigest": digest(rules_doc), "plan": lines, "planSummary": rep.get("plan"),
                    "report": path, "note": why + "；真正写回需 confirm=true 且 dry_run=false 并给 project"}
        if not project:
            raise ToolInputError("写回需要 project（.eprj3 工程路径；建议先在副本上验证）")
        try:
            result = apply_writeback(wb_plan, project)
        except WritebackError as e:
            raise ToolInputError(f"写回失败：{e}") from e
        rep = build_report(wb_plan, project, result, dry_run=False)
        path = _write_json(report, rep) if report else None
        return {"ok": bool(rep.get("ok")), "dryRun": False, "written": bool(rep.get("ok")), "project": project,
                "rulesDigest": digest(rules_doc), "plan": lines, "report": path,
                "verification": rep.get("verification"), "drc": rep.get("drc"), "error": rep.get("error"),
                "rolledBack": result.get("rolledBack")}
    except Exception as e:  # noqa: BLE001
        return _err(e)


def tool_plan(rules: str, board: str, phase_order: str | None = None, emit_playbook: bool = False,
              out: str | None = None, playbook_out: str | None = None) -> dict:
    """施工规划图：rules + board → plan（phases / keepouts / tips / steps）+ 可选 playbook。"""
    try:
        from .plan import (build_plan, build_playbook, digest, validate_plan, validate_playbook)

        rules_doc = _load_arg(rules, "rules")
        board_doc = _load_arg(board, "board")
        plan_doc = build_plan(rules_doc, board_doc, phase_order=phase_order)
        playbook = build_playbook(plan_doc, rules_doc, board_doc, ) if emit_playbook or playbook_out else None
        errs = validate_plan(plan_doc, rules_doc, board_doc)
        if playbook is not None:
            errs += validate_playbook(playbook, plan_doc, rules_doc, board_doc)
        if errs:
            raise ToolInputError("自检未通过：" + "；".join(errs[:6]))
        result = {"ok": True, "summary": plan_doc["summary"], "out": None, "playbookOut": None,
                  "digests": {"rules": digest(rules_doc), "board": digest(board_doc)},
                  "planDigest": digest(plan_doc)}
        if out:
            result["out"] = _write_json(out, plan_doc)
        if playbook is not None:
            if playbook_out:
                result["playbookOut"] = _write_json(playbook_out, playbook)
            result["playbookOps"] = len(playbook["ops"])
        result["plan"] = plan_doc
        if playbook is not None:
            result["playbook"] = playbook
        return result
    except Exception as e:  # noqa: BLE001
        return _err(e)


def _exit_code(overall: str) -> int:
    return 1 if overall == "FAIL" else (3 if overall == "UNKNOWN" else 0)


def tool_check(board: str, rules: str | None = None, drc: str | None = None, journal: str | None = None,
               min_severity: str = "WARN") -> dict:
    """规则合规校验（四态 PASS/WARN/FAIL/UNKNOWN，缺数据报 UNKNOWN 不算通过）。"""
    try:
        from .check import run_checks

        snapshot = _load_arg(board, "board")
        rules_doc = _load_arg(rules, "rules") if rules else None
        drc_doc = None
        if journal and not drc:
            jr = _load_arg(journal, "journal")
            g = (jr.get("gates") or {}).get("drc")
            if g is not None:
                drc_doc = {"violations": g.get("violations") if g.get("violations") is not None else -1,
                           "details": g.get("leaves") or []}
                if g.get("status") == "UNKNOWN":
                    drc_doc = None
        elif drc:
            drc_doc = _load_arg(drc, "drc")
            if isinstance(drc_doc, dict) and "groups" not in drc_doc and "violations" not in drc_doc \
                    and "leaves" not in drc_doc:
                drc_doc = drc_doc.get("drc", drc_doc)
        rep = run_checks(snapshot, rules=rules_doc, drc=drc_doc)
        out = {"ok": True, "exitCode": _exit_code(rep["overall"]), "overall": rep["overall"],
               "counts": rep["counts"], "rulesChecked": rep["rulesChecked"], "nativeDrc": rep["nativeDrc"],
               "snapshot": rep["snapshot"], "rulesDigest": rep["rulesDigest"],
               "minSeverity": min_severity}
        out["items"] = rep["items"]
        out["findings"] = [{"rule_id": it["rule_id"], "status": it["status"], "message": it["message"],
                            "fix": it.get("fix")} for it in rep["items"]
                           if it["status"] in ("FAIL", "WARN", "UNKNOWN")]
        return out
    except Exception as e:  # noqa: BLE001
        return _err(e)


def tool_route(plan: str, rules: str | None = None, paths: str | None = None, project: str | None = None,
               session: str | None = None, board: str | None = None, pcb: str | None = None,
               dry_run: bool = True, confirm: bool = False, stop_after: int | None = None,
               max_retries: int = 2, out: str | None = None) -> dict:
    """按计划逐段落笔（先删后画 + 回读 + 账本 + 收尾门禁）。写操作：必须 confirm=true 且 dry_run=false。"""
    try:
        from .journal import dumps_journal
        from .route import RouteError, load_paths, prepare_steps

        plan_doc = _load_arg(plan, "plan")
        rules_doc = _load_arg(rules, "rules") if rules else None
        paths_doc = load_paths(_load_arg(paths, "paths")) if paths else None
        prepared = prepare_steps(plan_doc, rules_doc, paths_doc)
        preview = []
        for prep in prepared:
            row = {"seq": prep["seq"], "kind": prep["kind"], "net": prep.get("net") or "",
                   "phase": prep.get("phase") or ""}
            if prep["kind"] == "route":
                row.update({"layer": prep["layer"], "width": prep["width"], "segments": len(prep["ops"]),
                            "pathsOverridden": prep["paths_overridden"], "detours": len(prep["detours"])})
            elif prep["kind"] == "via":
                row.update({"to": prep["to"], "via": prep["via"]})
            elif prep["kind"] == "pour":
                row.update({"layer": prep["layer"], "name": prep["name"], "boundary": prep["boundary"]})
            preview.append(row)
        will_write = bool(confirm) and not bool(dry_run)
        if not will_write:
            why = ("写操作默认演练：未落笔" if not confirm else "dry_run=true：即使 confirm=true 也只预览不落笔")
            return {"ok": True, "dryRun": True, "executed": False, "confirm": bool(confirm),
                    "steps": preview, "stepCount": len(preview),
                    "note": why + "；真落笔需 confirm=true 且 dry_run=false 并给 project 或 session（建议先在副本上）"}
        if bool(project) == bool(session):
            raise ToolInputError("真落笔需要 project 与 session 二选一")
        from .eda import Cli, EdaError, EdaSession, resolve_cli
        from .project import ProjectError, locate_project

        exe = resolve_cli(None)
        if not exe:
            raise ToolInputError("找不到 lceda-pro 可执行文件；真落笔需要嘉立创EDA客户端在线")
        cli = Cli(exe)
        sess = None
        try:
            if project:
                sess = EdaSession.open_project(cli, locate_project(project), pcb=pcb, board=board)
            else:
                sess = EdaSession.attach(cli, session, pcb=pcb, board=board)
            from .route import EdaBackend, run_route

            journal = run_route(plan_doc, rules_doc, EdaBackend(sess), paths=paths_doc,
                                max_retries=max(0, int(max_retries)), on_error="stop",
                                stop_after=stop_after, project=project, mode="eda")
            jpath = None
            if out:
                p = Path(out) if Path(out).is_absolute() else (ROOT / out)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(dumps_journal(journal), encoding="utf-8", newline="\n")
                jpath = str(p)
        except (ProjectError, EdaError, RouteError) as e:
            raise ToolInputError(f"落笔失败：{e}") from e
        finally:
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass
            cli.close()
        fin = journal.get("final") or {}
        rec = fin.get("reconcile") or {}
        gates = journal.get("gates") or {}
        return {"ok": bool(journal.get("ok")), "dryRun": False, "executed": True, "mode": journal.get("mode"),
                "stepCount": len(preview),
                "steps": [{"seq": s["seq"], "kind": s["kind"], "net": s.get("net") or "", "status": s["status"],
                           "error": s.get("error"), "actions": s.get("actions")} for s in journal.get("steps") or []],
                "final": {"lineCount": fin.get("lineCount"), "viaCount": fin.get("viaCount"),
                          "pourCount": fin.get("pourCount"), "reconcile": rec},
                "gates": {k: (v.get("status") if isinstance(v, dict) else v) for k, v in gates.items()},
                "gatesOk": gates.get("ok"), "journalPath": jpath, "journal": journal}
    except Exception as e:  # noqa: BLE001
        return _err(e)


# ---------------------------------------------------------------------------- Resources


def resource_stackups() -> str:
    """叠层库（rules/stackups.json 原文）。"""
    return (RULES_DIR / "stackups.json").read_text(encoding="utf-8")


def resource_constraints() -> str:
    """规则目录（rules/constraints.json 原文）。"""
    return (RULES_DIR / "constraints.json").read_text(encoding="utf-8")


def resource_netclass_rules() -> str:
    """网络类识别规则（rules/netclass.json 原文）。"""
    return (RULES_DIR / "netclass.json").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------- MCP 装配

_TOOL_SPECS = [
    ("xianling_read_board", tool_read_board,
     "读板（只读）：返回板快照 + 网表摘要。离线给 board_file/netlist_file；真实工程给 project 或 session（多板加 board/pcb）。"),
    ("xianling_classify_nets", tool_classify_nets,
     "网络类识别：返回每网络 class（power/ground/diff/clock/analog/signal）/confidence/reason。netlist 可给 JSON 字符串或文件路径。"),
    ("xianling_rule", tool_rule,
     "生成规则表：netlist + stackup（jlc-2l-1.6 / jlc-4l-7628 / jlc-4l-3313）+ currents/targets/overrides/widths → rules（含每网络线宽/间距/过孔/差分、rule_id 与依据）。"),
    ("xianling_apply_rules", tool_apply_rules,
     "把规则写回工程（网络类/设计规则/差分对）。写操作：默认 dry_run=true 只预览；真正写回必须 confirm=true 且 dry_run=false 并提供 project。"),
    ("xianling_plan", tool_plan,
     "施工规划图：rules + board → plan（phases/keepouts/tips/steps/channels/via_budget）+ 可选 playbook（emit_playbook=true）。"),
    ("xianling_check", tool_check,
     "四态合规校验：board + 可选 rules/drc/journal → overall PASS/WARN/FAIL/UNKNOWN + 每条 rule_id/status/message/fix。UNKNOWN 不算通过。"),
    ("xianling_route", tool_route,
     "按 plan 逐段落笔（先删后画+回读+账本+收尾门禁）。写操作：默认 dry_run=true 只预览；真正落笔必须 confirm=true 且 dry_run=false 并提供 project 或 session。"),
]


def build_server():
    """构造 MCP 服务对象（需要安装可选依赖 mcp）。"""
    try:
        from mcp.server.mcpserver import MCPServer as _Server  # mcp >= 2
    except Exception:  # pragma: no cover - mcp 1.x
        from mcp.server.fastmcp import FastMCP as _Server  # type: ignore

    server = _Server(
        name=SERVER_NAME,
        instructions=("线灵 XianLing = 嘉立创EDA 的布线决策层：规则生成 / 施工规划 / 辅助布线 / 合规校验。"
                      "写操作必须 confirm=true 且 dry_run=false；默认只预览。不自动布线、不改原理图。"),
    )
    for tname, fn, desc in _TOOL_SPECS:
        server.tool(name=tname, description=desc)(fn)

    server.resource("xianling://stackups", name="stackups", description="叠层库（铜厚/介质/Er，带 source+verified）",
                    mime_type="application/json")(resource_stackups)
    server.resource("xianling://constraints", name="constraints", description="规则目录（每条 rule_id + source）",
                    mime_type="application/json")(resource_constraints)
    server.resource("xianling://netclass-rules", name="netclass-rules", description="网络类识别规则（带 rule_id + source）",
                    mime_type="application/json")(resource_netclass_rules)
    return server


def main(argv: list[str] | None = None) -> int:
    """独立入口：xianling-mcp / python -m xianling mcp。"""
    ap = argparse.ArgumentParser(prog="xianling-mcp", description="线灵 MCP 服务（stdio）：7 tools + 3 resources")
    ap.add_argument("--transport", default="stdio", choices=["stdio", "sse"], help="传输方式（默认 stdio）")
    ap.add_argument("--port", type=int, default=8765, help="sse 模式端口（stdio 忽略）")
    args = ap.parse_args(argv)
    try:
        server = build_server()
    except ImportError as e:
        print("xianling-mcp: 需要可选依赖 mcp（python -m pip install -e '.[mcp]' 或 pip install 'mcp>=1.0'）；"
              f"不装不影响 CLI。详情：{e}", file=sys.stderr)
        return 2
    if args.transport == "stdio":
        server.run(transport="stdio")
    else:
        try:
            server.run(transport="sse")
        except Exception as e:  # pragma: no cover - 取决于 SDK 版本
            print(f"xianling-mcp: sse 传输启动失败（{e}）；请用 --transport stdio", file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
