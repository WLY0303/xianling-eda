#!/usr/bin/env python3
"""按客户端配置文件「原样」拉起线灵 MCP 服务并验证 —— 不用安装对应客户端也能证明配置可用。

识别方式（看顶层键）：
    .vscode/mcp.json  顶层 "servers"      → VS Code / GitHub Copilot
    .cursor/mcp.json  顶层 "mcpServers"   → Cursor
    .roo/mcp.json     顶层 "mcpServers"   → Roo Code
    .mcp.json         顶层 "mcpServers"   → Claude Code 等项目级 mcp.json

每份配置做三件事（经真实 stdio JSON-RPC，纯标准库）：
    1. initialize 握手             → serverInfo.name 必须是 "xianling"
    2. tools/list                  → 必须恰好 7 个 xianling_* 工具
    3. tools/call xianling_classify_nets（netlist=examples/usbhub/netlist.json）
                                   → 返回 ok=true 且 counts 与预期一致（power 4 / diff 10 / clock 2 / signal 3 / ground 1）

解析规则：`${workspaceFolder}` 替换为仓库根；command 为 python/python3 时替换为当前解释器 sys.executable
（保证用的是装了 mcp 的那个）。其余 command/args/cwd/env 一律按配置文件原样使用。

用法（仓库根目录，纯标准库，无需 pip install mcp —— 但被测服务端需要 mcp）：
    python scripts/check_client_configs.py
    python scripts/check_client_configs.py --report docs/evidence/client-configs-2027-01-02.json
    python scripts/check_client_configs.py --config path/to/mcp.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIGS = [".vscode/mcp.json", ".cursor/mcp.json", ".roo/mcp.json"]
EXPECTED_TOOLS = [
    "xianling_read_board", "xianling_classify_nets", "xianling_rule", "xianling_apply_rules",
    "xianling_plan", "xianling_check", "xianling_route",
]
EXPECTED_COUNTS = {"power": 4, "signal": 3, "ground": 1, "clock": 2, "diff": 10}


def _subst(s: str) -> str:
    return s.replace("${workspaceFolder}", ROOT.as_posix())


def load_entry(path: Path) -> tuple[str, str, dict]:
    """返回 (顶层键, 服务名, 服务条目)。"""
    d = json.loads(path.read_text(encoding="utf-8"))
    for key in ("servers", "mcpServers", "context_servers"):
        if isinstance(d.get(key), dict) and d[key]:
            name = "xianling" if "xianling" in d[key] else next(iter(d[key]))
            return key, name, d[key][name]
    raise SystemExit(f"{path}: 找不到 servers / mcpServers / context_servers")


def _spawn_argv(entry: dict) -> tuple[list[str], str, dict]:
    cmd = _subst(str(entry["command"]))
    if cmd in ("python", "python3"):
        cmd = sys.executable
    argv = [cmd] + [_subst(str(a)) for a in entry.get("args", [])]
    cwd = _subst(str(entry.get("cwd", ROOT)))
    env = dict(os.environ)
    for k, v in (entry.get("env") or {}).items():
        env[str(k)] = _subst(str(v))
    return argv, cwd, env


def check_one(path: Path) -> dict:
    top_key, name, entry = load_entry(path)
    argv, cwd, env = _spawn_argv(entry)
    rec: dict = {"config": path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path),
                 "topKey": top_key, "server": name, "argv": argv, "cwd": cwd,
                 "checks": [], "ok": False}
    p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    killer = threading.Timer(30.0, lambda: p.poll() is None and p.kill())
    killer.daemon = True
    killer.start()
    try:
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                        "clientInfo": {"name": "check_client_configs", "version": "0.1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "xianling_classify_nets",
                        "arguments": {"netlist": "examples/usbhub/netlist.json"}}},
        ]
        for m in msgs:
            p.stdin.write(json.dumps(m, ensure_ascii=False) + "\n")
        p.stdin.flush()
        replies: dict[int, dict] = {}
        deadline = time.time() + 30
        while time.time() < deadline and len(replies) < 3:
            line = p.stdout.readline()
            if not line:
                if p.poll() is not None:
                    break
                continue
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if isinstance(obj.get("id"), int):
                replies[obj["id"]] = obj
    finally:
        killer.cancel()
        try:
            p.kill()
        except Exception:
            pass
        err = ""
        try:
            err = (p.stderr.read() or "").strip()[:300]
        except Exception:
            pass

    def add(check: str, ok: bool, detail: str) -> None:
        rec["checks"].append({"check": check, "ok": bool(ok), "detail": detail})

    r1 = replies.get(1, {})
    si = (r1.get("result") or {}).get("serverInfo") or {}
    add("initialize", si.get("name") == "xianling", f"serverInfo.name={si.get('name')!r}")
    r2 = replies.get(2, {})
    tools = [t.get("name") for t in ((r2.get("result") or {}).get("tools") or [])]
    add("tools=7", tools == EXPECTED_TOOLS, ", ".join(str(t) for t in tools) or f"无响应 err={r2.get('error')}")
    r3 = replies.get(3, {})
    payload: dict = {}
    try:
        payload = json.loads(((r3.get("result") or {}).get("content") or [{}])[0].get("text", "{}"))
    except Exception:
        payload = {}
    counts = payload.get("counts") or {}
    add("tools/call xianling_classify_nets", payload.get("ok") is True and counts == EXPECTED_COUNTS,
        f"counts={counts}" + (f"；stderr={err}" if err and not payload.get("ok") else ""))
    rec["ok"] = all(c["ok"] for c in rec["checks"])
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="验证客户端 MCP 配置文件（真实 stdio 握手 + 列工具 + 调一次工具）")
    ap.add_argument("--config", action="append", help="指定配置文件（可多次；默认仓库自带 3 份）")
    ap.add_argument("--report", help="把结果写成 JSON 报告")
    args = ap.parse_args(argv)

    paths = [Path(c) for c in args.config] if args.config else [ROOT / c for c in DEFAULT_CONFIGS]
    results = []
    for p in paths:
        p = p if p.is_absolute() else (ROOT / p)
        if not p.exists():
            print(f"[SKIP] {p} 不存在")
            continue
        r = check_one(p)
        results.append(r)
        tag = "PASS" if r["ok"] else "FAIL"
        print(f"[{tag}] {r['config']}  ({r['topKey']} → {r['server']})")
        for c in r["checks"]:
            print(f"    {'ok ' if c['ok'] else 'BAD'} {c['check']}: {c['detail']}")

    passed = sum(1 for r in results if r["ok"])
    print(f"\n配置验证：{passed}/{len(results)} 通过")
    report = {
        "tool": "check_client_configs", "date": time.strftime("%Y-%m-%d %H:%M:%S"),
        "root": ROOT.as_posix(), "python": sys.executable,
        "expectedTools": EXPECTED_TOOLS, "expectedCounts": EXPECTED_COUNTS,
        "ok": passed == len(results) and bool(results), "passed": passed, "total": len(results),
        "configs": results,
    }
    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"report -> {out}")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
