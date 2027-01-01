"""W4.5 复用：同工程参照板（与原板逐脚同网表、已布线的板）→ 目标板「摆放 + 走线 + 过孔 + 铺铜」移植。

为什么是「复用」而不是「自动布线」：
- 已有工程里常常已经有一块同电路的完成板（或上一版）；只要**网表逐脚一致**（位号+脚号→网络
  完全相同），把它的摆放与铜几何整体移植到目标板，在电气上是可验证的（焊盘网络坐标一致、
  过孔集合一致、逐网总长一致、DRC 与参照板同状态），且不依赖任何自动布局/自动布线接口；
- 复用前后都留证据：网表比对、摆放逐器件比对、铜几何覆盖比对、飞线与 DRC 门禁（UNKNOWN 不报通过）。

流程（`run_reuse`）：
    读目标板现状（快照 + 网表 + 铺铜）
      → 找参照板（`--from` 指定，或自动遍历同工程其它板：网表逐脚一致且已有走线）
      → 校验（不一致直接停）
      → [--apply] 目标板若有铜且未 `--clean`：拒绝（不擅自清空）
      → 搬器件（按参照板 x/y/rotation/layer）→ 回读按 (x,y,net) 焊盘集比对；
        焊盘网相反（镜像封装）的器件再转 180° 修正
      → 批量建线 / 过孔 / 铺铜 → 重建覆铜 → save
      → 回读 + 门禁（飞线 / DRC）+ 与参照板铜几何比对
"""
from __future__ import annotations

import math
from collections import defaultdict

REUSE_SCHEMA = "reuse/0.1"


def _cf(s) -> str:
    return str(s or "").strip().casefold()


class ReuseError(RuntimeError):
    """复用前置校验 / 移植过程中止（CLI 退出码 1）。"""


# ---------------------------------------------------------------- 网表比对
def netlist_pin_map(doc: dict) -> dict[tuple[str, str], str]:
    """把网表（`{netlist:{...}}` 或裸 netlist）摊平成 {(位号, 脚号): 网络}；空网络记 ''。"""
    nl = doc.get("netlist") if isinstance(doc, dict) and isinstance(doc.get("netlist"), dict) else doc
    if not isinstance(nl, dict):
        raise ReuseError("网表格式不是对象")
    comps = nl.get("components")
    if not isinstance(comps, dict):
        raise ReuseError("网表缺少 components")
    pins: dict[tuple[str, str], str] = {}
    for _cid, comp in comps.items():
        if not isinstance(comp, dict):
            continue
        props = comp.get("props") or {}
        des = str(props.get("Designator") or "").strip()
        if not des:
            continue
        pm = comp.get("pinInfoMap") or {}
        if isinstance(pm, dict):
            items = pm.items()
        elif isinstance(pm, list):
            items = [(p.get("number"), p) for p in pm if isinstance(p, dict)]
        else:
            items = []
        for num, pi in items:
            net = ""
            if isinstance(pi, dict):
                net = str(pi.get("net") or "")
            pins[(des, str(num))] = net
    return pins


def compare_netlists(ref_doc: dict, tgt_doc: dict, max_diffs: int = 20) -> dict:
    """逐脚比对两份网表：返回 {ok, pins, pinsRef, pinsTgt, diffCount, diffs, netsRef, netsTgt, netsEqual, onlyRef, onlyTgt}。"""
    a = netlist_pin_map(ref_doc)
    b = netlist_pin_map(tgt_doc)
    keys = sorted(set(a) | set(b))
    diffs = []
    for k in keys:
        va, vb = a.get(k), b.get(k)
        if va != vb:
            diffs.append({"designator": k[0], "pin": k[1], "ref": va, "target": vb})
    nets_a = sorted({v for v in a.values() if v})
    nets_b = sorted({v for v in b.values() if v})
    only_a = sorted({d for d, _ in a} - {d for d, _ in b})
    only_b = sorted({d for d, _ in b} - {d for d, _ in a})
    return {
        "ok": len(diffs) == 0 and not only_a and not only_b and len(a) > 0,
        "pins": len(a), "pinsRef": len(a), "pinsTarget": len(b),
        "diffCount": len(diffs), "diffs": diffs[:max_diffs],
        "netsRef": len(nets_a), "netsTarget": len(nets_b), "netsEqual": nets_a == nets_b,
        "componentsOnlyRef": only_a[:max_diffs], "componentsOnlyTarget": only_b[:max_diffs],
    }


# ---------------------------------------------------------------- 摆放比对
def _pad_sig(c: dict) -> list[tuple]:
    return sorted((round(float(p["x"]), 1), round(float(p["y"]), 1), str(p.get("net") or ""))
                  for p in (c.get("pads") or []) if isinstance(p.get("x"), (int, float)))


def placement_check(ref_components: list, tgt_components: list, tol: float = 0.01) -> dict:
    """逐器件比对摆放：中心 x/y、层、以及按 (x,y,net) 的焊盘集合。

    返回 {total, matched, mismatched:[{designator, reason, ...}], rotated180: 候选（镜像封装）}。
    """
    tc = {c["designator"]: c for c in tgt_components}
    mismatched = []
    matched = 0
    for rc in ref_components:
        des = rc["designator"]
        t = tc.get(des)
        if t is None:
            mismatched.append({"designator": des, "reason": "missing"})
            continue
        if abs(float(t["x"]) - float(rc["x"])) > tol or abs(float(t["y"]) - float(rc["y"])) > tol \
                or int(t["layer"]) != int(rc["layer"]):
            mismatched.append({"designator": des, "reason": "pose", "target": [t["x"], t["y"], t["layer"]],
                               "ref": [rc["x"], rc["y"], rc["layer"]]})
            continue
        if _pad_sig(rc) != _pad_sig(t):
            mismatched.append({"designator": des, "reason": "pads", "target": _pad_sig(t)[:4], "ref": _pad_sig(rc)[:4]})
            continue
        matched += 1
    return {"total": len(ref_components), "matched": matched, "mismatched": mismatched}


# ---------------------------------------------------------------- 铜几何比对
def _seg_key(s: dict) -> tuple:
    a = (round(float(s["x1"]), 2), round(float(s["y1"]), 2))
    b = (round(float(s["x2"]), 2), round(float(s["y2"]), 2))
    if b < a:
        a, b = b, a
    return (str(s["net"]), int(s["layer"]), a[0], a[1], b[0], b[1], round(float(s["width"]), 2))


def _seg_len(s: dict) -> float:
    return math.hypot(float(s["x2"]) - float(s["x1"]), float(s["y2"]) - float(s["y1"]))


def _pt_seg_dist(px: float, py: float, s: dict) -> float:
    x1, y1, x2, y2 = float(s["x1"]), float(s["y1"]), float(s["x2"]), float(s["y2"])
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _coverage(src_lines: list, dst_lines: list, step: float = 5.0, tol: float = 0.05) -> dict:
    idx: dict[tuple, list] = defaultdict(list)
    for s in dst_lines:
        idx[(str(s["net"]), int(s["layer"]))].append(s)
    total = 0
    uncovered = []
    for s in src_lines:
        n = max(2, int(_seg_len(s) / step) + 1)
        for i in range(n + 1):
            t = i / n
            px = float(s["x1"]) + t * (float(s["x2"]) - float(s["x1"]))
            py = float(s["y1"]) + t * (float(s["y2"]) - float(s["y1"]))
            total += 1
            if not any(_pt_seg_dist(px, py, d) <= tol for d in idx.get((str(s["net"]), int(s["layer"])), [])):
                uncovered.append({"net": s["net"], "layer": s["layer"], "x": round(px, 1), "y": round(py, 1)})
    return {"samples": total, "uncovered": len(uncovered), "uncoveredSample": uncovered[:10]}


def copper_compare(ref_board: dict, tgt_board: dict, step: float = 5.0, tol: float = 0.05) -> dict:
    """比对两块板的铜：线段集合 / 逐网逐层总长 / 过孔集合 / 双向覆盖率。"""
    rl, tl = ref_board.get("lines") or [], tgt_board.get("lines") or []
    ka, kb = {_seg_key(s) for s in rl}, {_seg_key(s) for s in tl}
    la, lb = defaultdict(float), defaultdict(float)
    for s in rl:
        la[(str(s["net"]), int(s["layer"]))] += _seg_len(s)
    for s in tl:
        lb[(str(s["net"]), int(s["layer"]))] += _seg_len(s)
    len_diffs = [{"net": k[0], "layer": k[1], "ref": round(la[k], 2), "target": round(lb.get(k, 0.0), 2)}
                 for k in sorted(la) if abs(la[k] - lb.get(k, 0.0)) > 0.05]
    extra = [{"net": k[0], "layer": k[1], "target": round(v, 2)} for k, v in sorted(lb.items())
             if k not in la and v > 0.05]

    def _vkey(v: dict) -> tuple:
        return (str(v["net"]), round(float(v["x"]), 2), round(float(v["y"]), 2),
                round(float(v["hole"]), 2), round(float(v["diameter"]), 2))

    va = {_vkey(v) for v in ref_board.get("vias") or []}
    vb = {_vkey(v) for v in tgt_board.get("vias") or []}
    cov_r = _coverage(rl, tl, step, tol)
    cov_t = _coverage(tl, rl, step, tol)
    return {
        "lines": {"ref": len(rl), "target": len(tl), "identicalSegs": len(ka & kb),
                  "onlyRef": len(ka - kb), "onlyTarget": len(kb - ka),
                  "onlyRefSample": [list(x) for x in sorted(ka - kb)[:8]],
                  "onlyTargetSample": [list(x) for x in sorted(kb - ka)[:8]]},
        "netLengthDiffs": {"count": len(len_diffs), "sample": len_diffs[:12], "extraOnTarget": extra[:8]},
        "vias": {"ref": len(va), "target": len(vb), "sameSet": va == vb,
                 "onlyRef": len(va - vb), "onlyTarget": len(vb - va)},
        "coverage": {"refCoveredByTarget": cov_r, "targetCoveredByRef": cov_t},
    }


# ---------------------------------------------------------------- DRC 归类
def drc_categories(drc_raw) -> dict:
    """把 `pcb_Drc.check()` 原始返回按「错误类型/对象类型」计数。"""
    cats: dict[str, int] = {}

    def walk(node):
        if isinstance(node, dict):
            if "errorType" in node and "errorObjType" in node:
                k = f"{node.get('errorType')}/{node.get('errorObjType')}"
                cats[k] = cats.get(k, 0) + 1
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(drc_raw)
    return dict(sorted(cats.items()))


# ---------------------------------------------------------------- 参照板选择
def _match_ref(listing: dict, ref: str, tgt_uuid: str) -> dict:
    """按板名 / PCB 名在「非目标板」里匹配参照板（精确→唯一子串）。"""
    others = [b for b in (listing.get("boards") or [])
              if (b.get("pcb") or {}).get("uuid") and b["pcb"]["uuid"] != tgt_uuid]
    if not others:
        raise ReuseError("同工程里没有其它带 PCB 的板可当参照板")
    k = str(ref or "").strip().casefold()
    tgt = next((b for b in (listing.get("boards") or [])
                if (b.get("pcb") or {}).get("uuid") == tgt_uuid), None)
    if tgt and k and (k == _cf(tgt.get("board")) or k == _cf(tgt["pcb"].get("name"))):
        raise ReuseError(f"参照板 {ref!r} 就是目标板自己，换一块")
    names = [f"板「{b['board']}」/ PCB「{b['pcb']['name']}」" for b in others]

    def _pick(field: str, label: str):
        def val(b):
            return str((b["board"] if field == "board" else b["pcb"]["name"]) or "").casefold()
        exact = [b for b in others if val(b) == k]
        if len(exact) == 1:
            return exact[0]
        if len(exact) > 1:
            raise ReuseError(f"参照{label} {ref!r} 精确匹配到多块：{names}")
        part = [b for b in others if k and k in val(b)]
        if len(part) == 1:
            return part[0]
        if len(part) > 1:
            raise ReuseError(f"参照{label} {ref!r} 不唯一，匹配到：{names}")
        return None

    hit = _pick("board", "板") or _pick("pcb", "PCB")
    if hit is None:
        raise ReuseError(f"工程里没有参照板 {ref!r}（排除目标板后可选：{names}）")
    if hit["pcb"]["uuid"] == tgt_uuid:
        raise ReuseError(f"参照板 {ref!r} 就是目标板自己，换一块")
    return hit


# ---------------------------------------------------------------- 主流程
def _gates_summary(gates: dict) -> dict:
    cats = drc_categories(gates.get("drcRaw"))
    total = sum(cats.values())
    return {"ratlines": gates.get("ratlines"), "drcErr": gates.get("drcErr"), "drcTotal": total,
            "drcCategories": cats, "counts": gates.get("counts")}


def run_reuse(session, target: dict, ref: str | None = None, apply: bool = False, clean: bool = False,
              chunk: int = 60, log=None) -> dict:
    """在同工程里把参照板的摆放 + 走线 + 过孔 + 铺铜移植到目标板。

    session: 已 attach 到目标板的 EdaSession（当前活动板应是目标板）
    target : `select_board()` 的返回（含 board / pcb{name,uuid} / how）
    返回报告 dict（reuse/0.1）；apply=False 只做校验与计划，不动画布。
    """
    log = log or (lambda *_a, **_k: None)
    tgt_uuid = target["pcb"]["uuid"]
    listing = session.probe_listing(session.cli, session.session)
    tgt_snap = session.snapshot()
    tgt_nl = session.netlist()
    tgt_pours = session.read_pours()
    tb = tgt_snap["board"]
    before_cu = {"components": len(tb["components"]), "lines": len(tb["lines"]),
                 "vias": len(tb["vias"]), "pours": len(tgt_pours)}

    # ---- 参照板：显式指定只验这一块；否则遍历其它板找「逐脚同网表且有铜」
    others = [b for b in (listing.get("boards") or [])
              if (b.get("pcb") or {}).get("uuid") and b["pcb"]["uuid"] != tgt_uuid]
    if ref:
        cands = [_match_ref(listing, ref, tgt_uuid)]
    else:
        cands = others
    if not cands:
        raise ReuseError("同工程里没有其它带 PCB 的板可当参照板")
    tried, picked = [], None
    matches = []
    for cand in cands:
        session.switch_to(pcb=cand["pcb"]["name"])
        snap = session.snapshot()
        nl = session.netlist()
        cmp_ = compare_netlists(nl, tgt_nl)
        pours = session.read_pours()
        cb = snap["board"]
        tried.append({"board": cand["board"], "pcb": cand["pcb"]["name"],
                      "netlistOk": cmp_["ok"], "diffCount": cmp_["diffCount"], "pins": cmp_["pins"],
                      "copper": {"lines": len(cb["lines"]), "vias": len(cb["vias"]), "pours": len(pours)}})
        log(f"  参照候选：板「{cand['board']}」→ PCB「{cand['pcb']['name']}」 网表 {'一致' if cmp_['ok'] else '不一致'}"
            f"（{cmp_['diffCount']} 处差异） 铜 {len(cb['lines'])} 线 / {len(cb['vias'])} 孔 / {len(pours)} 铺铜")
        if cmp_["ok"] and (len(cb["lines"]) > 0 or len(cb["vias"]) > 0 or len(pours) > 0):
            matches.append({"cand": cand, "snap": snap, "cmp": cmp_, "pours": pours})
        if ref:
            break
    session.switch_to(pcb=target["pcb"]["name"])  # 无论结果都切回目标板
    if ref:
        if not matches:
            c = tried[0]
            raise ReuseError(f"参照板 {ref!r} 与目标板网表不一致（{c['diffCount']} 处差异，{c['pins']} 脚）；不能复用")
        picked = matches[0]
        how = "from"
    else:
        if len(matches) > 1:
            names = [f"板「{m['cand']['board']}」/ PCB「{m['cand']['pcb']['name']}」" for m in matches]
            raise ReuseError("多块板都满足「逐脚同网表且有铜」，请用 --from 指定：" + "；".join(names))
        if not matches:
            raise ReuseError("同工程里没有「逐脚同网表且已有铜」的板可复用：" +
                             "；".join(f"板「{t['board']}」差异 {t['diffCount']} 脚 / 铜 {t['copper']}" for t in tried))
        picked = matches[0]
        how = "auto"

    ref_cand = picked["cand"]
    ref_board = picked["snap"]["board"]
    ref_pours = picked["pours"]
    cmp_nl = picked["cmp"]

    # ---- 计划
    ids = session.component_ids()
    moves, missing = [], []
    for rc in ref_board["components"]:
        tid = ids.get(rc["designator"])
        if not tid:
            missing.append(rc["designator"])
            continue
        moves.append({"id": tid, "designator": rc["designator"], "x": rc["x"], "y": rc["y"],
                      "rotation": rc["rotation"], "layer": rc["layer"]})
    if missing:
        raise ReuseError(f"目标板缺少参照板上的器件（{len(missing)} 个）：{missing[:12]}… 先在原理图同步/更新 PCB")
    lines_p = [{"net": l["net"], "layer": int(l["layer"]), "x1": l["x1"], "y1": l["y1"],
                "x2": l["x2"], "y2": l["y2"], "width": l["width"]} for l in ref_board["lines"]]
    vias_p = [{"net": v["net"], "x": v["x"], "y": v["y"], "hole": v["hole"], "diameter": v["diameter"]}
              for v in ref_board["vias"]]
    pours_p = [{"net": p["net"], "layer": int(p["layer"]), "name": p["name"], "fill": p.get("fill") or "solid",
                "silos": bool(p.get("silos")), "prio": p.get("prio") or 0, "width": p.get("width") or 0.2,
                "polygon": p["polygon"]} for p in ref_pours]

    needs_clean = any(before_cu[k] > 0 for k in ("lines", "vias", "pours"))
    report = {
        "schemaVersion": REUSE_SCHEMA,
        "mode": "apply" if apply else "dry-run",
        "target": {"board": target["board"], "pcb": target["pcb"]["name"], "pcbUuid": tgt_uuid, "how": target.get("how")},
        "reference": {"board": ref_cand["board"], "pcb": ref_cand["pcb"]["name"],
                      "pcbUuid": ref_cand["pcb"]["uuid"], "how": how},
        "candidates": tried,
        "netlist": {k: cmp_nl[k] for k in ("ok", "pins", "diffCount", "diffs", "netsRef", "netsTarget",
                                           "netsEqual", "componentsOnlyRef", "componentsOnlyTarget")},
        "targetBefore": before_cu,
        "plan": {"moves": len(moves), "lines": len(lines_p), "vias": len(vias_p), "pours": len(pours_p),
                 "needsClean": needs_clean, "cleanRequested": bool(clean)},
    }
    if not apply:
        return report

    # ---- 动手前：目标板已有铜且没 --clean → 拒绝（不擅自清空）
    if needs_clean and not clean:
        raise ReuseError(f"目标板已有铜（{before_cu['lines']} 线 / {before_cu['vias']} 孔 / {before_cu['pours']} 铺铜），"
                         f"复用时不能叠画；确认要覆盖请加 --clean（先删后建）")
    if needs_clean and clean:
        dels = session.delete(lines=[l["id"] for l in tb["lines"]], vias=[v["id"] for v in tb["vias"]],
                              pours=[p["id"] for p in tgt_pours])
        if dels.get("err"):
            raise ReuseError(f"清空目标板既有铜时出错：{dels['err']}")
        report["plan"]["cleaned"] = {"lines": len(tb["lines"]), "vias": len(tb["vias"]), "pours": len(tgt_pours)}

    # ---- 1) 摆放
    mv = session.move_components(moves)
    if mv.get("err"):
        raise ReuseError(f"移动器件出错：{mv['err']}（未保存，已停）")
    snap2 = session.snapshot()
    pc = placement_check(ref_board["components"], snap2["board"]["components"])
    rotated = []
    pad_bad = [m for m in pc["mismatched"] if m["reason"] == "pads"]
    if pad_bad:
        # 镜像封装（同封装但焊盘编号相反）：升 180° 再回读
        rby = {c["designator"]: c for c in ref_board["components"]}
        fix = [{"id": ids[m["designator"]], "designator": m["designator"], "x": rby[m["designator"]]["x"],
                "y": rby[m["designator"]]["y"], "rotation": rby[m["designator"]]["rotation"] + 180,
                "layer": rby[m["designator"]]["layer"]} for m in pad_bad if m["designator"] in ids]
        if fix:
            session.move_components(fix)
            rotated = sorted(f["designator"] for f in fix)
            snap2 = session.snapshot()
            pc = placement_check(ref_board["components"], snap2["board"]["components"])
    report["placement"] = {"moved": len(moves), "err": mv.get("err"), "rotated180": rotated, **pc}
    if pc["mismatched"] or pc["matched"] != pc["total"]:
        raise ReuseError(f"摆放回读校验未过：一致 {pc['matched']}/{pc['total']}，不一致 {pc['mismatched'][:6]}（未保存，已停）")

    # ---- 2) 铜：线 → 过孔 → 铺铜 + 重建覆铜
    lg = session.create_lines_batch(lines_p, chunk=chunk)
    if lg["failed"]:
        raise ReuseError(f"建线失败 {len(lg['failed'])} 条：{lg['failed'][:4]}（未保存，已停）")
    vg = session.create_vias_batch(vias_p)
    if vg["failed"]:
        raise ReuseError(f"建过孔失败 {len(vg['failed'])} 个：{vg['failed'][:4]}（未保存，已停）")
    pg = session.create_pours_batch(pours_p)
    if pg["failed"]:
        raise ReuseError(f"建铺铜失败 {len(pg['failed'])} 块：{pg['failed'][:4]}（未保存，已停）")
    report["created"] = {"lines": lg["created"], "vias": vg["created"], "pours": len(pg["created"]),
                         "rebuilt": "ok" if not str(pg.get("rebuilt") or "").startswith("ERR") else pg.get("rebuilt")}

    # ---- 3) 保存 + 回读 + 门禁 + 与参照板铜比对
    sv = session.save()
    report["save"] = {"saved": bool(sv.get("saved")), "err": sv.get("err"), "missing": sv.get("missing") or [],
                      "counts": sv.get("counts") or {}}
    if not sv.get("saved"):
        raise ReuseError(f"保存失败：{sv.get('err')}（画布已改但未落盘）")
    snap_f = session.snapshot()
    fb = snap_f["board"]
    report["after"] = {"components": len(fb["components"]), "lines": len(fb["lines"]),
                       "vias": len(fb["vias"]), "pours": len(session.read_pours())}
    report["compare"] = copper_compare(ref_board, fb)
    gates = session.gates(wait_ms=6000)
    report["gates"] = _gates_summary(gates)
    return report


def report_text(report: dict) -> str:
    """人类可读的复用报告摘要。"""
    t, r = report["target"], report["reference"]
    out = [f"reuse [{report['mode']}]：目标 板「{t['board']}」→ PCB「{t['pcb']}」  ←  参照 板「{r['board']}」→ PCB「{r['pcb']}」（{r['how']}）",
           f"  网表逐脚比对：{report['netlist']['pins']} 脚，差异 {report['netlist']['diffCount']}，"
           f"网络 {report['netlist']['netsRef']} vs {report['netlist']['netsTarget']}（一致={report['netlist']['netsEqual']}）"]
    tb = report["targetBefore"]
    pl = report["plan"]
    out.append(f"  目标板现状：器件 {tb['components']} / 线 {tb['lines']} / 孔 {tb['vias']} / 铺铜 {tb['pours']}"
               f"；计划移植：器件 {pl['moves']} / 线 {pl['lines']} / 孔 {pl['vias']} / 铺铜 {pl['pours']}"
               f"（目标已有铜需清理={pl['needsClean']}）")
    if "placement" in report:
        p = report["placement"]
        out.append(f"  摆放：{p['matched']}/{p['total']} 一致；镜像封装转 180° 修正 {p.get('rotated180') or '无'}")
    if "created" in report:
        c = report["created"]
        out.append(f"  落笔：线 {c['lines']} / 孔 {c['vias']} / 铺铜 {c['pours']}；重建覆铜 {c['rebuilt']}；保存 {report['save']['saved']}")
    if "compare" in report:
        cmp = report["compare"]
        ln = cmp["lines"]
        out.append(f"  铜比对：线 {ln['ref']}→{ln['target']}（逐段相同 {ln['identicalSegs']}，仅参照 {ln['onlyRef']}，仅目标 {ln['onlyTarget']}）；"
                   f"逐网总长差异 {cmp['netLengthDiffs']['count']} 处；过孔同集合={cmp['vias']['sameSet']}；"
                   f"覆盖 参照被目标 {(cmp['coverage']['refCoveredByTarget']['samples'] - cmp['coverage']['refCoveredByTarget']['uncovered'])}/"
                   f"{cmp['coverage']['refCoveredByTarget']['samples']}")
    if "gates" in report:
        g = report["gates"]
        out.append(f"  门禁：飞线 {g['ratlines']}；DRC 违规 {g['drcTotal']} 条（{len(g['drcCategories'])} 类）；"
                   f"画布 线 {g['counts'].get('lines')} / 孔 {g['counts'].get('vias')} / 铺铜 {g['counts'].get('pours')}")
    return "\n".join(out)
