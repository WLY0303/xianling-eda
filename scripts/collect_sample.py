#!/usr/bin/env python3
"""线灵 · 采集真实板样本（只读）

把一块真实 .eprj3 工程回读成线灵后续要消费的 JSON 样本：
    examples/board.json     板快照：器件(含焊盘网络) / 走线 / 过孔 / 板框 / 网络名
    examples/netlist.json   pcb_Net.getNetlist() 解析后的网表（含 designRule / netClass / 差分 / 等长组）
    examples/drc.json       原生 DRC 结果（分组原样 + 扁平化违规项）

用法：
    python scripts/collect_sample.py --src "<工程.eprj3 或所在目录>" --out examples
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from smoke_minlink import Cli, resolve_cli  # noqa: E402

JS_BOARD = r"""
const a = __CLI__.args;
let info = null;
for (let i = 0; i < 60; i++) { info = await eda.dmt_Project.getCurrentProjectInfo(); if (info && info.uuid) break; await new Promise(r => setTimeout(r, 500)); }
let pcbs = [];
for (let i = 0; i < 80; i++) { pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || []; if (pcbs.length) break; await new Promise(r => setTimeout(r, 250)); }
const pcb = a.pcbUuid ? pcbs.find(p => p.uuid === a.pcbUuid) : pcbs[0];
const tabId = await eda.dmt_EditorControl.openDocument(pcb.uuid);
await eda.dmt_EditorControl.activateDocument(tabId);
const ready = await eda.dmt_EditorControl.waitForDocumentReady(pcb.uuid, 30000);
if (!ready) throw new Error('PCB 文档未就绪');

const comps = await eda.pcb_PrimitiveComponent.getAll();
const lines = await eda.pcb_PrimitiveLine.getAll();
const vias = await eda.pcb_PrimitiveVia.getAll();
const polys = await eda.pcb_PrimitivePolyline.getAll();
const nets = await eda.pcb_Net.getAllNetsName();

const toPoly = (pg) => {
  if (Array.isArray(pg)) return pg;
  try { return JSON.parse(JSON.stringify(pg)); } catch (e) { return String(pg); }
};

return {
  project: { name: info.name, uuid: info.uuid },
  pcbs: pcbs.map(p => ({ name: p.name, uuid: p.uuid })),
  pcb: { name: pcb.name, uuid: pcb.uuid },
  components: comps.map(c => {
    const fp = c.getState_Footprint();
    return {
      designator: c.getState_Designator(),
      name: c.getState_Name(),
      footprint: fp ? fp.name : null,
      footprintUuid: fp ? fp.uuid : null,
      x: c.getState_X(), y: c.getState_Y(),
      rotation: c.getState_Rotation(), layer: c.getState_Layer(),
      supplierId: c.getState_SupplierId() || '',
      pads: (c.getState_Pads() || []).map(p => ({ padNumber: p.padNumber, net: p.net, primitiveId: p.primitiveId }))
    };
  }),
  lines: lines.map(l => ({
    id: l.getState_PrimitiveId(), net: l.getState_Net(), layer: l.getState_Layer(),
    x1: l.getState_StartX(), y1: l.getState_StartY(), x2: l.getState_EndX(), y2: l.getState_EndY(),
    width: l.getState_LineWidth()
  })),
  vias: vias.map(v => ({
    id: v.getState_PrimitiveId(), net: v.getState_Net(), x: v.getState_X(), y: v.getState_Y(),
    hole: v.getState_HoleDiameter(), diameter: v.getState_Diameter(), type: v.getState_ViaType()
  })),
  outlines: polys.map(p => ({
    id: p.getState_PrimitiveId(), net: p.getState_Net(), layer: p.getState_Layer(),
    width: p.getState_LineWidth(), polygon: toPoly(p.getState_Polygon())
  })),
  nets
};
"""

JS_NET_DRC = r"""
const netlist = await eda.pcb_Net.getNetlist();
const drc = await eda.pcb_Drc.check(true, false, true);
return { netlist, drc };
"""


def flatten_drc(node, out):
    if isinstance(node, list):
        for n in node:
            flatten_drc(n, out)
    elif isinstance(node, dict):
        if "list" in node:
            flatten_drc(node["list"], out)
        else:
            out.append(node)


def main() -> int:
    ap = argparse.ArgumentParser(description="采集真实板样本到 examples/")
    ap.add_argument("--src", required=True, help=".eprj3 文件或所在目录")
    ap.add_argument("--out", default="examples", help="输出目录（默认 examples）")
    ap.add_argument("--pcb", default=None, help="只采指定 uuid 的 PCB（默认第一块）")
    args = ap.parse_args()

    exe = resolve_cli(None)
    if not exe:
        print("FAIL 找不到 lceda-pro", file=sys.stderr)
        return 2
    src = Path(args.src)
    proj_file = src if src.is_file() else next(iter(sorted(src.glob("*.eprj3"))), None)
    if not proj_file or not proj_file.exists():
        print(f"FAIL 找不到工程: {src}", file=sys.stderr)
        return 2

    work = Path(tempfile.mkdtemp(prefix="xianling_sample_"))
    copy_dir = work / proj_file.parent.name
    shutil.copytree(proj_file.parent, copy_dir)
    copy_file = copy_dir / proj_file.name

    cli = Cli(exe, work)
    session = None
    try:
        env = cli.raw("open", "--path", copy_file.as_posix(), "--headless", "true", timeout=300)
        if not env.get("ok"):
            print("FAIL open:", env.get("error"), file=sys.stderr)
            return 3
        session = env["value"]["sessionId"]

        env = cli.invoke(session, JS_BOARD, {"pcbUuid": args.pcb}, timeout=180, budget_ms=150000)
        if not env.get("ok"):
            print("FAIL 采板失败:", env.get("error"), file=sys.stderr)
            return 3
        board = env["value"]

        env = cli.invoke(session, JS_NET_DRC, timeout=180, budget_ms=150000)
        if not env.get("ok"):
            print("FAIL 采网表/DRC 失败:", env.get("error"), file=sys.stderr)
            return 3
        net_raw = env["value"]["netlist"]
        drc_raw = env["value"]["drc"]

        netlist = json.loads(net_raw) if isinstance(net_raw, str) else net_raw
        leaves: list = []
        flatten_drc(drc_raw, leaves)

        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        meta = {
            "source": {"projectFile": proj_file.name, "collectedAt": time.strftime("%Y-%m-%d %H:%M:%S")},
            "note": "由 scripts/collect_sample.py 从真实工程只读回读得到；原工程未被修改（在临时副本上打开）。",
        }
        (out / "board.json").write_text(json.dumps({**meta, "board": board}, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "netlist.json").write_text(json.dumps({**meta, "netlist": netlist}, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "drc.json").write_text(json.dumps({**meta, "groups": drc_raw, "leaves": leaves}, ensure_ascii=False, indent=1), encoding="utf-8")

        print(f"PASS 样本写入 {out.as_posix()}/")
        print(f"  器件 {len(board['components'])} | 走线 {len(board['lines'])} | 过孔 {len(board['vias'])} | 折线 {len(board['outlines'])} | 网络 {len(board['nets'])}")
        print(f"  网表 keys={list(netlist.keys()) if isinstance(netlist, dict) else type(netlist)}")
        print(f"  DRC 组 {len(drc_raw)} | 违规项 {len(leaves)}")
        return 0
    finally:
        if session:
            cli.raw("session", "close", "--session", session, "--destroy", timeout=60)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    sys.exit(main())
