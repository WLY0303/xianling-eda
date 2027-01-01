"""W4 单测：规则合规校验（check/0.1）——四态、缺数据 UNKNOWN、每条规则正反例、CLI 退出码。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from xianling import cli
from xianling.check import (
    CHECK_VERSION,
    CheckError,
    extract,
    load_check_rules,
    report_text,
    run_checks,
)
from xianling.plan import digest

ROOT = Path(__file__).resolve().parent.parent

try:
    import jsonschema  # type: ignore
except Exception:  # pragma: no cover
    jsonschema = None


# ---------------------------------------------------------------- 夹具

def _rule(net, cls, width=6.0, spacing=6.0, drill=12.0, dia=24.0, current_a=None,
          rule_ids=("TEST-RULE",), differential=None, no_via=False):
    r = {"net": net, "class": cls, "width_mil": width, "spacing_mil": spacing,
         "rule_ids": list(rule_ids), "reason": f"{net} 测试规则"}
    if not no_via:
        r["via"] = {"drill_mil": drill, "diameter_mil": dia}
    if current_a is not None:
        r["current_a"] = current_a
    if differential:
        r["differential"] = differential
    return r


def _rules(entries, layers=2, min_spacing=6.0, stackup=None):
    doc = {"schemaVersion": "rules/0.1",
           "process": {"name": "test", "layers": layers, "copper_oz": 1.0, "min_width_mil": 3.5,
                       "min_spacing_mil": min_spacing, "min_drill_mil": 12.0},
           "rules": entries}
    if stackup is not None:
        doc["stackup"] = stackup
    return doc


def _pad(num, net, x=None, y=None, w=10.0, h=10.0, shape="RECT", through=False):
    p = {"padNumber": str(num), "net": net, "w": w, "h": h, "shape": shape, "through": through}
    if x is not None:
        p["x"] = x
    if y is not None:
        p["y"] = y
    return p


def _comp(des, pads, name="", footprint="", x=None, y=None, bbox=None):
    c = {"designator": des, "name": name, "footprint": footprint, "value": "",
         "x": x, "y": y, "pads": pads}
    if bbox is not None:
        c["bbox"] = list(bbox)
    return c


def _board(comps, lines=(), vias=()):
    return {"source": {"projectFile": "t.eprj3"},
            "board": {"project": {"name": "t"}, "components": list(comps),
                      "lines": list(lines), "vias": list(vias), "outlines": [], "nets": {}}}


def _line(lid, net, x1, y1, x2, y2, width=10.0, layer=1):
    return {"id": lid, "net": net, "layer": layer, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "width": width}


def _via(vid, net, x, y, hole=12.0, dia=24.0):
    return {"id": vid, "net": net, "x": x, "y": y, "hole": hole, "diameter": dia}


def clean_rules(extra=()):
    return _rules([
        _rule("GND", "ground", 10.0, 6.0, rule_ids=("CLASS-GND-POUR",)),
        _rule("+5V", "power", 12.0, 6.0, drill=16.0, dia=28.0, current_a=1.0, rule_ids=("CLASS-PWR-MIN",)),
        _rule("SIG", "signal", 6.0, 6.0, rule_ids=("CLASS-SIG-W",)),
    ] + list(extra))


def clean_board():
    comps = [
        _comp("U1", [_pad(1, "+5V", 100, 100), _pad(2, "GND", 160, 100), _pad(3, "SIG", 220, 100)],
              "IC", "SOP-8"),
        _comp("C1", [_pad(1, "+5V", 100, 180), _pad(2, "GND", 160, 180)], "100nF", "0603"),
        _comp("R1", [_pad(1, "SIG", 300, 100)], "1kΩ", "0603"),
    ]
    lines = [
        _line("L1", "+5V", 100, 100, 100, 180, 12.0),
        _line("L2", "GND", 160, 100, 160, 180, 10.0),
        _line("L3", "SIG", 220, 100, 300, 100, 6.0),
    ]
    return _board(comps, lines)


def items_of(rep, rule_id, status=None):
    return [it for it in rep["items"] if it["rule_id"] == rule_id and (status is None or it["status"] == status)]


def statuses(rep, rule_id):
    return sorted({it["status"] for it in items_of(rep, rule_id)})


# ---------------------------------------------------------------- 规则表

class TestRuleTable(unittest.TestCase):
    def test_default_table_loaded_and_every_rule_has_source(self):
        cr = load_check_rules()
        self.assertEqual(cr["schemaVersion"], "check-rules/0.1")
        rules = cr["rules"]
        for rid in ("DATA-GEOM-01", "DRC-NATIVE-01", "WIDTH-CURRENT-01", "WIDTH-RULE-01", "SPACING-01",
                    "ANGLE-01", "DANGLING-01", "OVERLAP-01", "DIFF-IMP-01", "KEEPOUT-XTAL-01",
                    "KEEPOUT-IND-01", "PLACE-DECAP-01"):
            self.assertIn(rid, rules)
            self.assertTrue(rules[rid].get("source"), rid)
            self.assertTrue(rules[rid].get("reason"), rid)

    def test_rule_without_source_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cr.json"
            p.write_text(json.dumps({"schemaVersion": "check-rules/0.1",
                                     "rules": {"X-01": {"severity": "FAIL", "reason": "缺出处"}}}), encoding="utf-8")
            with self.assertRaises(CheckError) as cm:
                load_check_rules(p)
            self.assertIn("source", str(cm.exception))

    def test_missing_file_and_bad_json(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(CheckError):
                load_check_rules(Path(td) / "nope.json")
            bad = Path(td) / "bad.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(CheckError):
                load_check_rules(bad)


# ---------------------------------------------------------------- 归一化

class TestExtract(unittest.TestCase):
    def test_lines_vias_pads_normalized(self):
        b = clean_board()
        b["board"]["lines"].append({"id": "old", "net": "SIG", "layer": 1, "x1": 0, "y1": 0, "x2": 1, "y2": 1, "w": 8.0})
        b["board"]["components"][2]["pads"].append(_pad(2, None))
        g = extract(b)
        self.assertEqual(len(g["lines"]), 4)
        self.assertEqual(g["lines"][-1]["w"], 8.0)
        self.assertEqual(g["pads_total"], 7)
        self.assertEqual(g["pads_geom"], 6)
        c1 = g["comp_by_des"]["C1"]
        self.assertEqual(c1["_bbox_source"], "pads")
        # C1 焊盘 (100,180)(160,180) 10x10 → bbox 约 [95,175,165,185]
        self.assertEqual(c1["bbox"], [95.0, 175.0, 165.0, 185.0])

    def test_lines_without_coords_skipped(self):
        b = clean_board()
        b["board"]["lines"].append({"id": "bad", "net": "SIG", "layer": 1})
        g = extract(b)
        self.assertEqual(len(g["lines"]), 3)

    def test_pt_in_pad_shapes(self):
        from xianling.check import pt_in_pad
        rect = {"x": 0, "y": 0, "w": 20, "h": 10, "shape": "RECT"}
        ell = {"x": 0, "y": 0, "w": 20, "h": 10, "shape": "ELLIPSE"}
        self.assertTrue(pt_in_pad(rect, 9.5, 4.5))
        self.assertFalse(pt_in_pad(rect, 10.8, 0))
        self.assertFalse(pt_in_pad(ell, 9.5, 4.5))   # 椭圆角外
        self.assertTrue(pt_in_pad(ell, 0, 4.9))


# ---------------------------------------------------------------- 干净板 & 四态

class TestFourStates(unittest.TestCase):
    def test_clean_board_all_pass(self):
        rep = run_checks(clean_board(), rules=clean_rules(), drc=[])
        self.assertEqual(rep["overall"], "PASS", report_text(rep, "PASS"))
        self.assertEqual(rep["counts"]["FAIL"], 0)
        self.assertEqual(rep["counts"]["UNKNOWN"], 0)
        self.assertEqual(rep["counts"]["WARN"], 0)
        self.assertEqual(rep["nativeDrc"], {"provided": True, "violations": 0})
        self.assertEqual(rep["checkVersion"], CHECK_VERSION)
        self.assertEqual(rep["snapshot"]["padsWithGeometry"], 6)
        for rid in ("DATA-GEOM-01", "DRC-NATIVE-01", "WIDTH-CURRENT-01", "WIDTH-RULE-01", "SPACING-01",
                    "ANGLE-01", "DANGLING-01", "OVERLAP-01", "PLACE-DECAP-01"):
            self.assertEqual(statuses(rep, rid), ["PASS"], rid)

    def test_no_drc_is_unknown_not_pass(self):
        rep = run_checks(clean_board(), rules=clean_rules(), drc=None)
        self.assertEqual(rep["overall"], "UNKNOWN")
        self.assertEqual(statuses(rep, "DRC-NATIVE-01"), ["UNKNOWN"])
        self.assertFalse(rep["nativeDrc"]["provided"])
        self.assertIn("未提供原生 DRC", items_of(rep, "DRC-NATIVE-01")[0]["message"])

    def test_native_drc_violations_fail(self):
        drc = [{"list": [{"list": [{"ruleName": "Trace Spacing", "explanation": {"str": "间距不足"},
                                     "obj1": {"typeName": "Track", "suffix": "1"},
                                     "obj2": {"typeName": "Track", "suffix": "2"}}]}]}]
        rep = run_checks(clean_board(), rules=clean_rules(), drc=drc)
        self.assertEqual(rep["overall"], "FAIL")
        self.assertEqual(statuses(rep, "DRC-NATIVE-01"), ["FAIL"])
        it = items_of(rep, "DRC-NATIVE-01")[0]
        self.assertIn("Trace Spacing", it["message"])
        self.assertIn("间距不足", it["message"])
        self.assertEqual(rep["nativeDrc"]["violations"], 1)

    def test_drc_dict_forms(self):
        b = clean_board()
        rep = run_checks(b, rules=clean_rules(), drc={"violations": 2, "details": [{"ruleName": "A"}, {"ruleName": "B"}]})
        self.assertEqual(rep["nativeDrc"]["violations"], 2)
        self.assertEqual(len(items_of(rep, "DRC-NATIVE-01", "FAIL")), 2)
        rep2 = run_checks(b, rules=clean_rules(), drc={"groups": []})
        self.assertEqual(rep2["nativeDrc"]["violations"], 0)

    def test_fail_dominates_unknown_warn(self):
        b = clean_board()
        b["board"]["lines"][0]["width"] = 6.0          # WIDTH FAIL
        rep = run_checks(b, rules=clean_rules(), drc=None)  # 同时有 UNKNOWN
        self.assertEqual(rep["overall"], "FAIL")
        self.assertGreater(rep["counts"]["FAIL"], 0)
        self.assertGreater(rep["counts"]["UNKNOWN"], 0)

    def test_unknown_dominates_warn(self):
        b = clean_board()
        b["board"]["lines"][0]["width"] = 6.0
        rules = clean_rules()
        for r in rules["rules"]:
            if r["net"] == "+5V":
                r["width_mil"] = 12.0
                r["current_a"] = 1.0
        # 制造一个 WARN（直角）但不制造 FAIL/UNKNOWN：改 SIG 走 90° 折
        b["board"]["lines"][0]["width"] = 12.0
        b["board"]["lines"][2] = _line("L3", "SIG", 220, 100, 250, 100, 6.0)
        b["board"]["lines"].append(_line("L4", "SIG", 250, 100, 250, 140, 6.0))
        rep = run_checks(b, rules=rules, drc=[])
        self.assertEqual(statuses(rep, "ANGLE-01"), ["WARN"])
        # 新增 L4 终点悬空 → 会有 DANGLING FAIL；接到 R1 焊盘下方避免悬空：改为终点在焊盘上
        b["board"]["components"][2]["pads"].append(_pad(2, "SIG", 250, 140))
        rep = run_checks(b, rules=rules, drc=[])
        self.assertEqual(rep["overall"], "WARN")
        self.assertEqual(rep["counts"]["FAIL"], 0)
        self.assertEqual(rep["counts"]["UNKNOWN"], 0)
        self.assertGreater(rep["counts"]["WARN"], 0)


# ---------------------------------------------------------------- 数据完整度

class TestData(unittest.TestCase):
    def test_missing_pad_geometry_reports_unknown(self):
        b = clean_board()
        for c in b["board"]["components"]:
            for p in c["pads"]:
                p.pop("x", None)
                p.pop("y", None)
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(rep["overall"], "UNKNOWN")
        self.assertEqual(statuses(rep, "DATA-GEOM-01"), ["UNKNOWN"])
        self.assertEqual(rep["snapshot"]["padsWithGeometry"], 0)
        # 依赖焊盘几何的判定都报 UNKNOWN
        self.assertIn("UNKNOWN", statuses(rep, "SPACING-01"))
        self.assertEqual(statuses(rep, "DANGLING-01"), ["UNKNOWN"])

    def test_empty_board_unknown(self):
        rep = run_checks(_board([]), rules=clean_rules(), drc=[])
        self.assertEqual(rep["overall"], "UNKNOWN")
        self.assertEqual(statuses(rep, "DATA-GEOM-01"), ["UNKNOWN"])


# ---------------------------------------------------------------- 线宽

class TestWidth(unittest.TestCase):
    def test_power_too_thin_fails_current_and_rule(self):
        b = clean_board()
        b["board"]["lines"][0]["width"] = 6.0
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(rep["overall"], "FAIL")
        for rid in ("WIDTH-CURRENT-01", "WIDTH-RULE-01"):
            its = items_of(rep, rid, "FAIL")
            self.assertEqual(len(its), 1, rid)
            self.assertIn("+5V", its[0]["message"])
            self.assertEqual(its[0]["required_mil"], 12.0)
            self.assertEqual(its[0]["actual_mil"], 6.0)
            self.assertIn("12mil", its[0]["fix"])

    def test_signal_too_thin_fails_rule_only(self):
        b = clean_board()
        b["board"]["lines"][2]["width"] = 4.0
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "WIDTH-CURRENT-01"), ["PASS"])
        self.assertEqual(statuses(rep, "WIDTH-RULE-01"), ["FAIL"])
        it = items_of(rep, "WIDTH-RULE-01", "FAIL")[0]
        self.assertIn("SIG", it["message"])
        self.assertIn("CLASS-SIG-W", it["fix"])

    def test_power_without_current_is_unknown(self):
        rules = clean_rules()
        for r in rules["rules"]:
            if r["net"] == "+5V":
                r.pop("current_a", None)
        rep = run_checks(clean_board(), rules=rules, drc=[])
        self.assertIn("UNKNOWN", statuses(rep, "WIDTH-CURRENT-01"))
        it = items_of(rep, "WIDTH-CURRENT-01", "UNKNOWN")[0]
        self.assertIn("current_a", it["message"])
        self.assertIn("--currents", it["fix"])

    def test_no_rules_all_unknown(self):
        rep = run_checks(clean_board(), rules=None, drc=[])
        self.assertEqual(rep["overall"], "UNKNOWN")
        self.assertEqual(statuses(rep, "WIDTH-CURRENT-01"), ["UNKNOWN"])
        self.assertEqual(statuses(rep, "WIDTH-RULE-01"), ["UNKNOWN"])
        self.assertEqual(statuses(rep, "SPACING-01"), ["UNKNOWN"])

    def test_net_not_in_rules_ignored_for_width(self):
        b = clean_board()
        b["board"]["lines"].append(_line("L9", "ENIG", 200, 200, 260, 200, 4.0))  # 不在规则表
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "WIDTH-RULE-01"), ["PASS"])


# ---------------------------------------------------------------- 间距

class TestSpacing(unittest.TestCase):
    def test_line_line_too_close(self):
        b = clean_board()
        b["board"]["lines"].append(_line("LX", "SIG", 110, 120, 110, 160, 6.0))  # 距 +5V(x=100,w=12) 边到边 4mil
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = [it for it in items_of(rep, "SPACING-01", "FAIL") if it.get("kind") == "line-line"]
        self.assertTrue(its)
        self.assertIn("+5V", its[0]["message"])
        self.assertIn("SIG", its[0]["message"])
        self.assertAlmostEqual(its[0]["required_mil"], 6.0)
        self.assertLess(its[0]["actual_mil"], 6.0)

    def test_line_via_too_close(self):
        b = clean_board()
        b["board"]["vias"].append(_via("V1", "SIG", 108, 140))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = [it for it in items_of(rep, "SPACING-01", "FAIL") if it.get("kind") == "line-via"]
        self.assertTrue(its)
        self.assertIn("line:L1", its[0]["objects"][0])

    def test_via_via_too_close(self):
        b = clean_board()
        b["board"]["vias"] += [_via("V1", "+5V", 120, 220), _via("V2", "SIG", 130, 220)]
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = [it for it in items_of(rep, "SPACING-01", "FAIL") if it.get("kind") == "via-via"]
        self.assertTrue(its)

    def test_line_pad_too_close(self):
        b = clean_board()
        b["board"]["lines"].append(_line("LY", "SIG", 110, 170, 110, 195, 6.0))  # 距 C1.1(+5V) 焊盘
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = [it for it in items_of(rep, "SPACING-01", "FAIL") if it.get("kind") == "line-pad"]
        self.assertTrue(its)
        self.assertIn("C1.1", its[0]["objects"][0])

    def test_spacing_uses_max_of_both_nets(self):
        rules = clean_rules()
        for r in rules["rules"]:
            if r["net"] == "SIG":
                r["spacing_mil"] = 20.0
        b = clean_board()
        # SIG 走线与 GND 线：边到边 12mil < SIG 的 20mil（即使 process 只要求 6）
        b["board"]["lines"].append(_line("LZ", "SIG", 172, 120, 172, 160, 6.0))
        rep = run_checks(b, rules=rules, drc=[])
        its = [it for it in items_of(rep, "SPACING-01", "FAIL") if it.get("kind") == "line-line"]
        self.assertTrue(its)
        self.assertEqual(its[0]["required_mil"], 20.0)


# ---------------------------------------------------------------- 角度 / 悬空 / 重叠

class TestAngleDanglingOverlap(unittest.TestCase):
    def test_right_angle_warn(self):
        b = clean_board()
        b["board"]["lines"][2] = _line("L3", "SIG", 220, 100, 250, 100, 6.0)
        b["board"]["lines"].append(_line("L4", "SIG", 250, 100, 250, 140, 6.0))
        b["board"]["components"][2]["pads"].append(_pad(2, "SIG", 250, 140))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "ANGLE-01"), ["WARN"])
        it = items_of(rep, "ANGLE-01", "WARN")[0]
        self.assertAlmostEqual(it["angle_deg"], 90.0, places=1)
        self.assertIn("45°", it["fix"])

    def test_45_degree_bend_passes(self):
        b = clean_board()
        b["board"]["lines"][2] = _line("L3", "SIG", 220, 100, 250, 100, 6.0)
        b["board"]["lines"].append(_line("L4", "SIG", 250, 100, 270, 120, 6.0))
        b["board"]["components"][2]["pads"].append(_pad(2, "SIG", 270, 120))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "ANGLE-01"), ["PASS"])

    def test_back_fold_fails(self):
        b = clean_board()
        b["board"]["lines"].append(_line("L4", "SIG", 300, 100, 280, 100, 6.0))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "ANGLE-01", "FAIL")
        self.assertTrue(its)
        self.assertIn("锐角回折", its[0]["message"])
        self.assertAlmostEqual(its[0]["angle_deg"], 0.0, places=1)

    def test_dangling_endpoint_fails(self):
        b = clean_board()
        b["board"]["lines"].append(_line("L5", "SIG", 300, 100, 350, 100, 6.0))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "DANGLING-01", "FAIL")
        self.assertEqual(len(its), 1)
        self.assertIn("悬空", its[0]["message"])
        self.assertEqual(its[0]["point"], [350.0, 100.0])
        self.assertIn("焊盘", its[0]["fix"])

    def test_endpoint_on_via_or_line_ok(self):
        b = clean_board()
        b["board"]["lines"].append(_line("L5", "SIG", 300, 100, 340, 100, 6.0))
        b["board"]["vias"].append(_via("V1", "SIG", 340, 100))
        b["board"]["lines"].append(_line("L6", "SIG", 340, 100, 340, 140, 6.0))
        b["board"]["components"][2]["pads"].append(_pad(2, "SIG", 340, 140))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "DANGLING-01"), ["PASS"])

    def test_overlap_fails(self):
        b = clean_board()
        b["board"]["components"][2]["pads"].append(_pad(2, "SIG", 320, 100))
        b["board"]["lines"].append(_line("L4", "SIG", 220, 100, 320, 100, 6.0))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "OVERLAP-01", "FAIL")
        self.assertTrue(its)
        self.assertIn("共线重叠", its[0]["message"])
        self.assertGreater(it_overlap(its), 0)

    def test_zero_length_fails(self):
        b = clean_board()
        b["board"]["lines"].append(_line("L0", "SIG", 300, 100, 300, 100, 6.0))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "OVERLAP-01", "FAIL")
        self.assertTrue(any("零长" in it["message"] for it in its))


def it_overlap(its):
    return its[0].get("overlap_mil", 0)


# ---------------------------------------------------------------- 差分

def _diff_rules(stackup=True):
    pair = {"pair": "USB", "width_mil": 5.8, "gap_mil": 6.0, "target_ohm": 90.0, "achieved_ohm": 89.6, "layer": 1}
    entries = [
        _rule("GND", "ground", 10.0, 6.0),
        _rule("USB_DP", "diff", 5.8, 3.5, rule_ids=("DIFF-W",), differential=dict(pair, role="p")),
        _rule("USB_DN", "diff", 5.8, 3.5, rule_ids=("DIFF-W",), differential=dict(pair, role="n")),
    ]
    return _rules(entries, stackup={"name": "jlc-2l", "layers": 2, "params": {"er": 4.5, "h": 1.6}} if stackup else None)


def diff_board():
    comps = [
        _comp("U1", [_pad(1, "USB_DP", 100, 300, 6, 6), _pad(2, "USB_DN", 100, 316, 6, 6),
                     _pad(3, "USB_DP", 200, 300, 6, 6), _pad(4, "USB_DN", 200, 316, 6, 6)], "USB ESD", "SOT-23-6"),
    ]
    lines = [
        _line("P1", "USB_DP", 100, 300, 200, 300, 5.8),
        _line("N1", "USB_DN", 100, 316, 200, 316, 5.8),
    ]
    return _board(comps, lines)


class TestDiff(unittest.TestCase):
    def test_good_pair_pass(self):
        rep = run_checks(diff_board(), rules=_diff_rules(), drc=[])
        st = statuses(rep, "DIFF-IMP-01")
        self.assertEqual(st, ["PASS"], report_text(rep, "PASS"))
        msgs = " ".join(it["message"] for it in items_of(rep, "DIFF-IMP-01"))
        self.assertIn("89.6Ω", msgs)
        self.assertIn("目标 90.0Ω", msgs)

    def test_width_mismatch_fails(self):
        b = diff_board()
        b["board"]["lines"][0]["width"] = 6.5
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = [it for it in items_of(rep, "DIFF-IMP-01", "FAIL") if "线宽不符" in it["message"]]
        self.assertTrue(its)
        self.assertIn("5.8", its[0]["message"])

    def test_not_same_layer_fails(self):
        b = diff_board()
        b["board"]["lines"][1]["layer"] = 2
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = [it for it in items_of(rep, "DIFF-IMP-01", "FAIL") if "未同层" in it["message"]]
        self.assertTrue(its)

    def test_gap_too_small_fails(self):
        b = diff_board()
        for p in b["board"]["components"][0]["pads"]:
            if p["padNumber"] in ("2", "4"):
                p["y"] = 310
        b["board"]["lines"][1]["y1"] = 310
        b["board"]["lines"][1]["y2"] = 310
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = [it for it in items_of(rep, "DIFF-IMP-01", "FAIL") if "线距过小" in it["message"]]
        self.assertTrue(its)
        self.assertLess(its[0]["actual_mil"], 6.0)

    def test_too_far_not_tight_warn(self):
        b = diff_board()
        b["board"]["lines"][1] = _line("N1", "USB_DN", 100, 340, 200, 340, 5.8)
        for p in b["board"]["components"][0]["pads"]:
            if p["padNumber"] in ("2", "4"):
                p["y"] = 340
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = [it for it in items_of(rep, "DIFF-IMP-01", "WARN") if "未紧耦合" in it["message"]]
        self.assertTrue(its)

    def test_length_mismatch_fails_with_fix(self):
        b = diff_board()
        b["board"]["components"][0]["pads"].append(_pad(5, "USB_DN", 230, 316, 6, 6))
        b["board"]["lines"].append(_line("N2", "USB_DN", 200, 316, 230, 316, 5.8))
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = [it for it in items_of(rep, "DIFF-IMP-01", "FAIL") if "等长超差" in it["message"]]
        self.assertTrue(its)
        self.assertAlmostEqual(its[0]["delta_mil"], 30.0, places=2)
        self.assertIn("蛇形", its[0]["fix"])

    def test_unpaired_fails(self):
        b = diff_board()
        b["board"]["lines"].pop()
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = [it for it in items_of(rep, "DIFF-IMP-01", "FAIL") if "未成对" in it["message"]]
        self.assertTrue(its)
        self.assertIn("USB_DN", its[0]["message"])

    def test_missing_stackup_unknown(self):
        rep = run_checks(diff_board(), rules=_diff_rules(stackup=False), drc=[])
        self.assertIn("UNKNOWN", statuses(rep, "DIFF-IMP-01"))
        self.assertIn("stackup", " ".join(it["message"] for it in items_of(rep, "DIFF-IMP-01", "UNKNOWN")))

    def test_no_diff_lines_unknown(self):
        b = _board([_comp("U1", [_pad(1, "USB_DP", 100, 300, 6, 6), _pad(2, "USB_DN", 100, 316, 6, 6)])])
        rep = run_checks(b, rules=_diff_rules(), drc=[])
        its = items_of(rep, "DIFF-IMP-01", "UNKNOWN")
        self.assertTrue(any("没有走线" in it["message"] for it in its))


# ---------------------------------------------------------------- 禁布区 / 去耦

class TestKeepouts(unittest.TestCase):
    def _xtal_board(self, extra_lines=()):
        comps = [
            _comp("X1", [_pad(1, "OSC_IN", 410, 420), _pad(2, "GND", 410, 428),
                         _pad(3, "OSC_OUT", 430, 420), _pad(4, "GND", 430, 428)],
                  "12MHz 晶振", "HC-49S", bbox=(400, 400, 440, 440)),
            _comp("U1", [_pad(1, "OSC_IN", 500, 420), _pad(2, "OSC_OUT", 500, 440)], "IC", "SOP-8"),
        ]
        lines = list(extra_lines)
        return _board(comps, lines)

    def test_xtal_other_net_crossing_fails(self):
        b = self._xtal_board([
            _line("O1", "OSC_IN", 400, 420, 500, 420, 6.0),
            _line("O2", "OSC_OUT", 430, 420, 500, 440, 6.0),
            _line("S1", "SIG", 380, 410, 520, 410, 6.0),
        ])
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "KEEPOUT-XTAL-01", "FAIL")
        self.assertEqual(len(its), 1)
        self.assertIn("SIG", its[0]["message"])
        self.assertIn("X1", its[0]["message"])
        self.assertEqual(its[0]["keepout"]["refs"], ["X1"])

    def test_xtal_own_net_and_gnd_allowed(self):
        b = self._xtal_board([
            _line("O1", "OSC_IN", 400, 420, 500, 420, 6.0),
            _line("O2", "OSC_OUT", 430, 420, 500, 440, 6.0),
            _line("G1", "GND", 380, 410, 520, 410, 10.0),
        ])
        b["board"]["components"].append(_comp("C9", [_pad(1, "GND", 380, 410), _pad(2, "GND", 520, 410)]))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "KEEPOUT-XTAL-01"), ["PASS"])

    def test_xtal_via_other_net_fails(self):
        b = self._xtal_board()
        b["board"]["vias"].append(_via("V1", "SIG", 420, 420))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "KEEPOUT-XTAL-01", "FAIL")
        self.assertTrue(its)
        self.assertIn("过孔", its[0]["message"])

    def test_inductor_any_copper_fails_even_own_net(self):
        comps = [
            _comp("L1", [_pad(1, "+5V", 410, 520), _pad(2, "SIG", 430, 520)], "功率电感 4.7uH", "IND-SMD",
                  bbox=(400, 500, 440, 540)),
            _comp("U1", [_pad(1, "+5V", 500, 520), _pad(2, "SIG", 500, 540)], "IC", "SOP-8"),
        ]
        b = _board(comps, [_line("P1", "+5V", 410, 520, 480, 520, 12.0),
                           _line("P2", "+5V", 430, 520, 500, 520, 12.0)])
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "KEEPOUT-IND-01", "FAIL")
        self.assertTrue(its)
        self.assertIn("L1", its[0]["message"])
        self.assertIn("去铜", its[0]["fix"])

    def test_inductor_clear_pass(self):
        comps = [
            _comp("L1", [_pad(1, "+5V", 410, 520)], "功率电感", "IND-SMD", bbox=(400, 500, 440, 540)),
            _comp("U1", [_pad(1, "+5V", 500, 520)], "IC", "SOP-8"),
        ]
        b = _board(comps, [_line("P1", "+5V", 450, 520, 500, 520, 12.0)])
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(statuses(rep, "KEEPOUT-IND-01"), ["PASS"])

    def test_led_not_treated_as_inductor(self):
        # LED1 位号以 L 开头但不是电感：不得触发 KEEPOUT-IND-01（W4 真实 555 板实测误报）
        comps = [
            _comp("LED1", [_pad(1, "+5V", 410, 520), _pad(2, "SIG", 430, 520)], "贴片LED", "LED0603",
                  bbox=(400, 500, 440, 540)),
            _comp("U1", [_pad(1, "+5V", 500, 520), _pad(2, "SIG", 500, 540)], "IC", "SOP-8"),
        ]
        b = _board(comps, [_line("P1", "+5V", 410, 520, 500, 520, 12.0),
                           _line("P2", "SIG", 430, 520, 500, 540, 10.0)])
        rep = run_checks(b, rules=clean_rules(), drc=[])
        self.assertEqual(items_of(rep, "KEEPOUT-IND-01", "FAIL"), [])
        self.assertEqual(items_of(rep, "KEEPOUT-IND-01", "WARN"), [])

    def test_decap_far_warn(self):
        b = clean_board()
        c1 = b["board"]["components"][1]
        c1["x"], c1["y"] = 300, 180
        for p in c1["pads"]:
            p["x"] += 200
            p["y"] += 0
        # 走线也相应延长，只观察去耦距离
        b["board"]["lines"][0]["x2"] = 300
        b["board"]["lines"][1]["x2"] = 360
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "PLACE-DECAP-01", "WARN")
        self.assertTrue(its)
        self.assertIn("C1", its[0]["message"])
        self.assertIn("U1.1", its[0]["message"])
        self.assertGreater(its[0]["distance_mil"], 150.0)

    def test_decap_without_ic_unknown(self):
        comps = [_comp("C1", [_pad(1, "+5V", 100, 180), _pad(2, "GND", 160, 180)], "100nF", "0603")]
        b = _board(comps, [_line("L1", "+5V", 100, 100, 100, 180, 12.0)])
        b["board"]["components"].append(_comp("R1", [_pad(1, "+5V", 100, 100)], "1k", "0603"))
        rep = run_checks(b, rules=clean_rules(), drc=[])
        its = items_of(rep, "PLACE-DECAP-01", "UNKNOWN")
        self.assertTrue(its)
        self.assertIn("未找到", its[0]["message"])


# ---------------------------------------------------------------- 文本 & CLI & schema

class TestReportAndCli(unittest.TestCase):
    def test_report_text_severity_filter(self):
        b = clean_board()
        b["board"]["lines"][0]["width"] = 6.0
        rep = run_checks(b, rules=clean_rules(), drc=[])
        txt_all = report_text(rep, "PASS")
        self.assertIn("check: overall FAIL", txt_all)
        self.assertIn("WIDTH-CURRENT-01", txt_all)
        self.assertIn("fix:", txt_all)
        txt_fail = report_text(rep, "FAIL")
        self.assertIn("WIDTH-CURRENT-01", txt_fail)
        self.assertNotIn("[PASS]", txt_fail)

    def _run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def test_cli_exit_codes_pass_warn_fail_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            rules_p, drc_p = t / "rules.json", t / "drc.json"
            rules_p.write_text(json.dumps(clean_rules()), encoding="utf-8")
            drc_p.write_text(json.dumps([]), encoding="utf-8")

            def write(b, name):
                p = t / name
                p.write_text(json.dumps(b), encoding="utf-8")
                return str(p)

            # PASS → 0
            rc, out, _ = self._run_cli(["check", write(clean_board(), "ok.json"), "--rules", str(rules_p), "--drc", str(drc_p)])
            self.assertEqual(rc, 0)
            self.assertIn("overall PASS", out)
            # FAIL → 1
            bf = clean_board()
            bf["board"]["lines"][0]["width"] = 6.0
            rc, out, _ = self._run_cli(["check", write(bf, "fail.json"), "--rules", str(rules_p), "--drc", str(drc_p)])
            self.assertEqual(rc, 1)
            self.assertIn("overall FAIL", out)
            # UNKNOWN（无 DRC）→ 3
            rc, out, _ = self._run_cli(["check", write(clean_board(), "u.json"), "--rules", str(rules_p)])
            self.assertEqual(rc, 3)
            self.assertIn("overall UNKNOWN", out)
            # WARN（直角）→ 0
            bw = clean_board()
            bw["board"]["lines"][2] = _line("L3", "SIG", 220, 100, 250, 100, 6.0)
            bw["board"]["lines"].append(_line("L4", "SIG", 250, 100, 250, 140, 6.0))
            bw["board"]["components"][2]["pads"].append(_pad(2, "SIG", 250, 140))
            rc, out, _ = self._run_cli(["check", write(bw, "w.json"), "--rules", str(rules_p), "--drc", str(drc_p)])
            self.assertEqual(rc, 0)
            self.assertIn("overall WARN", out)

    def test_cli_out_and_json(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            rules_p, drc_p = t / "rules.json", t / "drc.json"
            rules_p.write_text(json.dumps(clean_rules()), encoding="utf-8")
            drc_p.write_text(json.dumps([]), encoding="utf-8")
            board_p = t / "b.json"
            board_p.write_text(json.dumps(clean_board()), encoding="utf-8")
            outp = t / "check.json"
            rc, out, _ = self._run_cli(["check", str(board_p), "--rules", str(rules_p), "--drc", str(drc_p),
                                        "--json", "--min-severity", "PASS", "-o", str(outp)])
            self.assertEqual(rc, 0)
            rep = json.loads(outp.read_text(encoding="utf-8"))
            self.assertEqual(rep["overall"], "PASS")
            self.assertTrue(out.lstrip().startswith("{"))
            if jsonschema is not None:
                schema = json.loads((ROOT / "schemas/check.schema.json").read_text(encoding="utf-8"))
                jsonschema.validate(rep, schema)

    def test_cli_missing_file_exit2(self):
        rc, out, err = self._run_cli(["check", "no_such_board.json"])
        self.assertEqual(rc, 2)
        self.assertIn("xianling check: 错误", err)

    def test_cli_journal_drc_unknown(self):
        # journal 的 gates.drc 为 UNKNOWN 时，check 不得当 PASS
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            rules_p = t / "rules.json"
            rules_p.write_text(json.dumps(clean_rules()), encoding="utf-8")
            jp = t / "journal.json"
            jp.write_text(json.dumps({"gates": {"drc": {"status": "UNKNOWN", "error": "没跑"}}}), encoding="utf-8")
            board_p = t / "b.json"
            board_p.write_text(json.dumps(clean_board()), encoding="utf-8")
            rc, out, _ = self._run_cli(["check", str(board_p), "--rules", str(rules_p), "--journal", str(jp)])
            self.assertEqual(rc, 3)
            self.assertIn("DRC-NATIVE-01", out)

    def test_digest_stable(self):
        rep1 = run_checks(clean_board(), rules=clean_rules(), drc=[])
        rep2 = run_checks(clean_board(), rules=clean_rules(), drc=[])
        self.assertEqual(rep1["snapshot"]["boardDigest"], rep2["snapshot"]["boardDigest"])
        self.assertEqual(rep1["snapshot"]["boardDigest"], digest(clean_board()))


if __name__ == "__main__":
    unittest.main()
