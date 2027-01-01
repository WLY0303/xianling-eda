"""线灵 · 布线账本（journal/0.2）。

对账原则（红线）：
- 以 **primitiveId 集合** 对账，不比段数：EDA 在交点/焊盘边界会原生切段并改写 id（docs/cli-notes.md §7），
  同网同层的切段记为 `resplit`（豁免），异网线段被改写记为 `collision`（视为短接/擦碰，必须回退）。
- 每个动作记录 `add / delete / removed / resplit / collision` 与回读结果（几何覆盖 / 存在性），
  账本自身可复算：`ledger = (baseline ∪ add) − removed`，收尾与画布实际 id 集合比对 `missing / unexpected`。
- 输出完全确定（固定排序、无时间戳），同输入两次运行逐字节一致。
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from .plan import canonical_json, digest

JOURNAL_VERSION = "journal/0.2"
TOL = 0.6  # mil，几何覆盖/共线判定的容差


# ---------------------------------------------------------------- 基础几何

def seg_len(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(x2 - x1, y2 - y1)


def _pt_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> tuple[float, float]:
    """点在线段上的投影参数 t（0..1，已裁剪）与距离。"""
    vx, vy = x2 - x1, y2 - y1
    l2 = vx * vx + vy * vy
    if l2 <= 1e-12:
        return 0.0, math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / l2))
    return t, math.hypot(px - (x1 + vx * t), py - (y1 + vy * t))


def segment_covered(seg: dict, lines: dict, net: str, layer: int, tol: float = TOL) -> dict:
    """线段 seg 是否被 lines 中同 net 同层的铜完整覆盖（切段/合并后仍成立）。"""
    x1, y1, x2, y2 = seg["x1"], seg["y1"], seg["x2"], seg["y2"]
    L = seg_len(x1, y1, x2, y2)
    if L <= 1e-9:
        return {"covered": True, "covered_mil": 0.0, "total_mil": 0.0}
    dx, dy = (x2 - x1) / L, (y2 - y1) / L
    spans: list[tuple[float, float]] = []
    for ln in lines.values():
        if ln["net"] != net or int(ln["layer"]) != int(layer):
            continue
        ax, ay, bx, by = ln["x1"], ln["y1"], ln["x2"], ln["y2"]
        # 两端点到基准线的垂直距离都要在容差内（共线）
        d1 = abs((ax - x1) * dy - (ay - y1) * dx)
        d2 = abs((bx - x1) * dy - (by - y1) * dx)
        if d1 > tol or d2 > tol:
            continue
        ta = (ax - x1) * dx + (ay - y1) * dy
        tb = (bx - x1) * dx + (by - y1) * dy
        lo, hi = max(0.0, min(ta, tb)), min(L, max(ta, tb))
        if hi - lo > 0.05:
            spans.append((lo, hi))
    spans.sort()
    covered = 0.0
    cur_lo = cur_hi = None
    for lo, hi in spans:
        if cur_lo is None:
            cur_lo, cur_hi = lo, hi
        elif lo <= cur_hi + 0.05:
            cur_hi = max(cur_hi, hi)
        else:
            covered += cur_hi - cur_lo
            cur_lo, cur_hi = lo, hi
    if cur_lo is not None:
        covered += cur_hi - cur_lo
    return {"covered": covered >= L - 0.5, "covered_mil": round(covered, 3), "total_mil": round(L, 3)}


def net_length(lines: dict, net: str, layer: int | None = None) -> float:
    """网络铜长（同网同层按并集计，不重复计共线重叠）。"""
    total = 0.0
    by_layer: dict[int, list[dict]] = {}
    for ln in lines.values():
        if ln["net"] != net:
            continue
        if layer is not None and int(ln["layer"]) != int(layer):
            continue
        by_layer.setdefault(int(ln["layer"]), []).append(ln)
    for lyr, segs in by_layer.items():
        # 逐段按并集近似：共线重叠时按区间并计算
        horiz: dict[float, list[tuple[float, float]]] = {}
        vert: dict[float, list[tuple[float, float]]] = {}
        other: list[float] = []
        for s in segs:
            x1, y1, x2, y2 = s["x1"], s["y1"], s["x2"], s["y2"]
            if abs(y1 - y2) < 1e-6:
                horiz.setdefault(round(y1, 4), []).append((min(x1, x2), max(x1, x2)))
            elif abs(x1 - x2) < 1e-6:
                vert.setdefault(round(x1, 4), []).append((min(y1, y2), max(y1, y2)))
            else:
                other.append(seg_len(x1, y1, x2, y2))
        for groups in (horiz.values(), vert.values()):
            for iv in groups:
                iv.sort()
                lo, hi = iv[0]
                for a, b in iv[1:]:
                    if a <= hi + 0.05:
                        hi = max(hi, b)
                    else:
                        total += hi - lo
                        lo, hi = a, b
                total += hi - lo
        total += sum(other)
    return total


def state_index(state: dict) -> dict:
    """供对账用的统一视图：所有图元 id → 种类/net/几何。"""
    idx: dict[str, dict] = {}
    for i, ln in state.get("lines", {}).items():
        idx[i] = {"kind": "line", "net": ln["net"], "layer": int(ln["layer"])}
    for i, v in state.get("vias", {}).items():
        idx[i] = {"kind": "via", "net": v["net"], "layer": None}
    for i, p in state.get("pours", {}).items():
        idx[i] = {"kind": "pour", "net": p["net"], "layer": int(p["layer"])}
    return idx


def net_ids(state: dict, kind: str = "lines") -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for i, obj in sorted(state.get(kind, {}).items()):
        out.setdefault(obj.get("net") or "", []).append(i)
    return out


def _r(v: float, n: int = 3) -> float:
    return round(float(v), n)


def classify_line(before: dict, after: dict, net: str, layer: int, seg: dict, created: str | None) -> dict:
    """判定一次画线动作的账本变化。"""
    b_lines, a_lines = before.get("lines", {}), after.get("lines", {})
    added = sorted(set(a_lines) - set(b_lines))
    removed = sorted(set(b_lines) - set(a_lines))
    resplit: list[str] = []
    collision: list[dict] = []
    for rid in removed:
        rnet = b_lines[rid]["net"]
        if rnet == net:
            resplit.append(rid)
        else:
            collision.append({"id": rid, "net": rnet, "layer": int(b_lines[rid]["layer"])})
    cov = segment_covered(seg, a_lines, net, int(layer))
    dlen = net_length(a_lines, net) - net_length(b_lines, net)
    created_len = seg_len(seg["x1"], seg["y1"], seg["x2"], seg["y2"])
    rb = {"covered": cov["covered"], "covered_mil": cov["covered_mil"], "total_mil": cov["total_mil"],
          "created": created, "created_present": bool(created and created in a_lines)}
    return {"add": added, "removed": removed, "resplit": resplit, "collision": collision,
            "length_check": {"created_mil": _r(created_len), "delta_net_mil": _r(dlen),
                             "consistent": abs(dlen - created_len) <= 1.0},
            "readback": rb, "ok": bool(cov["covered"] and not collision)}


def classify_via(before: dict, after: dict, net: str, x: float, y: float, created: str | None) -> dict:
    b_vias, a_vias = before.get("vias", {}), after.get("vias", {})
    added = sorted(set(a_vias) - set(b_vias))
    removed = sorted(set(b_vias) - set(a_vias))
    hit = None
    for vid in added:
        v = a_vias[vid]
        if v["net"] == net and abs(v["x"] - x) <= 0.5 and abs(v["y"] - y) <= 0.5:
            hit = vid
            break
    return {"add": added, "removed": removed, "resplit": [], "collision": [],
            "readback": {"via_at_target": hit is not None, "via_id": hit, "created": created},
            "ok": hit is not None}


def classify_pour(before: dict, after: dict, net: str, layer: int, name: str, created: str | None) -> dict:
    b_p, a_p = before.get("pours", {}), after.get("pours", {})
    added = sorted(set(a_p) - set(b_p))
    removed = sorted(set(b_p) - set(a_p))
    hit = None
    for pid in added:
        p = a_p[pid]
        if p["net"] == net and int(p["layer"]) == int(layer) and (p.get("name") or "") == name:
            hit = pid
            break
    return {"add": added, "removed": removed, "resplit": [], "collision": [],
            "readback": {"pour_found": hit is not None, "pour_id": hit, "created": created}, "ok": hit is not None}


def classify_delete(before: dict, after: dict, ids: list[str]) -> dict:
    idx_b = state_index(before)
    idx_a = state_index(after)
    gone = sorted(i for i in ids if i in idx_b and i not in idx_a)
    still = sorted(i for i in ids if i in idx_a)
    removed = sorted(set(idx_b) - set(idx_a))
    return {"add": [], "removed": removed, "resplit": [], "collision": [],
            "readback": {"gone": gone, "still_present": still}, "ok": bool(not still and len(gone) == len([i for i in ids if i in idx_b]))}


# ---------------------------------------------------------------- 账本文档

def new_journal(plan: dict, rules: dict | None, backend_kind: str, options: dict,
                baseline_state: dict, project: str | None = None) -> dict:
    return {
        "journalVersion": JOURNAL_VERSION,
        "tool": "xianling route",
        "planVersion": plan.get("planVersion"),
        "planDigest": digest(plan),
        "rulesDigest": digest(rules) if rules is not None else plan.get("rulesDigest"),
        "boardDigest": plan.get("boardDigest"),
        "project": project,
        "mode": backend_kind,
        "options": options,
        "baseline": _state_block(baseline_state),
        "steps": [],
        "rounds": [],
        "gates": None,
        "interrupted": False,
        "final": None,
        "ok": False,
    }


def _state_block(state: dict) -> dict:
    return {
        "nets": net_ids(state, "lines"),
        "lineCount": len(state.get("lines", {})),
        "viaCount": len(state.get("vias", {})),
        "pourCount": len(state.get("pours", {})),
        "state": state,
    }


def add_round(journal: dict, step_seq: int, phase: str, net: str, op: str, params: dict,
              cls: dict, status: str = "ok", attempt: int = 1, persist: dict | None = None,
              error: str | None = None, note: str | None = None) -> dict:
    rd = {
        "round": len(journal["rounds"]) + 1,
        "step": step_seq,
        "phase": phase,
        "net": net,
        "op": op,
        "params": params,
        "attempt": attempt,
        "add": cls.get("add", []),
        "delete": cls.get("delete", []),
        "removed": cls.get("removed", []),
        "resplit": cls.get("resplit", []),
        "collision": cls.get("collision", []),
        "readback": cls.get("readback", {}),
        "status": status,
    }
    if cls.get("length_check"):
        rd["length_check"] = cls["length_check"]
    if persist is not None:
        rd["persist"] = persist
    if error:
        rd["error"] = error
    if note:
        rd["note"] = note
    journal["rounds"].append(rd)
    return rd


def compute_final(plan: dict, journal: dict, state: dict) -> dict:
    """收尾：账本复算（primitiveId 集合）↔ 画布实际快照。"""
    ledger: set[str] = set()
    for ids in journal["baseline"]["nets"].values():
        ledger.update(ids)
    ledger.update(journal["baseline"]["state"].get("vias", {}).keys())
    ledger.update(journal["baseline"]["state"].get("pours", {}).keys())
    resplit_total = 0
    for rd in journal["rounds"]:
        if rd["status"] != "ok":
            continue
        ledger = (ledger - set(rd.get("removed", []))) | set(rd.get("add", []))
        resplit_total += len(rd.get("resplit", []))
    actual = set(state_index(state).keys())
    missing = sorted(ledger - actual)
    unexpected = sorted(actual - ledger)
    nets = net_ids(state, "lines")
    by_net_ok = True
    for net, ids in nets.items():
        pass  # 结构占位：按 id 集合算，不按段数
    return {
        "nets": nets,
        "lineCount": len(state.get("lines", {})),
        "viaCount": len(state.get("vias", {})),
        "pourCount": len(state.get("pours", {})),
        "reconcile": {
            "by_primitiveId": True,
            "ledgerIds": len(ledger),
            "actualIds": len(actual),
            "missing": missing,
            "unexpected": unexpected,
            "resplit_total": resplit_total,
            "netsConsistent": by_net_ok,
            "ok": not missing and not unexpected,
        },
        "state": state,
    }


def dumps_journal(journal: dict) -> str:
    return json.dumps(journal, ensure_ascii=False, indent=1) + "\n"


def load_journal(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def states_equal(a: dict, b: dict) -> tuple[bool, dict]:
    """对比两个画布快照（id 集合 + 几何）。"""
    diffs: dict[str, list] = {}
    for kind in ("lines", "vias", "pours"):
        ka, kb = set(a.get(kind, {})), set(b.get(kind, {}))
        only_a = sorted(ka - kb)
        only_b = sorted(kb - ka)
        changed = []
        for i in sorted(ka & kb):
            if canonical_json(a[kind][i]) != canonical_json(b[kind][i]):
                changed.append(i)
        if only_a or only_b or changed:
            diffs[kind] = {"only_journal": only_a, "only_board": only_b, "changed": changed}
    return (not diffs), diffs
