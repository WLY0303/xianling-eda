"""W4 单测：辅助布线执行器（route/0.2）——路径覆盖/禁布绕行/逐动作回读/重试/回退/删旧/续跑/门禁/CLI。"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path

from xianling import cli
from xianling.journal import (
    JOURNAL_VERSION,
    classify_line,
    compute_final,
    dumps_journal,
    net_length,
    segment_covered,
    states_equal,
)
from xianling.plan import digest
from xianling.route import (
    EdaBackend,
    RouteError,
    SimBackend,
    detour_polyline,
    load_paths,
    prepare_steps,
    run_route,
)

ROOT = Path(__file__).resolve().parent.parent

try:
    import jsonschema  # type: ignore
except Exception:  # pragma: no cover
    jsonschema = None


# ---------------------------------------------------------------- 夹具

def _rule(net, cls, width=6.0, spacing=6.0, drill=12.0, dia=24.0, differential=None):
    r = {"net": net, "class": cls, "width_mil": width, "spacing_mil": spacing,
         "via": {"drill_mil": drill, "diameter_mil": dia},
         "rule_ids": ["R-" + net], "reason": f"{net} 测试规则"}
    if differential:
        r["differential"] = differential
    return r


def base_rules(extra=()):
    return {"schemaVersion": "rules/0.1",
            "process": {"name": "t", "layers": 2, "copper_oz": 1.0, "min_width_mil": 3.5,
                        "min_spacing_mil": 6.0, "min_drill_mil": 12.0},
            "rules": [_rule("SIG", "signal", 6.0), _rule("GND", "ground", 10.0),
                      _rule("SIG2", "signal", 6.0)] + list(extra)}


def route_step(seq, net="SIG", waypoints=None, layer=1, phase="P4", width=6.0):
    wps = waypoints or [[0.0, 0.0], [100.0, 0.0]]
    return {"seq": seq, "kind": "route", "net": net, "class": "signal" if net != "GND" else "ground",
            "phase": phase, "layer": layer, "width_mil": width, "waypoints": wps,
            "from": wps[0], "to": wps[-1], "depends_on": [], "keepout_refs": [],
            "rule_ids": ["R-" + net], "reason": "test"}


def via_step(seq, net="GND", frm=None, to=None, layer=2, phase="P5"):
    frm = frm or [10.0, 10.0]
    to = to or [10.0, 40.0]
    return {"seq": seq, "kind": "via", "net": net, "class": "ground", "phase": phase,
            "layer": layer, "from": frm, "to": to, "via": {"drill_mil": 12.0, "diameter_mil": 24.0},
            "width_mil": 10.0, "depends_on": [], "keepout_refs": [], "rule_ids": ["R-" + net],
            "reason": "test"}


def pour_step(seq, net="GND", layer=2, phase="P5", frm=(0.0, 0.0), to=(100.0, 100.0)):
    return {"seq": seq, "kind": "pour", "net": net, "class": "ground", "phase": phase, "layer": layer,
            "from": list(frm), "to": list(to), "width_mil": 10.0, "pour_name": "BOT_GND",
            "pour_role": "pour", "depends_on": [], "keepout_refs": ["KEEPOUT-IND-01"],
            "rule_ids": ["LAYER-PLAN-01"], "reason": "test"}


def finish_step(seq, phase="P5"):
    return {"seq": seq, "kind": "finish", "net": "", "class": "", "phase": phase, "layer": 0,
            "depends_on": [], "keepout_refs": [], "rule_ids": ["CHECK-GATE-01"],
            "gates": ["flywire", "drc", "length", "readback", "manual"], "reason": "test"}


def plan_doc(steps, rules=None, keepouts=None):
    rules = rules or base_rules()
    return {"planVersion": "plan/0.2", "rulesDigest": digest(rules), "boardDigest": "sha256:test",
            "phaseOrder": ["power", "clock", "diff", "analog", "signal", "ground"],
            "keepouts": keepouts or [], "steps": steps}


def basic_plan(extra_steps=()):
    steps = [route_step(1), via_step(2), pour_step(3), finish_step(4)]
    return plan_doc(steps)


def line_ids(state, net=None):
    return sorted(i for i, ln in state["lines"].items() if net is None or ln["net"] == net)


class FlakySim(SimBackend):
    """在指定坐标段上注入失败（用于测试整步回滚）。"""

    def __init__(self, fail_seg=None, **kw):
        super().__init__(**kw)
        self.fail_seg = fail_seg

    def create_line(self, net, layer, x1, y1, x2, y2, width):
        if self.fail_seg and (x1, y1, x2, y2) == tuple(self.fail_seg):
            self.calls.append("line")
            before = self.state()
            return {"before": before, "after": before, "created": None, "err": "INJECTED_FAIL geom"}
        return super().create_line(net, layer, x1, y1, x2, y2, width)


class SaveFailSim(SimBackend):
    def save(self, expect_lines=None, expect_vias=None, expect_pours=None, expect_gone=None):
        self.calls.append("save")
        return {"saved": True, "err": None, "missing": ["line:sim-missing"], "counts": {}, "disk": {"changed": True}}


class SnapSim(SimBackend):
    def __init__(self, snap, **kw):
        super().__init__(**kw)
        self._snap = snap

    def snapshot(self):
        return self._snap


# ---------------------------------------------------------------- 路径覆盖

class TestPaths(unittest.TestCase):
    def test_load_paths_ok(self):
        p = load_paths({"routes": {"1": [[0, 0], [10, 0]]}, "vias": {"2": [5, 5]}})
        self.assertEqual(p["routes"][1], [[0.0, 0.0], [10.0, 0.0]])
        self.assertEqual(p["vias"][2], [5.0, 5.0])
        self.assertTrue(p["digest"].startswith("sha256:"))

    def test_load_paths_invalid(self):
        bad = [
            "not dict",
            {"routes": {"x": [[0, 0], [1, 0]]}},
            {"routes": {"1": [[0, 0]]}},
            {"routes": {"1": [[0, 0], [1, "a"]]}},
            {"vias": {"1": [1, 2, 3]}},
            {"vias": {"1": "x"}},
        ]
        for doc in bad:
            with self.assertRaises(RouteError, msg=str(doc)):
                load_paths(doc)

    def test_empty_paths_and_none(self):
        self.assertEqual(load_paths(None), {"routes": {}, "vias": {}, "digest": None})
        self.assertEqual(load_paths({})["routes"], {})


# ---------------------------------------------------------------- 禁布绕行

class TestDetour(unittest.TestCase):
    def _ko(self, **kw):
        ko = {"rule_id": "KEEPOUT-XTAL-01", "kind": "component", "action": "no_route",
              "rect": [40.0, -10.0, 20.0, 20.0], "refs": ["X1"], "allow_nets": ["OSC_IN"]}
        ko.update(kw)
        return ko

    def test_horizontal_detour_avoids_rect_and_chamfers(self):
        pts, detours = detour_polyline([[0.0, 0.0], [100.0, 0.0]], "SIG", 6.0, [self._ko()], 8.0)
        self.assertEqual(len(detours), 1)
        d = detours[0]
        self.assertEqual(d["keepout"], "KEEPOUT-XTAL-01")
        self.assertEqual(d["refs"], ["X1"])
        self.assertGreater(d["extra_mil"], 0)
        self.assertEqual(pts[0], [0.0, 0.0])
        self.assertEqual(pts[-1], [100.0, 0.0])
        # 每个中间点都在原禁布矩形外（x∈[40,60] y∈[-10,10]）
        for p in pts[1:-1]:
            inside = 40.0 <= p[0] <= 60.0 and -10.0 <= p[1] <= 10.0
            self.assertFalse(inside, p)
        # 倒角段 45°（dx==dy）
        diags = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)
                 if abs(pts[i][0] - pts[i + 1][0]) > 1e-6 and abs(pts[i][1] - pts[i + 1][1]) > 1e-6]
        self.assertGreaterEqual(len(diags), 2)
        for a, b in diags:
            self.assertAlmostEqual(abs(b[0] - a[0]), abs(b[1] - a[1]), places=3)

    def test_vertical_detour(self):
        pts, detours = detour_polyline([[50.0, -50.0], [50.0, 50.0]], "SIG", 6.0, [self._ko()], 8.0)
        self.assertEqual(len(detours), 1)
        for p in pts[1:-1]:
            inside = 40.0 <= p[0] <= 60.0 and -10.0 <= p[1] <= 10.0
            self.assertFalse(inside, p)

    def test_allow_net_not_detoured(self):
        pts, detours = detour_polyline([[0.0, 0.0], [100.0, 0.0]], "OSC_IN", 6.0, [self._ko()], 8.0)
        self.assertEqual(detours, [])
        self.assertEqual(pts, [[0.0, 0.0], [100.0, 0.0]])

    def test_diagonal_through_rect_raises(self):
        ko = self._ko(rect=[40.0, 40.0, 20.0, 20.0])
        with self.assertRaises(RouteError) as cm:
            detour_polyline([[0.0, 0.0], [100.0, 100.0]], "SIG", 6.0, [ko], 8.0)
        self.assertIn("斜线段", str(cm.exception))
        self.assertIn("--paths", str(cm.exception))

    def test_non_crossing_untouched(self):
        pts, detours = detour_polyline([[0.0, 50.0], [100.0, 50.0]], "SIG", 6.0, [self._ko()], 8.0)
        self.assertEqual(detours, [])
        self.assertEqual(pts, [[0.0, 50.0], [100.0, 50.0]])


# ---------------------------------------------------------------- 步骤准备

class TestPrepareSteps(unittest.TestCase):
    def test_width_from_rules_and_digest_check(self):
        rules = base_rules()
        rules["rules"][0]["width_mil"] = 8.0
        plan = plan_doc([route_step(1, width=6.0)], rules)
        prep = prepare_steps(plan, rules, None)[0]
        self.assertEqual(prep["width"], 8.0)
        self.assertEqual(prep["ops"][0]["width"], 8.0)
        self.assertEqual(len(prep["ops"]), 1)
        with self.assertRaises(RouteError) as cm:
            prepare_steps(plan, base_rules(), None)
        self.assertIn("rules.json 与 plan 不一致", str(cm.exception))

    def test_seq_must_be_contiguous(self):
        plan = plan_doc([route_step(1), finish_step(3)])
        with self.assertRaises(RouteError) as cm:
            prepare_steps(plan, base_rules(), None)
        self.assertIn("seq", str(cm.exception))

    def test_paths_override_and_validation(self):
        plan = plan_doc([route_step(1), via_step(2), finish_step(3)])
        paths = load_paths({"routes": {"1": [[0, 0], [50, 0], [50, 50]]}, "vias": {"2": [20, 20]}})
        preps = prepare_steps(plan, base_rules(), paths)
        self.assertTrue(preps[0]["paths_overridden"])
        self.assertEqual(preps[0]["waypoints"], [[0.0, 0.0], [50.0, 0.0], [50.0, 50.0]])
        self.assertEqual(len(preps[0]["ops"]), 2)
        self.assertEqual(preps[0]["diag_count"], 0)
        self.assertTrue(preps[1]["paths_overridden"])
        self.assertEqual(preps[1]["to"], [20.0, 20.0])
        self.assertEqual(preps[1]["stub"]["x2"], 20.0)
        # 指向不存在/类型不符的步序号
        for bad in ({"routes": {"99": [[0, 0], [1, 1]]}}, {"routes": {"2": [[0, 0], [1, 1]]}},
                    {"vias": {"1": [0, 0]}}):
            with self.assertRaises(RouteError):
                prepare_steps(plan, base_rules(), load_paths(bad))

    def test_via_same_point_no_stub(self):
        plan = plan_doc([via_step(1, frm=[10.0, 40.0], to=[10.0, 40.0], net="GND")])
        prep = prepare_steps(plan, base_rules(), None)[0]
        self.assertIsNone(prep["stub"])
        self.assertEqual(prep["via"]["drill_mil"], 12.0)

    def test_pour_and_finish_prepared(self):
        plan = plan_doc([pour_step(1, frm=(100.0, 50.0), to=(0.0, 0.0)), finish_step(2)])
        preps = prepare_steps(plan, base_rules(), None)
        self.assertEqual(preps[0]["boundary"], [0.0, 0.0, 100.0, 50.0])
        self.assertEqual(preps[0]["name"], "BOT_GND")
        self.assertEqual(preps[0]["keepout_refs"], ["KEEPOUT-IND-01"])
        self.assertEqual(preps[1]["kind"], "finish")

    def test_route_detour_from_plan_keepouts(self):
        ko = {"rule_id": "KEEPOUT-XTAL-01", "kind": "component", "action": "no_route",
              "rect": [40.0, -10.0, 20.0, 20.0], "refs": ["X1"], "allow_nets": []}
        plan = plan_doc([route_step(1, waypoints=[[0.0, 0.0], [100.0, 0.0]])], keepouts=[ko])
        prep = prepare_steps(plan, base_rules(), None)[0]
        self.assertEqual(len(prep["detours"]), 1)
        self.assertTrue(any(abs(op["x1"] - op["x2"]) > 1e-6 and abs(op["y1"] - op["y2"]) > 1e-6
                            for op in prep["ops"]))

    def test_unknown_kind_rejected(self):
        plan = plan_doc([{"seq": 1, "kind": "teleport", "net": "SIG", "phase": "P4"}])
        with self.assertRaises(RouteError):
            prepare_steps(plan, base_rules(), None)


# ---------------------------------------------------------------- 执行器（SimBackend）

class TestRunRoute(unittest.TestCase):
    def test_basic_plan_all_steps_done_and_gates(self):
        rules = base_rules()
        plan = basic_plan()
        be = SimBackend()
        j = run_route(plan, rules, be)
        self.assertTrue(j["ok"])
        self.assertEqual(j["journalVersion"], JOURNAL_VERSION)
        self.assertEqual(j["mode"], "sim")
        self.assertEqual(j["planDigest"], digest(plan))
        self.assertEqual(j["rulesDigest"], digest(rules))
        self.assertEqual([s["status"] for s in j["steps"]], ["done"] * 4)
        st = j["final"]["state"]
        self.assertEqual(len(line_ids(st, "SIG")), 1)
        self.assertEqual(len(st["vias"]), 1)
        self.assertEqual(len(line_ids(st, "GND")), 1)  # 扇出短桩
        self.assertEqual(len(st["pours"]), 1)
        self.assertTrue(j["final"]["reconcile"]["ok"])
        g = j["gates"]
        self.assertEqual(g["ratlines"]["status"], "PASS")
        self.assertEqual(g["drc"]["status"], "PASS")
        self.assertEqual(g["net_length"]["status"], "NA")
        self.assertEqual(g["readback"]["status"], "PASS")
        self.assertEqual(g["offline_check"]["status"], "NA")
        self.assertEqual(g["manual"]["status"], "TODO")
        self.assertTrue(g["ok"])
        # 线宽取自 rules（SIG=6）
        self.assertEqual(st["lines"][line_ids(st, "SIG")[0]]["w"], 6.0)

    def test_journal_schema(self):
        if jsonschema is None:
            self.skipTest("jsonschema 不可用")
        j = run_route(basic_plan(), base_rules(), SimBackend())
        schema = json.loads((ROOT / "schemas/journal.schema.json").read_text(encoding="utf-8"))
        jsonschema.validate(json.loads(dumps_journal(j)), schema)

    def test_deterministic_two_runs(self):
        j1 = run_route(basic_plan(), base_rules(), SimBackend())
        j2 = run_route(basic_plan(), base_rules(), SimBackend())
        self.assertEqual(dumps_journal(j1), dumps_journal(j2))
        self.assertTrue(dumps_journal(j1).endswith("\n"))

    def test_failure_stops_and_does_not_run_later_steps(self):
        plan = plan_doc([route_step(1, net="SIG"), route_step(2, net="SIG2"), finish_step(3)])
        be = SimBackend(fail={"create_line": {"SIG2": 99}})
        j = run_route(plan, base_rules(), be, max_retries=1, on_error="stop")
        self.assertFalse(j["ok"])
        self.assertTrue(j["interrupted"])
        self.assertEqual([s["status"] for s in j["steps"]], ["done", "failed"])
        self.assertEqual(len(j["steps"]), 2)     # 后续 finish 未执行
        s2 = j["steps"][1]
        self.assertEqual(s2["actions"]["retries"], 1)
        self.assertIn("落笔失败", s2["error"])
        self.assertIsNone(j["gates"])
        self.assertIn("SIG", j["final"]["nets"])
        self.assertNotIn("SIG2", j["final"]["nets"])

    def test_failure_continue_runs_later_steps(self):
        plan = plan_doc([route_step(1, net="SIG"), route_step(2, net="SIG2"), finish_step(3)])
        be = SimBackend(fail={"create_line": {"SIG2": 99}})
        j = run_route(plan, base_rules(), be, max_retries=0, on_error="continue")
        self.assertFalse(j["ok"])
        self.assertEqual([s["status"] for s in j["steps"]], ["done", "failed", "done"])
        self.assertIsNotNone(j["gates"])

    def test_retry_then_succeed(self):
        plan = plan_doc([route_step(1, net="SIG"), finish_step(2)])
        be = SimBackend(fail={"create_line": {"SIG": 1}})
        j = run_route(plan, base_rules(), be, max_retries=2)
        self.assertTrue(j["ok"])
        s = j["steps"][0]
        self.assertEqual(s["actions"]["retries"], 1)
        self.assertEqual(s["actions"]["lines"], 1)
        r = [rr for rr in j["rounds"] if rr["step"] == 1 and rr["op"] == "line"]
        self.assertEqual([x["status"] for x in r], ["failed", "ok"])

    def test_step_rollback_deletes_partial_copper(self):
        # 第 1 段成功、第 2 段必败 → 整步回滚：本步已落线段被删除，不留半截铜
        plan = plan_doc([route_step(1, net="SIG", waypoints=[[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]]),
                         finish_step(2)])
        be = FlakySim(fail_seg=(10.0, 0.0, 10.0, 10.0))
        j = run_route(plan, base_rules(), be, max_retries=0)
        self.assertFalse(j["ok"])
        s = j["steps"][0]
        self.assertEqual(s["status"], "failed")
        self.assertEqual(s["actions"]["rollbacks"], 1)
        self.assertEqual(s["actions"]["deleted"], 1)
        st = j["final"]["state"]
        self.assertEqual(line_ids(st, "SIG"), [])
        ops = [rr["op"] for rr in j["rounds"] if rr["step"] == 1]
        self.assertEqual(ops, ["line", "line", "delete"])
        self.assertIn("整步失败回滚", json.dumps(j["rounds"][-1], ensure_ascii=False))

    def test_via_failure_rolls_back_stub(self):
        plan = plan_doc([via_step(1, net="GND"), finish_step(2)])
        be = SimBackend(fail={"create_via": {"GND": 99}})
        j = run_route(plan, base_rules(), be, max_retries=0)
        self.assertFalse(j["ok"])
        st = j["final"]["state"]
        self.assertEqual(st["vias"], {})
        self.assertEqual(line_ids(st, "GND"), [])

    def test_save_barrier_failure_rolls_back(self):
        plan = plan_doc([route_step(1, net="SIG"), finish_step(2)])
        be = SaveFailSim()
        j = run_route(plan, base_rules(), be, max_retries=0)
        self.assertFalse(j["ok"])
        self.assertEqual(j["steps"][0]["status"], "failed")
        self.assertEqual(line_ids(j["final"]["state"], "SIG"), [])
        self.assertEqual(j["steps"][0]["actions"]["rollbacks"], 1)
        self.assertIn("落盘后回读缺失", j["steps"][0]["error"])

    def test_delete_before_draw_removes_baseline_lines(self):
        base_state = {"lines": {"old1": {"id": "old1", "net": "SIG", "layer": 1, "x1": 0.0, "y1": 0.0,
                                         "x2": 50.0, "y2": 0.0, "w": 6.0}},
                      "vias": {}, "pours": {}}
        plan = plan_doc([route_step(1, net="SIG"), finish_step(2)])
        j = run_route(plan, base_rules(), SimBackend(state=base_state))
        self.assertTrue(j["ok"])
        st = j["final"]["state"]
        self.assertNotIn("old1", st["lines"])
        self.assertEqual(len(line_ids(st, "SIG")), 1)
        self.assertEqual(j["steps"][0]["actions"]["deleted"], 1)
        self.assertTrue(j["final"]["reconcile"]["ok"])
        self.assertEqual(j["baseline"]["nets"]["SIG"], ["old1"])

    def test_t_junction_resplit_is_exempt(self):
        # 同网 T 接：旧线被原生切段（resplit 豁免），新段仍判定覆盖成功
        plan = plan_doc([
            route_step(1, net="SIG", waypoints=[[0.0, 0.0], [100.0, 0.0]]),
            route_step(2, net="SIG", waypoints=[[50.0, 0.0], [50.0, 40.0]]),
            finish_step(3),
        ])
        j = run_route(plan, base_rules(), SimBackend())
        self.assertTrue(j["ok"])
        rd = [rr for rr in j["rounds"] if rr["step"] == 2 and rr["op"] == "line"][-1]
        self.assertTrue(rd["resplit"])
        self.assertEqual(rd["collision"], [])
        self.assertTrue(j["final"]["reconcile"]["resplit_total"] >= 1)
        self.assertTrue(j["gates"]["readback"]["status"] == "PASS")

    def test_cross_net_collision_fails(self):
        # 与异网既有线段相交 → 异网线段被改写 = collision → 失败并回退
        base_state = {"lines": {"g1": {"id": "g1", "net": "GND", "layer": 1, "x1": 50.0, "y1": -50.0,
                                       "x2": 50.0, "y2": 50.0, "w": 10.0}},
                      "vias": {}, "pours": {}}
        plan = plan_doc([route_step(1, net="SIG", waypoints=[[0.0, 0.0], [100.0, 0.0]]), finish_step(2)])
        j = run_route(plan, base_rules(), SimBackend(state=base_state), max_retries=0)
        self.assertFalse(j["ok"])
        self.assertIn("异网", j["steps"][0]["error"])
        self.assertEqual(line_ids(j["final"]["state"], "SIG"), [])

    def test_stop_after_and_resume(self):
        plan = plan_doc([route_step(1, net="SIG"), route_step(2, net="SIG2"), finish_step(3)])
        be = SimBackend()
        j1 = run_route(plan, base_rules(), be, stop_after=1)
        self.assertFalse(j1["ok"])
        self.assertTrue(j1["interrupted"])
        self.assertEqual([s["status"] for s in j1["steps"]], ["done"])
        # 续跑：画布与账本一致 → 从第 2 步继续
        j2 = run_route(plan, base_rules(), be, resume_journal=j1)
        self.assertTrue(j2["ok"])
        self.assertEqual([s["status"] for s in j2["steps"]], ["done", "done", "done"])
        self.assertFalse(j2["interrupted"])
        self.assertEqual(sorted(j2["final"]["nets"].keys()), ["SIG", "SIG2"])
        self.assertTrue(j2["final"]["reconcile"]["ok"])

    def test_resume_rejects_changed_canvas(self):
        plan = plan_doc([route_step(1, net="SIG"), route_step(2, net="SIG2"), finish_step(3)])
        be = SimBackend()
        j1 = run_route(plan, base_rules(), be, stop_after=1)
        be.create_line("SIG2", 1, 5.0, 5.0, 20.0, 5.0, 6.0)
        with self.assertRaises(RouteError) as cm:
            run_route(plan, base_rules(), be, resume_journal=j1)
        self.assertIn("不一致", str(cm.exception))

    def test_pour_uses_board_outline_polygon(self):
        # 后端能读到板框（含 EasyEDA 矩形 ["R",x,y,w,h,0,0]）时，铺铜多边形用板框本身
        outline = ["R", 0, 0, 100, 100, 0, 0]
        be = SimBackend(outline_polygon=outline)
        j = run_route(plan_doc([pour_step(1), finish_step(2)]), base_rules(), be)
        self.assertTrue(j["ok"])
        self.assertEqual(be.pour_calls[-1]["polygon"], outline)
        # 读不到板框时退回 plan 的 from/to 边界
        be2 = SimBackend()
        j2 = run_route(plan_doc([pour_step(1), finish_step(2)]), base_rules(), be2)
        self.assertTrue(j2["ok"])
        self.assertEqual(be2.pour_calls[-1]["polygon"], ["R", 0.0, 0.0, 100.0, 100.0, 0, 0])

    def test_resume_rejects_other_plan(self):
        plan = plan_doc([route_step(1, net="SIG"), route_step(2, net="SIG2"), finish_step(3)])
        be = SimBackend()
        j1 = run_route(plan, base_rules(), be, stop_after=1)
        other = plan_doc([route_step(1, net="SIG"), route_step(2, net="SIG2"), finish_step(3)])
        other["phaseOrder"] = list(reversed(other["phaseOrder"]))
        with self.assertRaises(RouteError) as cm:
            run_route(other, base_rules(), be, resume_journal=j1)
        self.assertIn("plan", str(cm.exception))


# ---------------------------------------------------------------- 收尾门禁

DIFF_PAIR = {"pair": "USB", "width_mil": 5.8, "gap_mil": 6.0, "target_ohm": 90.0,
             "achieved_ohm": 89.6, "layer": 1}


def diff_rules():
    return base_rules(extra=[
        _rule("USB_DP", "diff", 5.8, 3.5, differential=dict(DIFF_PAIR, role="p")),
        _rule("USB_DN", "diff", 5.8, 3.5, differential=dict(DIFF_PAIR, role="n")),
    ])


class TestGates(unittest.TestCase):
    def _run(self, plan=None, rules=None, **kw):
        plan = plan or plan_doc([finish_step(1)])
        return run_route(plan, rules or base_rules(), SimBackend(**kw))

    def test_ratlines_fail(self):
        j = self._run(gates_fixture={"ratlines": 3})
        self.assertEqual(j["gates"]["ratlines"]["status"], "FAIL")
        self.assertEqual(j["gates"]["ratlines"]["value"], 3)
        self.assertFalse(j["gates"]["ok"])
        self.assertIn("ratlines=FAIL", j["steps"][0]["error"])

    def test_drc_fail(self):
        j = self._run(gates_fixture={"drcRaw": [{"ruleName": "Short", "explanation": {"str": "短接"}}]})
        self.assertEqual(j["gates"]["drc"]["status"], "FAIL")
        self.assertEqual(j["gates"]["drc"]["violations"], 1)
        self.assertFalse(j["ok"])

    def test_net_length_pass_and_fail(self):
        plan = plan_doc([finish_step(1)], diff_rules())
        j = self._run(plan, rules=diff_rules(), gates_fixture={"netLength": {"USB_DP": 100.0, "USB_DN": 104.0}})
        nl = j["gates"]["net_length"]
        self.assertEqual(nl["status"], "PASS")
        self.assertEqual(nl["pairs"][0]["delta_mil"], 4.0)
        self.assertTrue(j["ok"])
        j2 = self._run(plan, rules=diff_rules(), gates_fixture={"netLength": {"USB_DP": 100.0, "USB_DN": 140.0}})
        self.assertEqual(j2["gates"]["net_length"]["status"], "FAIL")
        self.assertFalse(j2["ok"])

    def test_offline_check_uses_snapshot(self):
        plan = plan_doc([finish_step(1)])
        snap = {"board": {"components": [], "lines": [], "vias": []}}
        calls = {}

        def fake_check(board_doc, rules=None, drc=None, plan_rules=None):
            calls["board"] = board_doc
            calls["drc"] = drc
            return {"overall": "FAIL", "counts": {"PASS": 0, "WARN": 0, "FAIL": 1, "UNKNOWN": 0},
                    "items": [{"rule_id": "X-01", "status": "FAIL", "message": "假违规"}], "rulesChecked": ["X-01"]}

        j = run_route(plan, base_rules(), SnapSim(snap, gates_fixture={"drcRaw": []}), check_fn=fake_check)
        self.assertEqual(j["gates"]["offline_check"]["status"], "FAIL")
        self.assertEqual(calls["board"], snap)
        self.assertFalse(j["gates"]["ok"])
        self.assertIn("offline_check=FAIL", j["steps"][0]["error"])

    def test_offline_check_without_snapshot_is_na(self):
        j = self._run()
        self.assertEqual(j["gates"]["offline_check"]["status"], "NA")


# ---------------------------------------------------------------- 账本基础函数

class TestJournalHelpers(unittest.TestCase):
    def test_segment_covered_and_net_length_union(self):
        lines = {
            "a": {"id": "a", "net": "SIG", "layer": 1, "x1": 0.0, "y1": 0.0, "x2": 50.0, "y2": 0.0, "w": 6.0},
            "b": {"id": "b", "net": "SIG", "layer": 1, "x1": 50.0, "y1": 0.0, "x2": 100.0, "y2": 0.0, "w": 6.0},
        }
        cov = segment_covered({"x1": 0.0, "y1": 0.0, "x2": 100.0, "y2": 0.0}, lines, "SIG", 1)
        self.assertTrue(cov["covered"])
        self.assertAlmostEqual(cov["covered_mil"], 100.0, places=3)
        # 共线重叠不双计
        lines["c"] = {"id": "c", "net": "SIG", "layer": 1, "x1": 20.0, "y1": 0.0, "x2": 80.0, "y2": 0.0, "w": 6.0}
        self.assertAlmostEqual(net_length(lines, "SIG"), 100.0, places=3)
        cov2 = segment_covered({"x1": 0.0, "y1": 0.0, "x2": 120.0, "y2": 0.0}, lines, "SIG", 1)
        self.assertFalse(cov2["covered"])
        self.assertAlmostEqual(cov2["covered_mil"], 100.0, places=3)

    def test_classify_line_detects_collision(self):
        before = {"lines": {"g": {"id": "g", "net": "GND", "layer": 1, "x1": 50.0, "y1": -10.0,
                                  "x2": 50.0, "y2": 10.0, "w": 10.0}}}
        after = {"lines": {"g2": {"id": "g2", "net": "GND", "layer": 1, "x1": 50.0, "y1": -10.0,
                                  "x2": 50.0, "y2": 0.0, "w": 10.0}}}
        cls = classify_line(before, after, "SIG", 1, {"x1": 0.0, "y1": 0.0, "x2": 100.0, "y2": 0.0}, None)
        self.assertFalse(cls["ok"])
        self.assertEqual(cls["collision"][0]["net"], "GND")

    def test_compute_final_reconcile_and_states_equal(self):
        plan = plan_doc([finish_step(1)])
        be = SimBackend()
        be.create_line("SIG", 1, 0.0, 0.0, 10.0, 0.0, 6.0)
        st = be.state()
        j = {"baseline": {"nets": {}, "state": {"lines": {}, "vias": {}, "pours": {}}},
             "rounds": [{"status": "ok", "add": sorted(st["lines"]), "removed": []}]}
        fin = compute_final(plan, j, st)
        self.assertTrue(fin["reconcile"]["ok"])
        self.assertEqual(fin["reconcile"]["ledgerIds"], 1)
        same, diffs = states_equal(st, be.state())
        self.assertTrue(same)
        be.create_via("GND", 5.0, 5.0, 12.0, 24.0)
        same2, diffs2 = states_equal(st, be.state())
        self.assertFalse(same2)
        self.assertIn("vias", diffs2)


# ---------------------------------------------------------------- CLI

class TestCli(unittest.TestCase):
    def _run(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(argv)
        return rc, out.getvalue(), err.getvalue()

    def _write(self, d: Path, name: str, doc) -> str:
        p = d / name
        p.write_text(json.dumps(doc, ensure_ascii=False) if not isinstance(doc, str) else doc, encoding="utf-8")
        return str(p)

    def test_dry_run_no_file_written(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            plan_p = self._write(t, "plan.json", basic_plan())
            out_p = t / "journal.json"
            rc, out, _ = self._run(["route", plan_p, "--dry-run", "-o", str(out_p)])
            self.assertEqual(rc, 0)
            self.assertIn("route: dry-run", out)
            self.assertIn("step  1 route", out)
            self.assertIn("短桩+过孔", out)
            self.assertIn("pour", out)
            self.assertIn("收尾门禁", out)
            self.assertFalse(out_p.exists())

    def test_sim_route_writes_journal_and_validates(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            plan_p = self._write(t, "plan.json", basic_plan())
            rules_p = self._write(t, "rules.json", base_rules())
            out_p = t / "journal.json"
            chk_p = t / "check.json"
            rc, out, _ = self._run(["route", plan_p, "--rules", rules_p, "-o", str(out_p),
                                    "--check-out", str(chk_p)])
            self.assertEqual(rc, 0, out)
            self.assertIn("result: OK", out)
            self.assertIn("对账 OK", out)
            self.assertIn("gates: ratlines PASS | drc PASS | net_length NA | readback PASS | offline_check NA | manual TODO", out)
            j = json.loads(out_p.read_text(encoding="utf-8"))
            self.assertTrue(j["ok"])
            self.assertEqual(j["journalVersion"], "journal/0.2")
            self.assertFalse(chk_p.exists())  # sim 无快照，offline_check 为 NA → 不写 check 报告

    def test_stop_after_exit3_and_resume_without_canvas_fails(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            plan = plan_doc([route_step(1), route_step(2, net="SIG2"), finish_step(3)])
            plan_p = self._write(t, "plan.json", plan)
            out_p = t / "journal.json"
            rc, out, _ = self._run(["route", plan_p, "--stop-after", "1", "-o", str(out_p)])
            self.assertEqual(rc, 3, out)
            self.assertIn("INTERRUPTED", out)
            j = json.loads(out_p.read_text(encoding="utf-8"))
            self.assertTrue(j["interrupted"])
            self.assertFalse(j["ok"])
            # sim 每次是空画布，续跑必须因画布与账本不一致而拒绝（真实续跑用 --project/--session）
            rc2, out2, err2 = self._run(["route", plan_p, "--resume", "-o", str(out_p)])
            self.assertEqual(rc2, 1)
            self.assertIn("不一致", err2)

    def test_resume_requires_existing_journal(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            plan_p = self._write(t, "plan.json", basic_plan())
            rc, out, err = self._run(["route", plan_p, "--resume", "-o", str(t / "none.json")])
            self.assertEqual(rc, 2)
            self.assertIn("--resume 需要已有账本", err)

    def test_bad_plan_and_bad_paths_exit1(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            bad_plan = self._write(t, "bad.json", "{oops")
            rc, out, err = self._run(["route", bad_plan, "--dry-run"])
            self.assertEqual(rc, 1)
            self.assertIn("xianling route: 错误", err)
            plan_p = self._write(t, "plan.json", basic_plan())
            bad_paths = self._write(t, "paths.json", {"routes": {"99": [[0, 0], [1, 1]]}})
            rc, out, err = self._run(["route", plan_p, "--paths", bad_paths, "--dry-run"])
            self.assertEqual(rc, 1)
            self.assertIn("步序号", err)

    def test_dry_run_shows_paths_and_detour(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            ko = {"rule_id": "KEEPOUT-XTAL-01", "kind": "component", "action": "no_route",
                  "rect": [40.0, -10.0, 20.0, 20.0], "refs": ["X1"], "allow_nets": []}
            plan = plan_doc([route_step(1, waypoints=[[0.0, 0.0], [100.0, 0.0]]), finish_step(2)], keepouts=[ko])
            plan_p = self._write(t, "plan.json", plan)
            paths_p = self._write(t, "paths.json", {"routes": {"1": [[0.0, 0.0], [100.0, 0.0]]}})
            rc, out, _ = self._run(["route", plan_p, "--paths", paths_p, "--dry-run"])
            self.assertEqual(rc, 0)
            self.assertIn("[paths覆盖]", out)
            self.assertIn("[禁布绕行 1 处]", out)

    def test_project_and_session_mutually_exclusive(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            plan_p = self._write(t, "plan.json", basic_plan())
            rc, out, err = self._run(["route", plan_p, "--project", "a.eprj3", "--session", "s1"])
            self.assertEqual(rc, 2)
            self.assertIn("二选一", err)
            rc, out, err = self._run(["route", plan_p, "--apply-rules", "r.json"])
            self.assertEqual(rc, 2)
            self.assertIn("--apply-rules 需要同时给 --project", err)


if __name__ == "__main__":
    unittest.main()
