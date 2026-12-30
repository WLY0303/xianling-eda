"""W2 单测：规则写回（计划生成 / 回读校验 / CLI dry-run 与错误码）。"""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from xianling import cli
from xianling.rulegen import build_rules
from xianling.writeback import (
    _mm,
    build_report,
    build_writeback_plan,
    plan_lines,
    verify_readback,
)

ROOT = Path(__file__).resolve().parent.parent
NL_555 = json.loads((ROOT / "examples/555/netlist.json").read_text(encoding="utf-8"))
NL_LQ = json.loads((ROOT / "examples/netlist.json").read_text(encoding="utf-8"))


def fake_readback(plan: dict) -> dict:
    """按计划合成一份“完美回读”，用于校验函数单测。"""
    rc = plan["rule_config"]
    track = {t["name"]: {"min_mm": _mm(t["width_mil"]), "default_mm": _mm(t["width_mil"]), "max_mm": 2.54}
             for t in rc["track_rules"]}
    via = {}
    for v in rc["via_rules"]:
        via[v["name"]] = {
            "od_min": _mm(v["dia_mil"]), "od_def": _mm(v["dia_mil"]), "od_max": 10.0,
            "id_min": _mm(v["hole_mil"]), "id_def": _mm(v["hole_mil"]), "id_max": 6.0,
        }
    spacing = {s["name"]: {"track_track_mm": _mm(s["spacing_mil"])} for s in rc["spacing_rules"]}
    dr = rc.get("diff_pair_rule")
    diff_rule = {"width_mm": _mm(dr["width_mil"]), "gap_mm": _mm(dr["gap_mil"])} if dr else {"width_mm": 0.254, "gap_mm": 0.1524}
    classes = [{"name": c["name"], "nets": list(c["nets"]), "color": dict(c["color"])} for c in plan["net_classes"]]
    net_rules = {}
    for c in plan["net_classes"]:
        fields = {"Track": c["track"], "Via": c["via"], "Spacing": c["spacing"] or "default"}
        net_rules[c["name"]] = {**fields, "sub": {n: dict(fields) for n in c["nets"]}}
    pairs = [{"name": p["name"], "positiveNet": p["positive"], "negativeNet": p["negative"]}
             for p in plan["differential_pairs"]]
    return {"configName": "test", "trackRules": track, "viaRules": via, "spacingRules": spacing,
            "diffRule": diff_rule, "classes": classes, "netRules": net_rules, "diffPairs": pairs}


class TestWritebackPlan(unittest.TestCase):
    def test_555_plan(self):
        rules = build_rules(NL_555, "jlc-2l-1.6", currents={"VCC": 1.0})
        plan = build_writeback_plan(rules)
        names = [c["name"] for c in plan["net_classes"]]
        self.assertEqual(names, ["XL_POWER", "XL_GROUND", "XL_SIGNAL"])
        by = {c["name"]: c for c in plan["net_classes"]}
        self.assertEqual(by["XL_POWER"]["nets"], ["VCC"])
        self.assertEqual(by["XL_POWER"]["track"], "XL_W_12mil")
        self.assertEqual(by["XL_POWER"]["via"], "XL_VIA_16_28")
        self.assertEqual(by["XL_GROUND"]["nets"], ["GND"])
        self.assertEqual(by["XL_GROUND"]["track"], "XL_W_12mil")
        self.assertEqual(by["XL_GROUND"]["via"], "XL_VIA_12_24")
        self.assertEqual(by["XL_SIGNAL"]["nets"], ["CONT", "DIS", "LEDA", "OUT", "THRES"])
        self.assertEqual(by["XL_SIGNAL"]["track"], "XL_W_10mil")
        self.assertIsNone(by["XL_SIGNAL"]["spacing"])
        rc = plan["rule_config"]
        self.assertEqual([t["name"] for t in rc["track_rules"]], ["XL_W_10mil", "XL_W_12mil"])
        self.assertEqual([v["name"] for v in rc["via_rules"]], ["XL_VIA_12_24", "XL_VIA_16_28"])
        self.assertEqual(rc["spacing_rules"], [])
        self.assertIsNone(rc["diff_pair_rule"])
        self.assertEqual(plan["differential_pairs"], [])
        self.assertEqual(plan["warnings"], [])

    def test_lanqiao_plan_diff_and_spacing(self):
        rules = build_rules(NL_LQ, "jlc-4l-7628", currents={"+5V0": 2.0})
        plan = build_writeback_plan(rules)
        by = {c["name"]: c for c in plan["net_classes"]}
        # 电源网线宽不同 → 拆成多个网络类（名称带线宽）
        self.assertIn("XL_POWER_31mil", by)
        self.assertEqual(by["XL_POWER_31mil"]["nets"], ["+5V0"])
        self.assertEqual(by["XL_POWER_31mil"]["track"], "XL_W_31mil")
        # 差分：USB_DP/DN 同宽同距同过孔 → 一个类，带 6mil 间距规则
        self.assertEqual(by["XL_DIFF"]["nets"], ["USB_DN", "USB_DP"])
        self.assertEqual(by["XL_DIFF"]["track"], "XL_W_10.3mil")
        self.assertEqual(by["XL_DIFF"]["spacing"], "XL_SP_6mil")
        # 时钟：3W → 12mil 间距规则
        self.assertEqual(by["XL_CLOCK"]["nets"], ["OSC_IN", "OSC_OUT"])
        self.assertEqual(by["XL_CLOCK"]["spacing"], "XL_SP_12mil")
        # 差分对极性
        self.assertEqual(len(plan["differential_pairs"]), 1)
        p = plan["differential_pairs"][0]
        self.assertEqual((p["name"], p["positive"], p["negative"]), ("USB", "USB_DP", "USB_DN"))
        self.assertEqual(p["target_ohm"], 90.0)
        self.assertEqual(plan["rule_config"]["diff_pair_rule"]["width_mil"], p["width_mil"])
        self.assertEqual(plan["rule_config"]["diff_pair_rule"]["gap_mil"], p["gap_mil"])
        self.assertIn("XL_SP_6mil", [s["name"] for s in plan["rule_config"]["spacing_rules"]])
        self.assertIn("XL_SP_12mil", [s["name"] for s in plan["rule_config"]["spacing_rules"]])

    def test_multi_diff_targets_warns(self):
        rules = build_rules(NL_LQ, "jlc-4l-7628", targets={"USB": 90, "ETH": 100})
        # 造一个第二差分对（仅用于测试警告逻辑）
        rules = copy.deepcopy(rules)
        extra = copy.deepcopy(next(r for r in rules["rules"] if r["net"] == "USB_DP"))
        extra["net"] = "ETH_TX_P"
        extra["differential"].update({"pair": "ETH", "role": "p", "peer": "ETH_TX_N", "target_ohm": 100.0,
                                      "width_mil": 8.3, "gap_mil": 6.0})
        extra["width_mil"], extra["spacing_mil"] = 8.3, 6.0
        peer = copy.deepcopy(extra)
        peer["net"] = "ETH_TX_N"
        peer["differential"].update({"role": "n", "peer": "ETH_TX_P"})
        rules["rules"] += [extra, peer]
        plan = build_writeback_plan(rules)
        self.assertEqual(len(plan["differential_pairs"]), 2)
        self.assertTrue(any("全局差分规则" in w for w in plan["warnings"]))
        # 多个差分对 W/S 不一致时取按名称排序的第一对（ETH）写入全局差分规则
        self.assertEqual(plan["rule_config"]["diff_pair_rule"]["width_mil"], 8.3)
        self.assertEqual(plan["rule_config"]["diff_pair_rule"]["source_pair"], "ETH")

    def test_deterministic(self):
        a = build_writeback_plan(build_rules(NL_LQ, "jlc-4l-7628"))
        b = build_writeback_plan(build_rules(NL_LQ, "jlc-4l-7628"))
        self.assertEqual(json.dumps(a, sort_keys=True, ensure_ascii=False),
                         json.dumps(b, sort_keys=True, ensure_ascii=False))

    def test_plan_lines(self):
        plan = build_writeback_plan(build_rules(NL_555, "jlc-2l-1.6"))
        text = "\n".join(plan_lines(plan))
        self.assertIn("XL_POWER", text)
        self.assertIn("XL_W_12mil", text)

    def test_empty_rules_raises(self):
        from xianling.writeback import WritebackError
        with self.assertRaises(WritebackError):
            build_writeback_plan({"rules": []})


class TestVerifyReadback(unittest.TestCase):
    def setUp(self):
        self.plan = build_writeback_plan(build_rules(NL_LQ, "jlc-4l-7628", currents={"+5V0": 2.0}))
        self.rb = fake_readback(self.plan)

    def test_all_ok(self):
        ok, checks = verify_readback(self.plan, self.rb)
        self.assertTrue(ok, [c for c in checks if not c["ok"]])
        self.assertGreaterEqual(len(checks), len(self.plan["net_classes"]) * 3)

    def test_missing_track_rule_fails(self):
        rb = copy.deepcopy(self.rb)
        del rb["trackRules"]["XL_W_31mil"]
        ok, checks = verify_readback(self.plan, rb)
        self.assertFalse(ok)
        self.assertTrue(any("XL_W_31mil" in c["item"] and not c["ok"] for c in checks))

    def test_wrong_width_fails(self):
        rb = copy.deepcopy(self.rb)
        rb["trackRules"]["XL_W_10.3mil"]["default_mm"] = _mm(12)
        ok, checks = verify_readback(self.plan, rb)
        self.assertFalse(ok)

    def test_class_member_mismatch_fails(self):
        rb = copy.deepcopy(self.rb)
        c = next(x for x in rb["classes"] if x["name"] == "XL_SIGNAL")
        c["nets"] = c["nets"][:-1]
        ok, _ = verify_readback(self.plan, rb)
        self.assertFalse(ok)

    def test_class_color_mismatch_fails(self):
        rb = copy.deepcopy(self.rb)
        rb["classes"][0]["color"]["r"] = 0
        ok, _ = verify_readback(self.plan, rb)
        self.assertFalse(ok)

    def test_sub_field_mismatch_fails(self):
        rb = copy.deepcopy(self.rb)
        rb["netRules"]["XL_CLOCK"]["sub"]["OSC_IN"]["Track"] = "default"
        ok, checks = verify_readback(self.plan, rb)
        self.assertFalse(ok)
        self.assertTrue(any("sub 条目" in c["item"] and not c["ok"] for c in checks))

    def test_diff_pair_polarity_fails(self):
        rb = copy.deepcopy(self.rb)
        rb["diffPairs"][0]["positiveNet"], rb["diffPairs"][0]["negativeNet"] = "USB_DN", "USB_DP"
        ok, _ = verify_readback(self.plan, rb)
        self.assertFalse(ok)

    def test_diff_rule_mismatch_fails(self):
        rb = copy.deepcopy(self.rb)
        rb["diffRule"]["gap_mm"] = _mm(8)
        ok, _ = verify_readback(self.plan, rb)
        self.assertFalse(ok)

    def test_spacing_rule_missing_fails(self):
        rb = copy.deepcopy(self.rb)
        del rb["spacingRules"]["XL_SP_12mil"]
        ok, _ = verify_readback(self.plan, rb)
        self.assertFalse(ok)


class TestCliWriteback(unittest.TestCase):
    def test_dry_run_writes_report_without_project(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rules.json"
            rep = Path(td) / "wb.json"
            rc = cli.main([
                "rule", str(ROOT / "examples/555/netlist.json"), "--stackup", "jlc-2l-1.6",
                "--write-back", "--project", "not/exist.eprj3", "--dry-run",
                "-o", str(out), "--report", str(rep),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(out.exists())
            data = json.loads(rep.read_text(encoding="utf-8"))
            self.assertTrue(data["dryRun"])
            self.assertTrue(data["ok"])
            self.assertEqual(len(data["plan"]["net_classes"]), 3)

    def test_write_back_requires_project(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rules.json"
            rc = cli.main(["rule", str(ROOT / "examples/555/netlist.json"),
                           "--stackup", "jlc-2l-1.6", "--write-back", "-o", str(out)])
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())

    def test_write_back_missing_project_file_returns_1(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rules.json"
            rc = cli.main(["rule", str(ROOT / "examples/555/netlist.json"),
                           "--stackup", "jlc-2l-1.6", "--write-back",
                           "--project", str(Path(td) / "nope.eprj3"), "-o", str(out)])
            self.assertEqual(rc, 1)
            self.assertTrue(out.exists())

    def test_report_failure_shape(self):
        plan = build_writeback_plan(build_rules(NL_555, "jlc-2l-1.6"))
        result = {"ok": False, "error": "boom", "rolledBack": True, "rollback": {"ok": True, "steps": ["x"]}}
        rep = build_report(plan, "a.eprj3", result)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["error"], "boom")
        self.assertTrue(rep["rolledBack"])


if __name__ == "__main__":
    unittest.main()
