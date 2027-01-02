#!/usr/bin/env python3
"""线灵 MCP 协议级实测（W5）：用官方 MCP 客户端 SDK 经 stdio 拉起 `xianling-mcp`，
按「对话改板」同一句需求的调用链逐工具实测并落证据 JSON。

用法（仓库根目录；需要 `pip install mcp`，仅本脚本用，不是运行依赖）：
    python scripts/mcp_e2e.py --report docs/evidence/mcp-chain-2027-01-02.json
    python scripts/mcp_e2e.py --no-write          # 跳过真实工程写回（不需要 EDA 客户端 / 不碰磁盘工程副本）

调用链（对应用户一句话：“帮我把当前工程按嘉立创四层板标准配好规则，USB 差分对设成 90 欧姆，
再检查一下有没有供电线太细的地方。”）：
    1. xianling_read_board   读板（离线样例：examples/usbhub 板快照 + 网表）
    2. xianling_classify_nets 网络类识别
    3. xianling_rule         四层板 3313 规则 + USB 差分 90Ω（+5V 1A）
    4. xianling_rule         供电 2A 复核规则（用来查“供电线太细”）
    5. xianling_apply_rules  默认（dry_run=true, confirm=false）→ 只预览
    6. xianling_apply_rules  confirm=true 但 dry_run 仍 true → 仍只预览（门禁）
    7. xianling_apply_rules  confirm=true + dry_run=false，对 555 临时副本真实写回（--no-write 跳过）
    8. xianling_plan         施工规划图 + playbook（usbhub：20 网 / 63 步 / 86 ops）
    9. xianling_check        供电 2A 规则校验 → 报 WIDTH-CURRENT-01「12mil < 31mil」并给 fix
   10. xianling_route        默认只预览（11 步，不落笔）
   11. xianling_route        confirm=true 但 dry_run 仍 true → 仍不落笔（门禁）
外加：initialize 握手、list_tools=7、list_resources=3、逐个 read_resource 内容可解析。

说明（诚实边界）：本脚本是**协议级实测**（真实 MCP stdio 服务端 + 官方客户端 SDK）；
route 真落笔不在此脚本里做（不碰画布），MCP 的 route 只验证 dry-run 预览与 confirm 门禁，
真实 EDA 落笔闭环证据见 docs/evidence/route-555-2027-01-01.json。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXPECTED_TOOLS = ["xianling_read_board", "xianling_classify_nets", "xianling_rule", "xianling_apply_rules",
                  "xianling_plan", "xianling_check", "xianling_route"]
EXPECTED_RESOURCES = ["xianling://stackups", "xianling://constraints", "xianling://netclass-rules"]


class Rec:
    def __init__(self):
        self.steps: list[dict] = []
        self.ok = True

    def add(self, label: str, tool: str | None, arguments: dict | None, asserts: list[tuple[str, bool, str]],
            result=None, note: str = "") -> dict:
        failed = [a for a in asserts if not a[1]]
        ok = not failed
        self.ok = self.ok and ok
        step = {"step": len(self.steps) + 1, "label": label, "tool": tool, "arguments": arguments,
                "ok": ok, "asserts": [{"id": a[0], "ok": bool(a[1]), "note": a[2]} for a in asserts],
                "note": note}
        if result is not None:
            step["result"] = result
        self.steps.append(step)
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {step['step']:>2}. {label}" + (f"  ({len(asserts)} 项断言)" if asserts else ""))
        for a in failed:
            print(f"       ✗ {a[0]}: {a[2]}")
        return step


def _tool_text(res) -> str:
    return next((c.text for c in (getattr(res, "content", None) or []) if getattr(c, "text", None)), "")


async def call_tool(session, name: str, arguments: dict) -> dict:
    res = await session.call_tool(name, arguments=arguments)
    text = _tool_text(res)
    try:
        data = json.loads(text)
    except Exception:
        data = {"ok": False, "error": text[:400]}
    if getattr(res, "isError", False):
        data = {"ok": False, "error": text[:400]}
    return data


def _rule_brief(rules_doc: dict, nets=("+5V", "VBUS_IN", "USB_DP", "USB_DN")) -> dict:
    out = {}
    for r in (rules_doc.get("rules") or []):
        if r.get("net") in nets:
            d = r.get("differential") or {}
            out[r["net"]] = {"class": r.get("class"), "width_mil": r.get("width_mil"),
                             "spacing_mil": r.get("spacing_mil"), "current_a": r.get("current_a"),
                             "rule_ids": r.get("rule_ids"),
                             **({"diff": {"width_mil": d.get("width_mil"), "gap_mil": d.get("gap_mil"),
                                          "target_ohm": d.get("target_ohm"), "achieved_ohm": d.get("achieved_ohm")}}
                                if d else {})}
    return out


async def run_chain(rec: Rec, with_write: bool, server_cmd: list[str]) -> dict:
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=server_cmd[0], args=server_cmd[1:], cwd=str(ROOT))
    meta: dict = {"serverCmd": " ".join(server_cmd)}
    tmp_555: Path | None = None
    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                info = await session.initialize()
                si = getattr(info, "serverInfo", None) or getattr(info, "server_info", None)
                meta["serverInfo"] = {"name": getattr(si, "name", None), "version": getattr(si, "version", None)}
                rec.add("initialize 握手", None, None,
                        [("server-name", getattr(si, "name", None) == "xianling", str(getattr(si, "name", None)))])

                tools = [t.name for t in (await session.list_tools()).tools]
                rec.add("tools/list", None, None,
                        [("7-tools", tools == EXPECTED_TOOLS, ", ".join(tools))], result={"tools": tools})

                rrs = [str(r.uri) for r in (await session.list_resources()).resources]
                rec.add("resources/list", None, None,
                        [("3-resources", rrs == EXPECTED_RESOURCES, ", ".join(rrs))], result={"resources": rrs})
                res_brief = {}
                for uri in EXPECTED_RESOURCES:
                    rr = await session.read_resource(uri)
                    txt = next((c.text for c in rr.contents if getattr(c, "text", None)), "")
                    doc = json.loads(txt)
                    res_brief[uri] = {"bytes": len(txt.encode("utf-8")), "keys": sorted(doc)[:8]}
                    rec.add(f"resources/read {uri}", None, None,
                            [("json-dict", isinstance(doc, dict) and len(doc) >= 4, f"{len(doc)} keys")],
                            result=res_brief[uri])
                meta["resources"] = res_brief

                # 1) read_board（离线样例 usbhub）
                rb = await call_tool(session, "xianling_read_board", {
                    "board_file": "examples/usbhub/board.json", "netlist_file": "examples/usbhub/netlist.json"})
                rec.add("read_board（usbhub 样例）", "xianling_read_board",
                        {"board_file": "examples/usbhub/board.json", "netlist_file": "examples/usbhub/netlist.json"},
                        [("ok", rb.get("ok") is True, str(rb.get("error"))),
                         ("board-29-comps", rb.get("board", {}).get("components") == 29, str(rb.get("board", {}).get("components"))),
                         ("board-20-nets", rb.get("board", {}).get("nets") == 20, str(rb.get("board", {}).get("nets"))),
                         ("netlist-20-nets", rb.get("netlist", {}).get("nets") == 20, str(rb.get("netlist", {}).get("nets")))],
                        result={"board": rb.get("board"), "netlist": rb.get("netlist")})

                # 2) classify_nets
                cn = await call_tool(session, "xianling_classify_nets", {"netlist": "examples/usbhub/netlist.json"})
                rec.add("classify_nets（20 网）", "xianling_classify_nets", {"netlist": "examples/usbhub/netlist.json"},
                        [("ok", cn.get("ok") is True, str(cn.get("error"))),
                         ("counts", cn.get("counts") == {"power": 4, "signal": 3, "ground": 1, "clock": 2, "diff": 10},
                          json.dumps(cn.get("counts"), ensure_ascii=False)),
                         ("usb-dp-diff", cn.get("nets", {}).get("USB_DP", {}).get("class") == "diff",
                          str(cn.get("nets", {}).get("USB_DP", {}).get("class")))],
                        result={"counts": cn.get("counts"), "sample": {k: cn.get("nets", {}).get(k) for k in ("+5V", "USB_DP", "OSC_IN")}})

                # 3) rule：四层板 3313 + USB 90Ω
                r1 = await call_tool(session, "xianling_rule", {
                    "netlist": "examples/usbhub/netlist.json", "stackup": "jlc-4l-3313",
                    "currents": '{"+5V":1.0,"VBUS_IN":0.5}', "targets": '{"USB_DP":90,"USB_DN":90}'})
                b1 = _rule_brief(r1.get("rules") or {})
                usb = b1.get("USB_DP", {}).get("diff") or {}
                rec.add("rule（jlc-4l-3313 / USB 90Ω / +5V 1A）", "xianling_rule",
                        {"netlist": "examples/usbhub/netlist.json", "stackup": "jlc-4l-3313",
                         "currents": '{"+5V":1.0,"VBUS_IN":0.5}', "targets": '{"USB_DP":90,"USB_DN":90}'},
                        [("ok", r1.get("ok") is True, str(r1.get("error"))),
                         ("20-nets", r1.get("summary", {}).get("nets") == 20, str(r1.get("summary", {}).get("nets"))),
                         ("usb-target-90", usb.get("target_ohm") == 90.0, str(usb.get("target_ohm"))),
                         ("usb-achieved", abs((usb.get("achieved_ohm") or 0) - 90.0) <= 3.0,
                          f"W {usb.get('width_mil')}mil / S {usb.get('gap_mil')}mil → {usb.get('achieved_ohm')}Ω"),
                         ("+5V-12mil", b1.get("+5V", {}).get("width_mil") == 12.0, str(b1.get("+5V", {}).get("width_mil")))],
                        result={"summary": r1.get("summary"), "rulesDigest": r1.get("rulesDigest"), "key": b1})
                rules_1a = r1.get("rules")

                # 4) rule：供电按 2A / 1A 复核（用来查“供电线太细”）
                r2 = await call_tool(session, "xianling_rule", {
                    "netlist": "examples/usbhub/netlist.json", "stackup": "jlc-4l-3313",
                    "currents": '{"+5V":2.0,"VBUS_IN":1.0,"VDD33":0.5,"VDD18":0.5}',
                    "targets": '{"USB_DP":90,"USB_DN":90}'})
                b2 = _rule_brief(r2.get("rules") or {})
                rec.add("rule（供电 2A 复核：+5V→31mil）", "xianling_rule", {"currents": '{"+5V":2.0,"VBUS_IN":1.0,...}'},
                        [("ok", r2.get("ok") is True, str(r2.get("error"))),
                         ("+5V-2A-31mil", b2.get("+5V", {}).get("width_mil") == 31.0 and b2.get("+5V", {}).get("current_a") == 2.0,
                          str(b2.get("+5V", {}).get("width_mil"))),
                         ("VBUS_IN-1A-12mil", b2.get("VBUS_IN", {}).get("width_mil") == 12.0, str(b2.get("VBUS_IN", {}).get("width_mil")))],
                        result={"key": b2})
                rules_2a = r2.get("rules")

                # 5) apply_rules 门禁：默认只预览
                ap0 = await call_tool(session, "xianling_apply_rules", {"rules": json.dumps(rules_1a)})
                rec.add("apply_rules 默认（dry_run 默认 true）", "xianling_apply_rules", {"rules": "<usbhub 规则>"},
                        [("ok", ap0.get("ok") is True, str(ap0.get("error"))),
                         ("dryRun", ap0.get("dryRun") is True, str(ap0.get("dryRun"))),
                         ("written-false", ap0.get("written") is False, str(ap0.get("written"))),
                         ("has-plan", isinstance(ap0.get("plan"), list) and len(ap0.get("plan")) > 0, str(len(ap0.get("plan") or [])))],
                        result={"dryRun": ap0.get("dryRun"), "written": ap0.get("written"), "planLines": len(ap0.get("plan") or []),
                                "planHead": (ap0.get("plan") or [])[:6], "note": ap0.get("note")})

                # 6) confirm=true 但 dry_run 仍为 true → 仍不写
                ap1 = await call_tool(session, "xianling_apply_rules", {"rules": json.dumps(rules_1a), "confirm": True})
                rec.add("apply_rules confirm=true 但 dry_run=true → 仍不写", "xianling_apply_rules",
                        {"confirm": True},
                        [("dryRun", ap1.get("dryRun") is True, str(ap1.get("dryRun"))),
                         ("written-false", ap1.get("written") is False, str(ap1.get("written")))],
                        result={"dryRun": ap1.get("dryRun"), "written": ap1.get("written"), "note": ap1.get("note")})

                # 7) 真实写回（555 临时副本）：confirm=true + dry_run=false
                if with_write:
                    tmp_555 = Path(tempfile.mkdtemp(prefix="xl_mcp_555_")) / "线灵555练习板"
                    shutil.copytree(ROOT / "examples/555/project", tmp_555)
                    eprj = tmp_555 / "线灵555练习板.eprj3"
                    r555 = await call_tool(session, "xianling_rule", {
                        "netlist": "examples/555/netlist.json", "stackup": "jlc-2l-1.6", "currents": '{"VCC":1.0}'})
                    apw = await call_tool(session, "xianling_apply_rules", {
                        "rules": json.dumps(r555.get("rules")), "project": str(eprj),
                        "confirm": True, "dry_run": False})
                    ver = (apw.get("verification") or {}).get("checks") or []
                    rec.add("apply_rules 真写回（555 临时副本，confirm+非 dry_run）", "xianling_apply_rules",
                            {"project": "<临时副本>/线灵555练习板.eprj3", "confirm": True, "dry_run": False},
                            [("ok", apw.get("ok") is True, str(apw.get("error"))),
                             ("written", apw.get("written") is True, str(apw.get("written"))),
                             ("readback-all-ok", bool(ver) and all(c.get("ok") for c in ver), f"{sum(1 for c in ver if c.get('ok'))}/{len(ver)}"),
                             ("drc-ok", (apw.get("drc") or {}).get("checked") is True and (apw.get("drc") or {}).get("violations") == 0,
                              json.dumps(apw.get("drc"), ensure_ascii=False))],
                            result={"ok": apw.get("ok"), "written": apw.get("written"),
                                    "verification": {"ok": sum(1 for c in ver if c.get("ok")), "total": len(ver)},
                                    "drc": apw.get("drc"), "rolledBack": apw.get("rolledBack")},
                            note="写回前快照、写后回读校验、原生 DRC 门禁同 CLI --write-back")
                else:
                    rec.add("apply_rules 真写回（--no-write 跳过）", "xianling_apply_rules", None, [], note="skipped")

                # 8) plan
                pl = await call_tool(session, "xianling_plan", {
                    "rules": json.dumps(rules_1a), "board": "examples/usbhub/board.json", "emit_playbook": True})
                sm = pl.get("summary") or {}
                rec.add("plan（usbhub 施工规划图 + playbook）", "xianling_plan", {"rules": "<usbhub 规则>", "board": "examples/usbhub/board.json", "emit_playbook": True},
                        [("ok", pl.get("ok") is True, str(pl.get("error"))),
                         ("20-nets", sm.get("nets") == 20, str(sm.get("nets"))),
                         ("63-steps", sm.get("steps") == 63, str(sm.get("steps"))),
                         ("playbook-86-ops", pl.get("playbookOps") == 86, str(pl.get("playbookOps"))),
                         ("tips-23", sm.get("tips") == 23, str(sm.get("tips")))],
                        result={"summary": sm, "playbookOps": pl.get("playbookOps"), "planDigest": pl.get("planDigest")})

                # 9) check：供电 2A 规则 → 供电线太细必须 FAIL 并给 fix
                ck = await call_tool(session, "xianling_check", {
                    "board": "examples/usbhub/board.json", "rules": json.dumps(rules_2a),
                    "drc": "examples/cases/case02_violation/drc_zero.json"})
                wc = [f for f in (ck.get("findings") or []) if f.get("rule_id") == "WIDTH-CURRENT-01" and f.get("status") == "FAIL"]
                plus5 = next((f for f in wc if "+5V" in f.get("message", "")), None)
                rec.add("check（供电 2A 规则 → 查供电线太细）", "xianling_check", {"board": "examples/usbhub/board.json", "rules": "<2A 规则>"},
                        [("ok", ck.get("ok") is True, str(ck.get("error"))),
                         ("overall-FAIL", ck.get("overall") == "FAIL", str(ck.get("overall"))),
                         ("WIDTH-CURRENT-01-+5V", plus5 is not None and "12mil" in plus5["message"] and "31mil" in plus5["message"],
                          (plus5 or {}).get("message", "")[:70]),
                         ("fix-31mil", plus5 is not None and "≥31mil" in (plus5.get("fix") or ""), (plus5 or {}).get("fix", "")[:50])],
                        result={"overall": ck.get("overall"), "counts": ck.get("counts"),
                                "findings": [{"rule_id": f["rule_id"], "status": f["status"], "message": f["message"][:140],
                                              "fix": (f.get("fix") or "")[:140]} for f in (ck.get("findings") or [])][:8]})

                # 10) route dry-run（555 plan）
                rt0 = await call_tool(session, "xianling_route", {
                    "plan": "examples/555/plan.json", "rules": "docs/evidence/rule-555-2026-12-30.json",
                    "paths": "examples/555/paths.json"})
                rec.add("route 默认（dry_run=true → 只预览）", "xianling_route",
                        {"plan": "examples/555/plan.json", "rules": "docs/evidence/rule-555-2026-12-30.json", "paths": "examples/555/paths.json"},
                        [("ok", rt0.get("ok") is True, str(rt0.get("error"))),
                         ("dryRun", rt0.get("dryRun") is True, str(rt0.get("dryRun"))),
                         ("executed-false", rt0.get("executed") is False, str(rt0.get("executed"))),
                         ("11-steps", rt0.get("stepCount") == 11, str(rt0.get("stepCount")))],
                        result={"dryRun": rt0.get("dryRun"), "executed": rt0.get("executed"), "stepCount": rt0.get("stepCount"),
                                "stepsHead": (rt0.get("steps") or [])[:4], "note": rt0.get("note")})

                # 11) route confirm=true 但 dry_run 仍 true → 仍不落笔
                rt1 = await call_tool(session, "xianling_route", {
                    "plan": "examples/555/plan.json", "rules": "docs/evidence/rule-555-2026-12-30.json",
                    "paths": "examples/555/paths.json", "confirm": True})
                rec.add("route confirm=true 但 dry_run=true → 仍不落笔", "xianling_route", {"confirm": True},
                        [("dryRun", rt1.get("dryRun") is True, str(rt1.get("dryRun"))),
                         ("executed-false", rt1.get("executed") is False, str(rt1.get("executed")))],
                        result={"dryRun": rt1.get("dryRun"), "executed": rt1.get("executed"), "note": rt1.get("note")})
    finally:
        if tmp_555 is not None:
            shutil.rmtree(tmp_555.parent, ignore_errors=True)
    return meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="线灵 MCP 协议级实测（对话改板调用链）")
    ap.add_argument("--report", default="out/mcp_e2e.json", help="证据 JSON 输出路径")
    ap.add_argument("--no-write", action="store_true", help="跳过真实工程写回（不需要 EDA 客户端）")
    ap.add_argument("--server-cmd", default=f"{sys.executable} -m xianling mcp --transport stdio",
                    help="被测 MCP 服务端启动命令")
    args = ap.parse_args(argv)

    try:
        import mcp as _mcp  # noqa: F401
        import importlib.metadata as _md
        mcp_ver = _md.version("mcp")
    except Exception as e:  # pragma: no cover
        print(f"缺少 mcp 客户端 SDK（pip install 'mcp>=1.0'）：{e}", file=sys.stderr)
        return 2

    rec = Rec()
    try:
        meta = asyncio.run(run_chain(rec, not args.no_write,
                                     [sys.executable, "-m", "xianling", "mcp", "--transport", "stdio"]))
    except Exception as e:  # noqa: BLE001
        rec.ok = False
        meta = {"fatal": f"{type(e).__name__}: {e}"}
        print(f"FATAL: {meta['fatal']}", file=sys.stderr)

    doc = {
        "evidence": "W5 MCP stdio 协议级实测：对话改板调用链（读板→分类→四层规则+USB 90Ω→写回门禁→写回真实副本→规划→查供电线太细→route 预览/门禁）",
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": "xianling 0.1.0",
        "env": {"python": platform.python_version(), "platform": platform.platform(), "mcpSdk": mcp_ver,
                "transport": "stdio", **meta},
        "summary": {"ok": rec.ok, "stepsTotal": len(rec.steps),
                    "stepsPassed": sum(1 for s in rec.steps if s["ok"]),
                    "assertsTotal": sum(len(s["asserts"]) for s in rec.steps),
                    "assertsPassed": sum(1 for s in rec.steps for a in s["asserts"] if a["ok"])},
        "steps": rec.steps,
    }
    rp = Path(args.report)
    if not rp.is_absolute():
        rp = ROOT / rp
    rp.parent.mkdir(parents=True, exist_ok=True)
    with open(rp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
    s = doc["summary"]
    print(f"\nMCP 实测：{s['stepsPassed']}/{s['stepsTotal']} 步通过，{s['assertsPassed']}/{s['assertsTotal']} 项断言通过 -> {rp}")
    return 0 if rec.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
