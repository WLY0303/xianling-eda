#!/usr/bin/env python3
"""线灵 W5 可运行案例断言运行器：一次跑通 3 个离线案例并逐项断言（不需要 EDA 客户端）。

用法（仓库根目录，Python ≥3.11，无第三方依赖）：
    python examples/cases/run_cases.py                 # 跑全部 3 个案例 + 断言；全过 exit 0
    python examples/cases/run_cases.py -k case02       # 只跑名字含 case02 的
    python examples/cases/run_cases.py --report out/w5_cases.json   # 另存机器可读报告（证据）
    python examples/cases/run_cases.py --record        # 重新录制 examples/expected/ 快照（维护用）

每个案例两层断言：
1) 语义门禁（写死在本文件 `assert_*` 里，人可读）：退出码、四态 overall、关键字段/Fix 文案；
2) 快照比对：产出的 JSON 与 `examples/expected/<case>/` 里已审阅的预期 JSON 逐值相等。

输出目录：out/cases/<case>/（可用 --out 改；每次先清掉该案例的输出子目录再跑）。
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXPECTED = ROOT / "examples/expected"

# ---------------------------------------------------------------------------- 小工具


def _read(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _dump(p: Path, doc) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")


def _argpath(p: Path) -> str:
    """把产出路径转成命令行参数里的相对路径（POSIX 斜杠）。"""
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def diff_json(a, b, path: str = "") -> str | None:
    """逐值比对，返回第一处差异描述；完全相等返回 None。"""
    if type(a) is not type(b) and not (isinstance(a, (int, float)) and isinstance(b, (int, float))):
        return f"{path or '/'}: 类型 {type(a).__name__} != {type(b).__name__}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a:
                return f"{path}/{k}: 预期之外多出"
            if k not in b:
                return f"{path}/{k}: 缺失"
            d = diff_json(a[k], b[k], f"{path}/{k}")
            if d:
                return d
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: 长度 {len(a)} != {len(b)}"
        for i, (x, y) in enumerate(zip(a, b)):
            d = diff_json(x, y, f"{path}[{i}]")
            if d:
                return d
        return None
    if a != b:
        return f"{path or '/'}: {a!r} != {b!r}"
    return None


class CaseRun:
    def __init__(self, name: str, out_root: Path, record: bool):
        self.name = name
        self.out_dir = out_root / name
        self.record = record
        self.steps: list[dict] = []
        self.checks: list[dict] = []
        self.ok = True

    # -- 执行一条可复制的命令并核对退出码 --
    def run(self, step_id: str, argv: list[str], expect_exit: int) -> int:
        proc = subprocess.run([sys.executable, *argv], cwd=str(ROOT), capture_output=True,
                              text=True, encoding="utf-8")
        passed = proc.returncode == expect_exit
        self.steps.append({"id": step_id, "cmd": "python " + " ".join(argv), "exit": proc.returncode,
                           "expectExit": expect_exit, "ok": passed,
                           "stdoutTail": [ln for ln in proc.stdout.splitlines() if ln.strip()][-4:]})
        if not passed:
            self.ok = False
            self.steps[-1]["stderrTail"] = proc.stderr.splitlines()[-6:]
        return proc.returncode

    # -- 快照比对 + 可记录 --
    def expect_file(self, produced: Path, expected_rel: str) -> None:
        got = _read(produced)
        exp_path = ROOT / expected_rel
        if self.record:
            _dump(exp_path, got)
            self.checks.append({"id": f"expected:{expected_rel}", "ok": True, "note": "recorded"})
            return
        if not exp_path.exists():
            self.ok = False
            self.checks.append({"id": f"expected:{expected_rel}", "ok": False, "note": "缺少预期文件"})
            return
        d = diff_json(got, _read(exp_path))
        good = d is None
        if not good:
            self.ok = False
        self.checks.append({"id": f"expected:{expected_rel}", "ok": good, "note": d or "逐值相等"})

    def check(self, cid: str, cond: bool, note: str = "") -> None:
        if not cond:
            self.ok = False
        self.checks.append({"id": cid, "ok": bool(cond), "note": note})
        return None


def _items(rep: dict, rule_id: str, status: str | None = None) -> list[dict]:
    return [it for it in rep["items"] if it["rule_id"] == rule_id and (status is None or it["status"] == status)]


# ---------------------------------------------------------------------------- case01


def case01_basic(cr: CaseRun) -> None:
    """正例：rule → plan → route(离线 sim 演练) → check(真实最终板快照 + 真实账本 DRC 门禁)，DRC 无 FAIL。"""
    o = _argpath(cr.out_dir)
    cr.run("rule", ["-m", "xianling", "rule", "examples/cases/case01_basic/netlist.json", "--stackup", "jlc-2l-1.6",
                    "--currents", '{"VCC":1.0}', "-o", f"{o}/rules.json"], 0)
    cr.run("plan", ["-m", "xianling", "plan", f"{o}/rules.json", "--board", "examples/cases/case01_basic/board.json",
                    "-o", f"{o}/plan.json", "--emit-playbook", f"{o}/playbook.json"], 0)
    cr.run("route", ["-m", "xianling", "route", f"{o}/plan.json", "--rules", f"{o}/rules.json",
                     "--paths", "examples/cases/case01_basic/paths.json", "-o", f"{o}/journal.json"], 0)
    cr.run("check", ["-m", "xianling", "check", "examples/cases/case01_basic/board_final.json",
                     "--rules", f"{o}/rules.json", "--journal", "examples/cases/case01_basic/journal_live_drc.json",
                     "--json", "-o", f"{o}/check.json"], 0)

    for fn in ("rules.json", "plan.json", "playbook.json", "journal.json", "check.json"):
        cr.expect_file(cr.out_dir / fn, f"examples/expected/case01_basic/{fn}")

    rules = _read(cr.out_dir / "rules.json")
    rbn = {r["net"]: r for r in rules["rules"]}
    cr.check("rules:7-nets", len(rules["rules"]) == 7, f"{len(rules['rules'])} nets")
    cr.check("rules:VCC-power-12mil-1A",
             rbn["VCC"]["class"] == "power" and rbn["VCC"]["width_mil"] == 12.0 and rbn["VCC"].get("current_a") == 1.0,
             f"VCC={rbn['VCC']['class']} {rbn['VCC']['width_mil']}mil {rbn['VCC'].get('current_a')}A")
    cr.check("rules:classes", sorted(r["class"] for r in rules["rules"]).count("signal") == 5 and
             any(r["class"] == "ground" for r in rules["rules"]), "power 1 / signal 5 / ground 1")

    plan = _read(cr.out_dir / "plan.json")
    sm = plan["summary"]
    cr.check("plan:11-steps", sm["steps"] == 11 and sm["steps_by_kind"] == {"route": 6, "via": 3, "pour": 1, "finish": 1},
             json.dumps(sm["steps_by_kind"], ensure_ascii=False))
    cr.check("plan:reproducible-digest", plan["rulesDigest"] == "sha256:b5467c21e3f0710b" and
             plan["boardDigest"] == "sha256:d1cd80407621b6a8", f"{plan['rulesDigest']} / {plan['boardDigest']}")

    j = _read(cr.out_dir / "journal.json")
    fin, rec = j["final"], j["final"]["reconcile"]
    cr.check("route:mode-sim", j["mode"] == "sim", j["mode"])
    cr.check("route:11-steps-done", j["ok"] and all(s["status"] == "done" for s in j["steps"]) and len(j["steps"]) == 11,
             f"{sum(1 for s in j['steps'] if s['status'] == 'done')}/11 done")
    cr.check("route:final-35-3-1", (fin["lineCount"], fin["viaCount"], fin["pourCount"]) == (35, 3, 1),
             f"lines {fin['lineCount']} / vias {fin['viaCount']} / pours {fin['pourCount']}")
    cr.check("route:reconcile-39-39", rec["ok"] and rec["ledgerIds"] == 39 and rec["actualIds"] == 39 and
             not rec["missing"] and not rec["unexpected"], f"ledger {rec['ledgerIds']} ↔ canvas {rec['actualIds']}")
    cr.check("route:no-retry-no-rollback", all(s["actions"]["retries"] == 0 and s["actions"]["rollbacks"] == 0 for s in j["steps"]),
             "重试 0 / 回退 0")

    rep = _read(cr.out_dir / "check.json")
    cr.check("check:overall-PASS", rep["overall"] == "PASS" and rep["counts"] == {"PASS": 9, "WARN": 0, "FAIL": 0, "UNKNOWN": 0},
             json.dumps(rep["counts"], ensure_ascii=False))
    cr.check("check:native-drc-0", rep["nativeDrc"].get("provided") is True and rep["nativeDrc"].get("violations") == 0,
             "DRC 0 违规（来自 555 真实落板账本收尾门禁）")
    cr.check("check:no-FAIL-item", not [it for it in rep["items"] if it["status"] in ("FAIL", "UNKNOWN")], "无 FAIL/UNKNOWN 条目")


# ---------------------------------------------------------------------------- case02


def case02_violation(cr: CaseRun) -> None:
    """反例：① 3A 电源线压到 0.2mm（7.874mil）必须 FAIL 并给修正线宽；② 去耦电容远离 IC 必须 WARN 并给挪件建议。"""
    c2 = "examples/cases/case02_violation"
    o_thin, o_decap = cr.out_dir / "check_thin_vcc.json", cr.out_dir / "check_decap_far.json"
    o_thin.parent.mkdir(parents=True, exist_ok=True)
    rel_thin, rel_decap = _argpath(o_thin), _argpath(o_decap)

    cr.run("check:thin-vcc", ["-m", "xianling", "check", f"{c2}/board_thin_vcc.json", "--rules", f"{c2}/rules_3a.json",
                              "--drc", f"{c2}/drc_zero.json", "--json", "-o", rel_thin], 1)
    cr.run("check:decap-far", ["-m", "xianling", "check", f"{c2}/board_decap_far.json", "--rules", f"{c2}/rules_decap.json",
                               "--drc", f"{c2}/drc_zero.json", "--json", "-o", rel_decap], 0)

    cr.expect_file(o_thin, "examples/expected/case02_violation/check_thin_vcc.json")
    cr.expect_file(o_decap, "examples/expected/case02_violation/check_decap_far.json")

    rep = _read(o_thin)
    cr.check("thin:overall-FAIL-exit1", rep["overall"] == "FAIL", json.dumps(rep["counts"], ensure_ascii=False))
    wc = _items(rep, "WIDTH-CURRENT-01", "FAIL")
    wr = _items(rep, "WIDTH-RULE-01", "FAIL")
    cr.check("thin:WIDTH-CURRENT-01-FAIL", len(wc) == 1 and "7.874mil" in wc[0]["message"] and "54mil" in wc[0]["message"],
             wc[0]["message"][:80] if wc else "missing")
    cr.check("thin:fix-gives-54mil", bool(wc) and "≥54mil" in (wc[0].get("fix") or ""), (wc[0].get("fix") or "")[:60] if wc else "")
    cr.check("thin:WIDTH-RULE-01-FAIL", len(wr) == 1 and "54mil" in (wr[0].get("fix") or ""), (wr[0].get("fix") or "")[:60] if wr else "")
    cr.check("thin:no-other-FAIL", rep["counts"]["FAIL"] == 2 and rep["counts"]["UNKNOWN"] == 0,
             json.dumps(rep["counts"], ensure_ascii=False))

    rep2 = _read(o_decap)
    cd = _items(rep2, "PLACE-DECAP-01", "WARN")
    cr.check("decap:overall-WARN", rep2["overall"] == "WARN" and rep2["counts"] == {"PASS": 8, "WARN": 1, "FAIL": 0, "UNKNOWN": 0},
             json.dumps(rep2["counts"], ensure_ascii=False))
    cr.check("decap:PLACE-DECAP-01-WARN-430mil", len(cd) == 1 and "C1" in cd[0]["message"] and "430.0mil" in cd[0]["message"],
             cd[0]["message"][:80] if cd else "missing")
    cr.check("decap:fix-suggests-100mil", bool(cd) and "100mil" in (cd[0].get("fix") or "") and "U1.1" in (cd[0].get("fix") or ""),
             (cd[0].get("fix") or "")[:70] if cd else "")
    cr.check("decap:no-FAIL", rep2["counts"]["FAIL"] == 0 and rep2["counts"]["UNKNOWN"] == 0,
             json.dumps(rep2["counts"], ensure_ascii=False))


# ---------------------------------------------------------------------------- case03


def case03_rework(cr: CaseRun) -> None:
    """改线：先删后画 + 账本对账；反面对照：不删就叠画 → check OVERLAP-01 必报 FAIL。"""
    c3 = "examples/cases/case03_rework"
    jout, cout = cr.out_dir / "journal_rework.json", cr.out_dir / "check_overlap.json"
    cr.out_dir.mkdir(parents=True, exist_ok=True)
    rel_j, rel_c = _argpath(jout), _argpath(cout)
    cr.run("rework", [f"{c3}/run_rework.py", "--out", rel_j, "--check-out", rel_c], 0)

    cr.expect_file(jout, "examples/expected/case03_rework/journal_rework.json")
    cr.expect_file(cout, "examples/expected/case03_rework/check_overlap.json")

    j = _read(jout)
    st = j["steps"][0]
    fin, rec = j["final"], j["final"]["reconcile"]
    old_ids = j["baseline"]["nets"].get("OUT", [])
    cr.check("rework:baseline-3-old", len(old_ids) == 3, f"{len(old_ids)} 段旧铜")
    cr.check("rework:delete-then-draw", st["status"] == "done" and st["actions"]["deleted"] == 3 and st["actions"]["lines"] == 4,
             f"删旧 {st['actions']['deleted']} / 画新 {st['actions']['lines']}")
    cr.check("rework:rounds-delete+4line",
             len(j["rounds"]) == 5 and j["rounds"][0]["op"] == "delete" and
             sum(1 for r in j["rounds"] if r["op"] == "delete") == 1 and
             sum(1 for r in j["rounds"] if r["op"] == "line") == 4 and all(r["status"] == "ok" for r in j["rounds"]),
             f"{len(j['rounds'])} 轮（首轮 delete）全 ok")
    cr.check("rework:old-copper-gone", all(i not in fin["state"]["lines"] for i in old_ids) and fin["lineCount"] == 4,
             f"最终 {fin['lineCount']} 段，旧铜残留 0")
    cr.check("rework:reconcile-4-4", rec["ok"] and rec["ledgerIds"] == 4 and rec["actualIds"] == 4 and
             not rec["missing"] and not rec["unexpected"], f"ledger {rec['ledgerIds']} ↔ canvas {rec['actualIds']}")

    rep = _read(cout)
    ov = _items(rep, "OVERLAP-01", "FAIL")
    cr.check("overlap:FAIL-exit1", rep["overall"] == "FAIL" and len(ov) == 2, f"OVERLAP-01 FAIL {len(ov)} 条 / {rep['overall']}")
    msgs = " | ".join(it["message"] for it in ov)
    cr.check("overlap:70-and-94.5mil", "70.0mil" in msgs and "94.5mil" in msgs, msgs[:110])
    cr.check("overlap:fix-says-delete-first", all("先删后画" in (it.get("fix") or "") for it in ov) and bool(ov),
             (ov[0].get("fix") or "")[:50] if ov else "")
    cr.check("overlap:no-spacing-noise", not [it for it in rep["items"] if it["rule_id"] == "SPACING-01" and it["status"] == "FAIL"],
             "反例只报重叠+折角，不混入间距噪声")


# ---------------------------------------------------------------------------- 主流程

ALL = ["case01_basic", "case02_violation", "case03_rework"]
RUNNERS = {"case01_basic": case01_basic, "case02_violation": case02_violation, "case03_rework": case03_rework}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="线灵 W5 案例运行器（3 个离线案例 + 断言）")
    ap.add_argument("-k", dest="filter", help="只跑名字包含该子串的案例")
    ap.add_argument("--out", default=str(ROOT / "out/cases"), help="产出目录（默认 out/cases）")
    ap.add_argument("--report", help="把运行报告 JSON 写到该路径")
    ap.add_argument("--record", action="store_true", help="重新录制 examples/expected/（维护用）")
    args = ap.parse_args(argv)

    out_root = Path(args.out)
    if not out_root.is_absolute():
        out_root = ROOT / out_root
    names = [n for n in ALL if not args.filter or args.filter in n]
    if not names:
        print(f"没有匹配的案例：{args.filter}", file=sys.stderr)
        return 2

    results, all_ok = [], True
    for name in names:
        cr = CaseRun(name, out_root, args.record)
        if cr.out_dir.exists() and not args.record:
            shutil.rmtree(cr.out_dir)
        cr.out_dir.mkdir(parents=True, exist_ok=True)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            RUNNERS[name](cr)
        tail = [ln for ln in buf.getvalue().splitlines() if ln.strip()][-3:]
        all_ok = all_ok and cr.ok
        bad = [c for c in cr.checks if not c["ok"]]
        print(f"[{'PASS' if cr.ok else 'FAIL'}] {name}: {len(cr.checks) - len(bad)}/{len(cr.checks)} 项断言通过")
        for s in cr.steps:
            mark = "ok" if s["ok"] else "FAIL"
            print(f"    step {s['id']:<18} exit={s['exit']} (预期 {s['expectExit']}) {mark}")
        for c in bad:
            print(f"    ✗ {c['id']}: {c['note']}")
        for ln in tail:
            print(f"    · {ln}")
        results.append({"case": name, "ok": cr.ok, "steps": cr.steps,
                        "checks": cr.checks, "checksPassed": sum(1 for c in cr.checks if c["ok"]),
                        "checksTotal": len(cr.checks)})

    passed = sum(1 for r in results if r["ok"])
    print(f"\n结果：{passed}/{len(results)} 个案例通过" + ("（录入了 examples/expected/）" if args.record else ""))
    if args.report:
        rp = Path(args.report)
        if not rp.is_absolute():
            rp = ROOT / rp
        _dump(rp, {"tool": "examples/cases/run_cases.py", "python": sys.version.split()[0],
                   "cases": results, "passed": passed, "total": len(results), "ok": all_ok})
        print(f"report -> {rp}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
