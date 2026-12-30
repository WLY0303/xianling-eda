"""W2 单测：规则生成（载流线宽 / 差分阻抗 / 网络类识别 / 反例 / 可复现）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from xianling import cli
from xianling.netclass import classify, unwrap_netlist
from xianling.rulegen import (
    RuleError,
    build_rules,
    get_stackup,
    ipc2221_width_mil,
    load_constraints,
    solve_diff,
)

ROOT = Path(__file__).resolve().parent.parent
NL_555 = json.loads((ROOT / "examples/555/netlist.json").read_text(encoding="utf-8"))
NL_LQ = json.loads((ROOT / "examples/netlist.json").read_text(encoding="utf-8"))


class TestCurrentWidth(unittest.TestCase):
    def test_monotonic_0p5_1_3(self):
        widths = []
        for i in (0.5, 1.0, 3.0):
            r = build_rules(NL_555, "jlc-2l-1.6", currents={"VCC": i})
            vcc = next(x for x in r["rules"] if x["net"] == "VCC")
            widths.append(vcc["width_mil"])
        self.assertEqual(widths, sorted(widths))
        self.assertTrue(widths[0] < widths[1] < widths[2], widths)

    def test_ipc_formula_known(self):
        params = load_constraints()["rules"]["IPC-2221-W-EXT"]["params"]
        w = ipc2221_width_mil(1.0, params, 1.0)
        self.assertAlmostEqual(w, 11.85, delta=0.3)

    def test_power_vs_signal_different(self):
        r = build_rules(NL_555, "jlc-2l-1.6", currents={"VCC": 2.0})
        vcc = next(x for x in r["rules"] if x["net"] == "VCC")
        out = next(x for x in r["rules"] if x["net"] == "OUT")
        self.assertEqual(vcc["class"], "power")
        self.assertEqual(out["class"], "signal")
        self.assertGreater(vcc["width_mil"], out["width_mil"])

    def test_below_process_min_raises(self):
        with self.assertRaises(RuleError):
            build_rules(NL_555, "jlc-2l-1.6", width_overrides={"VCC": 3.94})

    def test_above_process_max_raises(self):
        with self.assertRaises(RuleError):
            build_rules(NL_555, "jlc-2l-1.6", currents={"VCC": 50.0})


class TestNetClass(unittest.TestCase):
    def test_555(self):
        c = classify(unwrap_netlist(NL_555))
        self.assertEqual(c["VCC"]["class"], "power")
        self.assertEqual(c["GND"]["class"], "ground")
        for n in ("CONT", "DIS", "LEDA", "OUT", "THRES"):
            self.assertEqual(c[n]["class"], "signal")
        for v in c.values():
            self.assertTrue(v["reason"])

    def test_lanqiao(self):
        c = classify(unwrap_netlist(NL_LQ))
        self.assertEqual(c["USB_DP"]["class"], "diff")
        self.assertEqual(c["USB_DN"]["class"], "diff")
        self.assertEqual(c["USB_DP"]["pair"], c["USB_DN"]["pair"])
        self.assertEqual(c["OSC_IN"]["class"], "clock")
        self.assertEqual(c["OSC_OUT"]["class"], "clock")
        self.assertEqual(c["GND"]["class"], "ground")
        for n in ("+5V0", "VDD", "VBUS", "VBAT", "4G_PWR", "GPS_PWR"):
            self.assertEqual(c[n]["class"], "power", n)

    def test_override(self):
        c = classify(unwrap_netlist(NL_555), overrides={"OUT": "analog"})
        self.assertEqual(c["OUT"]["class"], "analog")
        self.assertEqual(c["OUT"]["confidence"], "override")


class TestDiffImpedance(unittest.TestCase):
    def test_usb_90_and_eth_100(self):
        for name in ("jlc-2l-1.6", "jlc-4l-7628", "jlc-4l-3313"):
            st = get_stackup(name)
            d90 = solve_diff(st, 90)
            d100 = solve_diff(st, 100)
            for d in (d90, d100):
                self.assertGreaterEqual(d["width_mil"], st["min_width_mil"])
                self.assertGreaterEqual(d["gap_mil"], st["min_spacing_mil"])
                self.assertLessEqual(abs(d["achieved_ohm"] - d["target_ohm"]) / d["target_ohm"], 0.05)
            self.assertNotEqual((d90["width_mil"], d90["gap_mil"]), (d100["width_mil"], d100["gap_mil"]))

    def test_unknown_stackup_raises(self):
        with self.assertRaises(RuleError):
            get_stackup("nope")


class TestRulesOutput(unittest.TestCase):
    def test_rule_ids_all_sourced(self):
        rules = build_rules(NL_LQ, "jlc-4l-7628", currents={"VDD": 1.0, "+5V0": 2.0})
        known = set(load_constraints()["rules"].keys())
        for r in rules["rules"]:
            self.assertTrue(r["rule_ids"])
            for rid in r["rule_ids"]:
                self.assertIn(rid, known, f"{r['net']} 引用了未定义规则 {rid}")
            self.assertTrue(r["reason"])

    def test_deterministic(self):
        a = build_rules(NL_LQ, "jlc-4l-7628")
        b = build_rules(NL_LQ, "jlc-4l-7628")
        self.assertEqual(json.dumps(a, sort_keys=True, ensure_ascii=False),
                         json.dumps(b, sort_keys=True, ensure_ascii=False))

    def test_diff_pair_fields(self):
        rules = build_rules(NL_LQ, "jlc-4l-7628")
        usb = next(r for r in rules["rules"] if r["net"] == "USB_DP")
        self.assertEqual(usb["class"], "diff")
        self.assertEqual(usb["differential"]["pair"], "USB")
        self.assertEqual(usb["differential"]["target_ohm"], 90.0)
        self.assertIn("impedance", usb)
        self.assertEqual(usb["width_mil"], usb["differential"]["width_mil"])

    def test_schema_if_available(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema 未安装")
        schema = json.loads((ROOT / "schemas/rules.schema.json").read_text(encoding="utf-8"))
        for nl, st in ((NL_555, "jlc-2l-1.6"), (NL_LQ, "jlc-4l-3313")):
            jsonschema.validate(build_rules(nl, st), schema)


class TestBoardHouseCompare(unittest.TestCase):
    """A10：与嘉立创阻抗计算器公开抽样对照（rules/impedance_refs.json）。"""

    def test_refs_vs_formula(self):
        from xianling.rulegen import MIL_PER_MM, _bisect_width, microstrip_z0, zdiff_from_z0

        data = json.loads((ROOT / "rules/impedance_refs.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(data["refs"]), 3)
        for ref in data["refs"]:
            st = get_stackup(ref["stackup"])
            outer = st["impedance"]["outer"]
            h = outer["h_mm"] * MIL_PER_MM
            t = st["outer_copper_oz"] * 1.378
            w_cap = min(st["max_width_mil"], 0.9 * (5.98 * h - t) / 0.8)
            w = _bisect_width(ref["target_ohm"], ref["gap_mil"], h, t, outer["er"],
                              st["min_width_mil"], w_cap)
            self.assertIsNotNone(w)
            err = (w - ref["jlc_width_mil"]) / ref["jlc_width_mil"]
            # 公式初值系统性偏宽（未计阻焊/蚀刻），偏差记录在 5.8%~14.7%；超出 20% 视为模型漂移
            self.assertGreater(err, 0, f"{ref['stackup']} {ref['target_ohm']}Ω 应比板厂值偏宽")
            self.assertLess(abs(err), 0.20, f"{ref['stackup']} {ref['target_ohm']}Ω 偏差过大 {err:.1%}")
            z = zdiff_from_z0(microstrip_z0(ref["jlc_width_mil"], h, t, outer["er"]), ref["gap_mil"], h)
            # 同一线宽下本公式算出的阻抗应高于板厂目标（阻焊会拉低阻抗）
            self.assertGreater(z, ref["target_ohm"])


class TestCli(unittest.TestCase):
    def test_cli_ok(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rules.json"
            rc = cli.main(["rule", str(ROOT / "examples/555/netlist.json"),
                           "--stackup", "jlc-2l-1.6", "-o", str(out)])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(len(data["rules"]), 7)

    def test_cli_bad_width_returns_1(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "rules.json"
            rc = cli.main(["rule", str(ROOT / "examples/555/netlist.json"),
                           "--stackup", "jlc-2l-1.6", "--widths", '{"VCC": 3.94}', "-o", str(out)])
            self.assertEqual(rc, 1)
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
