#!/usr/bin/env python3
"""线灵 · 最小链路冒烟（阶段 1 gate）

验证一条真实闭环：
    doctor → open 工程(临时副本) → 读工程/PCB → 打开并激活 PCB 文档
    → 画一段走线 → 回读确认 → save 落盘 → 删除 → 回读确认 → 关闭会话

用法：
    python scripts/smoke_minlink.py --src "<工程.eprj3 或所在目录>"
    python scripts/smoke_minlink.py --src "..." --report docs/evidence/smoke-2026-12-30.json
    python scripts/smoke_minlink.py --src "..." --keep        # 保留临时副本便于排查

退出码：0 = 全链 PASS；2 = 前置检查失败；3 = 链路步骤失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# ---------------------------------------------------------------- 常量 JS

JS_INFO = r"""
// open 返回时工程可能还没加载完：轮询直到能读到工程信息（最多 30 秒）
let info = null;
for (let i = 0; i < 60; i++) {
  info = await eda.dmt_Project.getCurrentProjectInfo();
  if (info && info.uuid) break;
  await new Promise(r => setTimeout(r, 500));
}
if (!info || !info.uuid) throw new Error('等待工程加载超时（30s）');
let pcbs = [];
for (let i = 0; i < 40; i++) {
  pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
  if (pcbs.length) break;
  await new Promise(r => setTimeout(r, 250));
}
return {
  project: { name: info.name, uuid: info.uuid },
  pcbs: pcbs.map(p => ({ name: p.name, uuid: p.uuid }))
};
"""

JS_OPEN_PCB = r"""
const a = __CLI__.args;
const tabId = await eda.dmt_EditorControl.openDocument(a.pcbUuid);
if (!tabId) throw new Error('openDocument 返回 undefined');
const activated = await eda.dmt_EditorControl.activateDocument(tabId);
const ready = await eda.dmt_EditorControl.waitForDocumentReady(a.pcbUuid, a.timeoutMs || 30000);
if (!ready) throw new Error('waitForDocumentReady 超时');
const lines = await eda.pcb_PrimitiveLine.getAll();
return { tabId, activated, ready, lineCount: lines ? lines.length : null };
"""

JS_CREATE = r"""
const a = __CLI__.args;
const before = await eda.pcb_PrimitiveLine.getAll();
const line = await eda.pcb_PrimitiveLine.create(a.net, a.layer, a.x, a.y, a.x + a.length, a.y, a.width, false);
if (!line) throw new Error('pcb_PrimitiveLine.create 返回 undefined');
const id = line.getState_PrimitiveId();
const after = await eda.pcb_PrimitiveLine.getAll();
return {
  id,
  lineCountBefore: before.length,
  lineCountAfter: after.length,
  foundById: after.some(l => l.getState_PrimitiveId() === id)
};
"""

JS_SAVE = r"""
const saved = await eda.pcb_Document.save();
await new Promise(r => setTimeout(r, __CLI__.args.waitMs || 2000));
return { saved };
"""

JS_DELETE = r"""
const a = __CLI__.args;
const deleted = await eda.pcb_PrimitiveLine.delete([a.id]);
const saved = await eda.pcb_Document.save();
await new Promise(r => setTimeout(r, a.waitMs || 2000));
const lines = await eda.pcb_PrimitiveLine.getAll();
return {
  deleted, saved,
  lineCount: lines.length,
  stillPresent: lines.some(l => l.getState_PrimitiveId() === a.id)
};
"""


# ---------------------------------------------------------------- 工具

def resolve_cli(explicit: str | None) -> str | None:
    """按 显式参数 → 环境变量 → PATH → 已知安装路径 顺序找可执行文件。"""
    cands: list[str] = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("XIANLING_EDA_CLI"):
        cands.append(os.environ["XIANLING_EDA_CLI"])
    for name in ("lceda-pro", "easyeda-pro", "lceda-pro.exe", "easyeda-pro.exe"):
        w = shutil.which(name)
        if w:
            cands.append(w)
    cands += [
        "D:/PCB/嘉立创v4/lceda-pro/lceda-pro.exe",
        "C:/Program Files/lceda-pro/lceda-pro.exe",
        "C:/Program Files/easyeda-pro/easyeda-pro.exe",
    ]
    for c in cands:
        p = Path(c)
        if not p.exists() and p.suffix == "":
            p = p.with_suffix(".exe")
        if p.exists():
            return p.as_posix()
    return None


def parse_envelope(stdout: str) -> dict:
    """从 CLI 输出里抠出 JSON 信封（容忍 Electron 噪声行）。"""
    text = stdout.strip()
    if not text:
        return {"ok": False, "error": {"code": "EMPTY_OUTPUT", "message": "stdout 为空"}}
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except json.JSONDecodeError:
        pass
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and "ok" in obj:
                    return obj
            except json.JSONDecodeError:
                continue
    return {"ok": False, "error": {"code": "UNPARSEABLE", "message": text[:300]}}


class Cli:
    def __init__(self, exe: str, tmpdir: Path):
        self.exe = exe
        self.tmpdir = tmpdir
        self._n = 0

    def raw(self, *args: str, timeout: float = 120) -> dict:
        proc = subprocess.run(
            [self.exe, *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
        )
        env = parse_envelope(proc.stdout)
        env.setdefault("_stderr", (proc.stderr or "")[:400])
        return env

    def invoke(self, session: str, code: str, args: dict | None = None,
               timeout: float = 120, budget_ms: int = 90000) -> dict:
        self._n += 1
        js = self.tmpdir / f"_op_{self._n}.js"
        js.write_text(code, encoding="utf-8")
        cmd = ["invoke", "--session", session, "--code-file", js.as_posix(),
               "--timeout", str(budget_ms)]
        if args is not None:
            cmd += ["--args", json.dumps(args, ensure_ascii=False)]
        return self.raw(*cmd, timeout=timeout)


def die(msg: str, code: int = 3) -> None:
    print(f"FAIL  {msg}")
    sys.exit(code)


def main() -> int:
    ap = argparse.ArgumentParser(description="线灵 最小链路冒烟：open → 读 → 写一段线 → 回读 → 保存 → 删除")
    ap.add_argument("--cli", help="lceda-pro 可执行文件路径（默认自动探测）")
    ap.add_argument("--src", required=True, help="测试工程：.eprj3 文件路径，或包含它的工程目录")
    ap.add_argument("--keep", action="store_true", help="保留临时副本")
    ap.add_argument("--report", help="把结果 JSON 写到该路径")
    ap.add_argument("--x", type=float, default=50000, help="测试走线起点 X (mil)")
    ap.add_argument("--y", type=float, default=50000, help="测试走线起点 Y (mil)")
    ap.add_argument("--length", type=float, default=600, help="测试走线长度 (mil)")
    ap.add_argument("--width", type=float, default=10, help="测试走线线宽 (mil)")
    ap.add_argument("--layer", type=int, default=1, help="铜层：1=顶层 2=底层")
    ap.add_argument("--net", default="", help="网络名（默认空网络）")
    args = ap.parse_args()

    report: dict = {"tool": "xianling smoke_minlink", "date": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "steps": {}, "pass": False}

    # ---- 1. 找 CLI
    exe = resolve_cli(args.cli)
    if not exe:
        die("找不到 lceda-pro / easyeda-pro 可执行文件，请用 --cli 指定", 2)
    report["cli"] = exe
    print(f"[0] CLI = {exe}")

    # ---- 2. 定位工程并复制副本
    src = Path(args.src)
    if src.is_file() and src.suffix == ".eprj3":
        proj_file, proj_dir = src, src.parent
    elif src.is_dir():
        found = sorted(src.glob("*.eprj3"))
        if len(found) != 1:
            die(f"{src} 下应恰好有 1 个 .eprj3，实际 {len(found)} 个", 2)
        proj_file, proj_dir = found[0], src
    else:
        die(f"--src 不存在: {src}", 2)

    work = Path(tempfile.mkdtemp(prefix="xianling_smoke_"))
    copy_dir = work / proj_dir.name
    shutil.copytree(proj_dir, copy_dir)
    copy_file = copy_dir / proj_file.name
    print(f"[1] 工程副本 = {copy_file.as_posix()}")
    report["project"] = {"src": proj_file.as_posix(), "copy": copy_file.as_posix()}

    cli = Cli(exe, work)
    session = None
    rc = 3
    try:
        # ---- 3. doctor
        doc = cli.raw("doctor", timeout=40)
        val = doc.get("value", {}) if doc.get("ok") else {}
        ok_pre = bool(doc.get("ok") and val.get("connected") and val.get("versionMatch"))
        report["steps"]["doctor"] = {"ok": ok_pre, "bridgeVersion": val.get("bridgeVersion"),
                                     "connected": val.get("connected"), "versionMatch": val.get("versionMatch")}
        print(f"[2] doctor: connected={val.get('connected')} versionMatch={val.get('versionMatch')} bridge={val.get('bridgeVersion')}")
        if not ok_pre:
            die(f"客户端桥未就绪: {json.dumps(doc, ensure_ascii=False)[:300]}", 2)

        # ---- 4. open（临时副本）
        env = cli.raw("open", "--path", copy_file.as_posix(), "--headless", "true", timeout=300)
        if not env.get("ok"):
            die(f"open 失败: {json.dumps(env, ensure_ascii=False)[:300]}", 3)
        session = env["value"]["sessionId"]
        report["steps"]["open"] = {"ok": True, "sessionId": session, "mode": env["value"].get("mode"),
                                   "durationMs": env.get("durationMs")}
        print(f"[3] open: session={session} mode={env['value'].get('mode')} ({env.get('durationMs')}ms)")

        # ---- 5. 读工程与 PCB 列表
        env = cli.invoke(session, JS_INFO)
        if not env.get("ok") or not env.get("value", {}).get("pcbs"):
            die(f"读取工程信息失败: {json.dumps(env, ensure_ascii=False)[:300]}", 3)
        info = env["value"]
        pcb = info["pcbs"][0]
        report["steps"]["info"] = {"ok": True, "project": info["project"],
                                   "pcbs": info["pcbs"]}
        print(f"[4] 工程 = {info['project']['name']}  PCB = {[p['name'] for p in info['pcbs']]}")

        # ---- 6. 打开并激活 PCB 文档（画布 API 前置）
        env = cli.invoke(session, JS_OPEN_PCB, {"pcbUuid": pcb["uuid"], "timeoutMs": 30000})
        if not env.get("ok") or not env.get("value", {}).get("ready"):
            die(f"打开/激活 PCB 失败: {json.dumps(env, ensure_ascii=False)[:300]}", 3)
        op = env["value"]
        report["steps"]["open_pcb"] = {"ok": True, **{k: op[k] for k in ("activated", "ready", "lineCount")}}
        print(f"[5] 激活 PCB 文档: ready={op['ready']} 现有走线 {op['lineCount']} 段")

        # ---- 7. 画一段走线并回读
        env = cli.invoke(session, JS_CREATE, {"net": args.net, "layer": args.layer, "x": args.x,
                                              "y": args.y, "length": args.length, "width": args.width})
        if not env.get("ok"):
            die(f"create 失败: {json.dumps(env, ensure_ascii=False)[:300]}", 3)
        cr = env["value"]
        if not cr.get("foundById"):
            die("create 成功但回读找不到该 primitiveId", 3)
        report["steps"]["create"] = {"ok": True, **cr}
        print(f"[6] 落笔: id={cr['id']}  {cr['lineCountBefore']} → {cr['lineCountAfter']} 段  回读命中={cr['foundById']}")

        # ---- 8. save 落盘，并核对磁盘文件
        env = cli.invoke(session, JS_SAVE, {"waitMs": 2000})
        saved = bool(env.get("ok") and env.get("value", {}).get("saved"))
        on_disk = False
        deadline = time.time() + 10
        pcb_dir = copy_dir / "pcb"
        while time.time() < deadline and not on_disk:
            for f in pcb_dir.glob("*.epcb2"):
                try:
                    if cr["id"] in f.read_text(encoding="utf-8", errors="ignore"):
                        on_disk = True
                        break
                except OSError:
                    pass
            if not on_disk:
                time.sleep(0.5)
        report["steps"]["save"] = {"ok": saved, "idOnDisk": on_disk}
        print(f"[7] save={saved}  磁盘出现该 id={on_disk}")
        if not saved:
            die("pcb_Document.save() 失败", 3)

        # ---- 9. 删除并回读
        env = cli.invoke(session, JS_DELETE, {"id": cr["id"], "waitMs": 2000})
        if not env.get("ok"):
            die(f"delete 失败: {json.dumps(env, ensure_ascii=False)[:300]}", 3)
        dl = env["value"]
        report["steps"]["delete"] = {"ok": not dl.get("stillPresent") and dl.get("lineCount") == cr["lineCountBefore"],
                                     **dl}
        print(f"[8] 删除: deleted={dl['deleted']} 回读仍在={dl['stillPresent']} 现有 {dl['lineCount']} 段")
        if dl.get("stillPresent") or dl.get("lineCount") != cr["lineCountBefore"]:
            die("删除后回读仍存在该走线或段数未恢复", 3)

        report["pass"] = True
        rc = 0
        print("PASS  最小链路闭环通过（open → 读 → 写 → 回读 → save → 删除 → 回读）")
    finally:
        if session:
            close = cli.raw("session", "close", "--session", session, "--destroy", timeout=60)
            report["steps"]["close"] = {"ok": bool(close.get("ok")), "status": close.get("value", {}).get("status")}
            print(f"[9] 关闭会话: {close.get('value', {}).get('status', close.get('error'))}")
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
        else:
            print(f"临时副本保留在: {work}")
        if args.report:
            rp = Path(args.report)
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"报告写入: {rp}")
    return rc


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    sys.exit(main())
