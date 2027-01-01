"""W4.5 单测：已有工程接续 —— 工程定位（locate_project）+ 工程树整理（normalize_listing）+ 选板（select_board）。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from xianling.project import ProjectError, listing_text, locate_project, normalize_listing, select_board


def _raw_two_boards() -> dict:
    """模拟 JS_INFO 的真实返回（工程树两块板 + 当前聚焦在「线灵梁山」）。"""
    return {
        "project": {"name": "/四层板", "friendlyName": "四层板", "uuid": "proj-uuid"},
        "boards": [
            {"board": "梁山", "boardUuid": "", "schematic": {"name": "Schematic", "uuid": "s1",
                                                              "pages": [{"uuid": "p1", "name": "core"}, {"uuid": "p2", "name": "interface"}]},
             "pcb": {"name": "PCB", "uuid": "pcb-a"}},
            {"board": "线灵梁山", "boardUuid": "", "schematic": {"name": "Schematic_1", "uuid": "s2",
                                                                  "pages": [{"uuid": "p3", "name": "core"}, {"uuid": "p4", "name": "interface"}]},
             "pcb": {"name": "PCB_1", "uuid": "pcb-b"}},
        ],
        "pcbs": [{"name": "PCB", "uuid": "pcb-a", "board": "梁山"}, {"name": "PCB_1", "uuid": "pcb-b", "board": "线灵梁山"}],
        "currentPcb": {"name": "PCB_1", "uuid": "pcb-b", "board": "线灵梁山"},
        "currentBoard": {"board": "线灵梁山", "boardUuid": "board-b"},
    }


def _boards_raw(*names: str) -> dict:
    """只给板名的极简工程树（每个板带一块 PCB，无当前聚焦）。"""
    boards, pcbs = [], []
    for i, n in enumerate(names):
        boards.append({"board": n, "schematic": {"name": f"S{i}", "uuid": f"s{i}", "pages": []},
                       "pcb": {"name": f"PCB_{i}", "uuid": f"pcb-{i}"}})
        pcbs.append({"name": f"PCB_{i}", "uuid": f"pcb-{i}", "board": n})
    return {"project": {"name": "P", "uuid": "u"}, "boards": boards, "pcbs": pcbs, "currentPcb": None, "currentBoard": None}


class TestLocateProject(unittest.TestCase):
    def test_project_file_direct(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "四层板.eprj2"
            f.write_bytes(b"x")
            self.assertEqual(locate_project(str(f)), f.as_posix())
            self.assertEqual(locate_project(f"  {f}  "), f.as_posix())

    def test_project_file_bad_suffix(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.txt"
            f.write_text("x", encoding="utf-8")
            with self.assertRaises(ProjectError) as ctx:
                locate_project(str(f))
            self.assertIn("不是工程文件", str(ctx.exception))

    def test_dir_with_single_project(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "x.eprj3").write_bytes(b"x")
            self.assertEqual(locate_project(d), (Path(d) / "x.eprj3").as_posix())

    def test_dir_scan_one_level_down(self):
        with tempfile.TemporaryDirectory() as d:
            sub = Path(d) / "深一层"
            sub.mkdir()
            (sub / "y.eprj2").write_bytes(b"x")
            self.assertEqual(locate_project(d), (sub / "y.eprj2").as_posix())

    def test_dir_empty_or_missing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ProjectError) as ctx:
                locate_project(d)
            self.assertIn("没有工程文件", str(ctx.exception))
            with self.assertRaises(ProjectError) as ctx2:
                locate_project(str(Path(d) / "不存在"))
            self.assertIn("工程路径不存在", str(ctx2.exception))

    def test_dir_multiple_projects_listed(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.eprj2").write_bytes(b"x")
            (Path(d) / "b.eprj2").write_bytes(b"x")
            with self.assertRaises(ProjectError) as ctx:
                locate_project(d)
            self.assertIn("多个工程文件", str(ctx.exception))
            self.assertIn("a.eprj2", str(ctx.exception))

    def test_blank(self):
        with self.assertRaises(ProjectError):
            locate_project("   ")


class TestNormalizeListing(unittest.TestCase):
    def test_two_boards_with_active(self):
        L = normalize_listing(_raw_two_boards())
        self.assertEqual(L["schemaVersion"], "boards/0.1")
        self.assertEqual(L["project"], {"name": "/四层板", "friendlyName": "四层板", "uuid": "proj-uuid"})
        self.assertEqual([b["board"] for b in L["boards"]], ["梁山", "线灵梁山"])
        self.assertEqual(L["boards"][1]["pcb"], {"name": "PCB_1", "uuid": "pcb-b"})
        self.assertEqual(len(L["boards"][1]["schematic"]["pages"]), 2)
        self.assertEqual(L["currentPcb"], {"name": "PCB_1", "uuid": "pcb-b", "board": "线灵梁山"})
        self.assertEqual(L["currentBoard"], {"board": "线灵梁山", "boardUuid": "board-b"})

    def test_board_uuid_backfilled_only_for_current_board(self):
        L = normalize_listing(_raw_two_boards())
        self.assertEqual(L["boards"][0]["boardUuid"], "")      # 工程树不带板 uuid：不猜
        self.assertEqual(L["boards"][1]["boardUuid"], "board-b")  # 当前聚焦板可由 getCurrentBoardInfo 补上

    def test_free_pcb_kept_out_of_boards(self):
        raw = _raw_two_boards()
        raw["pcbs"].append({"name": "PCB_free", "uuid": "pcb-x", "board": ""})
        L = normalize_listing(raw)
        self.assertEqual(len(L["boards"]), 2)                     # 游离 PCB 不冒充板子
        self.assertEqual(len(L["pcbs"]), 3)
        self.assertEqual(L["pcbs"][2], {"name": "PCB_free", "uuid": "pcb-x", "board": ""})

    def test_pcb_without_board_entry_filled_from_pcbs(self):
        raw = _raw_two_boards()
        raw["boards"][0]["pcb"] = None
        L = normalize_listing(raw)
        self.assertEqual(L["boards"][0]["pcb"], {"name": "PCB", "uuid": "pcb-a"})

    def test_board_without_pcb_stays_none(self):
        raw = _boards_raw("空板")
        raw["boards"][0]["pcb"] = None
        raw["pcbs"] = []
        L = normalize_listing(raw)
        self.assertIsNone(L["boards"][0]["pcb"])

    def test_dedupe_and_garbage(self):
        raw = {"project": None, "boards": [
            {"board": "A", "pcb": {"name": "P", "uuid": "u1"}},
            {"board": "仍A", "pcb": {"name": "P", "uuid": "u1"}},
            {"board": "", "pcb": None},
            "garbage",
        ], "pcbs": [{"name": "P", "uuid": "u1", "board": "A"}], "currentPcb": {}, "currentBoard": None}
        L = normalize_listing(raw)
        self.assertEqual(len(L["boards"]), 1)
        self.assertEqual(L["boards"][0]["board"], "A")
        self.assertIsNone(L["currentPcb"])
        self.assertEqual(L["project"]["uuid"], "")
        self.assertEqual(normalize_listing(None)["boards"], [])


class TestSelectBoard(unittest.TestCase):
    def setUp(self):
        self.L = normalize_listing(_raw_two_boards())

    def test_default_takes_active_board(self):
        got = select_board(self.L)
        self.assertEqual(got["board"], "线灵梁山")
        self.assertEqual(got["pcb"], {"name": "PCB_1", "uuid": "pcb-b"})
        self.assertEqual(got["how"], "active")

    def test_no_active_single_board_used(self):
        L = normalize_listing(_boards_raw("唯一板"))
        got = select_board(L)
        self.assertEqual((got["board"], got["how"]), ("唯一板", "only"))

    def test_multi_boards_no_active_refuses_to_pick_first(self):
        L = normalize_listing(_boards_raw("甲", "乙"))
        with self.assertRaises(ProjectError) as ctx:
            select_board(L)
        msg = str(ctx.exception)
        self.assertIn("不能默默挑第一块", msg)
        self.assertIn("甲", msg)
        self.assertIn("乙", msg)

    def test_board_exact_then_substring(self):
        got = select_board(self.L, board="梁山", pcb=None)
        # 「梁山」同时是「线灵梁山」的子串：精确匹配优先，唯一命中
        self.assertEqual((got["board"], got["how"]), ("梁山", "board"))
        self.assertEqual(got["pcb"]["name"], "PCB")
        got2 = select_board(self.L, board="线灵")
        self.assertEqual((got2["board"], got2["how"]), ("线灵梁山", "board"))

    def test_board_not_found_lists_candidates(self):
        with self.assertRaises(ProjectError) as ctx:
            select_board(self.L, board="没有这块")
        self.assertIn("可选", str(ctx.exception))
        self.assertIn("线灵梁山", str(ctx.exception))

    def test_board_ambiguous_substring(self):
        L = normalize_listing(_boards_raw("主板A", "主板B"))
        with self.assertRaises(ProjectError) as ctx:
            select_board(L, board="主板")
        self.assertIn("不唯一", str(ctx.exception))

    def test_pcb_select_maps_back_to_board(self):
        got = select_board(self.L, pcb="PCB_1")
        self.assertEqual((got["board"], got["how"], got["pcb"]["uuid"]), ("线灵梁山", "pcb", "pcb-b"))

    def test_pcb_not_found(self):
        with self.assertRaises(ProjectError) as ctx:
            select_board(self.L, pcb="PCB_9")
        self.assertIn("没有PCB", str(ctx.exception).replace(" ", ""))

    def test_board_and_pcb_same_board_ok(self):
        got = select_board(self.L, board="线灵梁山", pcb="PCB_1")
        self.assertEqual((got["board"], got["how"]), ("线灵梁山", "board+pcb"))

    def test_board_and_pcb_mismatch_rejected(self):
        with self.assertRaises(ProjectError) as ctx:
            select_board(self.L, board="梁山", pcb="PCB_1")
        self.assertIn("不是同一块板", str(ctx.exception))

    def test_free_pcb_rejected(self):
        raw = _raw_two_boards()
        raw["pcbs"].append({"name": "游离", "uuid": "pcb-g", "board": ""})
        L = normalize_listing(raw)
        with self.assertRaises(ProjectError) as ctx:
            select_board(L, pcb="游离")
        self.assertIn("游离", str(ctx.exception))

    def test_board_without_pcb_rejected(self):
        raw = _boards_raw("空板", "有板")
        raw["boards"][0]["pcb"] = None
        raw["pcbs"] = [p for p in raw["pcbs"] if p["uuid"] != "pcb-0"]
        L = normalize_listing(raw)
        with self.assertRaises(ProjectError) as ctx:
            select_board(L, board="空板")
        self.assertIn("还没有 PCB 文档", str(ctx.exception))

    def test_empty_project(self):
        with self.assertRaises(ProjectError) as ctx:
            select_board(normalize_listing({"project": {}, "boards": [], "pcbs": []}))
        self.assertIn("没有板子", str(ctx.exception))

    def test_selected_result_shape(self):
        got = select_board(self.L)
        self.assertEqual(sorted(got.keys()), ["board", "boardUuid", "how", "pcb", "schematic"])
        self.assertEqual(got["boardUuid"], "board-b")
        self.assertEqual(got["schematic"]["name"], "Schematic_1")
        self.assertEqual(got["pcb"]["uuid"], "pcb-b")


class TestListingText(unittest.TestCase):
    def test_text_marks_active_and_target(self):
        L = normalize_listing(_raw_two_boards())
        txt = listing_text(L, select_board(L, board="梁山"))
        self.assertIn("project: 四层板", txt)
        self.assertIn("boards: 2", txt)
        self.assertIn("[当前聚焦]", txt)
        self.assertIn("← 本次目标", txt)
        self.assertIn("selected: 板「梁山」 → PCB「PCB」 (依据: board)", txt)

    def test_text_board_without_pcb(self):
        raw = _boards_raw("空板")
        raw["boards"][0]["pcb"] = None
        raw["pcbs"] = []
        txt = listing_text(normalize_listing(raw))
        self.assertIn("（无 PCB）", txt)


if __name__ == "__main__":
    unittest.main()
