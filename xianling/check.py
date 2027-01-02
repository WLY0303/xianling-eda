"""线灵 · 规则合规校验（check/0.1）。

输入板快照（board.json，可含线/过孔/铺铜/焊盘几何/器件）+ 可选 rules.json + 可选原生 DRC 结果，
输出四态报告：PASS / WARN / FAIL / UNKNOWN。

约定：
- **UNKNOWN ≠ PASS**：缺 rules / 缺电流 / 缺叠层 / 焊盘缺坐标 / 没跑原生 DRC，一律报 UNKNOWN 并写明缺什么；
- 每个 FAIL/WARN 都带可执行的修正（fix）与定位对象（objects）；
- 阈值全部来自 `rules/check_rules.json`（每条带 source），不在此文件里硬编码判断数字。
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

CHECK_VERSION = "check/0.1"
ROOT = Path(__file__).resolve().parent.parent
STATUS_ORDER = {"FAIL": 0, "UNKNOWN": 1, "WARN": 2, "PASS": 3, "INFO": 4}
OVERALL_ORDER = ("FAIL", "UNKNOWN", "WARN", "PASS")
DISPLAY_RANK = {"PASS": 0, "INFO": 1, "WARN": 2, "UNKNOWN": 3, "FAIL": 4}


class CheckError(ValueError):
    pass


def load_check_rules(path: str | Path | None = None) -> dict:
    p = Path(path) if path else ROOT / "rules" / "check_rules.json"
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise CheckError(f"找不到校验规则表：{p}") from e
    except json.JSONDecodeError as e:
        raise CheckError(f"校验规则表不是合法 JSON：{p}（{e}）") from e
    rules = doc.get("rules")
    if not isinstance(rules, dict) or not rules:
        raise CheckError(f"校验规则表缺少 rules 字典：{p}")
    for rid, cfg in rules.items():
        if not isinstance(cfg, dict) or not cfg.get("source"):
            raise CheckError(f"校验规则 {rid} 缺 source（无出处的规则不许进表）")
    return doc


# ---------------------------------------------------------------- 板快照归一

def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _board(bd: dict) -> dict:
    return bd.get("board") if isinstance(bd.get("board"), dict) else bd


def extract(bd: dict) -> dict:
    """把板快照归一成几何检查用的结构。"""
    b = _board(bd)
    lines = []
    for ln in b.get("lines") or []:
        if not (_num(ln.get("x1")) and _num(ln.get("y1")) and _num(ln.get("x2")) and _num(ln.get("y2"))):
            continue
        lines.append({
            "id": str(ln.get("id") or ln.get("primitiveId") or f"L{len(lines)+1}"),
            "net": ln.get("net") or "",
            "layer": int(ln.get("layer", 1)),
            "x1": float(ln["x1"]), "y1": float(ln["y1"]),
            "x2": float(ln["x2"]), "y2": float(ln["y2"]),
            "w": float(ln.get("width", ln.get("w", 10.0)) or 10.0),
        })
    vias = []
    for v in b.get("vias") or []:
        if not (_num(v.get("x")) and _num(v.get("y"))):
            continue
        hole = v.get("hole", v.get("hole_mil", 12.0))
        dia = v.get("dia", v.get("diameter", v.get("diameter_mil", 24.0)))
        vias.append({"id": str(v.get("id") or f"V{len(vias)+1}"), "net": v.get("net") or "",
                     "x": float(v["x"]), "y": float(v["y"]),
                     "hole": float(hole) if _num(hole) else 12.0,
                     "dia": float(dia) if _num(dia) else 24.0})
    comps = []
    pads = []
    for c in b.get("components") or []:
        des = c.get("designator") or "?"
        bb = c.get("bbox")
        clayer = int(c.get("layer") or 1)
        comps.append({
            "designator": des,
            "name": c.get("name") or "",
            "footprint": c.get("footprint") or "",
            "value": c.get("value") or "",
            "layer": clayer,
            "x": float(c["x"]) if _num(c.get("x")) else None,
            "y": float(c["y"]) if _num(c.get("y")) else None,
            "bbox": [float(v) for v in bb] if isinstance(bb, (list, tuple)) and len(bb) == 4 and all(_num(v) for v in bb) else None,
            "pads": [],
        })
        for p in c.get("pads") or []:
            pd = {"ref": des, "padNumber": str(p.get("padNumber", p.get("num", ""))), "net": p.get("net") or "",
                  "primitiveId": str(p.get("primitiveId") or p.get("id") or ""),
                  "x": float(p["x"]) if _num(p.get("x")) else None,
                  "y": float(p["y"]) if _num(p.get("y")) else None,
                  "w": float(p.get("w", 0.0)) if _num(p.get("w")) else None,
                  "h": float(p.get("h", 0.0)) if _num(p.get("h")) else None,
                  "shape": (p.get("shape") or "RECT").upper(),
                  "through": bool(p.get("through")),
                  "clayer": clayer}
            comps[-1]["pads"].append(pd)
            pads.append(pd)
    comp_by_des = {c["designator"]: c for c in comps}
    for c in comps:
        w = [p for p in c["pads"] if p["x"] is not None and p["y"] is not None]
        if c["bbox"] is None and w:
            half = 0.0
            for p in w:
                half = max(half, (p["w"] or 0.0) / 2.0, (p["h"] or 0.0) / 2.0)
            c["_bbox_source"] = "pads"
            c["bbox"] = [min(p["x"] for p in w) - half, min(p["y"] for p in w) - half,
                         max(p["x"] for p in w) + half, max(p["y"] for p in w) + half]
        if (c["x"] is None or c["y"] is None) and c["bbox"] is not None:
            c["x"] = (c["bbox"][0] + c["bbox"][2]) / 2.0
            c["y"] = (c["bbox"][1] + c["bbox"][3]) / 2.0
        if c["bbox"] is None and c["x"] is not None and c["y"] is not None:
            c["_bbox_source"] = "nominal"
            c["bbox"] = [c["x"] - 50.0, c["y"] - 50.0, c["x"] + 50.0, c["y"] + 50.0]
    pads_geom = sum(1 for p in pads if p["x"] is not None and p["y"] is not None)
    return {"lines": lines, "vias": vias, "pads": pads, "comps": comps, "comp_by_des": comp_by_des,
            "pads_total": len(pads), "pads_geom": pads_geom,
            "nets": sorted(set([ln["net"] for ln in lines if ln["net"]]) | set([v["net"] for v in vias if v["net"]])
                           | set([p["net"] for p in pads if p["net"]]))}


# ---------------------------------------------------------------- 几何

def pt_seg_dist(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    vx, vy = x2 - x1, y2 - y1
    l2 = vx * vx + vy * vy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * vx + (py - y1) * vy) / l2))
    return math.hypot(px - (x1 + vx * t), py - (y1 + vy * t))


def _orient(ax, ay, bx, by, cx, cy) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def segs_intersect(a: tuple, b: tuple) -> bool:
    (ax1, ay1, ax2, ay2), (bx1, by1, bx2, by2) = a, b
    d1 = _orient(bx1, by1, bx2, by2, ax1, ay1)
    d2 = _orient(bx1, by1, bx2, by2, ax2, ay2)
    d3 = _orient(ax1, ay1, ax2, ay2, bx1, by1)
    d4 = _orient(ax1, ay1, ax2, ay2, bx2, by2)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        return True
    return False


def seg_seg_dist(a: tuple, b: tuple) -> float:
    if segs_intersect(a, b):
        return 0.0
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    return min(pt_seg_dist(ax1, ay1, bx1, by1, bx2, by2), pt_seg_dist(ax2, ay2, bx1, by1, bx2, by2),
               pt_seg_dist(bx1, by1, ax1, ay1, ax2, ay2), pt_seg_dist(bx2, by2, ax1, ay1, ax2, ay2))


def pt_rect_dist(px: float, py: float, rect: tuple) -> float:
    x0, y0, x1, y1 = rect
    return math.hypot(max(x0 - px, 0.0, px - x1), max(y0 - py, 0.0, py - y1))


def pt_rect_dist_rect(px: float, py: float, rect: tuple, hw: float, hh: float = None) -> float:
    """点到「中心 (px,py)、半宽 hw（半高 hh）」矩形的距离（旋转 0 的保守包围盒）。"""
    hh = hw if hh is None else hh
    box = (px - hw, py - hh, px + hw, py + hh)
    x0, y0, x1, y1 = rect
    return math.hypot(max(box[0] - x1, 0.0, x0 - box[2]), max(box[1] - y1, 0.0, y0 - box[3]))


def seg_rect_hit(seg: tuple, rect: tuple) -> bool:
    """线段是否进入矩形（含整段在内部）。"""
    x1, y1, x2, y2 = seg
    x0, y0, x3, y3 = rect
    if segs_intersect(seg, (x0, y0, x3, y0)) or segs_intersect(seg, (x3, y0, x3, y3)) or \
       segs_intersect(seg, (x3, y3, x0, y3)) or segs_intersect(seg, (x0, y3, x0, y0)):
        return True
    return x0 <= x1 <= x3 and y0 <= y1 <= y3


def pt_in_rect(px: float, py: float, rect: tuple, tol: float = 0.0) -> bool:
    x0, y0, x1, y1 = rect
    return (x0 - tol) <= px <= (x1 + tol) and (y0 - tol) <= py <= (y1 + tol)


def pt_in_pad(pad: dict, px: float, py: float, tol: float = 0.5) -> bool:
    if pad.get("x") is None or pad.get("y") is None:
        return False
    dx, dy = abs(px - pad["x"]), abs(py - pad["y"])
    hw, hh = (pad.get("w") or 0.0) / 2.0, (pad.get("h") or 0.0) / 2.0
    if pad.get("shape") == "OVAL":
        # 跑道形：以短边为直径、沿长边方向拉长的胶囊（不是椭圆；椭圆会把焊盘两端角误判在外）
        r = min(hw, hh)
        cx = max(0.0, dx - (hw - r))
        cy = max(0.0, dy - (hh - r))
        return math.hypot(cx, cy) <= r + tol
    if pad.get("shape") in ("ELLIPSE", "CIRCLE"):
        return (dx / max(hw + tol, 1e-6)) ** 2 + (dy / max(hh + tol, 1e-6)) ** 2 <= 1.0
    return dx <= hw + tol and dy <= hh + tol


# ---------------------------------------------------------------- 规则索引

def _rules_by_net(rules: dict | None) -> tuple[dict, dict]:
    if not isinstance(rules, dict):
        return {}, {}
    proc = rules.get("process") or {}
    rbn = {}
    for r in rules.get("rules") or []:
        if isinstance(r, dict) and r.get("net"):
            rbn[r["net"]] = r
    return rbn, proc


def _req_gap(na: str, nb: str, rbn: dict, proc: dict, cfg: dict) -> float:
    base = float(cfg.get("min_mil_fallback", 6.0))
    if _num(proc.get("min_spacing_mil")):
        base = max(base, float(proc["min_spacing_mil"]))
    for n in (na, nb):
        r = rbn.get(n)
        if r and _num(r.get("spacing_mil")):
            base = max(base, float(r["spacing_mil"]))
    return base


def _drc_violations(drc) -> tuple[int | None, list]:
    """归一原生 DRC 结果：支持 {groups, leaves} / 裸分组树 / {violations, details} / []。"""
    if drc is None:
        return None, []
    if isinstance(drc, dict):
        if isinstance(drc.get("leaves"), list):
            return len(drc["leaves"]), list(drc["leaves"])
        if "violations" in drc:
            det = drc.get("details") or []
            return int(drc["violations"]), list(det)
        drc = drc.get("groups", [])
    if isinstance(drc, list):
        leaves = []
        if not drc:
            return 0, []
        for item in drc:
            if isinstance(item, dict) and "list" in item:
                for g in item.get("list") or []:
                    if isinstance(g, dict) and "list" in g:
                        leaves.extend(g.get("list") or [])
                    else:
                        leaves.append(g)
            elif isinstance(item, dict) and ("errorType" in item or "ruleName" in item):
                leaves.append(item)
        return len(leaves), leaves
    return None, []


def _drc_text(leaf) -> str:
    if not isinstance(leaf, dict):
        return str(leaf)[:160]
    parts = [str(leaf.get("ruleName") or leaf.get("errorType") or "")]
    ex = leaf.get("explanation")
    if isinstance(ex, dict) and ex.get("str"):
        parts.append(str(ex.get("str")))
    elif isinstance(ex, str):
        parts.append(ex)
    for key in ("obj1", "obj2"):
        o = leaf.get(key)
        if isinstance(o, dict) and (o.get("typeName") or o.get("suffix")):
            parts.append(f"{o.get('typeName', '')}{o.get('suffix', '') or ''}".strip())
    return " | ".join(p for p in parts if p)[:220]


# ---------------------------------------------------------------- 主入口

def run_checks(board_doc: dict, rules: dict | None = None, drc=None,
               check_rules: dict | None = None, plan_rules: dict | None = None,
               limit: int = 40) -> dict:
    cr = check_rules or load_check_rules()
    cfg = cr["rules"]
    if plan_rules is None:
        try:
            from .plan import load_plan_rules
            plan_rules = load_plan_rules()
        except Exception:  # pragma: no cover
            plan_rules = {"rules": {}}
    g = extract(board_doc)
    rbn, proc = _rules_by_net(rules)
    lines, vias, pads, comps = g["lines"], g["vias"], g["pads"], g["comps"]
    items: list[dict] = []

    def add(rule_id: str, status: str, message: str, objects: list | None = None,
            fix: str | None = None, title: str | None = None, **extra) -> None:
        it = {"rule_id": rule_id, "status": status, "title": title or rule_id, "message": message}
        if objects:
            it["objects"] = objects
        if fix:
            it["fix"] = fix
        it.update(extra)
        items.append(it)

    def rhelp(rid: str) -> str:
        return str(cfg.get(rid, {}).get("source", ""))

    # ------------------------------------------------------------ 1. 数据完整度
    missing_pads = g["pads_total"] - g["pads_geom"]
    data_ok = True
    if missing_pads > 0:
        data_ok = False
        add("DATA-GEOM-01", "UNKNOWN",
            f"快照缺焊盘坐标：{missing_pads}/{g['pads_total']} 个焊盘没有 x/y，"
            "线-焊盘间距、端点落焊盘、去耦距离等依赖焊盘几何的判定无法完成（这些判定报 UNKNOWN，不报 PASS）",
            fix="重新回读板快照（pcb_PrimitivePad.getAll() 含 getState_X/Y）后再跑 check")
    if not lines and not vias:
        add("DATA-GEOM-01", "UNKNOWN", "快照里没有任何走线/过孔（lines/vias 为空），无从校验",
            fix="确认 board.json 含 lines/vias 回读数据")
    if missing_pads == 0 and (lines or vias):
        add("DATA-GEOM-01", "PASS", f"快照完整：走线 {len(lines)} 段 / 过孔 {len(vias)} 个 / 焊盘 {g['pads_total']} 个（含坐标）")

    # ------------------------------------------------------------ 2. 原生 DRC
    n_drc, drc_leaves = _drc_violations(drc)
    if n_drc is None:
        add("DRC-NATIVE-01", "UNKNOWN", "未提供原生 DRC 结果（pcb_Drc.check），不能把“没查到”当成通过",
            fix="先重算飞线（startCalculatingRatline）再 pcb_Drc.check(true,false,true)，结果用 --drc 传入或由 route 账本 gates 带入")
    elif n_drc == 0:
        add("DRC-NATIVE-01", "PASS", "原生 DRC 0 违规")
    else:
        for leaf in drc_leaves[:limit]:
            add("DRC-NATIVE-01", "FAIL", "原生 DRC 违规：" + _drc_text(leaf),
                fix="按 DRC 报告定位到对象后修正（先删后画，见 docs/pcb-routing-sop.md §6）")
        if len(drc_leaves) > limit:
            add("DRC-NATIVE-01", "FAIL", f"另有 {len(drc_leaves) - limit} 条原生 DRC 违规未逐条列出（共 {n_drc} 条）")

    # ------------------------------------------------------------ 3. 线宽
    widths = {rid: cfg[rid].get("width_tol_mil", 0.05) for rid in ("WIDTH-CURRENT-01", "WIDTH-RULE-01")}
    if rules is None:
        add("WIDTH-CURRENT-01", "UNKNOWN", "未提供 rules.json，无法判定供电线宽是否满足载流要求", fix="--rules rules.json")
        add("WIDTH-RULE-01", "UNKNOWN", "未提供 rules.json，无法判定各网络走线线宽是否达到规则 width_mil", fix="--rules rules.json")
    elif not lines:
        add("WIDTH-CURRENT-01", "UNKNOWN", "快照内无走线，线宽检查未执行")
        add("WIDTH-RULE-01", "UNKNOWN", "快照内无走线，线宽检查未执行")
    else:
        cur_fail, cur_unknown, cur_pass, rule_fail, rule_pass = [], [], 0, [], 0
        nets_in_lines = sorted(set(ln["net"] for ln in lines if ln["net"]))
        for net in nets_in_lines:
            r = rbn.get(net)
            net_lines = [ln for ln in lines if ln["net"] == net]
            min_w = min(ln["w"] for ln in net_lines)
            if r is None:
                cur_unknown.append((net, len(net_lines), min_w))
                continue
            cls = r.get("class")
            req = float(r.get("width_mil", 0))
            if cls == "power":
                if not _num(r.get("current_a")):
                    cur_unknown.append((net, len(net_lines), min_w))
                else:
                    bad = [ln for ln in net_lines if ln["w"] < req - widths["WIDTH-CURRENT-01"]]
                    if bad:
                        cur_fail.append((net, req, min_w, len(bad), len(net_lines), float(r["current_a"]), r))
                    else:
                        cur_pass += 1
            if req > 0:
                bad_all = [ln for ln in net_lines if ln["w"] < req - widths["WIDTH-RULE-01"]]
                if bad_all:
                    rule_fail.append((net, req, min_w, len(bad_all), len(net_lines), r))
                else:
                    rule_pass += 1
        for net, req, min_w, nb, total, cur, r in cur_fail[:limit]:
            add("WIDTH-CURRENT-01", "FAIL",
                f"{net}（{cur:g}A）有 {nb}/{total} 段走线宽 {min_w:g}mil < 规则要求 {req:g}mil（{', '.join(r.get('rule_ids', []))}）",
                objects=[f"net:{net}"],
                fix=f"把 {net} 走线加宽到 ≥{req:g}mil（按 {cur:g}A/外层 IPC-2221 ΔT10 计算）；或换 2oz 铜 / 多根并行分流后重生成规则",
                required_mil=req, actual_mil=min_w)
        for net, n, min_w in cur_unknown[:limit]:
            add("WIDTH-CURRENT-01", "UNKNOWN",
                f"{net} 属供电类但 rules.json 未提供 current_a（现有 {n} 段，最细 {min_w:g}mil），无法判定载流是否够",
                objects=[f"net:{net}"], fix=f"用 xianling rule --currents '{{\"{net}\": <实测/限流电流A>}}' 重新生成规则")
        if cur_pass and not cur_fail and not cur_unknown:
            add("WIDTH-CURRENT-01", "PASS", f"{cur_pass} 个供电网络线宽 ≥ 规则要求（按 current_a 计算）")
        for net, req, min_w, nb, total, r in rule_fail[:limit]:
            add("WIDTH-RULE-01", "FAIL",
                f"{net}（{r.get('class')}）有 {nb}/{total} 段走线宽 {min_w:g}mil < 规则 width_mil {req:g}mil",
                objects=[f"net:{net}"], fix=f"把 {net} 走线加宽到 {req:g}mil（规则来源：{', '.join(r.get('rule_ids', []))}）",
                required_mil=req, actual_mil=min_w)
        if rule_pass and not rule_fail:
            add("WIDTH-RULE-01", "PASS", f"{rule_pass} 个网络的走线宽度 ≥ 规则 width_mil")

    # ------------------------------------------------------------ 4. 间距
    if rules is None:
        add("SPACING-01", "UNKNOWN", "未提供 rules.json，无法取得各网络 spacing_mil，间距检查未执行", fix="--rules rules.json")
    elif lines or vias:
        sp_cfg = cfg["SPACING-01"]
        tol = float(sp_cfg.get("tol_mil", 0.1))
        viol = []
        # 线-线
        for i in range(len(lines)):
            a = lines[i]
            for j in range(i + 1, len(lines)):
                b = lines[j]
                if a["layer"] != b["layer"] or a["net"] == b["net"]:
                    continue
                req = _req_gap(a["net"], b["net"], rbn, proc, sp_cfg)
                # 包围盒粗筛：x/y 投影都相隔超过 req + 半宽和就跳过
                margin = (a["w"] + b["w"]) / 2.0 + req + 0.5
                if (min(a["x1"], a["x2"]) - max(b["x1"], b["x2"]) > margin or
                        min(b["x1"], b["x2"]) - max(a["x1"], a["x2"]) > margin or
                        min(a["y1"], a["y2"]) - max(b["y1"], b["y2"]) > margin or
                        min(b["y1"], b["y2"]) - max(a["y1"], a["y2"]) > margin):
                    continue
                d = seg_seg_dist((a["x1"], a["y1"], a["x2"], a["y2"]), (b["x1"], b["y1"], b["x2"], b["y2"])) - (a["w"] + b["w"]) / 2.0
                if d < req - tol:
                    viol.append(("line-line", a["net"], b["net"], d, req, f"line:{a['id']}×line:{b['id']}",
                                 a["layer"], round((a["x1"] + a["x2"] + b["x1"] + b["x2"]) / 4, 1),
                                 round((a["y1"] + a["y2"] + b["y1"] + b["y2"]) / 4, 1)))
        # 线-过孔
        for a in lines:
            for v in vias:
                if a["net"] == v["net"]:
                    continue
                req = _req_gap(a["net"], v["net"], rbn, proc, sp_cfg)
                d = pt_seg_dist(v["x"], v["y"], a["x1"], a["y1"], a["x2"], a["y2"]) - a["w"] / 2.0 - v["dia"] / 2.0
                if d < req - tol:
                    viol.append(("line-via", a["net"], v["net"], d, req, f"line:{a['id']}×via:{v['id']}",
                                 a["layer"], round(v["x"], 1), round(v["y"], 1)))
        # 过孔-过孔（通孔贯穿所有层）
        for i in range(len(vias)):
            for j in range(i + 1, len(vias)):
                va, vb = vias[i], vias[j]
                if va["net"] == vb["net"]:
                    continue
                req = _req_gap(va["net"], vb["net"], rbn, proc, sp_cfg)
                d = math.hypot(va["x"] - vb["x"], va["y"] - vb["y"]) - va["dia"] / 2.0 - vb["dia"] / 2.0
                if d < req - tol:
                    viol.append(("via-via", va["net"], vb["net"], d, req, f"via:{va['id']}×via:{vb['id']}",
                                 None, round(va["x"], 1), round(va["y"], 1)))
        viol.sort(key=lambda t: (t[0], t[1], t[2], t[5]))
        for kind, na, nb, d, req, objs, layer, x, y in viol[:limit]:
            add("SPACING-01", "FAIL",
                f"{kind} 间距不足：{na} 与 {nb} 边到边 {max(d, 0.0):.1f}mil < 要求 {req:g}mil（{objs}，层 {layer}，近 ({x},{y})）",
                objects=[objs], fix=f"拉开 {na}/{nb} 间距到 ≥{req:g}mil：移线/换层/绕行（保持 45° 折点）",
                actual_mil=round(max(d, 0.0), 3), required_mil=req, kind=kind)
        if len(viol) > limit:
            add("SPACING-01", "FAIL", f"另有 {len(viol) - limit} 处间距不足未逐条列出（共 {len(viol)} 处）")
        if not viol:
            add("SPACING-01", "PASS", f"线-线/线-过孔/过孔-过孔 间距全部 ≥ max(6mil, 双方 spacing_mil)（{len(lines)} 段 / {len(vias)} 孔）")
        # 焊盘相关间距
        if missing_pads > 0:
            add("SPACING-01", "UNKNOWN", f"{missing_pads} 个焊盘缺坐标：线-焊盘 / 过孔-焊盘 / 焊盘-焊盘间距未检查",
                fix="回读含焊盘坐标的板快照后重跑")
        elif rules is None:
            pass
        else:
            pad_viol = []
            for a in lines:
                ax0, ax1 = min(a["x1"], a["x2"]), max(a["x1"], a["x2"])
                ay0, ay1 = min(a["y1"], a["y2"]), max(a["y1"], a["y2"])
                for p in pads:
                    if p["x"] is None or p["net"] == a["net"]:
                        continue
                    if not (p.get("through") or int(p.get("clayer") or 1) == a["layer"]):
                        continue  # 贴片焊盘只在本层与走线比间距（底面器件焊盘不与顶层走线冲突）
                    hw, hh = (p.get("w") or 0.0) / 2.0, (p.get("h") or 0.0) / 2.0
                    req = _req_gap(a["net"], p["net"], rbn, proc, sp_cfg)
                    # 包围盒粗筛（粗筛留足余量，避免漏报）
                    margin = hw + hh + a["w"] / 2.0 + req + 1.0
                    if p["x"] < ax0 - margin or p["x"] > ax1 + margin or p["y"] < ay0 - margin or p["y"] > ay1 + margin:
                        continue
                    # 焊盘按内切圆保守估计（矩形焊盘四角更近的情况交给原生 DRC）
                    d = pt_seg_dist(p["x"], p["y"], a["x1"], a["y1"], a["x2"], a["y2"]) - a["w"] / 2.0 - min(hw, hh)
                    if d < req - tol:
                        pad_viol.append((a["net"], p["net"], d, req, f"line:{a['id']}×pad:{p['ref']}.{p['padNumber']}"))
            pad_viol.sort(key=lambda t: (t[0], t[1], t[4]))
            for na, nb, d, req, objs in pad_viol[:limit]:
                add("SPACING-01", "FAIL",
                    f"line-pad 间距不足：{na} 走线与 {nb} 焊盘 {max(d, 0.0):.1f}mil < 要求 {req:g}mil（{objs}）",
                    objects=[objs], fix="挪线让开焊盘（间距取焊盘内切圆保守估计，精确值以原生 DRC 为准）",
                    actual_mil=round(max(d, 0.0), 3), required_mil=req, kind="line-pad")

    # ------------------------------------------------------------ 5. 角度
    ang_cfg = cfg["ANGLE-01"]
    acute_max = float(ang_cfg.get("acute_max_turn_deg", 88.0))
    right_max = float(ang_cfg.get("right_angle_max_turn_deg", 100.0))
    by_net_layer: dict[tuple, list] = {}
    for ln in lines:
        by_net_layer.setdefault((ln["net"], ln["layer"]), []).append(ln)
    acute_hits, right_hits = [], []
    for (net, layer), segs in by_net_layer.items():
        ends: dict[tuple, list] = {}
        for ln in segs:
            ends.setdefault((round(ln["x1"], 2), round(ln["y1"], 2)), []).append((ln, "start"))
            ends.setdefault((round(ln["x2"], 2), round(ln["y2"], 2)), []).append((ln, "end"))
        seen = set()
        for pt, lst in ends.items():
            if len(lst) < 2:
                continue
            for i in range(len(lst)):
                for j in range(len(lst)):
                    if i == j:
                        continue
                    la, sa = lst[i]
                    lb, sb = lst[j]
                    if la["id"] == lb["id"]:
                        continue
                    key = tuple(sorted([la["id"], lb["id"]]))
                    if key in seen:
                        continue
                    # A 进入 pt，B 从 pt 离开
                    ax, ay = (la["x1"], la["y1"]) if sa == "end" else (la["x2"], la["y2"])
                    bx, by = (lb["x2"], lb["y2"]) if sb == "start" else (lb["x1"], lb["y1"])
                    v1 = (pt[0] - ax, pt[1] - ay)
                    v2 = (bx - pt[0], by - pt[1])
                    l1 = math.hypot(*v1)
                    l2 = math.hypot(*v2)
                    if l1 < 1e-6 or l2 < 1e-6:
                        continue
                    cosv = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (l1 * l2)))
                    # v1 进入方向、v2 离开方向：两者夹角 180° = 直行；0° = 原路折返。
                    # 铜箔的内侧夹角 inside = 180° − 两者夹角（直线 180°、45° 折弯 135°、直角 90°、折返 0°）。
                    turn = 180.0 - math.degrees(math.acos(cosv))
                    if turn < acute_max:
                        acute_hits.append((net, layer, pt, turn, la["id"], lb["id"]))
                        seen.add(key)
                    elif turn <= right_max:
                        right_hits.append((net, layer, pt, turn, la["id"], lb["id"]))
                        seen.add(key)
    if not lines:
        pass
    else:
        for net, layer, pt, turn, ia, ib in acute_hits[:limit]:
            add("ANGLE-01", "FAIL", f"{net} 在 ({pt[0]:g},{pt[1]:g}) 锐角回折 {turn:.1f}°（line:{ia}×line:{ib}，层 {layer}）",
                objects=[f"line:{ia}", f"line:{ib}"], fix="锐角回折改 45° 折线；删掉该段重画（先删后画）", angle_deg=round(turn, 2))
        for net, layer, pt, turn, ia, ib in right_hits[:limit]:
            add("ANGLE-01", "WARN", f"{net} 在 ({pt[0]:g},{pt[1]:g}) 直角/近直角转弯 {turn:.1f}°（line:{ia}×line:{ib}，层 {layer}）",
                objects=[f"line:{ia}", f"line:{ib}"], fix="折点切 45° 倒角（如 10–15mil 倒角）或改 45° 折线", angle_deg=round(turn, 2))
        if not acute_hits and not right_hits:
            add("ANGLE-01", "PASS", f"走线折点全部 45°/135° 或直线（{len(lines)} 段）")

    # ------------------------------------------------------------ 6. 悬空
    d_cfg = cfg["DANGLING-01"]
    dtol = float(d_cfg.get("tol_mil", 0.5))
    pads_by_net: dict[str, list] = {}
    for p in pads:
        if p["net"]:
            pads_by_net.setdefault(p["net"], []).append(p)
    vias_by_net: dict[str, list] = {}
    for v in vias:
        vias_by_net.setdefault(v["net"], []).append(v)
    dangling, unresolved = [], []
    for ln in lines:
        if not ln["net"]:
            continue
        for (px, py, tag) in ((ln["x1"], ln["y1"], "start"), (ln["x2"], ln["y2"], "end")):
            ok = False
            # 同网同层其它线
            for o in lines:
                if o["id"] == ln["id"] or o["net"] != ln["net"] or o["layer"] != ln["layer"]:
                    continue
                if pt_seg_dist(px, py, o["x1"], o["y1"], o["x2"], o["y2"]) <= dtol:
                    ok = True
                    break
            if ok:
                continue
            # 同网过孔（孔盘半径内即连通）
            for v in vias_by_net.get(ln["net"], []):
                if math.hypot(px - v["x"], py - v["y"]) <= v["dia"] / 2.0 + dtol:
                    ok = True
                    break
            if ok:
                continue
            # 同网焊盘
            pn = [p for p in pads_by_net.get(ln["net"], [])]
            for p in pn:
                if p["x"] is not None and (p.get("through") or int(p.get("clayer") or 1) == ln["layer"]) \
                        and pt_in_pad(p, px, py, dtol):
                    ok = True
                    break
            if ok:
                continue
            if pn and any(p["x"] is None for p in pn):
                unresolved.append((ln, tag, px, py))
            elif not pn and not vias_by_net.get(ln["net"]):
                unresolved.append((ln, tag, px, py))
            else:
                dangling.append((ln, tag, px, py))
    if unresolved:
        add("DANGLING-01", "UNKNOWN",
            f"{len(unresolved)} 个走线端点无法判定是否落焊盘（对应网络焊盘缺坐标或规则表未收录该网络），报 UNKNOWN 不算通过",
            fix="回读含焊盘坐标的快照后重跑 check")
    for ln, tag, px, py in dangling[:limit]:
        add("DANGLING-01", "FAIL", f"{ln['net']} 走线端点悬空：({px:g},{py:g})（line:{ln['id']} {tag}，层 {ln['layer']}）",
            objects=[f"line:{ln['id']}"], fix="把端点接到同网焊盘/过孔/走线，或删掉多余线段（先删后画）",
            point=[px, py])
    if len(dangling) > limit:
        add("DANGLING-01", "FAIL", f"另有 {len(dangling) - limit} 个悬空端点未逐条列出（共 {len(dangling)} 个）")
    if lines and not dangling and not unresolved:
        add("DANGLING-01", "PASS", f"{len(lines)} 段走线的端点全部接在同网焊盘/过孔/走线上")

    # ------------------------------------------------------------ 7. 共线重叠/零长线
    if lines:
        ov_cfg = cfg["OVERLAP-01"]
        min_ov = float(ov_cfg.get("min_overlap_mil", 0.5))
        zero_len = float(ov_cfg.get("zero_len_mil", 0.01))
        overlaps, zeros = [], []
        for ln in lines:
            if math.hypot(ln["x2"] - ln["x1"], ln["y2"] - ln["y1"]) < zero_len:
                zeros.append(ln)
        for i in range(len(lines)):
            a = lines[i]
            la = math.hypot(a["x2"] - a["x1"], a["y2"] - a["y1"])
            if la < zero_len:
                continue
            ux, uy = (a["x2"] - a["x1"]) / la, (a["y2"] - a["y1"]) / la
            for j in range(i + 1, len(lines)):
                b = lines[j]
                if a["net"] != b["net"] or a["layer"] != b["layer"]:
                    continue
                lb = math.hypot(b["x2"] - b["x1"], b["y2"] - b["y1"])
                if lb < zero_len:
                    continue
                d1 = abs((b["x1"] - a["x1"]) * uy - (b["y1"] - a["y1"]) * ux)
                d2 = abs((b["x2"] - a["x1"]) * uy - (b["y2"] - a["y1"]) * ux)
                if d1 > 0.3 or d2 > 0.3:
                    continue
                ta = sorted([(a["x1"] - a["x1"]) * ux + (a["y1"] - a["y1"]) * uy, la])
                tb = sorted([(b["x1"] - a["x1"]) * ux + (b["y1"] - a["y1"]) * uy,
                             (b["x2"] - a["x1"]) * ux + (b["y2"] - a["y1"]) * uy])
                ov = min(ta[1], tb[1]) - max(ta[0], tb[0])
                if ov > min_ov:
                    overlaps.append((a, b, ov))
        for a, b, ov in overlaps[:limit]:
            add("OVERLAP-01", "FAIL",
                f"{a['net']} 同网同层共线重叠 {ov:.1f}mil（line:{a['id']}×line:{b['id']}，层 {a['layer']}）；EDA 会合并、逐段求和会虚增线长",
                objects=[f"line:{a['id']}", f"line:{b['id']}"],
                fix="删掉重叠段，在分叉点/过孔处严格分段重画（先删后画；SOP §6.1）", overlap_mil=round(ov, 3))
        for ln in zeros[:limit]:
            add("OVERLAP-01", "FAIL", f"零长走线 line:{ln['id']}（{ln['net']} ({ln['x1']:g},{ln['y1']:g})）",
                objects=[f"line:{ln['id']}"], fix="删除该零长线段")
        if not overlaps and not zeros:
            add("OVERLAP-01", "PASS", "无共线重叠、无零长走线")

    # ------------------------------------------------------------ 8. 差分对
    diff_pairs: dict[str, dict] = {}
    for net, r in rbn.items():
        d = r.get("differential")
        if r.get("class") == "diff" and isinstance(d, dict):
            key = d.get("pair") or net
            pairs = diff_pairs.setdefault(key, {"pair": key, "width_mil": d.get("width_mil"), "gap_mil": d.get("gap_mil"),
                                                "target_ohm": d.get("target_ohm"), "achieved_ohm": d.get("achieved_ohm"),
                                                "layer": d.get("layer"), "p": None, "n": None})
            if d.get("role") == "p":
                pairs["p"] = net
            elif d.get("role") == "n":
                pairs["n"] = net
    if rules is not None and diff_pairs:
        dcfg = cfg["DIFF-IMP-01"]
        wtol = float(dcfg.get("width_tol_mil", 0.05))
        gtol = float(dcfg.get("gap_tol_mil", 0.15))
        ltol = float(dcfg.get("length_tolerance_mil", 10.0))
        loose = float(dcfg.get("loose_factor", 2.5))
        has_stackup = bool(rules.get("stackup"))
        for key in sorted(diff_pairs):
            dp = diff_pairs[key]
            pn, nn = dp["p"], dp["n"]
            if not pn or not nn:
                continue
            lp = [ln for ln in lines if ln["net"] == pn]
            ln_ = [ln for ln in lines if ln["net"] == nn]
            if not lp and not ln_:
                add("DIFF-IMP-01", "UNKNOWN", f"差分对 {key}（{pn}/{nn}）在快照里没有走线，未判定", objects=[f"net:{pn}", f"net:{nn}"])
                continue
            if bool(lp) != bool(ln_):
                have, miss = (pn, nn) if lp else (nn, pn)
                add("DIFF-IMP-01", "FAIL", f"差分对 {key} 未成对：{have} 有 {len(lp or ln_)} 段走线，{miss} 一段都没有",
                    objects=[f"net:{pn}", f"net:{nn}"], fix=f"补齐 {miss} 走线，与 {have} 同层并行（W {dp['width_mil']}mil / S {dp['gap_mil']}mil）")
            w_req = float(dp["width_mil"]) if _num(dp["width_mil"]) else None
            g_req = float(dp["gap_mil"]) if _num(dp["gap_mil"]) else None
            bad_w = []
            if w_req is not None:
                for net, ls in ((pn, lp), (nn, ln_)):
                    for ln in ls:
                        if abs(ln["w"] - w_req) > wtol:
                            bad_w.append((net, ln))
            if bad_w:
                ws = sorted(set(ln["w"] for _, ln in bad_w))
                add("DIFF-IMP-01", "FAIL",
                    f"差分对 {key} 线宽不符：规则 W {w_req:g}mil，实际 {ws}（{len(bad_w)} 段）",
                    objects=[f"line:{ln['id']}" for _, ln in bad_w[:6]],
                    fix=f"按差分规则重画 {pn}/{nn}：线宽 {w_req:g}mil、铜距 {g_req:g}mil、同层并行（differential.width/gap）",
                    required_mil=w_req, actual_mil=ws)
            layers_p = sorted(set(ln["layer"] for ln in lp))
            layers_n = sorted(set(ln["layer"] for ln in ln_))
            if lp and ln_ and layers_p != layers_n:
                add("DIFF-IMP-01", "FAIL",
                    f"差分对 {key} 未同层：{pn} 走层 {layers_p}，{nn} 走层 {layers_n}",
                    objects=[f"net:{pn}", f"net:{nn}"], fix="把两条线放到同一层（同层同向并行；换层处成对打孔）")
            # 线距（同层内最近边到边距离）
            if lp and ln_ and g_req is not None:
                common = set(layers_p) & set(layers_n)
                best = None
                for lay in sorted(common):
                    for a in lp:
                        if a["layer"] != lay:
                            continue
                        for b in ln_:
                            if b["layer"] != lay:
                                continue
                            d = seg_seg_dist((a["x1"], a["y1"], a["x2"], a["y2"]),
                                             (b["x1"], b["y1"], b["x2"], b["y2"])) - (a["w"] + b["w"]) / 2.0
                            if best is None or d < best[0]:
                                best = (d, a, b)
                if best is not None:
                    d, a, b = best
                    if d < g_req - gtol:
                        add("DIFF-IMP-01", "FAIL",
                            f"差分对 {key} 线距过小：{pn}/{nn} 同层最近边到边 {max(d, 0.0):.2f}mil < 规则 {g_req:g}mil（line:{a['id']}×line:{b['id']}）",
                            objects=[f"line:{a['id']}", f"line:{b['id']}"],
                            fix=f"按中心距 {w_req + g_req:g}mil（W {w_req:g} + S {g_req:g}）重排并行段，紧耦合但不得小于 {g_req:g}mil",
                            actual_mil=round(max(d, 0.0), 3), required_mil=g_req)
                    elif d > g_req + loose * (w_req or 6.0):
                        add("DIFF-IMP-01", "WARN",
                            f"差分对 {key} 未紧耦合：{pn}/{nn} 同层最近边到边 {d:.1f}mil，规则 {g_req:g}mil",
                            objects=[f"net:{pn}", f"net:{nn}"],
                            fix=f"把两线收拢到中心距约 {w_req + g_req:g}mil（边到边 {g_req:g}mil）并行到引脚")
            # 等长
            if lp and ln_:
                Lp = _net_len(lp)
                Ln = _net_len(ln_)
                diff = abs(Lp - Ln)
                if diff > ltol:
                    short = pn if Lp < Ln else nn
                    add("DIFF-IMP-01", "FAIL",
                        f"差分对 {key} 等长超差：{pn}={Lp:.2f}mil，{nn}={Ln:.2f}mil，差 {diff:.2f}mil > {ltol:g}mil",
                        objects=[f"net:{pn}", f"net:{nn}"],
                        fix=f"在 {short} 开阔直段加 45° 蛇形凸起：每个凸起高 h 补 ΔL≈0.828h，需补 {diff:.2f}mil（约 h={diff / 0.828:.1f}mil，或分 {max(1, int(math.ceil(diff / 25.0)))} 个凸起）",
                        delta_mil=round(diff, 3), tolerance_mil=ltol)
            # 阻抗依据
            if not has_stackup:
                add("DIFF-IMP-01", "UNKNOWN",
                    f"差分对 {key}：rules.json 缺 stackup 叠层参数，无法复核 {dp['target_ohm']}Ω 的 W/S 计算依据（仅按规则值检查了画法）",
                    objects=[f"net:{pn}", f"net:{nn}"], fix="用 xianling rule --stackup <叠层> 重新生成规则（含叠层参数）")
            elif dp["achieved_ohm"] is not None and dp["target_ohm"] is not None:
                dev = abs(float(dp["achieved_ohm"]) - float(dp["target_ohm"])) / max(float(dp["target_ohm"]), 1e-9) * 100.0
                st = "PASS" if dev <= float(dcfg.get("impedance_tol_pct", 10.0)) else "WARN"
                add("DIFF-IMP-01", st,
                    f"差分对 {key}：W {dp['width_mil']}mil / S {dp['gap_mil']}mil → {dp['achieved_ohm']}Ω（目标 {dp['target_ohm']}Ω，偏差 {dev:.1f}%，按叠层计算值，需板厂计算器复核）",
                    fix=None if st == "PASS" else "按板厂叠层计算器复核 W/S 并微调（见 docs/规则依据.md §5.1）")

    # ------------------------------------------------------------ 9/10. 禁布区
    pr_rules = (plan_rules or {}).get("rules", {})
    nominal_half = 50.0
    try:
        nominal_half = float((pr_rules.get("CHANNEL-EST-01") or {}).get("nominal_comp_half_mil", 50.0))
    except Exception:
        pass

    def matches(comp: dict, cfg_rule: dict) -> bool:
        des = comp["designator"].upper()
        det = cfg_rule.get("detect") if isinstance(cfg_rule.get("detect"), dict) else {}
        prefixes = [p.upper() for p in (cfg_rule.get("detect_designator_prefix") or det.get("designator_prefix") or [])]
        kws = [k.lower() for k in (cfg_rule.get("detect_keywords") or det.get("keywords") or [])]
        if any(des.startswith(p) for p in prefixes):
            return True
        hay = f"{comp['name']} {comp['footprint']} {comp.get('value', '')}".lower()
        return any(k in hay for k in kws)

    def comp_rect(comp: dict) -> tuple:
        bb = comp["bbox"]
        if comp.get("_bbox_source") == "nominal" or not bb:
            x = comp["x"] if comp["x"] is not None else 0.0
            y = comp["y"] if comp["y"] is not None else 0.0
            return (x - nominal_half, y - nominal_half, x + nominal_half, y + nominal_half)
        return tuple(bb)

    xtal_cfg = pr_rules.get("KEEPOUT-XTAL-01") or {"detect_designator_prefix": ["X", "Y"],
                                                    "detect_keywords": ["晶振", "XTAL", "CRYSTAL"]}
    ind_cfg = pr_rules.get("KEEPOUT-IND-01") or {"detect_designator_prefix": ["L"],
                                                  "detect_keywords": ["功率电感", "电感", "INDUCTOR"]}
    xtal_comps = [c for c in comps if matches(c, xtal_cfg)]
    # 电感位号必须是 L+数字（L1/L2/L5A）；LED1 不是电感（W4 实测 555 板 LED1 曾被误判）
    ind_comps = [c for c in comps if matches(c, ind_cfg) and re.match(r"^L\d", c["designator"].upper())]
    # 晶振：异网走线/过孔不得进入 bbox
    xtal_hits = []
    for c in xtal_comps:
        rect = comp_rect(c)
        allow = {p["net"] for p in c["pads"] if p["net"]} | {"GND"}
        for ln in lines:
            if ln["net"] in allow:
                continue
            if seg_rect_hit((ln["x1"], ln["y1"], ln["x2"], ln["y2"]), rect):
                xtal_hits.append((c, rect, "line", ln["id"], ln["net"]))
        for v in vias:
            if v["net"] in allow:
                continue
            if pt_in_rect(v["x"], v["y"], rect):
                xtal_hits.append((c, rect, "via", v["id"], v["net"]))
    if xtal_comps:
        for c, rect, kind, oid, net in xtal_hits[:limit]:
            add("KEEPOUT-XTAL-01", "FAIL",
                f"晶振 {c['designator']} 下方有异网{('走线' if kind == 'line' else '过孔')}：{net}（{kind}:{oid}）进入禁布区 "
                f"x[{rect[0]:.1f},{rect[2]:.1f}] y[{rect[1]:.1f},{rect[3]:.1f}]（仅允许 {c['designator']} 自身网络与 GND）",
                objects=[f"{kind}:{oid}", f"ref:{c['designator']}"],
                fix=f"把 {net} 走线移出 {c['designator']} 下方：从禁布区外绕行（保持 45°）或换层；时钟线紧贴 {c['designator']} 走最短路径",
                keepout={"refs": [c["designator"]], "rect": [round(rect[0], 2), round(rect[1], 2), round(rect[2], 2), round(rect[3], 2)]})
        if not xtal_hits:
            add("KEEPOUT-XTAL-01", "PASS", f"晶振禁布区检查通过（{', '.join(c['designator'] for c in xtal_comps)} 下方无禁走异网）")
    # 电感：去铜（任何网络走线/过孔都不许在 bbox 内）
    ind_hits = []
    for c in ind_comps:
        rect = comp_rect(c)
        for ln in lines:
            if seg_rect_hit((ln["x1"], ln["y1"], ln["x2"], ln["y2"]), rect):
                ind_hits.append((c, rect, "line", ln["id"], ln["net"]))
        for v in vias:
            if pt_in_rect(v["x"], v["y"], rect):
                ind_hits.append((c, rect, "via", v["id"], v["net"]))
    if ind_comps:
        for c, rect, kind, oid, net in ind_hits[:limit]:
            add("KEEPOUT-IND-01", "FAIL",
                f"电感 {c['designator']} 下方未去铜：{net}（{kind}:{oid}）进入禁布区 x[{rect[0]:.1f},{rect[2]:.1f}] y[{rect[1]:.1f},{rect[3]:.1f}]",
                objects=[f"{kind}:{oid}", f"ref:{c['designator']}"],
                fix=f"把 {net} 走线/过孔移出 {c['designator']} 下方并铺铜挖空（SOP：功率电感下方去铜）",
                keepout={"refs": [c["designator"]], "rect": [round(rect[0], 2), round(rect[1], 2), round(rect[2], 2), round(rect[3], 2)]})
        if not ind_hits:
            add("KEEPOUT-IND-01", "PASS", f"电感禁布区检查通过（{', '.join(c['designator'] for c in ind_comps)} 下方无铜）")

    # ------------------------------------------------------------ 11. 去耦距离
    dcfg2 = pr_rules.get("PLACE-DECAP-01") or {}
    max_d = float(dcfg2.get("max_distance_mil", 150.0)) if _num(dcfg2.get("max_distance_mil")) else 150.0
    rec_d = float(dcfg2.get("recommended_max_mil", 100.0)) if _num(dcfg2.get("recommended_max_mil")) else 100.0
    cap_prefix = [p.upper() for p in dcfg2.get("cap_prefix", ["C"])]
    ic_prefix = [p.upper() for p in dcfg2.get("ic_prefix", ["U"])]
    caps = []
    for c in comps:
        if any(c["designator"].upper().startswith(p) for p in cap_prefix):
            nets = [p["net"] for p in c["pads"] if p["net"]]
            pw = [n for n in nets if rbn.get(n, {}).get("class") == "power" or (rules is None and n != "GND")]
            gd = [n for n in nets if rbn.get(n, {}).get("class") == "ground" or n == "GND"]
            if pw and gd:
                caps.append((c, pw[0], gd[0]))
    if rules is not None and caps:
        unknown_caps, over, ok_caps = [], [], 0
        for c, pnet, gnet in caps:
            cx = c["x"] if c["x"] is not None else ((c["bbox"][0] + c["bbox"][2]) / 2.0 if c["bbox"] else None)
            cy = c["y"] if c["y"] is not None else ((c["bbox"][1] + c["bbox"][3]) / 2.0 if c["bbox"] else None)
            if cx is None:
                unknown_caps.append((c, pnet, "缺坐标"))
                continue
            best = None
            for ic in comps:
                if not any(ic["designator"].upper().startswith(p) for p in ic_prefix):
                    continue
                for p in ic["pads"]:
                    if p["net"] != pnet:
                        continue
                    if p["x"] is None:
                        best = best or ("nogeom", ic, p, None)
                        continue
                    d = math.hypot(cx - p["x"], cy - p["y"])
                    if best is None or best[0] == "nogeom" or d < best[3]:
                        best = ("ok", ic, p, d)
            if best is None:
                unknown_caps.append((c, pnet, "未找到同电源网络的 IC 焊盘"))
            elif best[0] == "nogeom":
                unknown_caps.append((c, pnet, "IC 焊盘缺坐标"))
            else:
                _, ic, p, d = best
                if d > max_d:
                    over.append((c, pnet, ic, p, d))
                else:
                    ok_caps += 1
        for c, pnet, ic, p, d in over[:limit]:
            add("PLACE-DECAP-01", "WARN",
                f"去耦电容 {c['designator']} 距最近 IC 电源脚 {ic['designator']}.{p['padNumber']}（{pnet}）{d:.1f}mil > {max_d:g}mil（推荐 ≤{rec_d:g}mil）",
                objects=[f"ref:{c['designator']}", f"ref:{ic['designator']}.{p['padNumber']}"],
                fix=f"下次布局把 {c['designator']} 挪到 {ic['designator']}.{p['padNumber']} 电源脚 {rec_d:g}mil 内并就近打孔；若 {c['designator']} 是端口/输入滤波大电容，可按用途判读",
                distance_mil=round(d, 1), limit_mil=max_d)
        for c, pnet, why in unknown_caps[:limit]:
            add("PLACE-DECAP-01", "UNKNOWN", f"去耦电容 {c['designator']}（{pnet}）无法评估：{why}", objects=[f"ref:{c['designator']}"])
        if ok_caps and not over and not unknown_caps:
            add("PLACE-DECAP-01", "PASS", f"{ok_caps} 个去耦电容距 IC 电源脚 ≤{max_d:g}mil")
    elif rules is not None and not caps:
        add("PLACE-DECAP-01", "PASS", "未发现同时接电源与地的去耦电容，跳过")

    # ------------------------------------------------------------ 汇总
    items.sort(key=lambda it: (STATUS_ORDER.get(it["status"], 9), it["rule_id"], it.get("message", "")))
    counts = {"PASS": 0, "WARN": 0, "FAIL": 0, "UNKNOWN": 0}
    for it in items:
        if it["status"] in counts:
            counts[it["status"]] += 1
    if counts["FAIL"]:
        overall = "FAIL"
    elif counts["UNKNOWN"]:
        overall = "UNKNOWN"
    elif counts["WARN"]:
        overall = "WARN"
    else:
        overall = "PASS"
    from .plan import digest
    return {
        "checkVersion": CHECK_VERSION,
        "snapshot": {
            "lines": len(lines), "vias": len(vias), "components": len(comps),
            "pads": g["pads_total"], "padsWithGeometry": g["pads_geom"], "nets": len(g["nets"]),
            "boardDigest": digest(board_doc),
        },
        "rulesDigest": digest(rules) if rules is not None else None,
        "nativeDrc": {"provided": drc is not None, "violations": n_drc},
        "overall": overall,
        "counts": counts,
        "rulesChecked": sorted({it["rule_id"] for it in items}),
        "items": items,
    }


def _net_len(net_lines: list) -> float:
    """同网走线铜长（按层分别求并集，避免共线重叠双计；对角线按真实长度）。"""
    total = 0.0
    by_layer: dict[int, list] = {}
    for ln in net_lines:
        by_layer.setdefault(ln["layer"], []).append(ln)
    for segs in by_layer.values():
        horiz: dict[float, list] = {}
        vert: dict[float, list] = {}
        other = 0.0
        for s in segs:
            x1, y1, x2, y2 = s["x1"], s["y1"], s["x2"], s["y2"]
            if abs(y1 - y2) < 1e-6:
                horiz.setdefault(round(y1, 4), []).append((min(x1, x2), max(x1, x2)))
            elif abs(x1 - x2) < 1e-6:
                vert.setdefault(round(x1, 4), []).append((min(y1, y2), max(y1, y2)))
            else:
                other += math.hypot(x2 - x1, y2 - y1)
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
        total += other
    return total


def report_text(report: dict, min_severity: str = "WARN") -> str:
    """人类可读摘要（按 --min-severity 过滤明细，汇总行始终输出）。"""
    thr = DISPLAY_RANK.get(min_severity, DISPLAY_RANK["WARN"])
    c = report["counts"]
    out = [f"check: overall {report['overall']}  (PASS {c['PASS']} / WARN {c['WARN']} / FAIL {c['FAIL']} / UNKNOWN {c['UNKNOWN']})",
           f"snapshot: {report['snapshot']['lines']} lines / {report['snapshot']['vias']} vias / "
           f"{report['snapshot']['components']} comps / pads {report['snapshot']['padsWithGeometry']}/{report['snapshot']['pads']} 含坐标"]
    for it in report["items"]:
        if DISPLAY_RANK.get(it["status"], 0) < thr and it["status"] != "FAIL":
            continue
        out.append(f"  [{it['status']}] {it['rule_id']}: {it['message']}")
        if it.get("fix"):
            out.append(f"      fix: {it['fix']}")
    return "\n".join(out)
