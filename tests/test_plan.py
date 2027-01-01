"""W3 单测：施工规划（phases / keepouts / tips / channels / via_budget / steps / playbook / 确定性）。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from xianling import cli
from xianling.plan import (
    PLAYBOOK_VERSION,
    PLAN_VERSION,
    PlanError,
    build_plan,
    build_playbook,
    canonical_json,
    digest,
    dumps_plan,
    load_plan_rules,
    parse_phase_order,
    validate_plan,
    validate_playbook,
)
from xianling.rulegen import build_rules

ROOT = Path(__file__).resolve().parent.parent
RULES_USB = json.loads((ROOT / "examples/usbhub/rules.json").read_text(encoding="utf-8"))
BOARD_USB = json.loads((ROOT / "examples/usbhub/board.json").read_text(encoding="utf-8"))
NL_LQ = json.loads((ROOT / "examples/netlist.json").read_text(encoding="utf-8"))
BOARD_LQ = json.loads((ROOT / "examples/board.json").read_text(encoding="utf-8"))
RULES_555 = json.loads((ROOT / "docs/evidence/rule-555-2026-12-30.json").read_text(encoding="utf-8"))
BOARD_555 = json.loads((ROOT / "examples/555/board.json").read_text(encoding="utf-8"))
PLAN_USB = json.loads((ROOT / "examples/usbhub/plan.json").read_text(encoding="utf-8"))
PB_USB = json.loads((ROOT / "examples/usbhub/playbook.json").read_text(encoding="utf-8"))

try:
    import jsonschema  # type: ignore
except Exception:  # pragma: no cover
    jsonschema = None


# ---------------------------------------------------------------- 合成夹具
def _rule(net, cls, width=6.0, spacing=3.5, drill=12.0, dia=24.0, rule_ids=("TEST-RULE",),
          differential=None, current_a=None):
    r = {"net": net, "class": cls, "width_mil": width, "spacing_mil": spacing,
         "via": {"drill_mil": drill, "diameter_mil": dia},
         "rule_ids": list(rule_ids), "reason": f"{net} 测试规则"}
    if differential:
        r["differential"] = differential
    if current_a is not None:
        r["current_a"] = current_a
    return r


def _rules(layers, entries):
    return {"schemaVersion": "rules/0.1",
            "process": {"name": "test", "layers": layers, "copper_oz": 1.0,
                        "min_width_mil": 3.5, "min_spacing_mil": 3.5, "min_drill_mil": 12.0},
            "rules": entries}


def _diff_rule(nets_pair, role, width=5.8, gap=6.0):
    peer = nets_pair[1] if role == "p" else nets_pair[0]
    return _rule(nets_pair[0] if role == "p" else nets_pair[1], "diff", width=width, spacing=3.5,
                 rule_ids=("DIFF-W",),
                 differential={"pair": nets_pair[2], "role": role, "peer": peer, "width_mil": width,
                               "gap_mil": gap, "target_ohm": 90.0, "achieved_ohm": 89.6, "layer": 1})


def _pad(num, net, x, y, through=False):
    return {"padNumber": str(num), "net": net, "x": x, "y": y, "w": 10.0, "h": 10.0,
            "shape": "RECT", "through": through}


def _comp(des, name, footprint, bbox, pads, x=None, y=None):
    c = {"designator": des, "name": name, "footprint": footprint, "layer": 1, "rotation": 0,
         "x": (bbox[0] + bbox[2]) / 2.0 if x is None else x,
         "y": (bbox[1] + bbox[3]) / 2.0 if y is None else y,
         "bbox": list(bbox), "pads": pads}
    return c


def proto_rules():
    return _rules(4, [
        _rule("GND", "ground", 10.0, rule_ids=("CLASS-GND-POUR",)),
        _rule("+5V", "power", 12.0, drill=16.0, dia=28.0, rule_ids=("CLASS-PWR-MIN",), current_a=1.0),
        _rule("VBUS", "power", 10.0, drill=16.0, dia=28.0, rule_ids=("CLASS-PWR-MIN",), current_a=0.5),
        _rule("OSC_IN", "clock", 6.0, spacing=12.0, rule_ids=("CLASS-CLK-W",)),
        _rule("OSC_OUT", "clock", 6.0, spacing=12.0, rule_ids=("CLASS-CLK-W",)),
        _diff_rule(["USB_DP", "USB_DN", "USB"], "p"),
        _diff_rule(["USB_DP", "USB_DN", "USB"], "n"),
        _rule("SIG", "signal", 6.0, rule_ids=("CLASS-SIG-W",)),
    ])


def proto_board():
    comps = [
        _comp("C1", "100nF", "0603", (470, 520, 500, 540),
              [_pad(1, "+5V", 475, 530), _pad(2, "GND", 490, 530)]),
        _comp("C2", "10uF", "0603", (900, 520, 950, 560),
              [_pad(1, "+5V", 910, 540), _pad(2, "GND", 930, 540)]),
        _comp("F1", "自恢复保险丝", "1206", (300, 380, 340, 420),
              [_pad(1, "VBUS", 306, 400), _pad(2, "+5V", 334, 400)]),
        _comp("L1", "功率电感 4.7uH", "IND-SMD", (700, 600, 740, 640),
              [_pad(1, "+5V", 708, 620), _pad(2, None, 730, 620)]),
        _comp("R1", "1kΩ", "0603", (750, 490, 770, 510),
              [_pad(1, "SIG", 760, 500)]),
        _comp("U1", "HUB 控制器", "SOP-16", (480, 440, 580, 560),
              [_pad(1, "+5V", 500, 470), _pad(2, "GND", 500, 540),
               _pad(3, "OSC_IN", 560, 480), _pad(4, "OSC_OUT", 560, 500),
               _pad(5, "USB_DP", 555, 520), _pad(6, "USB_DN", 565, 520),
               _pad(7, "SIG", 490, 500), _pad(8, "VBUS", 500, 450)]),
        _comp("USB1", "Type-C 母座", "SMD", (700, 140, 780, 220),
              [_pad("A6", "USB_DP", 710, 180), _pad("A7", "USB_DN", 710, 195)]),
        _comp("X1", "12MHz 晶振", "HC-49S", (630, 490, 670, 510),
              [_pad(1, "OSC_IN", 640, 500), _pad(2, "GND", 640, 492),
               _pad(3, "OSC_OUT", 660, 505), _pad(4, "GND", 660, 492)]),
    ]
    return {"source": {"projectFile": "test.eprj3"}, "note": "synthetic",
            "board": {"project": {"name": "proto"}, "components": comps, "lines": [], "vias": [],
                      "outlines": [{"polygon": ["R", 0, 0, 1200, 800, 0, 0]}], "nets": {}}}


def channel_rules(n_sigs, extra=()):
    entries = [
        _rule("GND", "ground", 10.0, rule_ids=("CLASS-GND-POUR",)),
        _rule("PWR", "power", 12.0, drill=16.0, dia=28.0, rule_ids=("CLASS-PWR-MIN",)),
    ]
    entries += list(extra)
    for i in range(1, n_sigs + 1):
        entries.append(_rule(f"SIG{i}", "signal", 6.0, rule_ids=("CLASS-SIG-W",)))
    return _rules(4, entries)


def channel_board(n_sigs, extra_pads=()):
    p_a = [_pad(1, "PWR", 110, 160)]
    p_b = [_pad(1, "PWR", 230, 160)]
    for i in range(1, n_sigs + 1):
        p_a.append(_pad(i + 1, f"SIG{i}", 130, 180))
        p_b.append(_pad(i + 1, f"SIG{i}", 230, 195))
    p_a += list(extra_pads[0]) if extra_pads else []
    p_b += list(extra_pads[1]) if extra_pads else []
    comps = [
        _comp("A1", "IC-A", "SOP-8", (100, 150, 140, 200), p_a),
        _comp("A2", "IC-B", "SOP-8", (210, 150, 250, 200), p_b),
        _comp("A3", "IC-C", "SOP-8", (400, 300, 440, 340), [_pad(1, "VBUS", 420, 320)]),
        _comp("A4", "IC-D", "SOP-8", (460, 300, 500, 340), [_pad(1, "VBUS", 480, 320)]),
    ]
    return {"board": {"project": {"name": "channel"}, "components": comps, "lines": [], "vias": [],
                      "outlines": [{"polygon": ["R", 0, 0, 500, 400, 0, 0]}], "nets": {}}}


def _channel_item(plan, net):
    return next(c for c in plan["channels"]["items"] if c["net"] == net)


# ---------------------------------------------------------------- 规则/顺序
class TestPlanRules(unittest.TestCase):
    def test_every_rule_sourced(self):
        pr = load_plan_rules()
        for rid, cfg in pr["rules"].items():
            self.assertIn("source", cfg, rid)
            self.assertTrue(any(k in cfg for k in ("reason", "reasons", "name")), rid)
            self.assertTrue(str(cfg["source"]).strip(), rid)
        for need in ("PHASE-ORDER-01", "LAYER-PLAN-01", "KEEPOUT-XTAL-01", "KEEPOUT-IND-01",
                     "PLACE-DECAP-01", "ROUTE-DIFF-01", "CHANNEL-EST-01", "VIA-BUDGET-01",
                     "CHECK-GATE-01", "DATA-APPROX-01", "FANOUT-01"):
            self.assertIn(need, pr["rules"])

    def test_parse_phase_order(self):
        pr = load_plan_rules()
        default = pr["rules"]["PHASE-ORDER-01"]["default"]
        self.assertEqual(parse_phase_order(None), default)
        self.assertEqual(parse_phase_order("power,clock,diff,analog,signal,ground"), default)
        custom = "signal,ground,power,clock,diff,analog"
        self.assertEqual(parse_phase_order(custom), custom.split(","))
        for bad in ("power,diff", "power,power,clock,diff,analog,signal", "foo,clock,diff,analog,signal,ground"):
            with self.assertRaises(PlanError):
                parse_phase_order(bad)

    def test_digest_stable(self):
        a = {"b": 1, "a": [1, 2]}
        b = {"a": [1, 2], "b": 1}
        self.assertEqual(digest(a), digest(b))
        self.assertTrue(digest(a).startswith("sha256:"))
        self.assertEqual(canonical_json(a), '{"a":[1,2],"b":1}')

    def test_bad_rules_raise(self):
        rules = proto_rules()
        bad = copy.deepcopy(rules)
        bad["process"]["layers"] = 3
        with self.assertRaises(PlanError):
            build_plan(bad, proto_board())
        bad = copy.deepcopy(rules)
        bad["rules"][0]["width_mil"] = 0
        with self.assertRaises(PlanError):
            build_plan(bad, proto_board())
        bad = copy.deepcopy(rules)
        bad["rules"][1]["net"] = bad["rules"][0]["net"]
        with self.assertRaises(PlanError):
            build_plan(bad, proto_board())
        bad = copy.deepcopy(rules)
        bad["rules"][1]["via"] = {"drill_mil": 30.0, "diameter_mil": 20.0}
        with self.assertRaises(PlanError):
            build_plan(bad, proto_board())


# ---------------------------------------------------------------- 合成板：phase/keepout/step
class TestProtoPlan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = proto_rules()
        cls.board = proto_board()
        cls.plan = build_plan(cls.rules, cls.board)
        cls.playbook = build_playbook(cls.plan, cls.rules, cls.board)

    def test_phases_order_and_coverage(self):
        p = self.plan
        self.assertEqual(p["planVersion"], PLAN_VERSION)
        self.assertEqual(p["phaseOrder"], ["power", "clock", "diff", "analog", "signal", "ground"])
        self.assertEqual([ph["id"] for ph in p["phases"]], [f"P{i}" for i in range(6)])
        self.assertEqual([ph["key"] for ph in p["phases"]], p["phaseOrder"])
        by_key = {ph["key"]: ph["nets"] for ph in p["phases"]}
        self.assertEqual(by_key["power"], ["+5V", "VBUS"])  # 线宽大者先
        self.assertEqual(by_key["clock"], ["OSC_IN", "OSC_OUT"])
        self.assertEqual(by_key["diff"], ["USB_DP", "USB_DN"])  # P 侧先于 N 侧
        self.assertEqual(by_key["analog"], [])
        self.assertEqual(by_key["signal"], ["SIG"])
        self.assertEqual(by_key["ground"], ["GND"])
        all_nets = sorted(n for nets in by_key.values() for n in nets)
        self.assertEqual(all_nets, sorted(r["net"] for r in self.rules["rules"]))
        for ph in p["phases"]:
            self.assertEqual(ph["count"], len(ph["nets"]))
            self.assertTrue(ph["label"].startswith(ph["id"]))
            self.assertTrue(ph["reason"])

    def test_custom_phase_order(self):
        p = build_plan(self.rules, self.board, phase_order="signal,power,clock,diff,analog,ground")
        self.assertEqual(p["phaseOrder"][0], "signal")
        self.assertEqual(p["phases"][0]["nets"], ["SIG"])
        self.assertEqual(p["steps"][0]["phase"], "P0")
        self.assertEqual(p["steps"][0]["net"], "SIG")

    def test_layer_plan_4layer(self):
        lp = self.plan["layer_plan"]
        self.assertEqual([l["layer"] for l in lp["layers"]], [1, 15, 16, 2])
        self.assertEqual(lp["plane_map"], {"+5V": 16, "GND": 15})
        self.assertEqual([(x["net"], x["layer"], x["name"], x["role"]) for x in lp["pours"]],
                         [("GND", 15, "IN1_GND", "plane"), ("+5V", 16, "IN2_5V0", "plane"),
                          ("GND", 2, "BOT_GND", "pour")])
        nl = lp["net_layers"]
        self.assertIsNone(nl["+5V"]["route"])          # 有内层平面：不拉顶层长线
        self.assertEqual(nl["+5V"]["plane"], 16)
        self.assertEqual(nl["+5V"]["plane_name"], "IN2_5V0")
        self.assertIsNone(nl["GND"]["route"])
        self.assertEqual(nl["VBUS"]["route"], 1)        # 非平面电源仍走 Top
        self.assertIsNone(nl["VBUS"]["plane"])
        self.assertEqual(nl["USB_DP"]["route"], 1)

    def test_keepouts_xtal_ind_decap_diff(self):
        kos = self.plan["keepouts"]
        by = {}
        for k in kos:
            by.setdefault(k["rule_id"], []).append(k)
        xtal = by["KEEPOUT-XTAL-01"]
        self.assertEqual(len(xtal), 1)
        self.assertEqual(xtal[0]["refs"], ["X1"])
        self.assertEqual(xtal[0]["rect"], [630.0, 490.0, 40.0, 20.0])
        self.assertEqual(xtal[0]["action"], "no_route")
        self.assertEqual(xtal[0]["allow_nets"], ["GND", "OSC_IN", "OSC_OUT"])
        ind = by["KEEPOUT-IND-01"]
        self.assertEqual(len(ind), 1)
        self.assertEqual(ind[0]["refs"], ["L1"])
        self.assertEqual(ind[0]["rect"], [700.0, 600.0, 40.0, 40.0])
        self.assertEqual(ind[0]["action"], "no_copper")
        dec = {k["refs"][0]: k for k in by["PLACE-DECAP-01"]}
        self.assertEqual(sorted(dec), ["C1", "C2"])
        m1 = dec["C1"]["measured"]
        self.assertEqual((m1["ic_ref"], m1["ic_pin"], m1["power_net"]), ("U1", "1", "+5V"))
        self.assertAlmostEqual(m1["distance_mil"], 65.0, delta=0.1)
        self.assertTrue(m1["ok"])
        self.assertEqual(dec["C1"]["refs"], ["C1", "U1"])
        m2 = dec["C2"]["measured"]
        self.assertAlmostEqual(m2["distance_mil"], 415.9, delta=0.2)
        self.assertFalse(m2["ok"])
        self.assertEqual(dec["C2"]["action"], "keep_short")
        self.assertEqual(dec["C2"]["limit_mil"] if "limit_mil" in dec["C2"] else m2["limit_mil"], 150.0)
        diff = by["ROUTE-DIFF-01"]
        self.assertEqual(len(diff), 1)
        self.assertEqual(diff[0]["nets"], ["USB_DP", "USB_DN"])
        self.assertEqual(diff[0]["kind"], "net_pair")
        self.assertEqual(diff[0]["action"], "same_layer_equal_length")
        self.assertEqual((diff[0]["layer"], diff[0]["measured"]["width_mil"], diff[0]["measured"]["gap_mil"]),
                         (1, 5.8, 6.0))
        self.assertEqual(diff[0]["measured"]["length_tolerance_mil"], 10.0)
        self.assertEqual(diff[0]["measured"]["max_vias_per_pair"], 2)

    def test_decap_tips(self):
        tips = self.plan["tips"]
        warn = [t for t in tips if t["rule_id"] == "PLACE-DECAP-01" and t["severity"] == "WARN"]
        self.assertEqual(len(warn), 1)
        self.assertIn("C2", warn[0]["text"])
        self.assertIn("415.9mil", warn[0]["text"])
        info = [t for t in tips if t["rule_id"] == "PLACE-DECAP-01" and t["severity"] == "INFO"]
        self.assertTrue(any("2 个电源-地去耦电容" in t["text"] and "1 个距 IC 电源脚" in t["text"] for t in info))
        self.assertTrue(any(t["rule_id"] == "KEEPOUT-XTAL-01" and t["severity"] == "WARN" for t in tips))
        self.assertTrue(any(t["rule_id"] == "KEEPOUT-IND-01" and t["severity"] == "WARN" for t in tips))
        self.assertTrue(any(t["rule_id"] == "ROUTE-DIFF-01" and "USB_DP/USB_DN" in t["text"] for t in tips))
        self.assertTrue(any(t["rule_id"] == "PHASE-ORDER-01" and "12mil（3W）" in t["text"] for t in tips))
        self.assertFalse(any(t["rule_id"] == "DATA-APPROX-01" for t in tips))
        self.assertEqual(tips[-1]["rule_id"], "CHECK-GATE-01")

    def test_steps_and_keepout_refs(self):
        steps = self.plan["steps"]
        self.assertEqual([s["seq"] for s in steps], list(range(1, len(steps) + 1)))
        self.assertEqual(steps[-1]["kind"], "finish")
        self.assertTrue(steps[-1]["gates"])
        by_net_kind = {}
        for s in steps:
            by_net_kind.setdefault((s["net"], s["kind"]), []).append(s)
        # 平面电源/地不拉线，但有逐 SMD 焊盘扇出过孔
        self.assertNotIn(("+5V", "route"), by_net_kind)
        self.assertNotIn(("GND", "route"), by_net_kind)
        self.assertEqual(len(by_net_kind[("+5V", "via")]), 5)   # F1.2 U1.1 C1.1 C2.1 L1.1
        self.assertEqual(len(by_net_kind[("GND", "via")]), 5)   # U1.2 C1.2 C2.2 X1.2 X1.4
        vbus = by_net_kind[("VBUS", "route")][0]
        self.assertEqual((vbus["layer"], vbus["width_mil"], vbus["class"]), (1, 10.0, "power"))
        self.assertEqual(vbus["waypoints"], [[306.0, 400.0], [500.0, 450.0]])
        # 差分 N 侧依赖同对 P 侧
        dp = by_net_kind[("USB_DP", "route")][0]
        dn = by_net_kind[("USB_DN", "route")][0]
        self.assertLess(dp["seq"], dn["seq"])
        self.assertIn(dp["seq"], dn["depends_on"])
        self.assertNotIn(dn["seq"], dp["depends_on"])
        self.assertIn("ROUTE-DIFF-01", dp["keepout_refs"])
        self.assertIn("ROUTE-DIFF-01", dn["keepout_refs"])
        self.assertIn("同层 1", dp["reason"])
        # 禁布区引用：异网 SIG 穿过晶振下方；时钟自身网络允许
        sig = by_net_kind[("SIG", "route")][0]
        self.assertEqual(sig["keepout_refs"], ["KEEPOUT-XTAL-01"])
        self.assertEqual(sig["waypoints"], [[490.0, 500.0], [760.0, 500.0]])
        self.assertEqual(by_net_kind[("OSC_IN", "route")][0]["keepout_refs"], [])
        # 铺铜步骤
        pours = [s for s in steps if s["kind"] == "pour"]
        self.assertEqual([(s["net"], s["layer"], s["pour_name"]) for s in pours],
                         [("GND", 15, "IN1_GND"), ("+5V", 16, "IN2_5V0"), ("GND", 2, "BOT_GND")])
        for s in pours:
            self.assertEqual((s["from"], s["to"]), ([0.0, 0.0], [1200.0, 800.0]))
        # 依赖只能指向更早步骤
        for s in steps:
            for d in s["depends_on"]:
                self.assertLess(d, s["seq"])

    def test_via_budget_and_layer_changes(self):
        vb = self.plan["via_budget"]
        self.assertEqual(vb["by_net"]["+5V"]["budget"], 5)
        self.assertEqual(vb["by_net"]["GND"]["budget"], 5)
        self.assertEqual(vb["by_net"]["VBUS"]["budget"], 2)
        self.assertEqual(vb["by_net"]["USB_DP"]["budget"], 1)
        self.assertEqual(vb["by_net"]["OSC_IN"]["budget"], 1)
        self.assertEqual(vb["by_net"]["SIG"]["budget"], 1)
        self.assertEqual(vb["total"], sum(v["budget"] for v in vb["by_net"].values()))
        vias = [s for s in self.plan["steps"] if s["kind"] == "via"]
        self.assertEqual(vb["total"], 17)
        self.assertEqual(len(self.plan["layer_changes"]), len(vias))
        gnd_via = next(s for s in vias if s["net"] == "GND")
        self.assertEqual((gnd_via["layer"], gnd_via["via"]), (15, {"drill_mil": 12.0, "diameter_mil": 24.0}))
        p5 = next(s for s in vias if s["net"] == "+5V")
        self.assertEqual((p5["layer"], p5["via"]), (16, {"drill_mil": 16.0, "diameter_mil": 28.0}))
        self.assertIn("FANOUT-01", p5["rule_ids"])
        self.assertEqual(p5["estimated_length_mil"], 30.0)
        for lc in self.plan["layer_changes"]:
            self.assertEqual(lc["from_layer"], 1)
            self.assertEqual(lc["via"], next(s for s in vias if s["seq"] == lc["step"])["via"])

    def test_validate_ok(self):
        self.assertEqual(validate_plan(self.plan, self.rules, self.board), [])
        self.assertEqual(validate_playbook(self.playbook, self.plan, self.rules, self.board), [])

    def test_playbook_shape(self):
        pb = self.playbook
        self.assertEqual(pb["playbookVersion"], PLAYBOOK_VERSION)
        self.assertEqual(pb["planVersion"], PLAN_VERSION)
        self.assertEqual((pb["rulesDigest"], pb["boardDigest"]),
                         (self.plan["rulesDigest"], self.plan["boardDigest"]))
        self.assertEqual(pb["dryRun"]["executed"], False)
        self.assertEqual([o["seq"] for o in pb["ops"]], list(range(1, len(pb["ops"]) + 1)))
        cmds = {o["command"] for o in pb["ops"]}
        self.assertEqual(cmds, {"pcb_PrimitiveLine.create", "pcb_PrimitiveVia.create",
                                "pcb_PrimitivePour.create", "pcb_Document.save"})
        lines = [o for o in pb["ops"] if o["command"] == "pcb_PrimitiveLine.create"]
        vias = [o for o in pb["ops"] if o["command"] == "pcb_PrimitiveVia.create"]
        pours = [o for o in pb["ops"] if o["command"] == "pcb_PrimitivePour.create"]
        saves = [o for o in pb["ops"] if o["command"] == "pcb_Document.save"]
        steps = self.plan["steps"]
        need_lines = sum(max(0, len(s.get("waypoints") or []) - 1) for s in steps if s["kind"] == "route")
        self.assertEqual(len(lines), need_lines)
        self.assertEqual(len(vias), sum(1 for s in steps if s["kind"] == "via"))
        self.assertEqual(len(pours), sum(1 for s in steps if s["kind"] == "pour"))
        self.assertEqual(len(saves), 1)
        self.assertEqual(saves[0]["step"], steps[-1]["seq"])
        pour_ops = {o["args"]["net"] + str(o["args"]["layer"]): o for o in pours}
        self.assertIn("outline_polygon", pour_ops["+5V16"]["args"])
        self.assertEqual(len(pour_ops["GND15"]["args"]["boundary"]), 4)
        self.assertTrue(pb["gates"])
        # 画线长度与坐标一致
        o = lines[0]
        a = o["args"]
        self.assertAlmostEqual(o["expect"]["length_mil"],
                               ((a["x2"] - a["x1"]) ** 2 + (a["y2"] - a["y1"]) ** 2) ** 0.5, delta=0.01)


# ---------------------------------------------------------------- 去耦缺 IC / 空焊盘
class TestDecapEdge(unittest.TestCase):
    def test_decap_without_ic_pin(self):
        rules = _rules(4, [
            _rule("GND", "ground", 10.0, rule_ids=("CLASS-GND-POUR",)),
            _rule("VDD33", "power", 10.0, rule_ids=("CLASS-PWR-MIN",)),
            _rule("SIG", "signal", 6.0, rule_ids=("CLASS-SIG-W",)),
        ])
        board = {"board": {"project": {"name": "noic"}, "components": [
            _comp("C9", "100nF", "0603", (300, 300, 330, 320),
                  [_pad(1, "VDD33", 305, 310), _pad(2, "GND", 320, 310)]),
            _comp("C8", "1nF", "0603", (350, 300, 380, 320),
                  [_pad(1, "SIG", 355, 310), _pad(2, "GND", 370, 310)]),   # 只有 signal，不是去耦
            _comp("R9", "1kΩ", "0603", (500, 300, 520, 320),
                  [_pad(1, "SIG", 510, 310), _pad(2, "VDD33", 515, 310)]),
            _comp("U9", "BUF", "SOT-23", (600, 300, 620, 320),
                  [_pad(1, "SIG", 610, 310)]),
        ], "lines": [], "vias": [], "outlines": [{"polygon": ["R", 0, 0, 800, 600, 0, 0]}], "nets": {}}}
        plan = build_plan(rules, board)
        dec = [k for k in plan["keepouts"] if k["rule_id"] == "PLACE-DECAP-01"]
        self.assertEqual([k["refs"] for k in dec], [["C9"]])
        m = dec[0]["measured"]
        self.assertIsNone(m["ok"])
        self.assertIsNone(m["ic_ref"])
        self.assertIsNone(m["distance_mil"])
        self.assertEqual(validate_plan(plan, rules, board), [])
        info = [t for t in plan["tips"] if t["rule_id"] == "PLACE-DECAP-01" and "未评估" in t["text"]]
        self.assertEqual(len(info), 1)


# ---------------------------------------------------------------- 通道粗判
class TestChannels(unittest.TestCase):
    def test_status_ok_tight_crowded(self):
        for n, status in ((2, "ok"), (4, "tight"), (6, "crowded")):
            rules = channel_rules(n)
            board = channel_board(n)
            plan = build_plan(rules, board)
            item = _channel_item(plan, "SIG1")
            self.assertEqual(item["status"], status, (n, item["status"], item["utilization"]))
            self.assertEqual(item["scan"]["axis"], "h")
            self.assertEqual(item["free_width_mil"], 50.0)
            self.assertEqual(item["lane_pitch_mil"], 12.0)
            self.assertEqual(item["demand_nets"], n)
            self.assertEqual(item["demand_mil"], round(12.0 * n, 1))
            if status == "tight":
                self.assertEqual(item["suggestions"], [])
                tip = [t for t in plan["tips"] if t["rule_id"] == "CHANNEL-EST-01"]
                self.assertTrue(tip)
                self.assertEqual({t["severity"] for t in tip}, {"INFO"})
                self.assertTrue(any("通道偏紧：SIG1" in t["text"] for t in tip))
                self.assertTrue(all(c["status"] == "tight" for c in plan["channels"]["items"]))
            elif status == "crowded":
                acts = [s["action"] for s in item["suggestions"]]
                self.assertEqual(acts, ["换层", "绕行", "加宽间距"])
                change = item["suggestions"][0]["detail"]
                # need = 72-50 = 22 → k = ceil(22/12) = 2，只让单端信号
                self.assertIn("单端信号", change)
                self.assertIn("SIG2", change)
                self.assertIn("SIG3", change)
                self.assertNotIn("SIG1", change)
                self.assertIn("加宽间距", item["suggestions"][2]["action"])
                self.assertIn("当前需求 72.0mil > 可用 50.0mil", item["suggestions"][2]["detail"])
                tip = [t for t in plan["tips"] if t["rule_id"] == "CHANNEL-EST-01"]
                self.assertTrue(tip)
                self.assertEqual({t["severity"] for t in tip}, {"WARN"})
                self.assertTrue(any("通道拥挤：SIG1" in t["text"] for t in tip))
                self.assertEqual(validate_plan(plan, rules, board), [])
            else:
                self.assertEqual(item["suggestions"], [])
                self.assertFalse(any(t["rule_id"] == "CHANNEL-EST-01" for t in plan["tips"]))
            self.assertEqual(validate_plan(plan, rules, board), [])

    def test_crowded_no_single_ended_candidate_never_moves_power(self):
        # crossing = SIGX + VBUS(power) + USB_DP/DN(diff)；没有可让的单端信号
        rules = _rules(4, [
            _rule("GND", "ground", 10.0, rule_ids=("CLASS-GND-POUR",)),
            _rule("PWR", "power", 12.0, drill=16.0, dia=28.0, rule_ids=("CLASS-PWR-MIN",)),
            _rule("VBUS", "power", 10.0, drill=16.0, dia=28.0, rule_ids=("CLASS-PWR-MIN",)),
            _diff_rule(["USB_DP", "USB_DN", "USB"], "p"),
            _diff_rule(["USB_DP", "USB_DN", "USB"], "n"),
            _rule("SIG1", "signal", 6.0, rule_ids=("CLASS-SIG-W",)),
        ])
        board = channel_board(1, extra_pads=(
            [_pad(9, "VBUS", 130, 180), _pad(10, "USB_DP", 130, 180), _pad(11, "USB_DN", 130, 180)],
            [_pad(9, "VBUS", 230, 195), _pad(10, "USB_DP", 230, 195), _pad(11, "USB_DN", 230, 195)],
        ))
        board["board"]["components"] = board["board"]["components"][:3]  # 去掉 VBUS 远处的 A4 不影响
        plan = build_plan(rules, board)
        item = _channel_item(plan, "SIG1")
        self.assertEqual(item["status"], "crowded")
        self.assertEqual(sorted(item["crossing_nets"]), ["SIG1", "USB_DN", "USB_DP", "VBUS"])
        self.assertAlmostEqual(item["demand_mil"], 12.0 + 16.0 + 11.8 + 11.8, delta=0.2)
        change = item["suggestions"][0]["detail"]
        self.assertIn("没有可让的单端信号", change)
        self.assertIn("没有可让的单端信号", item["suggestions"][0]["detail"])
        self.assertNotIn("非关键", change)
        self.assertIn("SIG1", change)
        self.assertEqual(validate_plan(plan, rules, board), [])

    def test_2layer_crowded_suggests_no_layer_change(self):
        rules = channel_rules(6)
        rules["process"]["layers"] = 2
        rules["rules"] = [r for r in rules["rules"]]
        board = channel_board(6)
        plan = build_plan(rules, board)
        self.assertEqual([l["name"] for l in plan["layer_plan"]["layers"]], ["Top", "Bottom"])
        self.assertEqual(plan["layer_plan"]["pours"],
                         [{"net": "GND", "layer": 2, "name": "BOT_GND", "role": "pour"}])
        self.assertEqual(plan["layer_plan"]["net_layers"]["PWR"]["route"], 1)  # 2 层无内层平面可分配
        item = _channel_item(plan, "SIG1")
        self.assertEqual(item["status"], "crowded")
        self.assertIn("2 层板无内层/背层可换", item["suggestions"][0]["detail"])
        self.assertEqual(validate_plan(plan, rules, board), [])


# ---------------------------------------------------------------- 真实示例板
class TestExampleBoards(unittest.TestCase):
    def test_usbhub_plan_committed_matches_build(self):
        plan = build_plan(RULES_USB, BOARD_USB)
        self.assertEqual(plan, PLAN_USB)
        self.assertEqual(dumps_plan(plan), (ROOT / "examples/usbhub/plan.json").read_text(encoding="utf-8"))
        pb = build_playbook(plan, RULES_USB, BOARD_USB)
        self.assertEqual(pb, PB_USB)
        self.assertEqual(dumps_plan(pb), (ROOT / "examples/usbhub/playbook.json").read_text(encoding="utf-8"))

    def test_usbhub_numbers(self):
        p = PLAN_USB
        sm = p["summary"]
        self.assertEqual(sm["nets"], 20)
        self.assertEqual(sm["phases"], 6)
        self.assertEqual(sm["steps_by_kind"], {"route": 18, "via": 41, "pour": 3, "finish": 1})
        self.assertEqual(sm["keepouts_by_rule"],
                         {"KEEPOUT-XTAL-01": 1, "PLACE-DECAP-01": 12, "ROUTE-DIFF-01": 5})
        self.assertEqual(sm["channels"], {"checked": 18, "ok": 18, "tight": 0, "crowded": 0})
        self.assertEqual(sm["via_budget_total"], 61)
        self.assertEqual(sm["layer_changes"], 41)
        self.assertEqual(sm["tips_by_severity"]["FAIL"], 0)
        x = next(k for k in p["keepouts"] if k["rule_id"] == "KEEPOUT-XTAL-01")
        self.assertEqual(x["refs"], ["Y1"])
        self.assertEqual(x["allow_nets"], ["GND", "OSC_IN", "OSC_OUT"])
        self.assertEqual(len(p["keepouts"][0]["rect"]), 4)
        # 5 对差分
        pairs = sorted(k["measured"]["pair"] for k in p["keepouts"] if k["rule_id"] == "ROUTE-DIFF-01")
        self.assertEqual(pairs, ["USB", "USB1", "USB2", "USB3", "USB4"])
        # 平面配送：+5V/GND 无 route 步骤，18/+5V 过孔与实板一致
        self.assertFalse(any(s["kind"] == "route" and s["net"] in ("+5V", "GND") for s in p["steps"]))
        self.assertEqual(sum(1 for s in p["steps"] if s["net"] == "+5V" and s["kind"] == "via"), 18)
        self.assertEqual(validate_plan(p, RULES_USB, BOARD_USB), [])
        self.assertEqual(validate_playbook(PB_USB, p, RULES_USB, BOARD_USB), [])

    def test_lanqiao_plan_reproducible_and_ind_xtal(self):
        rules = build_rules(NL_LQ, "jlc-4l-7628",
                            currents={"VDD": 1.0, "+5V0": 2.0, "4G_PWR": 1.5, "GPS_PWR": 0.5,
                                      "VBAT": 1.0, "VBUS": 1.5})
        plan = build_plan(rules, BOARD_LQ)
        self.assertEqual(dumps_plan(plan), (ROOT / "examples/plan.json").read_text(encoding="utf-8"))
        pb = build_playbook(plan, rules, BOARD_LQ)
        self.assertEqual(dumps_plan(pb), (ROOT / "examples/playbook.json").read_text(encoding="utf-8"))
        kos = plan["keepouts"]
        by = {}
        for k in kos:
            by.setdefault(k["rule_id"], []).append(k)
        self.assertEqual([k["refs"][0] for k in by["KEEPOUT-IND-01"]], ["L1", "L2"])
        self.assertTrue(all(k["action"] == "no_copper" for k in by["KEEPOUT-IND-01"]))
        self.assertEqual(by["KEEPOUT-XTAL-01"][0]["refs"], ["X1"])
        self.assertEqual(by["ROUTE-DIFF-01"][0]["nets"], ["USB_DP", "USB_DN"])
        # 旧快照缺焊盘坐标 → 必须给出近似 WARN，不伪装成真实坐标
        approx = [t for t in plan["tips"] if t["rule_id"] == "DATA-APPROX-01"]
        self.assertEqual(len(approx), 1)
        self.assertEqual(approx[0]["severity"], "WARN")
        self.assertIn("缺坐标", approx[0]["text"])
        self.assertEqual(plan["layer_plan"]["net_layers"]["+5V0"]["route"], None)
        self.assertEqual(plan["layer_plan"]["plane_map"], {"GND": 15, "+5V0": 16})
        self.assertEqual(validate_plan(plan, rules, BOARD_LQ), [])
        self.assertEqual(validate_playbook(pb, plan, rules, BOARD_LQ), [])

    def test_555_2layer_real_geometry(self):
        # 2027-01-01 W4：555 快照已升级为真实焊盘几何（含 x/y 与 pad 形状），不再按器件中心近似
        plan = build_plan(RULES_555, BOARD_555)
        self.assertEqual([l["name"] for l in plan["layer_plan"]["layers"]], ["Top", "Bottom"])
        self.assertEqual(plan["layer_plan"]["net_layers"]["VCC"]["route"], 1)
        self.assertIsNone(plan["layer_plan"]["net_layers"]["GND"]["route"])   # 地走底层铺铜
        self.assertEqual(plan["layer_plan"]["plane_map"], {"GND": 2})
        self.assertEqual(plan["keepouts"], [])
        # 坐标完整：不触发 DATA-APPROX-01，WARN 为 0
        self.assertEqual([t["rule_id"] for t in plan["tips"] if t["severity"] == "WARN"], [])
        self.assertEqual(plan["summary"]["tips_by_severity"], {"INFO": 3, "WARN": 0, "FAIL": 0})
        # 3 个 SMD 地焊盘扇出（C1.2 / C2.2 / LED1.1；U1.1 为通孔免打孔）
        self.assertEqual(plan["summary"]["steps_by_kind"], {"route": 6, "via": 3, "pour": 1, "finish": 1})
        self.assertEqual(validate_plan(plan, RULES_555, BOARD_555), [])
        pb = build_playbook(plan, RULES_555, BOARD_555)
        self.assertEqual(validate_playbook(pb, plan, RULES_555, BOARD_555), [])


# ---------------------------------------------------------------- 自检反例
class TestValidateNegative(unittest.TestCase):
    def setUp(self):
        self.rules = proto_rules()
        self.board = proto_board()
        self.plan = build_plan(self.rules, self.board)
        self.pb = build_playbook(self.plan, self.rules, self.board)

    def _errs_plan(self, mutate):
        p = copy.deepcopy(self.plan)
        mutate(p)
        return validate_plan(p, self.rules, self.board)

    def test_plan_mutations(self):
        cases = [
            (lambda p: p.__setitem__("planVersion", "plan/0.0"), "planVersion"),
            (lambda p: p["phases"][0]["nets"].pop(), "phases.nets"),
            (lambda p: p["steps"][0].__setitem__("seq", 99), "seq"),
            (lambda p: next(s for s in p["steps"] if s["kind"] == "route").__setitem__("width_mil", 99.0), "width_mil"),
            (lambda p: next(s for s in p["steps"] if s["kind"] == "route").__setitem__("waypoints", [[0, 0]]), "waypoints"),
            (lambda p: next(s for s in p["steps"] if s["kind"] == "route").__setitem__("rule_ids", ["NOPE-01"]), "未定义 rule_id"),
            (lambda p: next(s for s in p["steps"] if s["kind"] == "via").__setitem__("layer", 99), "非法"),
            (lambda p: next(s for s in p["steps"] if s["kind"] == "finish").__setitem__("gates", []), "gates"),
            (lambda p: p["steps"].pop(), "finish"),
            (lambda p: p["keepouts"][0].__setitem__("action", "whatever"), "action 非法"),
            (lambda p: p["keepouts"][0].__setitem__("rule_id", "NO-SUCH"), "未在 plan_rules"),
            (lambda p: p["tips"][0].__setitem__("severity", "BAD"), "severity"),
            (lambda p: p["tips"][0].__setitem__("text", ""), "text"),
            (lambda p: p["via_budget"].__setitem__("total", 999), "via_budget.total"),
            (lambda p: p["channels"]["items"].append({"net": "X", "status": "crowded", "suggestions": []}), "降级建议不完整"),
            (lambda p: p["steps"][0]["depends_on"].append(p["steps"][0]["seq"]), "依赖"),
        ]
        for mutate, needle in cases:
            errs = self._errs_plan(mutate)
            self.assertTrue(errs, needle)
            self.assertTrue(any(needle in e for e in errs), (needle, errs))

    def test_playbook_mutations(self):
        def errs(mutate, plan=None):
            pb = copy.deepcopy(self.pb)
            mutate(pb)
            return validate_playbook(pb, plan or self.plan, self.rules, self.board)

        cases = [
            (lambda b: b.__setitem__("playbookVersion", "x"), "playbookVersion"),
            (lambda b: b.__setitem__("rulesDigest", "sha256:0"), "rulesDigest"),
            (lambda b: b["ops"].pop(), "保存指令"),
            (lambda b: b["ops"][1].__setitem__("seq", 99), "ops.seq"),
            (lambda b: b["ops"][0].__setitem__("command", "pcb_Board.delete"), "白名单"),
            (lambda b: b["ops"][0].__setitem__("step", 9999), "不存在的 step"),
            (lambda b: next(o for o in b["ops"] if o["command"] == "pcb_PrimitiveLine.create")["args"].__setitem__("width_mil", 999.0), "线宽"),
            (lambda b: next(o for o in b["ops"] if o["command"] == "pcb_PrimitiveLine.create")["args"].__setitem__("x1", 99999.0), "超出板范围"),
            (lambda b: next(o for o in b["ops"] if o["command"] == "pcb_PrimitiveVia.create")["args"].__setitem__("x", -5.0), "过孔坐标"),
            (lambda b: next(o for o in b["ops"] if o["command"] == "pcb_PrimitivePour.create")["args"].__setitem__("layer", 1), "铺铜 net/layer"),
            (lambda b: b.__setitem__("gates", []), "gates"),
        ]
        for mutate, needle in cases:
            errs_ = errs(mutate)
            self.assertTrue(errs_, needle)
            self.assertTrue(any(needle in e for e in errs_), (needle, errs_))

        # 删掉一个画线指令 → 该 route 步骤展开数量不符
        def drop_line(b):
            i = next(i for i, o in enumerate(b["ops"]) if o["command"] == "pcb_PrimitiveLine.create")
            b["ops"].pop(i)
            for n, o in enumerate(b["ops"], 1):
                o["seq"] = n
        e = errs(drop_line)
        self.assertTrue(any("应展开" in x for x in e), e)

        # 把画线指令指向 via 步骤 → 步骤类型不匹配
        def wrong_step(b):
            via_step = next(s["seq"] for s in self.plan["steps"] if s["kind"] == "via")
            line = next(o for o in b["ops"] if o["command"] == "pcb_PrimitiveLine.create")
            line["step"] = via_step
        e = errs(wrong_step)
        self.assertTrue(any("画线却指向" in x for x in e), e)


# ---------------------------------------------------------------- schema / CLI / 确定性
class TestCliAndSchema(unittest.TestCase):
    def test_cli_plan_and_determinism(self):
        with tempfile.TemporaryDirectory() as td:
            p1, b1 = Path(td) / "plan.json", Path(td) / "playbook.json"
            p2, b2 = Path(td) / "plan2.json", Path(td) / "playbook2.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc1 = cli.main(["plan", str(ROOT / "examples/usbhub/rules.json"),
                                "--board", str(ROOT / "examples/usbhub/board.json"),
                                "-o", str(p1), "--emit-playbook", str(b1)])
                rc2 = cli.main(["plan", str(ROOT / "examples/usbhub/rules.json"),
                                "--board", str(ROOT / "examples/usbhub/board.json"),
                                "-o", str(p2), "--emit-playbook", str(b2)])
            self.assertEqual((rc1, rc2), (0, 0))
            out = buf.getvalue()
            self.assertIn("plan: 20 nets", out)
            self.assertIn("playbook: 86 ops", out)
            self.assertIn("P2 diff 10个", out)
            self.assertIn("channels: checked 18", out)
            self.assertIn("via budget: 61 vias; layer changes: 41", out)
            self.assertEqual(p1.read_bytes(), p2.read_bytes())
            self.assertEqual(b1.read_bytes(), b2.read_bytes())
            self.assertNotIn(b"\r\n", p1.read_bytes())  # 固定 LF，跨平台逐字节一致
            self.assertEqual(p1.read_text(encoding="utf-8"), dumps_plan(PLAN_USB))
            self.assertEqual(b1.read_text(encoding="utf-8"), dumps_plan(PB_USB))

    def test_cli_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "plan.json"
            pb = Path(td) / "pb.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["plan", str(ROOT / "examples/usbhub/rules.json"),
                               "--board", str(ROOT / "examples/usbhub/board.json"),
                               "-o", str(out), "--emit-playbook", str(pb), "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertFalse(out.exists())
            self.assertFalse(pb.exists())
            self.assertIn("[dry-run] 校验通过", buf.getvalue())
            self.assertIn("steps: 63 (route 18 / via 41 / pour 3 / finish 1); playbook ops: 86", buf.getvalue())
            self.assertEqual(validate_plan(PLAN_USB, RULES_USB, BOARD_USB), [])

    def test_cli_phase_order_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "plan.json"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["plan", str(ROOT / "examples/usbhub/rules.json"),
                               "--board", str(ROOT / "examples/usbhub/board.json"),
                               "-o", str(out), "--phase-order", "clock,power,diff,analog,signal,ground"])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["phaseOrder"][:2], ["clock", "power"])
            self.assertEqual(data["phases"][0]["nets"], ["OSC_IN", "OSC_OUT"])
            self.assertIn("P0 clock 2个 | P1 power 4个", buf.getvalue())

            err = io.StringIO()
            bad_out = Path(td) / "bad.json"
            with contextlib.redirect_stderr(err):
                rc = cli.main(["plan", str(ROOT / "examples/usbhub/rules.json"),
                               "--board", str(ROOT / "examples/usbhub/board.json"),
                               "-o", str(bad_out), "--phase-order", "power,diff"])
            self.assertEqual(rc, 1)
            self.assertIn("错误", err.getvalue())
            self.assertIn("--phase-order", err.getvalue())
            self.assertFalse(bad_out.exists())

            err2 = io.StringIO()
            with contextlib.redirect_stderr(err2):
                rc = cli.main(["plan", str(Path(td) / "nope.json"),
                               "--board", str(ROOT / "examples/usbhub/board.json"), "-o", str(bad_out)])
            self.assertEqual(rc, 1)
            self.assertIn("错误", err2.getvalue())

    @unittest.skipUnless(jsonschema is not None, "需要 jsonschema（仅测试用）")
    def test_schemas_validate_examples(self):
        ps = json.loads((ROOT / "schemas/plan.schema.json").read_text(encoding="utf-8"))
        bs = json.loads((ROOT / "schemas/playbook.schema.json").read_text(encoding="utf-8"))
        for f in ("examples/usbhub/plan.json", "examples/plan.json"):
            jsonschema.validate(json.loads((ROOT / f).read_text(encoding="utf-8")), ps)
        for f in ("examples/usbhub/playbook.json", "examples/playbook.json"):
            jsonschema.validate(json.loads((ROOT / f).read_text(encoding="utf-8")), bs)


if __name__ == "__main__":
    unittest.main()
