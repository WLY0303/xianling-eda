"""线灵 · 嘉立创EDA 画布桥（lceda-pro CLI 封装）。

只做两件事：**逐条动作**（画一段线 / 打一个过孔 / 建一块铺铜 / 删除 / 保存）与**回读**。
不调用 `autoRouting()`、不导 DSN/SES；每个动作都返回动作前后的画布快照（lines/vias/pours），
由调用方（route 执行器）按 primitiveId 集合对账。

实测依据（docs/cli-notes.md）：
- 写盘必须显式 `pcb_Document.save()`（§5）；删除是写墓碑（§6）；回读以 `getAll()` 为准；
- 交点会被原生切段并改写 primitiveId（§7），所以对账按 id 集合 + 切段豁免；
- 线几何取值：`getState_StartX/StartY/EndX/EndY/LineWidth`；过孔：`getState_X/Y/HoleDiameter/Diameter`；
  焊盘：`getState_X/Y/Pad/Net/Layer/PadNumber/Hole`（无位号 getter，按 primitiveId 前缀归属器件）；
- `getRatlines` 的 `limit` 必须是 1..1000 的整数；`pcb_Drc.check(true,false,true)` 无违规时返回 `[]`。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


class EdaError(RuntimeError):
    """CLI/画布交互失败。"""


def resolve_cli(explicit: str | None = None) -> str | None:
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
    text = (stdout or "").strip()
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
    """lceda-pro 子进程封装。"""

    def __init__(self, exe: str, workdir: Path | None = None):
        self.exe = exe
        self._own_dir = workdir is None
        self.workdir = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="xianling_eda_"))
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._n = 0

    def close(self) -> None:
        if self._own_dir:
            shutil.rmtree(self.workdir, ignore_errors=True)

    def raw(self, *args: str, timeout: float = 120) -> dict:
        try:
            proc = subprocess.run(
                [self.exe, *args],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "error": {"code": "TIMEOUT", "message": f"超时 {timeout}s"}}
        env = parse_envelope(proc.stdout)
        env.setdefault("_stderr", (proc.stderr or "")[:400])
        return env

    def invoke(self, session: str, code: str, args: dict | None = None,
               timeout: float = 120, budget_ms: int = 90000) -> dict:
        self._n += 1
        js = self.workdir / f"_op_{os.getpid()}_{self._n}.js"
        js.write_text(code, encoding="utf-8")
        cmd = ["invoke", "--session", session, "--code-file", js.as_posix(),
               "--timeout", str(budget_ms)]
        if args is not None:
            cmd += ["--args", json.dumps(args, ensure_ascii=False)]
        try:
            return self.raw(*cmd, timeout=timeout)
        finally:
            try:
                js.unlink()
            except OSError:
                pass


# ---------------------------------------------------------------- JS 片段

_JS_SNAP = r"""
const snap = async () => {
  const lines = (await eda.pcb_PrimitiveLine.getAll()).map(l => [
    String(l.getState_PrimitiveId()), l.getState_Net() || '', l.getState_Layer(),
    l.getState_StartX(), l.getState_StartY(), l.getState_EndX(), l.getState_EndY(), l.getState_LineWidth()]);
  const vias = (await eda.pcb_PrimitiveVia.getAll()).map(v => [
    String(v.getState_PrimitiveId()), v.getState_Net() || '', v.getState_X(), v.getState_Y(),
    v.getState_HoleDiameter(), v.getState_Diameter()]);
  const pours = (await eda.pcb_PrimitivePour.getAll()).map(p => [
    String(p.getState_PrimitiveId()), p.getState_Net() || '', p.getState_Layer(), p.getState_PourName() || '']);
  return {lines, vias, pours};
};
"""

JS_INFO = r"""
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
return {project: {name: info.name, uuid: info.uuid}, pcbs: pcbs.map(p => ({name: p.name, uuid: p.uuid}))};
"""

JS_ACTIVATE = r"""
const a = __CLI__.args;
const tabId = await eda.dmt_EditorControl.openDocument(a.pcbUuid);
if (!tabId) throw new Error('openDocument 返回空');
const activated = await eda.dmt_EditorControl.activateDocument(tabId);
const ready = await eda.dmt_EditorControl.waitForDocumentReady(a.pcbUuid, a.timeoutMs || 30000);
if (!ready) throw new Error('waitForDocumentReady 超时');
return {tabId, activated, ready};
"""

JS_STATE = _JS_SNAP + r"""
const s = await snap();
return s;
"""

JS_LINE_CREATE = _JS_SNAP + r"""
const a = __CLI__.args;
const before = await snap();
let created = null, err = null;
try {
  const line = await eda.pcb_PrimitiveLine.create(a.net, a.layer, a.x1, a.y1, a.x2, a.y2, a.width, false);
  created = line ? String(line.getState_PrimitiveId()) : null;
} catch (e) { err = String((e && e.message) || e); }
const after = await snap();
return {before, after, created, err};
"""

JS_VIA_CREATE = _JS_SNAP + r"""
const a = __CLI__.args;
const before = await snap();
let created = null, err = null;
try {
  const v = await eda.pcb_PrimitiveVia.create(a.net, a.x, a.y, a.hole, a.diameter);
  created = v ? String(v.getState_PrimitiveId()) : null;
} catch (e) { err = String((e && e.message) || e); }
const after = await snap();
return {before, after, created, err};
"""

JS_DELETE = _JS_SNAP + r"""
const a = __CLI__.args;
const before = await snap();
const out = {deleted: {}, err: null};
try {
  if (a.lines && a.lines.length) out.deleted.lines = await eda.pcb_PrimitiveLine.delete(a.lines);
  if (a.vias && a.vias.length) out.deleted.vias = await eda.pcb_PrimitiveVia.delete(a.vias);
  if (a.pours && a.pours.length) out.deleted.pours = await eda.pcb_PrimitivePour.delete(a.pours);
} catch (e) { out.err = String((e && e.message) || e); }
const after = await snap();
return {before, after, deleted: out.deleted, err: out.err};
"""

JS_POUR_CREATE = _JS_SNAP + r"""
const a = __CLI__.args;
const before = await snap();
let created = null, err = null, rebuilt = null;
try {
  const poly = eda.pcb_MathPolygon.createPolygon(a.polygon);
  const p = await eda.pcb_PrimitivePour.create(a.net, a.layer, poly, 'solid', false, a.name, 0, a.width || 10, false);
  created = p ? String(p.getState_PrimitiveId()) : null;
} catch (e) { err = String((e && e.message) || e); }
if (created) {
  try { rebuilt = String(await eda.pcb_PrimitivePour.rebuildAllCopperRegions()); } catch (e) { rebuilt = 'ERR:' + String((e && e.message) || e); }
}
const after = await snap();
return {before, after, created, err, rebuilt};
"""

JS_OUTLINE = r"""
const out = [];
const polys = await eda.pcb_PrimitivePolyline.getAll();
for (const p of polys) {
  try {
    if (p.getState_Layer() === 11) {
      const pg = p.getState_Polygon();
      out.push(pg && pg.polygon ? pg.polygon : pg);
    }
  } catch (e) {}
}
return {outlines: out};
"""

JS_SAVE = r"""
const a = __CLI__.args;
let saved = false, err = null;
try { saved = await eda.pcb_Document.save(); } catch (e) { err = String((e && e.message) || e); }
const check = async () => {
  const lines = (await eda.pcb_PrimitiveLine.getAll()).map(l => String(l.getState_PrimitiveId()));
  const vias = (await eda.pcb_PrimitiveVia.getAll()).map(v => String(v.getState_PrimitiveId()));
  const pours = (await eda.pcb_PrimitivePour.getAll()).map(p => String(p.getState_PrimitiveId()));
  const missing = [];
  for (const id of (a.expectLines || [])) if (!lines.includes(id)) missing.push('line:' + id);
  for (const id of (a.expectVias || [])) if (!vias.includes(id)) missing.push('via:' + id);
  for (const id of (a.expectPours || [])) if (!pours.includes(id)) missing.push('pour:' + id);
  for (const id of (a.expectGone || [])) {
    if (lines.includes(id) || vias.includes(id) || pours.includes(id)) missing.push('still:' + id);
  }
  return {missing, lines: lines.length, vias: vias.length, pours: pours.length};
};
let res = await check();
let waited = 0;
const poll = a.waitPollMs || 2500;
while (res.missing.length && waited < poll) {
  await new Promise(r => setTimeout(r, 250));
  waited += 250;
  res = await check();
}
return {saved, err, missing: res.missing, waitedMs: waited,
        counts: {lines: res.lines, vias: res.vias, pours: res.pours}};
"""

JS_GATES = r"""
const a = __CLI__.args;
const out = {};
try { out.rebuilt = String(await eda.pcb_PrimitivePour.rebuildAllCopperRegions()).slice(0, 120); }
catch (e) { out.rebuiltErr = String((e && e.message) || e).slice(0, 200); }
try { out.ratStarted = await eda.pcb_Document.startCalculatingRatline(); }
catch (e) { out.ratErr = String((e && e.message) || e).slice(0, 200); }
await new Promise(r => setTimeout(r, a.waitMs || 3000));
try {
  const rl = await eda.pcb_Document.getRatlines({limit: 1000});
  out.ratlines = rl && typeof rl.total === 'number' ? rl.total : (rl && rl.items ? rl.items.length : null);
  out.ratSample = (rl && rl.items ? rl.items : []).slice(0, 8).map(it => ({net: it.net, length: it.length}));
} catch (e) { out.rlErr = String((e && e.message) || e).slice(0, 200); }
try { const d = await eda.pcb_Drc.check(true, false, true); out.drcRaw = d; }
catch (e) { out.drcErr = String((e && e.message) || e).slice(0, 300); }
if (a.nets && a.nets.length) {
  out.netLength = {};
  for (const n of a.nets) {
    try { out.netLength[n] = await eda.pcb_Net.getNetLength(n); }
    catch (e) { out.netLength[n] = null; }
  }
}
try {
  const lines = await eda.pcb_PrimitiveLine.getAll();
  const vias = await eda.pcb_PrimitiveVia.getAll();
  const pours = await eda.pcb_PrimitivePour.getAll();
  out.counts = {lines: lines.length, vias: vias.length, pours: pours.length};
} catch (e) { out.countsErr = String(e); }
return out;
"""

JS_SNAPSHOT = _JS_SNAP + r"""
const comps = (await eda.pcb_PrimitiveComponent.getAll()).map(c => ({
  id: String(c.getState_PrimitiveId()), designator: c.getState_Designator(),
  x: c.getState_X(), y: c.getState_Y(), layer: c.getState_Layer(), rotation: c.getState_Rotation()}));
const pads = (await eda.pcb_PrimitivePad.getAll()).map(p => ({
  id: String(p.getState_PrimitiveId()), num: p.getState_PadNumber(), net: p.getState_Net() || '',
  x: p.getState_X(), y: p.getState_Y(), layer: p.getState_Layer(), rotation: p.getState_Rotation(),
  pad: p.getState_Pad(), hole: p.getState_Hole()}));
const polys = [];
try {
  for (const p of (await eda.pcb_PrimitivePolyline.getAll())) {
    if (p.getState_Layer() === 11) {
      const pg = p.getState_Polygon();
      polys.push({id: String(p.getState_PrimitiveId()), layer: 11, width: p.getState_LineWidth ? p.getState_LineWidth() : 10,
                  polygon: pg && pg.polygon ? pg.polygon : pg});
    }
  }
  // 板级区域（Slot Region 等）：仅计数，用于数据完整度记录
  var regionCount = 0;
  try { regionCount = (await eda.pcb_PrimitiveRegion.getAll()).length; } catch (e2) {}
} catch (e) {}
const s = await snap();
return {lines: s.lines, vias: s.vias, pours: s.pours, comps, pads, outlines: polys, regionCount: typeof regionCount === 'number' ? regionCount : 0};
"""


def state_from_raw(lines: list, vias: list, pours: list) -> dict:
    """把 JS 返回的紧凑数组转成 dict 状态（按 id 索引）。"""
    return {
        "lines": {str(r[0]): {"id": str(r[0]), "net": r[1] or "", "layer": int(r[2]),
                              "x1": float(r[3]), "y1": float(r[4]), "x2": float(r[5]), "y2": float(r[6]),
                              "w": float(r[7])} for r in lines},
        "vias": {str(r[0]): {"id": str(r[0]), "net": r[1] or "", "x": float(r[2]), "y": float(r[3]),
                             "hole": float(r[4]), "dia": float(r[5])} for r in vias},
        "pours": {str(r[0]): {"id": str(r[0]), "net": r[1] or "", "layer": int(r[2]), "name": r[3] or ""} for r in pours},
    }


class EdaSession:
    """一个已打开并激活 PCB 文档的会话。"""

    def __init__(self, cli: Cli, session: str, pcb_uuid: str, project: str | None = None,
                 pcb_name: str | None = None, owned: bool = True):
        self.cli = cli
        self.session = session
        self.pcb_uuid = pcb_uuid
        self.project = project
        self.pcb_name = pcb_name
        self.owned = owned
        self._last_disk: tuple[float, int] | None = None

    # ------------------------------------------------------------ 打开 / 关闭
    @classmethod
    def open_project(cls, cli: Cli, project: str, pcb: str | None = None,
                     headless: bool = True, timeout: float = 300) -> "EdaSession":
        doc = cli.raw("doctor", timeout=40)
        val = doc.get("value", {}) if doc.get("ok") else {}
        if not (doc.get("ok") and val.get("connected") and val.get("versionMatch")):
            raise EdaError(f"客户端桥未就绪：connected={val.get('connected')} versionMatch={val.get('versionMatch')} "
                           f"bridge={val.get('bridgeVersion')}")
        env = cli.raw("open", "--path", project, "--headless", "true" if headless else "false", timeout=timeout)
        if not env.get("ok"):
            raise EdaError(f"open 失败：{json.dumps(env, ensure_ascii=False)[:300]}")
        sess = env["value"]["sessionId"]
        try:
            info = cli.invoke(sess, JS_INFO, timeout=120)
            if not info.get("ok"):
                raise EdaError(f"读取工程信息失败：{json.dumps(info, ensure_ascii=False)[:300]}")
            pcbs = info["value"]["pcbs"]
            if pcb:
                hit = [p for p in pcbs if p["name"] == pcb]
                if not hit:
                    raise EdaError(f"工程内没有名为 {pcb!r} 的 PCB，可选：{[p['name'] for p in pcbs]}")
                target = hit[0]
            else:
                target = pcbs[0]
            act = cli.invoke(sess, JS_ACTIVATE, {"pcbUuid": target["uuid"], "timeoutMs": 30000}, timeout=120)
            if not act.get("ok") or not act.get("value", {}).get("ready"):
                raise EdaError(f"激活 PCB 文档失败：{json.dumps(act, ensure_ascii=False)[:300]}")
        except Exception:
            cli.raw("session", "close", "--session", sess, "--destroy", timeout=60)
            raise
        obj = cls(cli, sess, target["uuid"], project=project, pcb_name=target["name"], owned=True)
        obj._last_disk = obj._disk_sig()
        return obj

    @classmethod
    def attach(cls, cli: Cli, session: str, pcb: str | None = None) -> "EdaSession":
        info = cli.invoke(session, JS_INFO, timeout=120)
        if not info.get("ok"):
            raise EdaError(f"会话不可用：{json.dumps(info, ensure_ascii=False)[:300]}")
        pcbs = info["value"]["pcbs"]
        if not pcbs:
            raise EdaError("会话里没有可用的 PCB 文档")
        target = pcbs[0]
        if pcb:
            hit = [p for p in pcbs if p["name"] == pcb]
            if not hit:
                raise EdaError(f"会话内没有名为 {pcb!r} 的 PCB，可选：{[p['name'] for p in pcbs]}")
            target = hit[0]
        act = cli.invoke(session, JS_ACTIVATE, {"pcbUuid": target["uuid"], "timeoutMs": 30000}, timeout=120)
        if not act.get("ok") or not act.get("value", {}).get("ready"):
            raise EdaError(f"激活 PCB 文档失败：{json.dumps(act, ensure_ascii=False)[:300]}")
        return cls(cli, session, target["uuid"], project=None, pcb_name=target["name"], owned=False)

    def close(self) -> None:
        if self.owned:
            self.cli.raw("session", "close", "--session", self.session, "--destroy", timeout=60)

    # ------------------------------------------------------------ 基础调用
    def _invoke(self, code: str, args: dict | None = None, timeout: float = 120) -> dict:
        env = self.cli.invoke(self.session, code, args, timeout=timeout)
        if not env.get("ok"):
            err = env.get("error") or {}
            raise EdaError(f"{err.get('code', 'INVOKE_FAIL')}: {str(err.get('message', ''))[:300]}")
        return env.get("value")

    def _disk_files(self) -> list[Path]:
        if not self.project:
            return []
        pdir = Path(self.project).parent / "pcb"
        return sorted(pdir.glob("*.epcb2")) if pdir.is_dir() else []

    def _disk_sig(self) -> tuple[float, int] | None:
        files = self._disk_files()
        if not files:
            return None
        m = max((f.stat().st_mtime, f.stat().st_size) for f in files)
        return m

    # ------------------------------------------------------------ 读
    def state(self) -> dict:
        v = self._invoke(JS_STATE)
        return state_from_raw(v.get("lines") or [], v.get("vias") or [], v.get("pours") or [])

    def outline_polygon(self) -> list | None:
        v = self._invoke(JS_OUTLINE)
        outs = v.get("outlines") or []
        return outs[0] if outs else None

    def snapshot(self) -> dict:
        """导出板快照（板级结构，用于 check / 证据留档）。"""
        v = self._invoke(JS_SNAPSHOT, timeout=120)
        comps = v.get("comps") or []
        pads_raw = v.get("pads") or []
        comp_by_id: dict[str, dict] = {}
        by_des: dict[str, dict] = {}
        for c in comps:
            entry = {"designator": c["designator"], "name": "", "footprint": "", "x": c["x"], "y": c["y"],
                     "rotation": c["rotation"], "layer": c["layer"], "pads": [], "_pad_ids": []}
            comp_by_id[c["id"]] = entry
            by_des[c["designator"]] = entry
        for p in pads_raw:
            pid = str(p["id"])
            owner = None
            for cid, entry in comp_by_id.items():
                if pid.startswith(cid):
                    owner = entry
                    break
            pad = {"padNumber": str(p["num"]), "net": p["net"] or None, "primitiveId": pid,
                   "x": p["x"], "y": p["y"], "shape": "RECT", "through": False}
            raw_pad = p.get("pad")
            if isinstance(raw_pad, (list, tuple)) and raw_pad:
                kind = str(raw_pad[0])
                if kind == "RECT":
                    pad["shape"] = "RECT"
                    pad["w"], pad["h"] = float(raw_pad[1]), float(raw_pad[2])
                elif kind in ("ELLIPSE", "OVAL"):
                    pad["shape"] = "ELLIPSE" if kind == "ELLIPSE" else "OVAL"
                    pad["w"], pad["h"] = float(raw_pad[1]), float(raw_pad[2])
                elif kind == "POLYGON":
                    nums = [float(x) for x in raw_pad[1] if isinstance(x, (int, float))]
                    xs, ys = nums[0::2], nums[1::2]
                    pad["shape"] = "POLYGON"
                    pad["w"], pad["h"] = max(xs) - min(xs), max(ys) - min(ys)
                    pad["x"], pad["y"] = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
            hole = p.get("hole")
            if isinstance(hole, (list, tuple)) and hole:
                pad["through"] = True
            if owner is not None:
                owner["pads"].append(pad)
            else:
                by_des.setdefault("?", {"designator": "?", "name": "", "footprint": "", "x": 0, "y": 0,
                                         "rotation": 0, "layer": 1, "bbox": None, "pads": []})["pads"].append(pad)
        components = []
        for entry in sorted(by_des.values(), key=lambda c: c["designator"]):
            entry.pop("_pad_ids", None)
            withxy = [p for p in entry["pads"] if isinstance(p.get("x"), (int, float))]
            if withxy:
                half = max(max(p.get("w", 0.0), p.get("h", 0.0)) for p in withxy) / 2.0
                entry["bbox"] = [round(min(p["x"] for p in withxy) - half, 3), round(min(p["y"] for p in withxy) - half, 3),
                                 round(max(p["x"] for p in withxy) + half, 3), round(max(p["y"] for p in withxy) + half, 3)]
            else:
                entry["bbox"] = None
            entry["pads"].sort(key=lambda p: (p["padNumber"], p["primitiveId"]))
            components.append(entry)
        st = state_from_raw(v.get("lines") or [], v.get("vias") or [], v.get("pours") or [])
        lines = sorted(({"id": r["id"], "net": r["net"], "layer": r["layer"], "x1": round(r["x1"], 3),
                         "y1": round(r["y1"], 3), "x2": round(r["x2"], 3), "y2": round(r["y2"], 3),
                         "width": round(r["w"], 3)} for r in st["lines"].values()), key=lambda r: r["id"])
        vias = sorted(({"id": r["id"], "net": r["net"], "x": round(r["x"], 3), "y": round(r["y"], 3),
                        "hole": r["hole"], "dia": r["dia"]} for r in st["vias"].values()), key=lambda r: r["id"])
        pours = sorted(({"id": r["id"], "net": r["net"], "layer": r["layer"]} for r in st["pours"].values()),
                       key=lambda r: r["id"])
        nets = sorted({p["net"] for c in components for p in c["pads"] if p.get("net")})
        return {"board": {
            "project": self.project or "",
            "pcb": self.pcb_name or "",
            "components": components,
            "lines": lines,
            "vias": vias,
            "pours": pours,
            "outlines": v.get("outlines") or [],
            "nets": nets,
            "regionCount": v.get("regionCount", 0),
        }}

    # ------------------------------------------------------------ 写（单动作 + 回读）
    def create_line(self, net: str, layer: int, x1: float, y1: float, x2: float, y2: float, width: float) -> dict:
        v = self._invoke(JS_LINE_CREATE, {"net": net, "layer": int(layer), "x1": float(x1), "y1": float(y1),
                                          "x2": float(x2), "y2": float(y2), "width": float(width)})
        return {"before": state_from_raw(v["before"]["lines"], v["before"]["vias"], v["before"]["pours"]),
                "after": state_from_raw(v["after"]["lines"], v["after"]["vias"], v["after"]["pours"]),
                "created": v.get("created"), "err": v.get("err")}

    def create_via(self, net: str, x: float, y: float, hole: float, diameter: float) -> dict:
        v = self._invoke(JS_VIA_CREATE, {"net": net, "x": float(x), "y": float(y),
                                         "hole": float(hole), "diameter": float(diameter)})
        return {"before": state_from_raw(v["before"]["lines"], v["before"]["vias"], v["before"]["pours"]),
                "after": state_from_raw(v["after"]["lines"], v["after"]["vias"], v["after"]["pours"]),
                "created": v.get("created"), "err": v.get("err")}

    def delete(self, lines: list[str] | None = None, vias: list[str] | None = None,
               pours: list[str] | None = None) -> dict:
        args = {"lines": list(lines or []), "vias": list(vias or []), "pours": list(pours or [])}
        v = self._invoke(JS_DELETE, args)
        return {"before": state_from_raw(v["before"]["lines"], v["before"]["vias"], v["before"]["pours"]),
                "after": state_from_raw(v["after"]["lines"], v["after"]["vias"], v["after"]["pours"]),
                "deleted": v.get("deleted"), "err": v.get("err")}

    def create_pour(self, net: str, layer: int, name: str, polygon: list, width: float = 10.0) -> dict:
        v = self._invoke(JS_POUR_CREATE, {"net": net, "layer": int(layer), "name": name,
                                          "polygon": polygon, "width": float(width)}, timeout=180)
        return {"before": state_from_raw(v["before"]["lines"], v["before"]["vias"], v["before"]["pours"]),
                "after": state_from_raw(v["after"]["lines"], v["after"]["vias"], v["after"]["pours"]),
                "created": v.get("created"), "err": v.get("err"), "rebuilt": v.get("rebuilt")}

    def save(self, expect_lines: list[str] | None = None, expect_vias: list[str] | None = None,
             expect_pours: list[str] | None = None, expect_gone: list[str] | None = None) -> dict:
        before_sig = self._last_disk if self._last_disk is not None else self._disk_sig()
        t0 = time.time()
        v = self._invoke(JS_SAVE, {"expectLines": list(expect_lines or []), "expectVias": list(expect_vias or []),
                                   "expectPours": list(expect_pours or []), "expectGone": list(expect_gone or [])},
                         timeout=120)
        # 磁盘侧屏障：save 返回后轮询 .epcb2 的 (mtime, size)，等它变化（证明已落盘；最多 3s）
        disk = None
        files = self._disk_files()
        if files and before_sig is not None:
            deadline = time.time() + 3.0
            sig = before_sig
            while time.time() < deadline:
                sig = max((f.stat().st_mtime, f.stat().st_size) for f in files)
                if sig != before_sig:
                    break
                time.sleep(0.1)
            self._last_disk = sig
            disk = {"files": [f.name for f in files], "changed": sig != before_sig, "sig": [sig[0], sig[1]]}
        elif files:
            sig = max((f.stat().st_mtime, f.stat().st_size) for f in files)
            self._last_disk = sig
            disk = {"files": [f.name for f in files], "changed": False, "sig": [sig[0], sig[1]]}
        return {"saved": bool(v.get("saved")), "err": v.get("err"), "missing": v.get("missing") or [],
                "counts": v.get("counts") or {}, "waitedMs": v.get("waitedMs"), "disk": disk}

    def gates(self, nets: list[str] | None = None, wait_ms: int = 3000) -> dict:
        return self._invoke(JS_GATES, {"nets": list(nets or []), "waitMs": wait_ms}, timeout=180)


# ---------------------------------------------------------------- 板快照工具

def board_doc_info(board_doc: dict) -> dict:
    """兼容两种快照外壳：`{board:{...}}` 或直接 `{components, lines, ...}`。"""
    bd = board_doc.get("board") if isinstance(board_doc.get("board"), dict) else board_doc
    return bd
