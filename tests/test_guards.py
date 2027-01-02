"""守卫单测：防止三类真实事故再犯 —— 违规层(平面层布信号) / 假收敛(丢网报干净) / 贴边几何与下界误判。

对应实现：
  - xianling/router_grid.py  RouterGrid(layers=...) 平面层守卫 + PLANE_LAYERS
  - xianling/router_neg.py   NegRouter.orphan_nets() / state() / export() 完整性兜底
  - xianling/preflight.py    preflight_board / verify_routing / compare_drc_to_floor
"""
from __future__ import annotations

import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _outline(w=120.0, h=70.0):
    return [dict(polygon=[0.0, 0.0, "L", w, 0.0, "L", w, h, "L", 0.0, h, "L", 0.0, 0.0])]


def _pad(num, net, x, y, w=8.0, h=8.0, through=False):
    return dict(padNumber=num, net=net, x=float(x), y=float(y), w=float(w), h=float(h),
                shape="RECT", through=bool(through))


def _mini_board():
    comps = [
        dict(designator="U1", x=20.0, y=35.0, layer=1, pads=[_pad("1", "NETA", 20, 35)]),
        dict(designator="U2", x=100.0, y=35.0, layer=1, pads=[_pad("1", "NETA", 100, 35)]),
        dict(designator="U3", x=20.0, y=18.0, layer=1, pads=[_pad("1", "NETB", 20, 18)]),
        dict(designator="U4", x=100.0, y=18.0, layer=1, pads=[_pad("1", "NETB", 100, 18)]),
    ]
    return dict(outlines=_outline(), components=comps, lines=[], vias=[], nets=["NETA", "NETB"])


_HAS_DLL = os.path.exists(os.path.join(ROOT, "xianling", "router_core.dll"))


class TestPlaneLayerGuard(unittest.TestCase):
    def test_plane_layers_rejected_by_default(self):
        from xianling.router_grid import RouterGrid
        g = RouterGrid(_mini_board())
        self.assertEqual(g.layers, [1, 2])
        with self.assertRaises(ValueError) as cm:
            RouterGrid(_mini_board(), layers=(1, 2, 15, 16))
        self.assertIn("15", str(cm.exception))

    def test_plane_layers_only_when_explicit(self):
        from xianling.router_grid import RouterGrid
        g = RouterGrid(_mini_board(), layers=(1, 2, 15, 16), allow_plane_routing=True)
        self.assertEqual(g.layers, [1, 2, 15, 16])
        self.assertTrue(g.allow_plane_routing)

    def test_layer_16_alone_also_rejected(self):
        from xianling.router_grid import RouterGrid
        with self.assertRaises(ValueError):
            RouterGrid(_mini_board(), layers=(1, 16))


class TestPreflightBoard(unittest.TestCase):
    def test_clean_board_ok(self):
        from xianling.preflight import preflight_board
        rep = preflight_board(_mini_board())
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["pad_edge_violations"], [])
        self.assertTrue(rep["outline"])

    def test_edge_pads_and_plane_lines_flagged(self):
        from xianling.preflight import preflight_board
        b = _mini_board()
        b["components"].append(dict(designator="F1", x=60, y=2.0, layer=1,
                                    pads=[_pad("1", "NETA", 60, 2.0, 2.0, 4.0)]))
        b["components"].append(dict(designator="USB1", x=90, y=-3.0, layer=1,
                                    pads=[_pad("3", "NETA", 90, -3.0, 6.0, 6.0, through=True)]))
        b["lines"].append(dict(id="old1", net="NETX", layer=16, x1=10, y1=10, x2=30, y2=10, width=6))
        rep = preflight_board(b)
        self.assertFalse(rep["ok"])
        refs = {v["ref"]: v for v in rep["pad_edge_violations"]}
        self.assertIn("F1.1", refs)
        self.assertIn("USB1.3", refs)
        self.assertFalse(refs["F1.1"]["outside"])
        self.assertTrue(refs["USB1.3"]["outside"])
        self.assertLess(refs["F1.1"]["margin"], 11.8)
        self.assertEqual(len(rep["plane_layer_lines"]), 1)
        self.assertEqual(rep["plane_layer_line_nets"], ["NETX"])


class TestVerifyRouting(unittest.TestCase):
    def test_all_nets_covered(self):
        from xianling.preflight import verify_routing
        sim = dict(lines=[dict(id="n1", net="NETA", layer=1, x1=20, y1=35, x2=100, y2=35, width=6),
                          dict(id="n2", net="NETB", layer=1, x1=20, y1=18, x2=100, y2=18, width=6)],
                   vias=[])
        rep = verify_routing(_mini_board(), sim)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["empty_nets"], [])
        self.assertEqual(rep["nets_need"], 2)
        self.assertEqual(rep["nets_with_copper"], 2)

    def test_empty_net_detected_and_whitelist(self):
        from xianling.preflight import verify_routing
        sim = dict(lines=[dict(id="n1", net="NETA", layer=1, x1=20, y1=35, x2=100, y2=35, width=6)], vias=[])
        rep = verify_routing(_mini_board(), sim)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["empty_nets"], ["NETB"])
        rep2 = verify_routing(_mini_board(), sim, allowed_empty=["NETB"])
        self.assertTrue(rep2["ok"])
        self.assertEqual(rep2["allowed_empty"], ["NETB"])

    def test_plane_layer_line_fails(self):
        from xianling.preflight import verify_routing
        sim = dict(lines=[dict(id="n1", net="NETA", layer=15, x1=20, y1=35, x2=100, y2=35, width=6),
                          dict(id="n2", net="NETB", layer=1, x1=20, y1=18, x2=100, y2=18, width=6)], vias=[])
        rep = verify_routing(_mini_board(), sim)
        self.assertFalse(rep["ok"])
        self.assertEqual(len(rep["plane_layer_lines"]), 1)


class TestLayoutGuard(unittest.TestCase):
    """布局固定守卫：固定布局板布线前后器件布局一字不许改。"""

    def test_identical_layout_ok(self):
        from xianling.preflight import verify_layout_unchanged
        b = _mini_board()
        rep = verify_layout_unchanged(b, b)
        self.assertTrue(rep["ok"])
        self.assertEqual(rep["counts"], dict(base=4, new=4))
        self.assertEqual(rep["moved"], [])

    def test_moved_nudged_removed_flagged(self):
        from xianling.preflight import verify_layout_unchanged
        import copy
        base = _mini_board()
        new = copy.deepcopy(base)
        new["components"][0]["x"] += 12.0           # 挪了 U1
        new["components"][1]["rotation"] = 90.0     # 转了 U2
        new["components"].pop()                     # 删了 U4
        new["components"].append(dict(designator="U9", x=60, y=50, layer=1, pads=[]))
        rep = verify_layout_unchanged(base, new)
        self.assertFalse(rep["ok"])
        self.assertEqual({m["designator"] for m in rep["moved"]}, {"U1", "U2"})
        self.assertEqual(rep["removed"], ["U4"])
        self.assertEqual(rep["added"], ["U9"])

    def test_within_tolerance_not_flagged(self):
        from xianling.preflight import verify_layout_unchanged
        import copy
        base = _mini_board()
        new = copy.deepcopy(base)
        new["components"][0]["x"] += 0.001
        rep = verify_layout_unchanged(base, new)
        self.assertTrue(rep["ok"])

    def test_pad_position_change_flagged(self):
        from xianling.preflight import verify_layout_unchanged
        import copy
        base = _mini_board()
        new = copy.deepcopy(base)
        new["components"][0]["pads"][0]["x"] += 3.0
        rep = verify_layout_unchanged(base, new)
        self.assertFalse(rep["ok"])
        self.assertEqual([p["designator"] for p in rep["pads_changed"]], ["U1"])


class TestDrcFloor(unittest.TestCase):
    def test_compare_drc_to_floor(self):
        from xianling.preflight import compare_drc_to_floor
        floor = {"Board Outline to SMD Pad": 8, "Connection Error/SMD Pad": 10}
        same = compare_drc_to_floor({"Board Outline to SMD Pad": 8, "Track to Track": 0}, floor)
        self.assertTrue(same["ok"], "低于下界的类不算超标（只判 extra>0）")
        self.assertEqual(same["extra_total"], 0)
        over = compare_drc_to_floor({"Board Outline to SMD Pad": 8, "Connection Error/SMD Pad": 10,
                                     "Track to Track": 3}, floor)
        self.assertFalse(over["ok"])
        self.assertEqual(over["extra_total"], 3)
        worse = {r["category"]: r for r in over["rows"]}
        self.assertFalse(worse["Board Outline to SMD Pad"]["worse"])
        self.assertTrue(worse["Track to Track"]["worse"])
        clean = compare_drc_to_floor(dict(floor), floor)
        self.assertTrue(clean["ok"])
        self.assertEqual(clean["extra_total"], 0)


@unittest.skipUnless(_HAS_DLL, "缺 router_core.dll，跳过布线器守卫")
class TestNegRouterCompleteness(unittest.TestCase):
    def _routed(self):
        from xianling.router_grid import RouterGrid
        from xianling.router_neg import NegRouter
        b = _mini_board()
        g = RouterGrid(b)
        neg = NegRouter(g)
        neg.build_connections()
        st = neg.run_ripup(max_expand=400_000, via_cost=40.0, max_attempts=2, max_rips_total=5,
                           time_limit=30.0, polish_iters=0, verbose=False)
        return b, g, neg, st

    def test_state_and_export_clean(self):
        b, g, neg, st = self._routed()
        self.assertEqual(st["failed_conns"], 0)
        self.assertEqual(st["total_conns"], 2)
        self.assertEqual(st["ok_conns"], 2)
        self.assertEqual(st["orphan_nets"], [])
        ex = neg.export()
        self.assertEqual(ex["orphans"], [])
        self.assertGreaterEqual(len(ex["lines"]), 2)
        from xianling.preflight import verify_routing
        self.assertTrue(verify_routing(b, ex)["ok"])

    def test_ripped_net_never_reported_clean(self):
        """假收敛回归：把网走线拆空后，state/export 必须报 orphan + failed，不得报干净。"""
        b, g, neg, st = self._routed()
        nid = g.net_id["NETA"]
        neg._rip(nid)
        neg.recompute_conflicts()
        st2 = neg.state()
        self.assertIn("NETA", st2["orphan_nets"])
        self.assertGreaterEqual(st2["failed_nets"], 1)
        self.assertGreaterEqual(st2["failed_conns"], 1)
        ex = neg.export()
        self.assertIn("NETA", ex["orphans"])
        from xianling.preflight import verify_routing
        rep = verify_routing(b, ex)
        self.assertFalse(rep["ok"])
        self.assertIn("NETA", rep["empty_nets"])


if __name__ == "__main__":
    unittest.main()
