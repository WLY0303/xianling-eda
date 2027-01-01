"""W4.5 单测：复用（网表逐脚比对 / 摆放回读比对 / 铜几何比对 / DRC 归类 / 参照板匹配 / 流程编排）。"""
from __future__ import annotations

import copy
import math
import unittest

from xianling.reuse import (
    ReuseError,
    _match_ref,
    compare_netlists,
    copper_compare,
    drc_categories,
    netlist_pin_map,
    placement_check,
    report_text,
    run_reuse,
)


def _netlist(pins: dict[tuple[str, str], str]) -> dict:
    comps: dict[str, dict] = {}
    for (des, pin), net in pins.items():
        c = comps.setdefault(des, {"props": {"Designator": des}, "pinInfoMap": {}})
        c["pinInfoMap"][pin] = {"net": net, "number": pin}
    return {"components": comps}


def _comp(des, x, y, rot=0, layer=1, pads=None):
    return {"designator": des, "x": x, "y": y, "rotation": rot, "layer": layer, "pads": pads or []}


def _board(comps=None, lines=None, vias=None):
    return {"board": {"components": comps or [], "lines": lines or [], "vias": vias or [], "nets": []}}


class TestNetlistCompare(unittest.TestCase):
    def test_pin_map_shapes(self):
        n1 = _netlist({("R1", "1"): "GND", ("R1", "2"): "SIG"})
        self.assertEqual(netlist_pin_map({"netlist": n1}), {("R1", "1"): "GND", ("R1", "2"): "SIG"})
        self.assertEqual(netlist_pin_map(n1), {("R1", "1"): "GND", ("R1", "2"): "SIG"})
        # pinInfoMap 为数组、空网络、缺位号都容忍
        n2 = {"components": {"x": {"props": {"Designator": "U1"}, "pinInfoMap": [{"number": "1", "net": "A1"}, {"number": "2"}]},
                             "y": {"props": {}, "pinInfoMap": {}}}}
        self.assertEqual(netlist_pin_map(n2), {("U1", "1"): "A1", ("U1", "2"): ""})

    def test_bad_netlist_raises(self):
        with self.assertRaises(ReuseError):
            netlist_pin_map({"components": []})
        with self.assertRaises(ReuseError):
            netlist_pin_map(None)

    def test_identical_and_diff(self):
        a = {"netlist": _netlist({("R1", "1"): "GND", ("R1", "2"): "N1", ("U1", "1"): "N1"})}
        b = {"netlist": _netlist({("R1", "1"): "GND", ("R1", "2"): "N1", ("U1", "1"): "N1"})}
        cmp = compare_netlists(a, b)
        self.assertTrue(cmp["ok"])
        self.assertEqual((cmp["pins"], cmp["diffCount"], cmp["netsRef"], cmp["netsTarget"]), (3, 0, 2, 2))
        self.assertTrue(cmp["netsEqual"])
        b2 = {"netlist": _netlist({("R1", "1"): "GND", ("R1", "2"): "N2", ("U1", "1"): "N1"})}
        cmp2 = compare_netlists(a, b2)
        self.assertFalse(cmp2["ok"])
        self.assertEqual(cmp2["diffCount"], 1)
        self.assertEqual(cmp2["diffs"][0], {"designator": "R1", "pin": "2", "ref": "N1", "target": "N2"})
        self.assertFalse(cmp2["netsEqual"])

    def test_missing_component_breaks_ok(self):
        a = {"netlist": _netlist({("R1", "1"): "GND"})}
        b = {"netlist": _netlist({("R1", "1"): "GND", ("R2", "1"): "GND"})}
        cmp = compare_netlists(a, b)
        self.assertFalse(cmp["ok"])
        self.assertEqual(cmp["componentsOnlyTarget"], ["R2"])
        self.assertTrue(all(d["designator"] != "R1" for d in cmp["diffs"]))


class TestPlacementCheck(unittest.TestCase):
    def test_match_pose_pads_missing(self):
        ref = [_comp("R1", 0, 0, pads=[{"x": -10.0, "y": 0, "net": "GND"}, {"x": 10.0, "y": 0, "net": "S"}]),
               _comp("R2", 50, 0, pads=[{"x": 40.0, "y": 0, "net": "GND"}, {"x": 60.0, "y": 0, "net": "T"}]),
               _comp("R3", 90, 0, pads=[{"x": 90.0, "y": 0, "net": "X"}])]
        tgt = [_comp("R1", 0, 0, pads=[{"x": -10.0, "y": 0, "net": "GND"}, {"x": 10.0, "y": 0, "net": "S"}]),
               _comp("R2", 50, 0, pads=[{"x": 40.0, "y": 0, "net": "T"}, {"x": 60.0, "y": 0, "net": "GND"}]),
               _comp("R3", 90, 5, pads=[{"x": 90.0, "y": 5, "net": "X"}])]
        got = placement_check(ref, tgt)
        self.assertEqual((got["total"], got["matched"]), (3, 1))
        reasons = {m["designator"]: m["reason"] for m in got["mismatched"]}
        self.assertEqual(reasons, {"R2": "pads", "R3": "pose"})
        got2 = placement_check(ref, tgt[:2])
        self.assertEqual({m["designator"]: m["reason"] for m in got2["mismatched"]}, {"R2": "pads", "R3": "missing"})


class TestCopperCompare(unittest.TestCase):
    def setUp(self):
        self.line = {"net": "N1", "layer": 1, "x1": 0, "y1": 0, "x2": 100, "y2": 0, "width": 6}
        self.via = {"net": "N1", "x": 100, "y": 0, "hole": 12, "diameter": 24}

    def test_identical(self):
        b = _board(lines=[self.line], vias=[self.via])["board"]
        cmp = copper_compare(b, copy.deepcopy(b))
        ln = cmp["lines"]
        self.assertEqual((ln["ref"], ln["target"], ln["identicalSegs"], ln["onlyRef"], ln["onlyTarget"]), (1, 1, 1, 0, 0))
        self.assertEqual(cmp["netLengthDiffs"]["count"], 0)
        self.assertTrue(cmp["vias"]["sameSet"])
        self.assertEqual(cmp["coverage"]["refCoveredByTarget"]["uncovered"], 0)
        self.assertEqual(cmp["coverage"]["targetCoveredByRef"]["uncovered"], 0)

    def test_merged_segments_still_cover(self):
        ref = _board(lines=[self.line])["board"]
        tgt = _board(lines=[{"net": "N1", "layer": 1, "x1": 0, "y1": 0, "x2": 40, "y2": 0, "width": 6},
                            {"net": "N1", "layer": 1, "x1": 40, "y1": 0, "x2": 100, "y2": 0, "width": 6}])["board"]
        cmp = copper_compare(ref, tgt)
        self.assertEqual(cmp["lines"]["identicalSegs"], 0)
        self.assertEqual(cmp["lines"]["onlyRef"], 1)
        self.assertEqual(cmp["lines"]["onlyTarget"], 2)
        self.assertEqual(cmp["netLengthDiffs"]["count"], 0)
        self.assertEqual(cmp["coverage"]["refCoveredByTarget"]["uncovered"], 0)
        self.assertEqual(cmp["coverage"]["targetCoveredByRef"]["uncovered"], 0)

    def test_shifted_segment_detected(self):
        ref = _board(lines=[self.line])["board"]
        tgt = _board(lines=[{"net": "N1", "layer": 1, "x1": 0, "y1": 0, "x2": 100, "y2": 10, "width": 6}])["board"]
        cmp = copper_compare(ref, tgt)
        self.assertEqual(cmp["netLengthDiffs"]["count"], 1)
        self.assertGreater(cmp["coverage"]["refCoveredByTarget"]["uncovered"], 0)
        self.assertEqual(cmp["lines"]["onlyRef"], 1)

    def test_net_or_layer_matters(self):
        ref = _board(lines=[self.line])["board"]
        tgt = _board(lines=[dict(self.line, layer=2)])["board"]
        cmp = copper_compare(ref, tgt)
        self.assertEqual(cmp["coverage"]["refCoveredByTarget"]["uncovered"], cmp["coverage"]["refCoveredByTarget"]["samples"])
        self.assertEqual(cmp["lines"]["onlyTarget"], 1)

    def test_via_mismatch(self):
        ref = _board(vias=[self.via])["board"]
        tgt = _board(vias=[dict(self.via, x=101)])["board"]
        cmp = copper_compare(ref, tgt)
        self.assertFalse(cmp["vias"]["sameSet"])
        self.assertEqual((cmp["vias"]["onlyRef"], cmp["vias"]["onlyTarget"]), (1, 1))


class TestDrcAndText(unittest.TestCase):
    def test_drc_categories(self):
        raw = [{"name": "Clearance Error", "list": [
            {"name": "Track to Track", "list": [
                {"errorType": "Clearance Error", "errorObjType": "Track to Track"},
                {"errorType": "Clearance Error", "errorObjType": "Track to Track"}]},
            {"name": "Track to Via", "list": [{"errorType": "Clearance Error", "errorObjType": "Track to Via"}]}]}]
        self.assertEqual(drc_categories(raw), {"Clearance Error/Track to Track": 2, "Clearance Error/Track to Via": 1})
        self.assertEqual(drc_categories([]), {})
        self.assertEqual(drc_categories(None), {})


class TestMatchRef(unittest.TestCase):
    def setUp(self):
        self.listing = {"boards": [
            {"board": "梁山", "pcb": {"name": "PCB", "uuid": "u-a"}},
            {"board": "线灵梁山", "pcb": {"name": "PCB_1", "uuid": "u-b"}},
            {"board": "空板", "pcb": None},
        ]}

    def test_exact_board_and_pcb(self):
        self.assertEqual(_match_ref(self.listing, "梁山", "u-b")["pcb"]["uuid"], "u-a")
        self.assertEqual(_match_ref(self.listing, "PCB", "u-b")["pcb"]["uuid"], "u-a")
        # 「梁山」是「线灵梁山」的子串：精确匹配优先；且目标板被排除
        self.assertEqual(_match_ref(self.listing, "梁山", "u-b")["board"], "梁山")

    def test_target_itself_rejected(self):
        with self.assertRaises(ReuseError) as ctx:
            _match_ref(self.listing, "梁山", "u-a")
        self.assertIn("目标板自己", str(ctx.exception))

    def test_unknown_and_ambiguous(self):
        with self.assertRaises(ReuseError):
            _match_ref(self.listing, "不存在", "u-b")
        lst = {"boards": [
            {"board": "参照主板A", "pcb": {"name": "P1", "uuid": "u1"}},
            {"board": "参照主板B", "pcb": {"name": "P2", "uuid": "u2"}},
            {"board": "目标", "pcb": {"name": "PT", "uuid": "uT"}},
        ]}
        with self.assertRaises(ReuseError) as ctx:
            _match_ref(lst, "参照主板", "uT")
        self.assertIn("不唯一", str(ctx.exception))
        with self.assertRaises(ReuseError):
            _match_ref({"boards": [{"board": "目标", "pcb": {"name": "PT", "uuid": "uT"}}]}, "x", "uT")


# ---------------------------------------------------------------- 流程编排（假会话）
class FakeSession:
    """最小假会话：两块板（ref 已布 / tgt 空堆放）。器件旋转用「焊盘绕中心转 delta 角」模拟。

    目标板 R2 故意做成镜像封装（焊盘偏移与参照板相反）：按参照 rotation 落位时焊盘网对不上，
    旋转 180° 后才对齐 —— 用来验证 run_reuse 的 +180° 修正分支。
    """

    def __init__(self):
        self.cli = None
        self.session = "fake"
        self.listing = {"schemaVersion": "boards/0.1", "project": {"name": "P", "uuid": "p"}, "boards": [
            {"board": "梁山", "boardUuid": "", "schematic": None, "pcb": {"name": "PCB", "uuid": "u-ref"}},
            {"board": "线灵梁山", "boardUuid": "", "schematic": None, "pcb": {"name": "PCB_1", "uuid": "u-tgt"}},
        ], "pcbs": [{"name": "PCB", "uuid": "u-ref", "board": "梁山"},
                    {"name": "PCB_1", "uuid": "u-tgt", "board": "线灵梁山"}],
            "currentPcb": {"name": "PCB_1", "uuid": "u-tgt", "board": "线灵梁山"}, "currentBoard": None}
        self.ref_comps = [
            _comp("R1", 10, 10, pads=[{"x": 0.0, "y": 10, "net": "GND"}, {"x": 20.0, "y": 10, "net": "S1"}]),
            _comp("R2", 50, 10, pads=[{"x": 40.0, "y": 10, "net": "GND"}, {"x": 60.0, "y": 10, "net": "S2"}]),
        ]

        def mirror(c):  # 同中心、焊盘偏移取反（镜像封装）
            out = copy.deepcopy(c)
            for p in out["pads"]:
                p["x"] = 2 * c["x"] - p["x"]
                p["y"] = 2 * c["y"] - p["y"]
            return out

        self.states = {
            "u-ref": {"comps": copy.deepcopy(self.ref_comps),
                      "lines": [{"id": "l1", "net": "S1", "layer": 1, "x1": 0, "y1": 0, "x2": 30, "y2": 0, "width": 6}],
                      "vias": [{"id": "v1", "net": "S1", "x": 30, "y": 0, "hole": 12, "diameter": 24}],
                      "pours": [{"id": "p1", "net": "GND", "layer": 1, "name": "POUR1", "fill": "solid", "silos": False,
                                 "prio": 0, "width": 0.2, "polygon": [0, 0, "L", 10, 0, 10, 10, 0, 0]}]},
            "u-tgt": {"comps": [self._dumped(c, mirror if c["designator"] == "R2" else copy.deepcopy)
                                for c in self.ref_comps],
                      "lines": [], "vias": [], "pours": []},
        }
        self.ids = {"u-ref": {"R1": "c1r", "R2": "c2r"}, "u-tgt": {"R1": "c1t", "R2": "c2t"}}
        self.cur = "u-tgt"
        self.saved = False

    @staticmethod
    def _dumped(comp, shaper):
        c = shaper(comp)
        dx, dy = 900 - c["x"], 900 - c["y"]
        c["x"], c["y"] = 900, 900
        for p in c["pads"]:
            p["x"], p["y"] = p["x"] + dx, p["y"] + dy
        return c

    # --- 只读
    def probe_listing(self, _cli, _session):
        return copy.deepcopy(self.listing)

    def component_ids(self):
        return dict(self.ids[self.cur])

    def read_pours(self):
        return copy.deepcopy(self.states[self.cur]["pours"])

    def snapshot(self):
        st = self.states[self.cur]
        return {"board": {"components": copy.deepcopy(st["comps"]), "lines": copy.deepcopy(st["lines"]),
                          "vias": copy.deepcopy(st["vias"])}}

    def netlist(self):
        pins = {("R1", "1"): "GND", ("R1", "2"): "S1", ("R2", "1"): "GND", ("R2", "2"): "S2"}
        return {"netlist": _netlist(pins)}

    # --- 写
    def switch_to(self, board=None, pcb=None):
        for b in self.listing["boards"]:
            if (pcb and b["pcb"]["name"] == pcb) or (board and b["board"] == board):
                self.cur = b["pcb"]["uuid"]
                return b
        raise ReuseError("no board")

    def move_components(self, moves):
        st = self.states[self.cur]
        by_id = {v: k for k, v in self.ids[self.cur].items()}
        for m in moves:
            c = next(c for c in st["comps"] if c["designator"] == by_id[m["id"]])
            old_x, old_y, old_rot = c["x"], c["y"], c.get("rotation", 0)
            new_x, new_y = m["x"], m["y"]
            new_rot = m.get("rotation", old_rot)
            d = math.radians(new_rot - old_rot)
            cos_d, sin_d = round(math.cos(d)), round(math.sin(d))
            for p in c["pads"]:
                ox, oy = p["x"] - old_x, p["y"] - old_y
                rx, ry = ox * cos_d - oy * sin_d, ox * sin_d + oy * cos_d
                p["x"], p["y"] = new_x + rx, new_y + ry
            c["x"], c["y"], c["rotation"] = new_x, new_y, new_rot
            if "layer" in m:
                c["layer"] = m["layer"]
        return {"before": {}, "after": {}, "err": None}

    def delete(self, lines=None, vias=None, pours=None):
        st = self.states[self.cur]
        st["lines"] = [l for l in st["lines"] if l["id"] not in set(lines or [])]
        st["vias"] = [v for v in st["vias"] if v["id"] not in set(vias or [])]
        st["pours"] = [p for p in st["pours"] if p["id"] not in set(pours or [])]
        return {"err": None, "deleted": {"lines": lines or [], "vias": vias or [], "pours": pours or []}}

    def create_lines_batch(self, lines, chunk=60):
        st = self.states[self.cur]
        for i, l in enumerate(lines):
            st["lines"].append(dict(l, id=f"nl{i}"))
        return {"created": len(lines), "failed": [], "count": len(st["lines"]), "requested": len(lines)}

    def create_vias_batch(self, vias):
        st = self.states[self.cur]
        for i, v in enumerate(vias):
            st["vias"].append(dict(v, id=f"nv{i}"))
        return {"created": len(vias), "failed": [], "count": len(st["vias"]), "requested": len(vias)}

    def create_pours_batch(self, pours):
        st = self.states[self.cur]
        ids = []
        for i, p in enumerate(pours):
            pid = f"np{i}"
            st["pours"].append(dict(p, id=pid))
            ids.append(pid)
        return {"created": ids, "failed": [], "rebuilt": "ok", "count": len(st["pours"])}

    def save(self):
        self.saved = True
        st = self.states[self.cur]
        return {"saved": True, "err": None, "missing": [], "counts": {"lines": len(st["lines"]),
                                                                      "vias": len(st["vias"]),
                                                                      "pours": len(st["pours"])}}

    def gates(self, nets=None, wait_ms=3000):
        st = self.states[self.cur]
        return {"ratlines": 0, "drcRaw": [], "counts": {"lines": len(st["lines"]), "vias": len(st["vias"]),
                                                         "pours": len(st["pours"])}}


class TestRunReuse(unittest.TestCase):
    TARGET = {"board": "线灵梁山", "pcb": {"name": "PCB_1", "uuid": "u-tgt"}, "how": "active", "schematic": None}

    def test_dry_run_does_not_touch_canvas(self):
        s = FakeSession()
        rep = run_reuse(s, self.TARGET, ref="梁山", apply=False)
        self.assertEqual(rep["mode"], "dry-run")
        self.assertTrue(rep["netlist"]["ok"])
        self.assertEqual(rep["reference"]["board"], "梁山")
        self.assertEqual(rep["plan"], {"moves": 2, "lines": 1, "vias": 1, "pours": 1,
                                       "needsClean": False, "cleanRequested": False})
        self.assertFalse(s.saved)
        self.assertEqual(s.states["u-tgt"]["lines"], [])
        self.assertEqual(s.cur, "u-tgt")
        txt = report_text(rep)
        self.assertIn("网表逐脚比对：4 脚，差异 0", txt)

    def test_apply_moves_rotates_and_ports_copper(self):
        s = FakeSession()
        rep = run_reuse(s, self.TARGET, ref="梁山", apply=True)
        self.assertTrue(s.saved)
        self.assertEqual(rep["placement"]["matched"], 2)
        self.assertEqual(rep["placement"]["rotated180"], ["R2"])
        self.assertEqual(rep["created"]["lines"], 1)
        self.assertEqual(rep["after"], {"components": 2, "lines": 1, "vias": 1, "pours": 1})
        self.assertEqual(rep["compare"]["lines"]["identicalSegs"], 1)
        self.assertTrue(rep["compare"]["vias"]["sameSet"])
        self.assertEqual(rep["gates"]["ratlines"], 0)
        self.assertEqual(s.cur, "u-tgt")
        # 参照板的旋转未被修改（只动目标板）
        self.assertEqual(s.states["u-ref"]["comps"][1]["rotation"], 0)
        self.assertEqual(s.states["u-tgt"]["comps"][1]["rotation"], 180)

    def test_refusal_when_target_has_copper_unless_clean(self):
        s = FakeSession()
        s.states["u-tgt"]["lines"].append({"id": "old1", "net": "S1", "layer": 1, "x1": 0, "y1": 0,
                                           "x2": 5, "y2": 0, "width": 6})
        rep = run_reuse(s, self.TARGET, ref="梁山", apply=False)
        self.assertTrue(rep["plan"]["needsClean"])
        with self.assertRaises(ReuseError) as ctx:
            run_reuse(s, self.TARGET, ref="梁山", apply=True)
        self.assertIn("--clean", str(ctx.exception))
        self.assertFalse(s.saved)
        rep2 = run_reuse(s, self.TARGET, ref="梁山", apply=True, clean=True)
        self.assertEqual(rep2["plan"]["cleaned"]["lines"], 1)
        self.assertEqual(rep2["after"]["lines"], 1)   # 旧线删了，只剩移植的 1 条

    def test_netlist_mismatch_rejected(self):
        s = FakeSession()
        orig = s.netlist

        def nl():
            if s.cur == "u-tgt":
                return orig()
            return {"netlist": _netlist({("R1", "1"): "GND", ("R1", "2"): "S1",
                                         ("R2", "1"): "GND", ("R2", "2"): "OTHER"})}

        s.netlist = nl
        with self.assertRaises(ReuseError) as ctx:
            run_reuse(s, self.TARGET, ref="梁山", apply=True)
        self.assertIn("网表不一致", str(ctx.exception))
        self.assertFalse(s.saved)

    def test_auto_pick_only_matching_board(self):
        s = FakeSession()
        rep = run_reuse(s, self.TARGET, ref=None, apply=False)
        self.assertEqual(rep["reference"]["how"], "auto")
        self.assertEqual(rep["reference"]["board"], "梁山")
        self.assertEqual(len(rep["candidates"]), 1)
        self.assertTrue(rep["candidates"][0]["netlistOk"])


if __name__ == "__main__":
    unittest.main()
