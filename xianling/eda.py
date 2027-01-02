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

from .project import normalize_listing, select_board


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
const sleep = ms => new Promise(r => setTimeout(r, ms));
let info = null;
for (let i = 0; i < 120; i++) {
  try { info = await eda.dmt_Project.getCurrentProjectInfo(); } catch (e) { info = null; }
  if (info && info.uuid && Array.isArray(info.data) && info.data.length) break;
  await sleep(500);
}
let pcbs = [];
for (let i = 0; i < 40; i++) {
  pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
  if (pcbs.length) break;
  await sleep(250);
}
let curPcb = null;
try { curPcb = await eda.dmt_Pcb.getCurrentPcbInfo(); } catch (e) {}
let curBoard = null;
try { curBoard = await eda.dmt_Board.getCurrentBoardInfo(); } catch (e) {}
const boards = (info && info.data ? info.data : []).map(b => {
  const pages = (b.schematic && b.schematic.page) ? b.schematic.page.map(p => ({uuid: p.uuid, name: p.name || ''})) : [];
  return {
    board: b.name || '', boardUuid: b.uuid || '',
    schematic: b.schematic ? {name: b.schematic.name || '', uuid: b.schematic.uuid || '', pages} : null,
    pcb: (b.pcb && b.pcb.uuid) ? {name: b.pcb.name || '', uuid: b.pcb.uuid} : null,
  };
});
for (const p of pcbs) {
  const hit = boards.find(b => (b.pcb && b.pcb.uuid === p.uuid) || (b.board && b.board === p.parentBoardName));
  if (hit) { if (!hit.pcb) hit.pcb = {name: p.name, uuid: p.uuid}; }
  else if (p.parentBoardName) boards.push({board: p.parentBoardName, boardUuid: '', schematic: null, pcb: {name: p.name, uuid: p.uuid}});
}
return {
  project: info ? {name: info.name || '', friendlyName: info.friendlyName || info.name || '', uuid: info.uuid || ''} : null,
  boards,
  pcbs: pcbs.map(p => ({name: p.name, uuid: p.uuid, board: p.parentBoardName || ''})),
  currentPcb: (curPcb && curPcb.uuid) ? {name: curPcb.name || '', uuid: curPcb.uuid, board: curPcb.parentBoardName || ''} : null,
  currentBoard: curBoard ? {board: curBoard.name || '', boardUuid: curBoard.uuid || ''} : null,
};
"""

JS_NETLIST = r"""
// 切过文档的会话里 getNetlist() 会返回数组（前一个文档 + 当前文档各一份 JSON 串）；取最后一份（当前活动板）
let raw = await eda.pcb_Net.getNetlist();
let fromArray = false;
if (Array.isArray(raw)) { fromArray = true; raw = raw.length ? raw[raw.length - 1] : ''; }
if (raw && typeof raw !== 'string') raw = JSON.stringify(raw);
return {raw: raw || '', fromArray};
"""

JS_MOVE_COMP = r"""
const a = __CLI__.args;
const ids = new Set((a.moves || []).map(m => m.id));
const snapComp = async () => {
  const out = {};
  for (const c of (await eda.pcb_PrimitiveComponent.getAll())) {
    const id = String(c.getState_PrimitiveId());
    if (!ids.has(id)) continue;
    out[id] = {designator: c.getState_Designator(), x: c.getState_X(), y: c.getState_Y(),
               rotation: c.getState_Rotation(), layer: c.getState_Layer()};
  }
  return out;
};
const before = await snapComp();
let err = null;
try {
  for (const m of (a.moves || [])) {
    const patch = {x: m.x, y: m.y};
    if (m.rotation !== undefined && m.rotation !== null) patch.rotation = m.rotation;
    if (m.layer !== undefined && m.layer !== null) patch.layer = m.layer;
    await eda.pcb_PrimitiveComponent.modify(m.id, patch);
  }
} catch (e) { err = String((e && e.message) || e); }
const after = await snapComp();
return {before, after, err};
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

JS_COMP_IDS = r"""
const out = {};
for (const c of (await eda.pcb_PrimitiveComponent.getAll())) {
  out[c.getState_Designator()] = String(c.getState_PrimitiveId());
}
return out;
"""

JS_READ_POURS = r"""
const out = [];
for (const p of (await eda.pcb_PrimitivePour.getAll())) {
  const cp = p.getState_ComplexPolygon();
  out.push({id: String(p.getState_PrimitiveId()), net: p.getState_Net() || '', layer: p.getState_Layer(),
            name: p.getState_PourName() || '', fill: p.getState_PourFillMethod() || 'solid',
            silos: !!p.getState_PreserveSilos(), prio: p.getState_PourPriority() || 0,
            width: p.getState_LineWidth(),
            polygon: cp && cp.polygon ? cp.polygon : cp});
}
return out;
"""

JS_LINES_BATCH = r"""
const a = __CLI__.args;
const res = {created: 0, failed: []};
for (const ln of (a.lines || [])) {
  try {
    await eda.pcb_PrimitiveLine.create(ln.net, ln.layer, ln.x1, ln.y1, ln.x2, ln.y2, ln.width, false);
    res.created++;
  } catch (e) { res.failed.push({net: ln.net, err: String((e && e.message) || e)}); }
}
res.count = (await eda.pcb_PrimitiveLine.getAll()).length;
return res;
"""

JS_VIAS_BATCH = r"""
const a = __CLI__.args;
const res = {created: 0, failed: []};
for (const v of (a.vias || [])) {
  try {
    await eda.pcb_PrimitiveVia.create(v.net, v.x, v.y, v.hole, v.diameter);
    res.created++;
  } catch (e) { res.failed.push({net: v.net, err: String((e && e.message) || e)}); }
}
res.count = (await eda.pcb_PrimitiveVia.getAll()).length;
return res;
"""

JS_POURS_BATCH = r"""
const a = __CLI__.args;
const res = {created: [], failed: [], rebuilt: null};
for (const p of (a.pours || [])) {
  try {
    const poly = eda.pcb_MathPolygon.createPolygon(p.polygon);
    const obj = await eda.pcb_PrimitivePour.create(p.net, p.layer, poly, p.fill || 'solid', !!p.silos,
                                                   p.name || '', p.prio || 0, p.width || 0.2, false);
    res.created.push(obj ? String(obj.getState_PrimitiveId()) : null);
  } catch (e) { res.failed.push({name: p.name, err: String((e && e.message) || e)}); }
}
try { res.rebuilt = await eda.pcb_PrimitivePour.rebuildAllCopperRegions(); }
catch (e) { res.rebuilt = 'ERR:' + String((e && e.message) || e); }
res.count = (await eda.pcb_PrimitivePour.getAll()).length;
return res;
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
    """一个已打开并激活 PCB 文档的会话（带工程内「找板」结果）。"""

    def __init__(self, cli: Cli, session: str, pcb_uuid: str, project: str | None = None,
                 pcb_name: str | None = None, owned: bool = True, board_name: str | None = None,
                 boards: list | None = None, project_info: dict | None = None):
        self.cli = cli
        self.session = session
        self.pcb_uuid = pcb_uuid
        self.project = project
        self.pcb_name = pcb_name
        self.board_name = board_name
        self.boards = boards or []
        self.project_info = project_info or {}
        self.owned = owned
        self._last_disk: tuple[float, int] | None = None

    # ------------------------------------------------------------ 找板 / 打开 / 关闭
    @staticmethod
    def probe_listing(cli: Cli, session: str) -> dict:
        """只读读取工程树里的板子清单（不激活/不切换任何文档）。"""
        env = cli.invoke(session, JS_INFO, timeout=180, budget_ms=120000)
        if not env.get("ok"):
            raise EdaError(f"读取工程信息失败：{json.dumps(env, ensure_ascii=False)[:300]}")
        return normalize_listing(env.get("value"))

    @classmethod
    def _activate(cls, cli: Cli, session: str, pcb_uuid: str, what: str) -> None:
        act = cli.invoke(session, JS_ACTIVATE, {"pcbUuid": pcb_uuid, "timeoutMs": 30000}, timeout=120)
        if not act.get("ok") or not act.get("value", {}).get("ready"):
            raise EdaError(f"激活{what} PCB 文档失败：{json.dumps(act, ensure_ascii=False)[:300]}")

    @classmethod
    def open_project(cls, cli: Cli, project: str, pcb: str | None = None, board: str | None = None,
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
            env_info = cli.invoke(sess, JS_INFO, timeout=180, budget_ms=120000)
            if not env_info.get("ok"):
                raise EdaError(f"读取工程信息失败：{json.dumps(env_info, ensure_ascii=False)[:300]}")
            listing = normalize_listing(env_info.get("value"))
            chosen = select_board(listing, board=board, pcb=pcb)
            cls._activate(cli, sess, chosen["pcb"]["uuid"], "目标")
        except Exception:
            cli.raw("session", "close", "--session", sess, "--destroy", timeout=60)
            raise
        obj = cls(cli, sess, chosen["pcb"]["uuid"], project=project, pcb_name=chosen["pcb"]["name"], owned=True,
                  board_name=chosen["board"], boards=listing["boards"], project_info=listing["project"])
        obj._last_disk = obj._disk_sig()
        return obj

    @classmethod
    def attach(cls, cli: Cli, session: str, pcb: str | None = None, board: str | None = None) -> "EdaSession":
        env_info = cli.invoke(session, JS_INFO, timeout=180, budget_ms=120000)
        if not env_info.get("ok"):
            raise EdaError(f"会话不可用：{json.dumps(env_info, ensure_ascii=False)[:300]}")
        listing = normalize_listing(env_info.get("value"))
        chosen = select_board(listing, board=board, pcb=pcb)
        cls._activate(cli, session, chosen["pcb"]["uuid"], "目标")
        return cls(cli, session, chosen["pcb"]["uuid"], project=None, pcb_name=chosen["pcb"]["name"], owned=False,
                   board_name=chosen["board"], boards=listing["boards"], project_info=listing["project"])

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
                    # 点列形如 [x0, y0, "L", x1, y1, "L", x2, y2, ...]：只取数值，按顺序两两成点
                    nums: list[float] = []
                    pts_raw = raw_pad[1] if len(raw_pad) > 1 and isinstance(raw_pad[1], (list, tuple)) else raw_pad[1:]
                    for tok in pts_raw:
                        if isinstance(tok, (int, float)) and not isinstance(tok, bool):
                            nums.append(float(tok))
                    xs, ys = nums[0::2], nums[1::2]
                    if xs and ys:
                        pad["shape"] = "POLYGON"
                        pad["w"], pad["h"] = max(xs) - min(xs), max(ys) - min(ys)
                        pad["x"], pad["y"] = (min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0
            # 焊盘旋转：raw pad 的 w/h 是封装本地系，板面尺寸需按焊盘旋转 90° 互换（U2/C27 等 151 个焊盘）
            rot = p.get("rotation")
            if isinstance(rot, (int, float)) and not isinstance(rot, bool):
                pad["rot"] = round(float(rot) % 360.0, 3)
                if abs((float(rot) % 180.0) - 90.0) < 1.0 and "w" in pad:
                    pad["w"], pad["h"] = pad["h"], pad["w"]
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
                        "hole": r["hole"], "diameter": r["dia"]} for r in st["vias"].values()), key=lambda r: r["id"])
        nets = sorted({p["net"] for c in components for p in c["pads"] if p.get("net")})
        proj = self.project_info or {}
        return {"board": {
            "project": {"name": proj.get("name") or self.project or "", "uuid": proj.get("uuid") or ""},
            "pcbs": [{"name": b["pcb"]["name"], "uuid": b["pcb"]["uuid"]}
                     for b in self.boards if b.get("pcb") and b["pcb"].get("uuid")],
            "pcb": {"name": self.pcb_name or "", "uuid": self.pcb_uuid},
            "boardName": self.board_name or "",
            "components": components,
            "lines": lines,
            "vias": vias,
            "outlines": v.get("outlines") or [],
            "nets": nets,
        }}

    def netlist(self) -> dict:
        """导出网表（`pcb_Net.getNetlist()` 原始 JSON）；返回可直接喂给 `xianling rule` 的外壳。"""
        v = self._invoke(JS_NETLIST, timeout=120)
        raw = v.get("raw") or ""
        if isinstance(raw, list):          # 兜底：桥把字符串拆成数组
            raw = raw[-1] if raw else ""
        if isinstance(raw, dict):          # 兜底：已经是解析好的对象
            netlist = raw
            raw = json.dumps(raw, ensure_ascii=False)
            return {
                "source": {"projectFile": Path(self.project).name if self.project else (self.project_info or {}).get("friendlyName", ""),
                           "board": self.board_name or "", "pcb": self.pcb_name or "", "via": "xianling snap"},
                "note": "xianling snap 从工程只读回读（pcb_Net.getNetlist），未改画布。",
                "netlist": netlist,
            }
        try:
            netlist = json.loads(raw) if raw else None
        except json.JSONDecodeError as e:
            raise EdaError(f"网表 JSON 解析失败：{e}") from e
        if not isinstance(netlist, dict) or not netlist.get("components"):
            raise EdaError("网表为空（板上还没有器件/网络？）")
        return {
            "source": {"projectFile": Path(self.project).name if self.project else (self.project_info or {}).get("friendlyName", ""),
                       "board": self.board_name or "", "pcb": self.pcb_name or "", "via": "xianling snap"},
            "note": "xianling snap 从工程只读回读（pcb_Net.getNetlist），未改画布。",
            "netlist": netlist,
        }

    # ------------------------------------------------------------ 写（单动作 + 回读）
    def move_components(self, moves: list[dict]) -> dict:
        """批量移动器件（每项 {id, x, y, rotation?, layer?}），返回回读后的全部器件状态。"""
        if not moves:
            return {"after": {}, "err": None}
        v = self._invoke(JS_MOVE_COMP, {"moves": moves}, timeout=180)
        return {"before": v.get("before") or {}, "after": v.get("after") or {}, "err": v.get("err")}

    # ---- W4.5 复用：元件 id / 铺铜读取 / 批量创建（同工程参照板移植用）
    def component_ids(self) -> dict:
        """designator → primitiveId（移动器件前需要 id）。"""
        return {str(k): str(v) for k, v in (self._invoke(JS_COMP_IDS) or {}).items()}

    def read_pours(self) -> list[dict]:
        """读取当前板全部铺铜边框（含多边形点列），按 primitiveId 排序返回。"""
        pours = self._invoke(JS_READ_POURS, timeout=120) or []
        return sorted(pours, key=lambda p: str(p.get("id")))

    def create_lines_batch(self, lines: list[dict], chunk: int = 60) -> dict:
        """批量建线（每项 {net, layer, x1, y1, x2, y2, width}）：按 chunk 分批，返回累计 created/failed/count。"""
        lines = list(lines or [])
        created, failed, count = 0, [], 0
        for i in range(0, len(lines), max(1, int(chunk))):
            part = lines[i:i + chunk]
            v = self._invoke(JS_LINES_BATCH, {"lines": part}, timeout=240)
            created += int(v.get("created") or 0)
            failed += v.get("failed") or []
            count = v.get("count") if v.get("count") is not None else count
        return {"created": created, "failed": failed, "count": count, "requested": len(lines)}

    def create_vias_batch(self, vias: list[dict]) -> dict:
        """批量打过孔（每项 {net, x, y, hole, diameter}）。"""
        vias = list(vias or [])
        if not vias:
            return {"created": 0, "failed": [], "count": None, "requested": 0}
        v = self._invoke(JS_VIAS_BATCH, {"vias": vias}, timeout=240)
        return {"created": int(v.get("created") or 0), "failed": v.get("failed") or [],
                "count": v.get("count"), "requested": len(vias)}

    def create_pours_batch(self, pours: list[dict]) -> dict:
        """批量建铺铜（每项 {net, layer, name, fill, silos, prio, width, polygon}）并重建全部覆铜区域。"""
        pours = list(pours or [])
        if not pours:
            return {"created": [], "failed": [], "rebuilt": None, "count": None}
        v = self._invoke(JS_POURS_BATCH, {"pours": pours}, timeout=240)
        return {"created": v.get("created") or [], "failed": v.get("failed") or [],
                "rebuilt": v.get("rebuilt"), "count": v.get("count")}

    def switch_to(self, board: str | None = None, pcb: str | None = None) -> dict:
        """在当前会话内切到另一块板（按选板规则），并刷新 session 元数据。返回选板结果。"""
        listing = self.probe_listing(self.cli, self.session)
        chosen = select_board(listing, board=board, pcb=pcb)
        self._activate(self.cli, self.session, chosen["pcb"]["uuid"], "目标")
        self.pcb_uuid = chosen["pcb"]["uuid"]
        self.pcb_name = chosen["pcb"]["name"]
        self.board_name = chosen["board"]
        self.boards = listing["boards"]
        self.project_info = listing["project"]
        return chosen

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
