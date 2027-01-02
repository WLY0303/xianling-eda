"""W5 单测：MCP 服务层（tool 函数直调 + 原始 JSON-RPC stdio 协议级）。

协议级测试用**纯标准库**起子进程说 JSON-RPC（不依赖 mcp 客户端 SDK）；
服务端本身需要可选依赖 mcp，缺失时自动 skip 协议用例（CLI 不受影响）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

from xianling import mcp_server as M

ROOT = Path(__file__).resolve().parent.parent


def _has_mcp() -> bool:
    try:
        import mcp  # noqa: F401
        return True
    except Exception:
        return False


CASES = ROOT / "examples/cases"


class TestResources(unittest.TestCase):
    def test_three_resources_are_valid_json(self):
        for fn, key in ((M.resource_stackups, "stackups"), (M.resource_constraints, "rules"),
                        (M.resource_netclass_rules, "rules")):
            doc = json.loads(fn())
            self.assertIsInstance(doc, dict)
            self.assertIn(key, doc)
        self.assertEqual(len(json.loads(M.resource_stackups())["stackups"]), 3)


class TestToolFunctions(unittest.TestCase):
    def test_read_board_offline_summary(self):
        r = M.tool_read_board(board_file="examples/usbhub/board.json",
                              netlist_file="examples/usbhub/netlist.json")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["mode"], "files")
        self.assertEqual(r["board"]["components"], 29)
        self.assertEqual(r["board"]["nets"], 20)
        self.assertEqual(r["netlist"]["nets"], 20)
        self.assertIn("USB_DP", r["board"]["netNames"])

    def test_read_board_requires_source(self):
        r = M.tool_read_board()
        self.assertFalse(r["ok"])
        self.assertIn("board_file", r["error"])
        r2 = M.tool_read_board(project="a.eprj3", session="s1")
        self.assertFalse(r2["ok"])
        self.assertIn("二选一", r2["error"])

    def test_read_board_missing_file(self):
        r = M.tool_read_board(board_file="examples/nope.json")
        self.assertFalse(r["ok"])
        self.assertIn("不存在", r["error"])

    def test_classify_nets_counts_and_override(self):
        r = M.tool_classify_nets("examples/usbhub/netlist.json")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["counts"], {"power": 4, "signal": 3, "ground": 1, "clock": 2, "diff": 10})
        self.assertEqual(r["nets"]["USB_DP"]["class"], "diff")
        self.assertEqual(r["nets"]["USB_DP"]["pair_role"], "p")
        r2 = M.tool_classify_nets("examples/usbhub/netlist.json", overrides='{"CC1":"power"}')
        self.assertEqual(r2["nets"]["CC1"]["confidence"], "override")
        self.assertEqual(r2["nets"]["CC1"]["class"], "power")

    def test_rule_usb_90_ohm_and_bad_stackup(self):
        r = M.tool_rule("examples/usbhub/netlist.json", stackup="jlc-4l-3313",
                        currents='{"+5V":1.0,"VBUS_IN":0.5}', targets='{"USB_DP":90,"USB_DN":90}')
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["summary"]["nets"], 20)
        rbn = {x["net"]: x for x in r["rules"]["rules"]}
        d = rbn["USB_DP"]["differential"]
        self.assertEqual(d["target_ohm"], 90.0)
        self.assertLessEqual(abs(d["achieved_ohm"] - 90.0), 3.0)
        self.assertEqual(rbn["+5V"]["width_mil"], 12.0)
        bad = M.tool_rule("examples/usbhub/netlist.json", stackup="nope")
        self.assertFalse(bad["ok"])
        self.assertIn("叠层", bad["error"])

    def test_rule_writes_out_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rules.json"
            r = M.tool_rule("examples/555/netlist.json", stackup="jlc-2l-1.6", currents='{"VCC":1.0}', out=str(out))
            self.assertTrue(r["ok"] and out.is_file())
            self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["rules"][0]["net"], "CONT")

    def test_apply_rules_dry_run_and_confirm_gates(self):
        r = M.tool_rule("examples/555/netlist.json", stackup="jlc-2l-1.6", currents='{"VCC":1.0}')
        rules_json = json.dumps(r["rules"])
        a0 = M.tool_apply_rules(rules_json, project="examples/555/project/线灵555练习板.eprj3")
        self.assertTrue(a0["ok"], a0)
        self.assertTrue(a0["dryRun"])
        self.assertFalse(a0["written"])
        self.assertGreater(len(a0["plan"]), 0)
        self.assertIn("confirm", a0["note"])
        # confirm=true 但 dry_run 默认仍为 true → 只预览不写
        a1 = M.tool_apply_rules(rules_json, project="examples/555/project/线灵555练习板.eprj3", confirm=True)
        self.assertTrue(a1["dryRun"])
        self.assertFalse(a1["written"])
        self.assertIn("dry_run=true", a1["note"])
        # confirm + 非 dry_run 但没给 project → 明确报错，不静默
        a2 = M.tool_apply_rules(rules_json, confirm=True, dry_run=False)
        self.assertFalse(a2["ok"])
        self.assertIn("project", a2["error"])
        # 非法 rules
        a3 = M.tool_apply_rules('{"rules": "x"}')
        self.assertFalse(a3["ok"])

    def test_plan_summary(self):
        r = M.tool_rule("examples/usbhub/netlist.json", stackup="jlc-4l-3313",
                        currents='{"+5V":1.0,"VBUS_IN":0.5}', targets='{"USB_DP":90,"USB_DN":90}')
        p = M.tool_plan(json.dumps(r["rules"]), "examples/usbhub/board.json", emit_playbook=True)
        self.assertTrue(p["ok"], p)
        self.assertEqual(p["summary"]["nets"], 20)
        self.assertEqual(p["summary"]["steps"], 63)
        self.assertEqual(p["playbookOps"], 86)
        self.assertEqual(p["summary"]["steps_by_kind"], {"route": 18, "via": 41, "pour": 3, "finish": 1})

    def test_check_pass_fail_unknown(self):
        rules = ROOT / "examples/expected/case01_basic/rules.json"
        ok = M.tool_check("examples/cases/case01_basic/board_final.json", rules=str(rules),
                          journal="examples/cases/case01_basic/journal_live_drc.json")
        self.assertTrue(ok["ok"], ok)
        self.assertEqual(ok["overall"], "PASS")
        self.assertEqual(ok["exitCode"], 0)
        self.assertEqual(ok["counts"], {"PASS": 9, "WARN": 0, "FAIL": 0, "UNKNOWN": 0})
        bad = M.tool_check("examples/cases/case02_violation/board_thin_vcc.json",
                           rules="examples/cases/case02_violation/rules_3a.json",
                           drc="examples/cases/case02_violation/drc_zero.json")
        self.assertEqual(bad["overall"], "FAIL")
        self.assertEqual(bad["exitCode"], 1)
        wc = [f for f in bad["findings"] if f["rule_id"] == "WIDTH-CURRENT-01" and f["status"] == "FAIL"]
        self.assertTrue(wc and "≥54mil" in wc[0]["fix"])
        # 缺 DRC → UNKNOWN（不静默当 PASS）
        unk = M.tool_check("examples/cases/case01_basic/board_final.json", rules=str(rules))
        self.assertEqual(unk["overall"], "UNKNOWN")
        self.assertEqual(unk["exitCode"], 3)

    def test_route_dry_run_and_confirm_gates(self):
        plan = "examples/555/plan.json"
        rules = "docs/evidence/rule-555-2026-12-30.json"
        paths = "examples/555/paths.json"
        r0 = M.tool_route(plan, rules=rules, paths=paths)
        self.assertTrue(r0["ok"], r0)
        self.assertTrue(r0["dryRun"])
        self.assertFalse(r0["executed"])
        self.assertEqual(r0["stepCount"], 11)
        self.assertEqual(r0["steps"][0]["kind"], "route")
        self.assertEqual(r0["steps"][0]["net"], "VCC")
        r1 = M.tool_route(plan, rules=rules, paths=paths, confirm=True)
        self.assertTrue(r1["dryRun"])
        self.assertFalse(r1["executed"])
        self.assertIn("dry_run=true", r1["note"])
        # confirm + 非 dry_run 但既没 project 也没 session → 报错
        r2 = M.tool_route(plan, rules=rules, confirm=True, dry_run=False)
        self.assertFalse(r2["ok"])
        self.assertIn("project", r2["error"])
        # plan 文件不存在
        r3 = M.tool_route("examples/nope_plan.json")
        self.assertFalse(r3["ok"])

    def test_route_missing_rules_digest_mismatch(self):
        # rules 与 plan digest 不一致必须拒绝（沿用 W4 门禁）
        r = M.tool_route("examples/555/plan.json", rules="examples/usbhub/rules.json")
        self.assertFalse(r["ok"])
        self.assertIn("不一致", r["error"])


def _rpc_lines(proc: subprocess.Popen):
    def send(obj):
        proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def recv():
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("服务端无输出（提前退出）：" + (proc.stderr.read() or "")[:400])
        return json.loads(line)

    return send, recv


@unittest.skipUnless(_has_mcp(), "可选依赖 mcp 未安装（CLI 不受影响）")
class TestMcpStdioProtocol(unittest.TestCase):
    def setUp(self):
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "xianling", "mcp", "--transport", "stdio"],
            cwd=str(ROOT), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8")

    def tearDown(self):
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()
        finally:
            for s in (self.proc.stdout, self.proc.stderr):
                try:
                    s.close()
                except Exception:
                    pass

    def test_initialize_list_and_call(self):
        send, recv = _rpc_lines(self.proc)
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "xianling-test", "version": "0.1"}}})
        init = recv()
        self.assertEqual(init["id"], 1)
        self.assertIn("capabilities", init["result"])
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = [t["name"] for t in recv()["result"]["tools"]]
        self.assertEqual(tools, ["xianling_read_board", "xianling_classify_nets", "xianling_rule",
                                 "xianling_apply_rules", "xianling_plan", "xianling_check", "xianling_route"])
        send({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
        uris = [r["uri"] for r in recv()["result"]["resources"]]
        self.assertEqual(uris, ["xianling://stackups", "xianling://constraints", "xianling://netclass-rules"])
        send({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "xianling://stackups"}})
        contents = recv()["result"]["contents"]
        doc = json.loads(contents[0]["text"])
        self.assertIn("stackups", doc)
        send({"jsonrpc": "2.0", "id": 5, "method": "tools/call",
              "params": {"name": "xianling_classify_nets", "arguments": {"netlist": "examples/usbhub/netlist.json"}}})
        res = recv()["result"]
        payload = json.loads(res["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["counts"]["diff"], 10)
        # 写操作默认不落笔（协议层再验一次门禁）
        rules_text = (ROOT / "examples/expected/case01_basic/rules.json").read_text(encoding="utf-8")
        send({"jsonrpc": "2.0", "id": 6, "method": "tools/call",
              "params": {"name": "xianling_apply_rules", "arguments": {
                  "rules": rules_text, "project": "examples/555/project/线灵555练习板.eprj3"}}})
        payload = json.loads(recv()["result"]["content"][0]["text"])
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["dryRun"])
        self.assertFalse(payload["written"])


if __name__ == "__main__":
    unittest.main()
