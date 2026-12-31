"""W2 附属单测：原理图标注（功能分区名 + 差分阻抗 / 布线优先级 / 禁布区 / 电路提醒）。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from xianling import cli
from xianling.annotate import AnnotateError, build_annotations, diff_impedance, emit_eda_js

ROOT = Path(__file__).resolve().parent.parent
RULES = json.loads((ROOT / "examples/usbhub/rules.json").read_text(encoding="utf-8"))
SPEC = json.loads((ROOT / "examples/usbhub/annotate-spec.json").read_text(encoding="utf-8"))
NETLIST = json.loads((ROOT / "examples/usbhub/netlist.json").read_text(encoding="utf-8"))


class TestDiffImpedance(unittest.TestCase):
    def test_pairs_from_rules(self):
        diff = diff_impedance(RULES)
        self.assertEqual([p["pair"] for p in diff], ["USB1", "USB2", "USB3", "USB4", "USB"])
        for p in diff:
            self.assertEqual((p["width_mil"], p["gap_mil"]), (5.8, 6.0))
            self.assertEqual(p["target_ohm"], 90.0)
            self.assertEqual(p["achieved_ohm"], 89.6)
            self.assertEqual(p["deviation_pct"], -0.4)
            self.assertEqual(p["nets"], sorted([p["pair"] + "_DP", p["pair"] + "_DN"]))

    def test_no_diff_nets(self):
        self.assertEqual(diff_impedance({"rules": [{"net": "VCC", "class": "power"}]}), [])


class TestBuildAnnotations(unittest.TestCase):
    def setUp(self):
        self.ann = build_annotations(RULES, SPEC, netlist=NETLIST["netlist"])

    def test_counts(self):
        a = self.ann
        self.assertEqual(len(a["blocks"]), 11)
        self.assertEqual(len(a["diffImpedance"]), 5)
        self.assertEqual(len(a["routePriority"]), 7)
        self.assertEqual(len(a["keepouts"]), 4)
        self.assertEqual(len(a["circuitNotes"]), 5)
        # 11 个分区标签 + 1 条副行
        self.assertEqual(len(a["labels"]), 12)
        self.assertEqual(a["labels"][0]["text"], "① USB-C 输入 + CC 配置")

    def test_panel_has_all_four_reminders(self):
        lines = [ln["text"] for ln in self.ann["panel"]["lines"]]
        joined = "\n".join(lines)
        self.assertIn("【功能分区】", joined)
        self.assertIn("【差分阻抗】", joined)
        self.assertIn("【布线优先级】", joined)
        self.assertIn("【禁布区提醒】", joined)
        self.assertIn("【电路特殊提醒】", joined)
        self.assertIn("89.6Ω", joined)
        self.assertIn("5.8mil", joined)
        self.assertIn("KEEPOUT-VBUS-01", joined)
        self.assertIn("5.1kΩ", joined)
        # 5 对参数相同的差分对合并为 1 行
        diff_lines = [t for t in lines if "89.6Ω" in t]
        self.assertEqual(len(diff_lines), 1)
        self.assertIn("USB / USB1 / USB2 / USB3 / USB4", diff_lines[0])

    def test_priority_order(self):
        ids = [p["id"] for p in self.ann["routePriority"]]
        self.assertEqual(ids[0], "P0")
        self.assertEqual(ids[-1], "P5")
        diff_phase = next(p for p in self.ann["routePriority"] if "差分对" in p["label"])
        self.assertEqual(diff_phase["nets"][0], "USB4_DP")
        self.assertEqual(diff_phase["nets"][-1], "USB_DN")

    def test_deterministic(self):
        again = build_annotations(RULES, SPEC, netlist=NETLIST["netlist"])
        d1 = json.dumps(self.ann, ensure_ascii=False, sort_keys=True)
        d2 = json.dumps(again, ensure_ascii=False, sort_keys=True)
        self.assertEqual(d1, d2)
        self.assertEqual(self.ann["rulesDigest"], again["rulesDigest"])

    def test_default_priority_when_spec_omits_it(self):
        spec = dict(SPEC)
        spec.pop("route_priority")
        ann = build_annotations(RULES, spec)
        ids = [p["id"] for p in ann["routePriority"]]
        self.assertEqual(ids[0], "P0")
        self.assertIn("P5", ids)
        p5 = next(p for p in ann["routePriority"] if p["id"] == "P5")
        self.assertEqual(p5["nets"], ["GND"])

    def test_no_diff_nets_panel_line(self):
        rules = {"rules": [{"net": "VCC", "class": "power"}]}
        spec = {"blocks": [{"id": "B1", "name": "电源", "refs": ["VCC"], "label": {"x": 1, "y": 1, "text": "① 电源"}}]}
        ann = build_annotations(rules, spec)
        self.assertIn("（rules.json 无差分对）", [ln["text"] for ln in ann["panel"]["lines"]])

    def test_unknown_priority_net_raises(self):
        spec = json.loads(json.dumps(SPEC))
        spec["route_priority"][0]["nets"].append("NOPE")
        with self.assertRaises(AnnotateError):
            build_annotations(RULES, spec)

    def test_unknown_ref_in_netlist_raises(self):
        spec = json.loads(json.dumps(SPEC))
        spec["blocks"][0]["refs"].append("U99")
        with self.assertRaises(AnnotateError):
            build_annotations(RULES, spec, netlist=NETLIST["netlist"])

    def test_empty_blocks_raises(self):
        spec = dict(SPEC)
        spec["blocks"] = []
        with self.assertRaises(AnnotateError):
            build_annotations(RULES, spec)

    def test_frames_one_per_block(self):
        frames = self.ann["frames"]
        self.assertEqual(len(frames), 11)
        self.assertEqual([f["block"] for f in frames], [b["id"] for b in self.ann["blocks"]])
        f0 = frames[0]
        self.assertEqual((f0["x1"], f0["y1"], f0["x2"], f0["y2"]), (18, 500, 214, 790))
        self.assertEqual(f0["color"], "#5B9BD5")
        # 每个方框里都要有对应标题（标签锚点落在框内）
        for f in frames:
            lbs = [lb for lb in self.ann["labels"] if lb["block"] == f["block"]]
            self.assertTrue(lbs, f["block"])
            for lb in lbs:
                self.assertTrue(f["x1"] <= lb["x"] <= f["x2"] and f["y1"] <= lb["y"] <= f["y2"])
        # 方框两两不重叠（整齐的前提）
        for i in range(len(frames)):
            for j in range(i + 1, len(frames)):
                a, b = frames[i], frames[j]
                overlap = a["x1"] < b["x2"] and b["x1"] < a["x2"] and a["y1"] < b["y2"] and b["y1"] < a["y2"]
                self.assertFalse(overlap, f"{a['block']} 与 {b['block']} 方框重叠")

    def test_bad_frame_raises(self):
        spec = json.loads(json.dumps(SPEC))
        spec["blocks"][0]["frame"] = {"x1": 100, "y1": 100, "x2": 50, "y2": 200}
        with self.assertRaises(AnnotateError):
            build_annotations(RULES, spec)
        spec = json.loads(json.dumps(SPEC))
        spec["blocks"][0]["label"]["x"] = 999
        with self.assertRaises(AnnotateError):
            build_annotations(RULES, spec)
        spec = json.loads(json.dumps(SPEC))
        spec["blocks"][0]["frame"].pop("y2")
        with self.assertRaises(AnnotateError):
            build_annotations(RULES, spec)


class TestEmitJs(unittest.TestCase):
    def setUp(self):
        self.ann = build_annotations(RULES, SPEC, netlist=NETLIST["netlist"])
        self.js = emit_eda_js(self.ann)

    def test_js_contains_all_texts(self):
        for lb in self.ann["labels"]:
            self.assertIn(json.dumps(lb["text"], ensure_ascii=False), self.js)
        for ln in self.ann["panel"]["lines"]:
            self.assertIn(json.dumps(ln["text"], ensure_ascii=False), self.js)

    def test_js_clears_then_creates(self):
        self.assertIn("sch_PrimitiveRectangle.create", self.js)
        self.assertIn("sch_PrimitiveText.create", self.js)
        self.assertIn("sch_PrimitiveText.delete", self.js)
        self.assertIn("sch_PrimitiveRectangle.delete", self.js)
        self.assertLess(self.js.index("sch_PrimitiveText.delete"), self.js.index("sch_PrimitiveText.create"))

    def test_js_draws_frames(self):
        self.assertIn("for (const f of A.frames)", self.js)
        for f in self.ann["frames"]:
            self.assertIn(f'"x1": {f["x1"]}', self.js)
            self.assertIn(f'"y2": {f["y2"]}', self.js)
        # 方框先于标题文字创建
        self.assertLess(self.js.index("A.frames"), self.js.index("for (const b of A.labels)"))

    def test_no_clear_flag(self):
        js = emit_eda_js(self.ann, clear=False)
        self.assertIn('"clear": false', js)
        self.assertIn('"clear": true', self.js)


class TestCli(unittest.TestCase):
    def test_cli_annotate(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "annotations.json"
            js = Path(td) / "annotate_sch.js"
            rc = cli.main([
                "annotate",
                str(ROOT / "examples/usbhub/rules.json"),
                "--spec", str(ROOT / "examples/usbhub/annotate-spec.json"),
                "--netlist", str(ROOT / "examples/usbhub/netlist.json"),
                "-o", str(out), "--emit-js", str(js),
            ])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["schemaVersion"], "annotations/0.1")
            self.assertIn("KEEPOUT-VBUS-01", js.read_text(encoding="utf-8"))

    def test_cli_bad_spec_returns_1(self):
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text("{}", encoding="utf-8")
            rc = cli.main([
                "annotate", str(ROOT / "examples/usbhub/rules.json"),
                "--spec", str(bad), "-o", str(Path(td) / "a.json"),
            ])
            self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
