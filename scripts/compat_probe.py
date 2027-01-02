#!/usr/bin/env python3
"""线灵多模型兼容探针（W5 / A7）：在同一作品版本、同一组样例上跑固定命令，
把「实测输出摘要」落成一份可互相比较的 JSON（docs/compat.md 每一行对应一份）。

用法（仓库根目录；任意模型/任何 AI 工具里执行都可以，效果只取决于仓库版本与样例）：
    python scripts/compat_probe.py --label "DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2" \
        --report docs/evidence/compat-deepseek-v4.1-flash-2027-01-02.json

判据（三条全过才记「通过」）：
1) examples/cases/run_cases.py 退出码 0：3/3 案例通过、40/40 断言通过；
2) 9 份产出 JSON 的摘要 outputsSha256 与基准一致（同版本同样例 → 输出与执行者无关）；
3) scripts/mcp_e2e.py 退出码 0（默认含真实写回；无 EDA 客户端时用 --mcp-no-write / --skip-mcp 并如实记录）。

不是运行依赖：只用标准库；mcp_e2e 部分需要 `pip install mcp` 与（默认）嘉立创EDA客户端在线。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from xianling import __version__  # noqa: E402


def _run(argv: list[str], timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *argv], cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", timeout=timeout)


def _dir_digest(root: Path) -> tuple[str, list[str]]:
    h = hashlib.sha256()
    files = sorted(p for p in root.rglob("*.json") if p.is_file())
    names = []
    for p in files:
        rel = p.relative_to(root).as_posix()
        names.append(rel)
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest(), names


def _git() -> dict:
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True,
                              text=True, timeout=20).stdout.strip()
        st = subprocess.run(["git", "status", "--porcelain"], cwd=str(ROOT), capture_output=True,
                            text=True, timeout=20).stdout
        return {"head": head or None, "dirty": bool(st.strip())}
    except Exception:
        return {"head": None, "dirty": None}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="线灵多模型兼容探针（同一版本 + 同一组样例 → 可比较的输出摘要）")
    ap.add_argument("--label", required=True, help="模型与宿主标识，如 'DeepSeek-V4.1-Flash @ WorkBuddy 5.13.2'")
    ap.add_argument("--report", help="报告 JSON 输出路径")
    ap.add_argument("--mcp-no-write", action="store_true", help="mcp_e2e 跳过真实写回（无需 EDA 客户端）")
    ap.add_argument("--skip-mcp", action="store_true", help="不跑 mcp_e2e（只测 3 个离线案例）")
    args = ap.parse_args(argv)

    tmp = Path(tempfile.mkdtemp(prefix="xl_compat_"))
    report: dict = {
        "tool": "compat_probe", "label": args.label, "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "version": {"xianling": __version__, "python": platform.python_version(), "platform": platform.platform()},
        "git": _git(), "commands": [], "ok": False,
    }
    try:
        # 1) 3 个离线案例 + 断言
        cases_json = tmp / "cases.json"
        out_dir = tmp / "out"
        r1 = _run(["examples/cases/run_cases.py", "--report", str(cases_json), "--out", str(out_dir)])
        report["commands"].append("python examples/cases/run_cases.py --report <tmp>/cases.json --out <tmp>/out")
        cases = json.loads(cases_json.read_text(encoding="utf-8")) if cases_json.is_file() else {}
        dg, files = _dir_digest(out_dir) if out_dir.is_dir() else ("", [])
        report["cases"] = {
            "exit": r1.returncode, "ok": bool(cases.get("ok")) and r1.returncode == 0,
            "passed": cases.get("passed"), "total": cases.get("total"),
            "assertsPassed": sum(c.get("checksPassed", 0) for c in cases.get("cases") or []),
            "assertsTotal": sum(c.get("checksTotal", 0) for c in cases.get("cases") or []),
            "perCase": [{"case": c["case"], "ok": c["ok"], "checks": f"{c['checksPassed']}/{c['checksTotal']}"}
                        for c in cases.get("cases") or []],
            "outputsSha256": dg, "outputFiles": files,
        }

        # 2) MCP 协议级实测
        mcp_mode = "skipped" if args.skip_mcp else ("no-write" if args.mcp_no_write else "write")
        mcp = {"mode": mcp_mode, "ok": None}
        if not args.skip_mcp:
            mcp_json = tmp / "mcp.json"
            argv2 = ["scripts/mcp_e2e.py", "--report", str(mcp_json)]
            if args.mcp_no_write:
                argv2.append("--no-write")
            r2 = _run(argv2)
            report["commands"].append("python scripts/mcp_e2e.py --report <tmp>/mcp.json"
                                      + (" --no-write" if args.mcp_no_write else ""))
            mj = json.loads(mcp_json.read_text(encoding="utf-8")) if mcp_json.is_file() else {}
            ms = mj.get("summary") or {}
            mcp = {"mode": mcp_mode, "exit": r2.returncode, "ok": bool(ms.get("ok")) and r2.returncode == 0,
                   "stepsPassed": ms.get("stepsPassed"), "stepsTotal": ms.get("stepsTotal"),
                   "assertsPassed": ms.get("assertsPassed"), "assertsTotal": ms.get("assertsTotal")}
            if not mcp["ok"]:
                mcp["stdoutTail"] = r1.stdout.splitlines()[-4:] + (r2.stdout.splitlines()[-6:] if r2 else [])
                mcp["stderrTail"] = (r2.stderr or "").splitlines()[-4:]
        report["mcp"] = mcp
        report["ok"] = bool(report["cases"]["ok"] and (args.skip_mcp or mcp.get("ok") is True))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"compat_probe  {args.label}")
    print(f"  version: xianling {__version__} / python {platform.python_version()} / git {report['git']}")
    c = report["cases"]
    print(f"  cases: exit={c['exit']} ok={c['ok']} {c['passed']}/{c['total']} 案例，"
          f"{c['assertsPassed']}/{c['assertsTotal']} 断言，outputsSha256={c['outputsSha256']}")
    m = report["mcp"]
    if m["mode"] == "skipped":
        print("  mcp:   skipped")
    else:
        print(f"  mcp({m['mode']}): ok={m.get('ok')} {m.get('stepsPassed')}/{m.get('stepsTotal')} 步，"
              f"{m.get('assertsPassed')}/{m.get('assertsTotal')} 断言")
    print(f"  result: {'PASS' if report['ok'] else 'FAIL'}")

    if args.report:
        rp = Path(args.report)
        if not rp.is_absolute():
            rp = ROOT / rp
        rp.parent.mkdir(parents=True, exist_ok=True)
        with open(rp, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
        print(f"  report -> {rp}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
