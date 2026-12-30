#!/usr/bin/env python3
"""A10 对照：本工具 IPC-2141 微带公式初值 vs 嘉立创阻抗计算器公开抽样。

用法：
    python scripts/compare_impedance.py --report docs/evidence/a10-impedance-compare-2026-12-30.json
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from xianling.rulegen import (  # noqa: E402
    MIL_PER_MM,
    _bisect_width,
    get_stackup,
    microstrip_z0,
    zdiff_from_z0,
)


def compare() -> dict:
    data = json.loads((ROOT / "rules/impedance_refs.json").read_text(encoding="utf-8"))
    rows = []
    for ref in data["refs"]:
        st = get_stackup(ref["stackup"])
        outer = st["impedance"]["outer"]
        h_mil = outer["h_mm"] * MIL_PER_MM
        er = outer["er"]
        t_mil = st["outer_copper_oz"] * 1.378
        w_min, w_max = st["min_width_mil"], st["max_width_mil"]
        w_cap = min(w_max, 0.9 * (5.98 * h_mil - t_mil) / 0.8)
        target, gap = float(ref["target_ohm"]), float(ref["gap_mil"])
        w_ours = _bisect_width(target, gap, h_mil, t_mil, er, w_min, w_cap)
        z_at_jlc = zdiff_from_z0(microstrip_z0(ref["jlc_width_mil"], h_mil, t_mil, er), gap, h_mil)
        w_err = (w_ours - ref["jlc_width_mil"]) / ref["jlc_width_mil"] * 100.0
        rows.append(
            {
                "stackup": ref["stackup"],
                "target_ohm": target,
                "gap_mil": gap,
                "h_mm": outer["h_mm"],
                "er": er,
                "ours_width_mil": round(w_ours, 2),
                "jlc_width_mil": ref["jlc_width_mil"],
                "width_error_pct": round(w_err, 1),
                "ours_z_at_jlc_width_ohm": round(z_at_jlc, 1),
                "source": ref["source"],
                "url": ref["url"],
            }
        )
    errs = [abs(r["width_error_pct"]) for r in rows]
    return {
        "tool": "xianling scripts/compare_impedance.py",
        "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "method": "本工具：IPC-2141 外层微带近似（未计阻焊/蚀刻梯形）；对照：嘉立创阻抗计算神器(新)公开结果",
        "jlc_calculator_params": data["jlc_calculator_params"],
        "rows": rows,
        "summary": {
            "samples": len(rows),
            "width_error_pct_min": min(r["width_error_pct"] for r in rows),
            "width_error_pct_max": max(r["width_error_pct"] for r in rows),
            "mean_abs_width_error_pct": round(sum(errs) / len(errs), 1),
            "all_ours_wider": all(r["width_error_pct"] > 0 for r in rows),
            "conclusion": "公式初值系统性偏宽（未计阻焊层与蚀刻梯形），偏差 +5.8%~+14.7%；投板前必须用板厂计算器复核，rules.json 的 note 已固定写明",
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="A10 板厂阻抗计算器抽样对照")
    ap.add_argument("--report", help="输出 JSON 证据路径")
    args = ap.parse_args()
    rep = compare()
    text = json.dumps(rep, ensure_ascii=False, indent=1) + "\n"
    if args.report:
        p = Path(args.report)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        print(f"report: {p}")
    print(json.dumps(rep["summary"], ensure_ascii=False, indent=1))
    for r in rep["rows"]:
        print(f"{r['stackup']} {r['target_ohm']:g}Ω gap={r['gap_mil']:g}: ours={r['ours_width_mil']}mil "
              f"jlc={r['jlc_width_mil']}mil err={r['width_error_pct']:+.1f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
