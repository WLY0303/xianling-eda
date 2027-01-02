#!/usr/bin/env python3
"""case02 反例夹具生成器（可复现；从 case01 真实输入派生，不改任何真实快照）。

在仓库根目录运行：
    python examples/cases/case02_violation/build_fixtures.py

生成（覆盖）本目录下 4 个夹具 + 1 个 DRC 占位：

- board_thin_vcc.json : 555 真实最终板快照（case01/basic board_final.json）上**仅**把 VCC 8 段走线
                        宽度从 12mil 改成 0.2mm（=7.874mil），其余一字不动；
- rules_3a.json       : 用 xianling.rulegen.build_rules 按 VCC=3.0A 生成（要求 54mil）；
- rules_decap.json    : 最小 3 网络合成反例板的规则（+5V 1A=12mil / GND 10mil / SIG 6mil）；
- board_decap_far.json: 合成最小板：U1 + 去耦电容 C1 故意放在距 U1.1(+5V) 430mil 处
                        （> 150mil 阈值）；其余几何（45° 折点/间距/线宽/悬空/重叠）保持干净，
                        让 check 只报 PLACE-DECAP-01 一条 WARN；
- drc_zero.json       : 原生 DRC 0 违规占位（事实来源：route-555 真实 EDA 收尾门禁 drc PASS 0 违规，
                        见 docs/evidence/route-555-2027-01-01.json）。
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xianling.rulegen import build_rules  # noqa: E402

THIN_MM = 0.2
THIN_MIL = round(THIN_MM / 0.0254, 3)  # 7.874


def _dump(path: Path, doc: dict) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def _pad(num, net, x, y, w=10.0, h=10.0):
    return {"padNumber": str(num), "net": net, "x": x, "y": y, "w": w, "h": h, "shape": "RECT", "through": False}


def _comp(des, pads, x, y, name="", fp=""):
    return {"designator": des, "name": name, "footprint": fp, "value": "", "x": x, "y": y, "pads": pads}


def _line(i, net, x1, y1, x2, y2, w):
    return {"id": i, "net": net, "layer": 1, "x1": x1, "y1": y1, "x2": x2, "y2": y2, "width": w}


def build_thin_vcc() -> None:
    src = json.loads((ROOT / "examples/cases/case01_basic/board_final.json").read_text(encoding="utf-8"))
    snap = copy.deepcopy(src)
    snap["source"] = dict(src.get("source") or {})
    snap["source"]["note"] = (f"反例夹具（case02）：555 真实最终板上仅把 VCC 走线宽改 0.2mm={THIN_MIL}mil，其余不动；"
                              "由 build_fixtures.py 从 case01_basic/board_final.json 派生")
    n = 0
    for ln in snap["board"]["lines"]:
        if ln.get("net") == "VCC":
            ln["width"] = THIN_MIL
            n += 1
    if n != 8:
        raise SystemExit(f"预期 VCC 8 段走线，实际 {n} 段；555 夹具可能被改动")
    _dump(HERE / "board_thin_vcc.json", snap)

    netlist = json.loads((ROOT / "examples/cases/case01_basic/netlist.json").read_text(encoding="utf-8"))
    rules3 = build_rules(netlist, "jlc-2l-1.6", currents={"VCC": 3.0})
    _dump(HERE / "rules_3a.json", rules3)


def build_decap() -> None:
    p5, gn = 12.0, 10.0
    lines = [
        # +5V：U1.1（100,100）向上绕 y=30 到 C1.1（500,100），两端 45° 倒角
        _line("P5a", "+5V", 100, 100, 100, 40, p5),
        _line("P5b", "+5V", 100, 40, 110, 30, p5),
        _line("P5c", "+5V", 110, 30, 490, 30, p5),
        _line("P5d", "+5V", 490, 30, 500, 40, p5),
        _line("P5e", "+5V", 500, 40, 500, 100, p5),
        # GND：U1.2（160,100）向下绕 y=170 到 C1.2（560,100），四角 45° 倒角
        _line("Ga", "GND", 160, 100, 160, 160, gn),
        _line("Gb", "GND", 160, 160, 170, 170, gn),
        _line("Gc", "GND", 170, 170, 550, 170, gn),
        _line("Ge", "GND", 550, 170, 560, 160, gn),
        _line("Gd", "GND", 560, 160, 560, 100, gn),
        # SIG：U1.3（220,100）→ R1.1（300,100）
        _line("S1", "SIG", 220, 100, 300, 100, 6.0),
    ]
    board = {
        "source": {"projectFile": "decap_far_synthetic",
                   "note": "合成反例夹具（case02）：最小 3 网络板，去耦电容 C1 故意放在距 U1.1(+5V) 430mil 处；"
                           "其余几何保持干净（45° 折点 / 间距 / 线宽 / 无悬空 / 无重叠）"},
        "board": {
            "project": {"name": "decap_far"},
            "components": [
                _comp("U1", [_pad(1, "+5V", 100, 100), _pad(2, "GND", 160, 100), _pad(3, "SIG", 220, 100)],
                      130, 100, "IC", "SOP-8"),
                _comp("C1", [_pad(1, "+5V", 500, 100), _pad(2, "GND", 560, 100)], 530, 100, "100nF", "0603"),
                _comp("R1", [_pad(1, "SIG", 300, 100)], 300, 100, "1kΩ", "0603"),
            ],
            "lines": lines,
            "vias": [],
            "outlines": [],
            "nets": {},
        },
    }
    _dump(HERE / "board_decap_far.json", board)

    rules = {
        "schemaVersion": "rules/0.1",
        "process": {"name": "decap-fixture", "layers": 2, "copper_oz": 1.0,
                    "min_width_mil": 3.5, "min_spacing_mil": 6.0, "min_drill_mil": 12.0},
        "rules": [
            {"net": "GND", "class": "ground", "width_mil": 10.0, "spacing_mil": 6.0,
             "via": {"drill_mil": 12.0, "diameter_mil": 24.0}, "rule_ids": ["CLASS-GND-POUR"], "reason": "地"},
            {"net": "+5V", "class": "power", "width_mil": 12.0, "spacing_mil": 6.0, "current_a": 1.0,
             "via": {"drill_mil": 16.0, "diameter_mil": 28.0}, "rule_ids": ["CLASS-PWR-MIN"], "reason": "电源"},
            {"net": "SIG", "class": "signal", "width_mil": 6.0, "spacing_mil": 6.0,
             "via": {"drill_mil": 12.0, "diameter_mil": 24.0}, "rule_ids": ["CLASS-SIG-W"], "reason": "信号"},
        ],
    }
    _dump(HERE / "rules_decap.json", rules)

    _dump(HERE / "drc_zero.json", {
        "source": "555 最终板真实 DRC：route-555 真实 EDA 收尾门禁 drc PASS 0 违规"
                  "（docs/evidence/route-555-2027-01-01.json leg2）；反例只看线宽/去耦规则，DRC 取 0 违规占位",
        "violations": 0,
        "details": [],
    })


def main() -> int:
    build_thin_vcc()
    build_decap()
    print(f"case02 fixtures rebuilt: board_thin_vcc.json (VCC width={THIN_MIL}mil) / rules_3a.json / "
          "board_decap_far.json / rules_decap.json / drc_zero.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
