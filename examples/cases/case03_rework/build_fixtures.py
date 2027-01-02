#!/usr/bin/env python3
"""case03 夹具生成器（可复现；从 examples/555 旧板与 555 施工计划派生，不改真实工程）。

在仓库根目录运行：
    python examples/cases/case03_rework/build_fixtures.py

生成（覆盖）本目录：
- plan_rework.json      : 从 examples/555/plan.json 取 OUT 改线步 + 收尾步并重排 seq 1..2；
- paths_rework.json     : OUT 新走向（与旧线共线：主干 94.5mil、水平 70mil 后分叉）；
- baseline_state.json   : 基线画布（内存）状态 = 555 旧板 OUT 3 段旧铜；
- board_overlap_raw.json: 反面对照快照 = 555 器件 + 旧 OUT 3 段 + 新 OUT 4 段（**不删旧段=叠画**）；
- drc_zero.json         : 原生 DRC 0 违规占位（555 旧板 examples/555/drc.json 本身 0 违规）。

依赖：本目录 rules.json 与 case01 由 `xianling rule` 生成的 rules.json 一致（VCC 1A → 12mil），
`plan_rework.json` 的 rulesDigest 与它匹配。
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent

NEWPATH = [[750.0, 344.5], [750.0, 250.0], [820.0, 250.0], [914.5, 344.5], [970.3, 344.5]]


def _dump(path: Path, doc: dict) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def main() -> int:
    plan = json.loads((ROOT / "examples/555/plan.json").read_text(encoding="utf-8"))
    steps = [copy.deepcopy(s) for s in plan["steps"]
             if (s["kind"] == "route" and s["net"] == "OUT") or s["kind"] == "finish"]
    if len(steps) != 2:
        raise SystemExit(f"预期从 555 plan 取到 OUT 改线 + finish 共 2 步，实际 {len(steps)} 步")
    for i, s in enumerate(steps, 1):
        s["seq"] = i
        s["depends_on"] = [1] if s["kind"] == "finish" else []
    rplan = {k: copy.deepcopy(v) for k, v in plan.items() if k not in ("steps", "summary")}
    rplan["steps"] = steps
    rplan["summary"] = {"note": "rework 夹具：只保留 OUT 改线 1 步 + 收尾门禁 1 步（seq 重排 1..2），其余字段沿用 555 plan"}
    _dump(HERE / "plan_rework.json", rplan)

    _dump(HERE / "paths_rework.json", {
        "note": "OUT 改线新走向：与旧线共用 (750,344.5)→(750,250) 主干与 (750,250)→(820,250) 一段后分叉；"
                "旧线不删就会共线重叠 94.5mil / 70mil",
        "routes": {"1": NEWPATH},
    })

    board = json.loads((ROOT / "examples/555/board.json").read_text(encoding="utf-8"))["board"]
    old_out = [ln for ln in board["lines"] if ln["net"] == "OUT"]
    if len(old_out) != 3:
        raise SystemExit(f"预期 555 旧板 OUT 3 段，实际 {len(old_out)} 段")
    state = {"note": "基线画布状态：只有 555 旧板的 OUT 3 段旧铜（其余网络未布，便于观察先删后画）",
             "lines": {}, "vias": {}, "pours": {}}
    for ln in old_out:
        state["lines"][ln["id"]] = {"id": ln["id"], "net": ln["net"], "layer": ln["layer"],
                                    "x1": float(ln["x1"]), "y1": float(ln["y1"]),
                                    "x2": float(ln["x2"]), "y2": float(ln["y2"]), "w": float(ln["width"])}
    _dump(HERE / "baseline_state.json", state)

    new_lines = [{"id": f"rework-new-{i + 1}", "net": "OUT", "layer": 1,
                  "x1": NEWPATH[i][0], "y1": NEWPATH[i][1],
                  "x2": NEWPATH[i + 1][0], "y2": NEWPATH[i + 1][1], "width": 10.0} for i in range(4)]
    _dump(HERE / "board_overlap_raw.json", {
        "source": {"projectFile": "555_rework_stale",
                   "note": "反面对照夹具：555 器件 + 旧 OUT 3 段铜 + 新 OUT 4 段（不删旧段=叠画）"},
        "board": {"project": board["project"], "components": board["components"],
                  "lines": old_out + new_lines, "vias": [], "outlines": board["outlines"],
                  "nets": board.get("nets", {})},
    })

    _dump(HERE / "drc_zero.json", {
        "source": "555 旧板自带原生 DRC：examples/555/drc.json groups/leaves 均为空（0 违规）",
        "violations": 0, "details": [],
    })
    print("case03 fixtures rebuilt: plan_rework.json / paths_rework.json / baseline_state.json / "
          "board_overlap_raw.json / drc_zero.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
