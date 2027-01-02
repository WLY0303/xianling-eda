#!/usr/bin/env python3
"""case03_rework 运行器：改一个网络（OUT）的走向 —— 先删后画 + 账本对账，并附「不删就叠画」反面对照。

用法（仓库根目录）：
    python examples/cases/case03_rework/run_rework.py \
        --out out/cases/case03/journal_rework.json \
        --check-out out/cases/case03/check_overlap.json

做什么：
1) 基线画布（内存 SimBackend）= baseline_state.json：555 旧板的 OUT 3 段旧铜；
2) 用 plan_rework.json（OUT 改线 1 步 + 收尾 1 步）+ paths_rework.json（新走向）跑 run_route：
   route 对每个 route 步**先删同网旧铜再画新线** → 账本 rounds = delete×3 + line×4，
   最终画布只剩新 4 段，reconcile ledger 4 ↔ canvas 4（missing/unexpected 空）；
3) 反面对照：对 board_overlap_raw.json（旧 3 段 + 新 4 段同时存在 = 没删旧线）跑
   `python -m xianling check` → OVERLAP-01 FAIL（共线重叠 70.0 / 94.5mil，fix 指回「先删后画」），exit 1。
   反面快照 exit=1 是**预期**（反例必须报 FAIL），本脚本照常返回 0。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xianling.route import SimBackend, load_paths, run_route  # noqa: E402


def _read(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _write(p: Path, doc: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="out/cases/case03/journal_rework.json", help="改线账本输出路径")
    ap.add_argument("--check-out", default="out/cases/case03/check_overlap.json", help="反面对照 check 报告输出路径")
    args = ap.parse_args(argv)

    rules = _read(HERE / "rules.json")
    plan = _read(HERE / "plan_rework.json")
    paths = load_paths(_read(HERE / "paths_rework.json"))
    baseline = _read(HERE / "baseline_state.json")
    state = {"lines": baseline["lines"], "vias": baseline.get("vias") or {}, "pours": baseline.get("pours") or {}}

    journal = run_route(plan, rules, SimBackend(state=state), paths=paths)
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    _write(out_path, journal)

    st = journal["steps"]
    rec = journal["final"]["reconcile"]
    print(f"rework: 账本 -> {out_path}（mode={journal['mode']}）")
    print(f"  step 1 route OUT: 完成 线 {st[0]['actions']['lines']} / 删旧 {st[0]['actions']['deleted']} / "
          f"重试 {st[0]['actions']['retries']} / 回退 {st[0]['actions']['rollbacks']}")
    print(f"  rounds: {len(journal['rounds'])}（delete {sum(1 for r in journal['rounds'] if r['op'] == 'delete')} / "
          f"line {sum(1 for r in journal['rounds'] if r['op'] == 'line')}），全部 ok = "
          f"{all(r['status'] == 'ok' for r in journal['rounds'])}")
    print(f"  baseline OUT 旧铜: {len(journal['baseline']['nets'].get('OUT', []))} 段 -> 最终画布: "
          f"{journal['final']['lineCount']} 段（旧铜残留 "
          f"{sum(1 for i in journal['baseline']['nets'].get('OUT', []) if i in journal['final']['state']['lines'])} 段）")
    print(f"  对账: {'OK' if rec['ok'] else 'FAIL'}（ledger {rec['ledgerIds']} ↔ canvas {rec['actualIds']}，"
          f"missing {len(rec['missing'])} / unexpected {len(rec['unexpected'])}）")

    # 反面对照：不删就叠画 → check 必报 OVERLAP-01 FAIL（exit 1 是预期）
    chk_out = Path(args.check_out)
    if not chk_out.is_absolute():
        chk_out = ROOT / chk_out
    chk_out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-m", "xianling", "check", str(HERE / "board_overlap_raw.json"),
           "--rules", str(HERE / "rules.json"), "--drc", str(HERE / "drc_zero.json"),
           "--json", "-o", str(chk_out)]
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    rep = _read(chk_out)
    ov = [it for it in rep["items"] if it["rule_id"] == "OVERLAP-01" and it["status"] == "FAIL"]
    print(f"反面（不删就叠画）: check exit={proc.returncode}（预期 1）/ overall {rep['overall']} / "
          f"OVERLAP-01 FAIL {len(ov)} 条")
    for it in ov:
        print(f"  - {it['message'][:96]}  fix: {it.get('fix', '')[:60]}")
    return 0 if journal["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
