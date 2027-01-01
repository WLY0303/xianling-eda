"""线灵 · 辅助布线执行器（route/0.2）。

按 plan.json 的步骤顺序逐段落笔：**一次只做一类动作**（1 段线 / 1 个过孔 / 1 块铺铜 / 1 次删除 / 1 次保存），
每个动作之后立刻回读（before/after 画布快照）并写入账本（journal/0.2）：

- 动作后回读：新线段必须被同网同层铜完整覆盖；异网线段被改写 = 交点擦碰 → 回退；
- 步进落盘：每个成功动作都 `save()`，并等回读可见 + `.epcb2` 落盘（EdaBackend）；
- 失败处理：单动作失败 → 回退本次新增的铜（先删后画，不叠画）→ 重试；超过重试次数则整步回滚；
- 先删后画：画某网络前，先把基线里该网络的旧线删掉（改线不叠铜）；
- 断点续跑：`--stop-after N` 中断后，`--resume` 核对画布现状与账本一致再从下一步继续；
- 禁布避让：路径穿过 `KEEPOUT-*-01` 禁布区（异网）时自动绕行（矩形外扩安全间距，拐角切 45°）。
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

from .check import _drc_violations, pt_seg_dist, run_checks
from .journal import (
    JOURNAL_VERSION,
    add_round,
    classify_delete,
    classify_line,
    classify_pour,
    classify_via,
    compute_final,
    dumps_journal,
    new_journal,
    seg_len,
    state_index,
    states_equal,
)
from .plan import canonical_json, digest, load_plan_rules

ROUTE_VERSION = "route/0.2"
PATHS_VERSION = "route-paths/0.1"
EPS = 1e-6


class RouteError(ValueError):
    pass


# ---------------------------------------------------------------- 路径覆盖（落板级微调）

def load_paths(doc: dict | None) -> dict:
    """解析 `--paths` 覆盖文件：{"routes": {"<step seq>": [[x,y],...]}, "vias": {"<step seq>": [x,y]}}。"""
    if not doc:
        return {"routes": {}, "vias": {}, "digest": None}
    if not isinstance(doc, dict):
        raise RouteError("paths 必须是 JSON 对象")
    out = {"routes": {}, "vias": {}, "note": doc.get("note") or "", "digest": digest(doc)}
    for key, target in (("routes", out["routes"]), ("vias", out["vias"])):
        raw = doc.get(key) or {}
        if not isinstance(raw, dict):
            raise RouteError(f"paths.{key} 必须是 {{step seq: ...}} 对象")
        for k, v in raw.items():
            try:
                seq = int(k)
            except (TypeError, ValueError):
                raise RouteError(f"paths.{key} 的键必须是步序号（整数），收到 {k!r}")
            if target is out["routes"]:
                if not isinstance(v, list) or len(v) < 2 or not all(isinstance(p, (list, tuple)) and len(p) == 2 for p in v):
                    raise RouteError(f"paths.routes[{seq}] 必须是 ≥2 个 [x, y] 路径点")
                try:
                    target[seq] = [[float(p[0]), float(p[1])] for p in v]
                except (TypeError, ValueError) as e:
                    raise RouteError(f"paths.routes[{seq}] 坐标必须是数字：{e}") from e
            else:
                if not isinstance(v, (list, tuple)) or len(v) != 2:
                    raise RouteError(f"paths.vias[{seq}] 必须是 [x, y]")
                try:
                    target[seq] = [float(v[0]), float(v[1])]
                except (TypeError, ValueError) as e:
                    raise RouteError(f"paths.vias[{seq}] 坐标必须是数字：{e}") from e
    return out


# ---------------------------------------------------------------- 禁布绕行

def _ko_rect(ko: dict) -> tuple[float, float, float, float]:
    r = ko.get("rect") or []
    if len(r) == 4:
        x, y, w, h = [float(v) for v in r]
        return (x, y, x + w, y + h)
    if len(r) == 2 and len(ko.get("rect_xyxy", [])) == 4:
        a = [float(v) for v in ko["rect_xyxy"]]
        return (a[0], a[1], a[2], a[3])
    raise RouteError("禁布区缺少 rect [x, y, w, h]")


def _seg_hits_rect(a, b, rect) -> bool:
    x0, y0, x1, y1 = rect
    ax, ay = a
    bx, by = b
    if x0 <= ax <= x1 and y0 <= ay <= y1:
        return True
    if x0 <= bx <= x1 and y0 <= by <= y1:
        return True
    # Liang–Barsky 裁剪
    dx, dy = bx - ax, by - ay
    p = [-dx, dx, -dy, dy]
    q = [ax - x0, x1 - ax, ay - y0, y1 - ay]
    u1, u2 = 0.0, 1.0
    for pi, qi in zip(p, q):
        if abs(pi) < EPS:
            if qi < 0:
                return False
        else:
            t = qi / pi
            if pi < 0:
                u1 = max(u1, t)
            else:
                u2 = min(u2, t)
            if u1 > u2:
                return False
    return True


def _chamfer_pts(pts: list[list[float]], indices: set[int], c: float) -> list[list[float]]:
    """只对指定下标插入点做 45° 倒角（前后段都为水平/垂直且足够长才倒）。"""
    out: list[list[float]] = []
    n = len(pts)
    for i, p in enumerate(pts):
        if i not in indices or i == 0 or i == n - 1:
            out.append(p)
            continue
        a, b = pts[i - 1], pts[i + 1]
        v1 = (p[0] - a[0], p[1] - a[1])
        v2 = (b[0] - p[0], b[1] - p[1])
        l1, l2 = math.hypot(*v1), math.hypot(*v2)
        axis1 = abs(v1[0]) < EPS or abs(v1[1]) < EPS
        axis2 = abs(v2[0]) < EPS or abs(v2[1]) < EPS
        perpendicular = abs(v1[0] * v2[0] + v1[1] * v2[1]) < 1e-6 * max(l1, l2, 1.0) + 1e-9
        cc = min(c, l1 * 0.45, l2 * 0.45)
        if axis1 and axis2 and perpendicular and cc >= 1.0:
            out.append([round(p[0] - v1[0] / l1 * cc, 3), round(p[1] - v1[1] / l1 * cc, 3)])
            out.append([round(p[0] + v2[0] / l2 * cc, 3), round(p[1] + v2[1] / l2 * cc, 3)])
        else:
            out.append(p)
    return out


def detour_polyline(points: list[list[float]], net: str, width: float, keepouts: list[dict],
                    margin_base: float, chamfer: float = 8.0) -> tuple[list[list[float]], list[dict]]:
    """把穿过禁布区（异网禁走）的路径段绕到矩形外（水平/垂直绕行 + 45° 倒角）。"""
    pts = [[float(p[0]), float(p[1])] for p in points]
    out: list[list[float]] = [pts[0]]
    detours: list[dict] = []
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        seg = [a, b]
        cur = a
        for ko in keepouts:
            if ko.get("action") != "no_route" or ko.get("kind") != "component" or not ko.get("rect"):
                continue
            if net in (ko.get("allow_nets") or []):
                continue
            x0, y0, x1, y1 = _ko_rect(ko)
            m = margin_base + width / 2.0
            rect = (x0 - m, y0 - m, x1 + m, y1 + m)
            if not _seg_hits_rect(cur, b, rect):
                continue
            # 判定走向：只支持水平/垂直段自动绕行
            horizontal = abs(a[1] - b[1]) < 1e-6
            vertical = abs(a[0] - b[0]) < 1e-6
            if not horizontal and not vertical:
                raise RouteError(
                    f"网络 {net} 的斜线段 {a}→{b} 穿过禁布区 {ko.get('rule_id')}（{ko.get('refs')}），"
                    f"无法自动绕行；请用 --paths 把路径点挪到禁布区外（或拆成水平/垂直段）")
            if horizontal:
                side_top, side_bot = rect[3], rect[1]
                side = side_top if abs(a[1] - side_top) <= abs(a[1] - side_bot) else side_bot
                xa, xb = (rect[0], rect[2]) if b[0] > a[0] else (rect[2], rect[0])
                if not ((cur[0] <= rect[0] and b[0] >= rect[2]) or (cur[0] >= rect[2] and b[0] <= rect[0])):
                    raise RouteError(
                        f"网络 {net} 的水平段 {cur}→{b} 与禁布区 {ko.get('rule_id')} 重叠但端点落在区内，"
                        f"请在 --paths 中把路径点放到禁布区外")
                mid = [[xa, cur[1]], [xa, side], [xb, side], [xb, b[1]]]
                # 中间两个拐角 + 入口/出口共 4 个插入点做倒角：位置：[xa,cur.y] 是入口角、[xa,side] 角、[xb,side] 角、[xb,b.y] 出口角
                base = [cur, [xa, cur[1]], [xa, side], [xb, side], [xb, b[1]], b]
                base = _chamfer_pts(base, {1, 2, 3, 4}, chamfer)
                added = base[1:-1]
                extra = _poly_len(base) - seg_len(cur[0], cur[1], b[0], b[1])
                detours.append({"keepout": ko.get("rule_id"), "refs": ko.get("refs") or [], "action": ko.get("action"),
                                "segment": [cur, b], "side": "top" if side == side_top else "bottom",
                                "added_points": added, "extra_mil": round(extra, 3)})
                out.extend(added)
                out.append(b)
                cur = b
            else:
                side_r, side_l = rect[2], rect[0]
                side = side_r if abs(a[0] - side_r) <= abs(a[0] - side_l) else side_l
                ya, yb = (rect[1], rect[3]) if b[1] > a[1] else (rect[3], rect[1])
                if not ((cur[1] <= rect[1] and b[1] >= rect[3]) or (cur[1] >= rect[3] and b[1] <= rect[1])):
                    raise RouteError(
                        f"网络 {net} 的垂直段 {cur}→{b} 与禁布区 {ko.get('rule_id')} 重叠但端点落在区内，"
                        f"请在 --paths 中把路径点放到禁布区外")
                base = [cur, [cur[0], ya], [side, ya], [side, yb], [b[0], yb], b]
                base = _chamfer_pts(base, {1, 2, 3, 4}, chamfer)
                added = base[1:-1]
                extra = _poly_len(base) - seg_len(cur[0], cur[1], b[0], b[1])
                detours.append({"keepout": ko.get("rule_id"), "refs": ko.get("refs") or [], "action": ko.get("action"),
                                "segment": [cur, b], "side": "right" if side == side_r else "left",
                                "added_points": added, "extra_mil": round(extra, 3)})
                out.extend(added)
                out.append(b)
                cur = b
        if cur is a:
            out.append(b)
        out = _dedupe(out)
    return out, detours


def _poly_len(pts: list[list[float]]) -> float:
    return sum(seg_len(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]) for i in range(len(pts) - 1))


def _dedupe(pts: list[list[float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for p in pts:
        if not out or abs(out[-1][0] - p[0]) > 1e-6 or abs(out[-1][1] - p[1]) > 1e-6:
            out.append(p)
    return out


# ---------------------------------------------------------------- 步骤准备

def _rules_by_net(rules: dict | None) -> dict:
    if not rules:
        return {}
    return {r["net"]: r for r in rules.get("rules") or [] if r.get("net")}


def prepare_steps(plan: dict, rules: dict | None, paths: dict | None, pr: dict | None = None) -> list[dict]:
    """把 plan 的 steps 解释成可执行动作（含路径覆盖、按规则取线宽、禁布绕行）。"""
    pr = pr or load_plan_rules()
    rbn = _rules_by_net(rules)
    if rules is not None and plan.get("rulesDigest") and digest(rules) != plan["rulesDigest"]:
        raise RouteError(f"rules.json 与 plan 不一致：rules {digest(rules)} vs plan {plan['rulesDigest']}；"
                         "请用同一份 rules 重新 plan")
    paths = paths or {"routes": {}, "vias": {}, "digest": None}
    steps = sorted(plan.get("steps") or [], key=lambda s: s.get("seq", 0))
    seqs = [int(s["seq"]) for s in steps]
    if seqs != list(range(1, len(steps) + 1)):
        raise RouteError("plan.steps 的 seq 必须从 1 连续递增")
    kind_by_seq = {int(s["seq"]): s.get("kind") for s in steps}
    for k in ("routes", "vias"):
        for seq in paths.get(k, {}):
            if seq not in kind_by_seq:
                raise RouteError(f"paths.{k} 引用了不存在的步序号 {seq}")
    for seq in paths.get("routes", {}):
        if kind_by_seq[seq] != "route":
            raise RouteError(f"paths.routes[{seq}] 指向的步骤不是 route（实际 {kind_by_seq[seq]}）")
    for seq in paths.get("vias", {}):
        if kind_by_seq[seq] != "via":
            raise RouteError(f"paths.vias[{seq}] 指向的步骤不是 via（实际 {kind_by_seq[seq]}）")
    preps: list[dict] = []
    for s in steps:
        seq, kind, net = int(s["seq"]), s.get("kind"), s.get("net") or ""
        base = {"seq": seq, "kind": kind, "net": net, "phase": s.get("phase") or "", "step": s}
        if kind == "route":
            r = rbn.get(net) if rules else None
            width = float(r["width_mil"]) if r and r.get("width_mil") is not None else float(s.get("width_mil") or 6.0)
            layer = int(s.get("layer") or 1)
            pts = paths["routes"].get(seq) or s.get("waypoints")
            if not pts or len(pts) < 2:
                raise RouteError(f"step {seq}（{net}）缺少 ≥2 个路径点")
            wps, detours = detour_polyline(pts, net, width,
                                           [k for k in plan.get("keepouts") or [] if k.get("kind") == "component"
                                            and k.get("action") == "no_route"],
                                           float((r or {}).get("spacing_mil") or 6.0) + 2.0)
            ops = []
            for i in range(len(wps) - 1):
                a, b = wps[i], wps[i + 1]
                if seg_len(a[0], a[1], b[0], b[1]) < 1e-6:
                    continue
                diag = None
                dx, dy = abs(b[0] - a[0]), abs(b[1] - a[1])
                if dx > 1e-6 and dy > 1e-6:
                    diag = "45" if abs(dx - dy) < 0.05 else "other"
                ops.append({"x1": float(a[0]), "y1": float(a[1]), "x2": float(b[0]), "y2": float(b[1]),
                            "layer": layer, "width": width, "diag": diag})
            base.update({"layer": layer, "width": width, "waypoints": wps, "source_waypoints": pts,
                         "paths_overridden": bool(paths["routes"].get(seq)), "detours": detours, "ops": ops,
                         "diag_count": sum(1 for o in ops if o["diag"])})
        elif kind == "via":
            r = rbn.get(net) if rules else None
            via = s.get("via") or (r or {}).get("via") or {}
            if not via.get("drill_mil") or not via.get("diameter_mil"):
                raise RouteError(f"step {seq}（{net}）缺少过孔尺寸")
            pt = paths["vias"].get(seq) or s.get("to")
            if not pt:
                raise RouteError(f"step {seq}（{net}）缺少过孔坐标 to")
            frm = s.get("from")
            width = float((r or {}).get("width_mil") or s.get("width_mil") or 10.0)
            stub = None
            if frm and (abs(frm[0] - pt[0]) > 1e-6 or abs(frm[1] - pt[1]) > 1e-6):
                stub = {"x1": float(frm[0]), "y1": float(frm[1]), "x2": float(pt[0]), "y2": float(pt[1]),
                        "layer": 1, "width": width}
            base.update({"to": [float(pt[0]), float(pt[1])], "from": frm, "via": {"drill_mil": float(via["drill_mil"]),
                        "diameter_mil": float(via["diameter_mil"])}, "layer": int(s.get("layer") or 1),
                        "stub": stub, "paths_overridden": bool(paths["vias"].get(seq))})
        elif kind == "pour":
            x0, y0 = [float(v) for v in s["from"]]
            x1, y1 = [float(v) for v in s["to"]]
            base.update({"layer": int(s["layer"]), "name": s.get("pour_name") or f"POUR_{net}",
                         "role": s.get("pour_role") or "pour", "boundary": [min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)],
                         "keepout_refs": list(s.get("keepout_refs") or [])})
        elif kind == "finish":
            pass
        else:
            raise RouteError(f"step {seq} 类型未知：{kind!r}")
        preps.append(base)
    return preps


# ---------------------------------------------------------------- 模拟后端（测试 / 离线演练）

class SimBackend:
    """内存画布：模拟切线（交点/T 接改写 primitiveId）与单动作读写，用于单测与离线演练。"""

    def __init__(self, state: dict | None = None, outline_polygon: list | None = None,
                 gates_fixture: dict | None = None, fail: dict | None = None):
        self._state = copy.deepcopy(state) if state else {"lines": {}, "vias": {}, "pours": {}}
        self.outline_polygon = outline_polygon
        self.gates_fixture = gates_fixture or {}
        self.fail = {k: dict(v) for k, v in (fail or {}).items()}  # {"create_line": {"NET": 剩余失败次数}}
        self._seq = 1000
        self.calls: list[str] = []
        self.pour_calls: list[dict] = []

    def _nid(self, pfx: str) -> str:
        self._seq += 1
        return f"sim-{pfx}-{self._seq:05d}"

    def state(self) -> dict:
        return copy.deepcopy(self._state)

    def _maybe_fail(self, op: str, net: str) -> str | None:
        d = self.fail.get(op)
        if d and d.get(net, 0) > 0:
            d[net] -= 1
            return f"INJECTED_FAIL {op} {net}"
        return None

    # -- 单动作 --
    def create_line(self, net, layer, x1, y1, x2, y2, width):
        self.calls.append("line")
        before = self.state()
        err = self._maybe_fail("create_line", net)
        if err:
            return {"before": before, "after": before, "created": None, "err": err}
        st = self._state
        new_ids: list[str] = []
        # 与现有线求交：新线内部交点切新线；旧线内部交点切旧线（含 T 接）
        cuts_new: list[float] = []
        split_old: dict[str, list[float]] = {}
        rx, ry = x2 - x1, y2 - y1
        L2 = rx * rx + ry * ry
        for lid, ln in list(st["lines"].items()):
            if ln["layer"] != layer:
                continue
            sx, sy = ln["x2"] - ln["x1"], ln["y2"] - ln["y1"]
            den = rx * sy - ry * sx
            qpx, qpy = ln["x1"] - x1, ln["y1"] - y1
            if abs(den) < 1e-9:
                continue  # 平行/共线：不加切
            t = (qpx * sy - qpy * sx) / den
            u = (qpx * ry - qpy * rx) / den
            if -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9:
                if 1e-6 < t < 1 - 1e-6:
                    cuts_new.append(min(max(t, 0.0), 1.0))
                if 1e-6 < u < 1 - 1e-6:
                    split_old.setdefault(lid, []).append(min(max(u, 0.0), 1.0))
        # 先切旧线（旧 id 消失 → 新 id 段）
        for lid in sorted(split_old):
            ln = st["lines"].pop(lid)
            us = [0.0] + sorted(set(round(u, 9) for u in split_old[lid])) + [1.0]
            for i in range(len(us) - 1):
                ua, ub = us[i], us[i + 1]
                if ub - ua < 1e-9:
                    continue
                ax = ln["x1"] + (ln["x2"] - ln["x1"]) * ua
                ay = ln["y1"] + (ln["y2"] - ln["y1"]) * ua
                bx = ln["x1"] + (ln["x2"] - ln["x1"]) * ub
                by = ln["y1"] + (ln["y2"] - ln["y1"]) * ub
                nid = self._nid("L")
                st["lines"][nid] = {"id": nid, "net": ln["net"], "layer": layer, "x1": round(ax, 4), "y1": round(ay, 4),
                                    "x2": round(bx, 4), "y2": round(by, 4), "w": ln["w"]}
        ts = [0.0] + sorted(set(round(t, 9) for t in cuts_new)) + [1.0]
        pieces = []
        for i in range(len(ts) - 1):
            ta, tb = ts[i], ts[i + 1]
            if tb - ta < 1e-9:
                continue
            ax, ay = x1 + rx * ta, y1 + ry * ta
            bx, by = x1 + rx * tb, y1 + ry * tb
            nid = self._nid("L")
            st["lines"][nid] = {"id": nid, "net": net, "layer": layer, "x1": round(ax, 4), "y1": round(ay, 4),
                                "x2": round(bx, 4), "y2": round(by, 4), "w": width}
            pieces.append(nid)
        created = pieces[0] if len(pieces) == 1 else None
        return {"before": before, "after": self.state(), "created": created, "err": None}

    def create_via(self, net, x, y, hole, diameter):
        self.calls.append("via")
        before = self.state()
        err = self._maybe_fail("create_via", net)
        if err:
            return {"before": before, "after": before, "created": None, "err": err}
        nid = self._nid("V")
        self._state["vias"][nid] = {"id": nid, "net": net, "x": round(x, 4), "y": round(y, 4),
                                    "hole": hole, "dia": diameter}
        return {"before": before, "after": self.state(), "created": nid, "err": None}

    def create_pour(self, net, layer, name, polygon, width=10.0):
        self.calls.append("pour")
        self.pour_calls.append({"net": net, "layer": layer, "name": name, "polygon": copy.deepcopy(polygon),
                                "width": width})
        before = self.state()
        err = self._maybe_fail("create_pour", net)
        if err:
            return {"before": before, "after": before, "created": None, "err": err}
        nid = self._nid("P")
        self._state["pours"][nid] = {"id": nid, "net": net, "layer": layer, "name": name}
        return {"before": before, "after": self.state(), "created": nid, "err": None}

    def delete(self, lines=None, vias=None, pours=None):
        self.calls.append("delete")
        before = self.state()
        err = self._maybe_fail("delete", "*")
        if err:
            return {"before": before, "after": before, "deleted": {}, "err": err}
        for i in (lines or []):
            self._state["lines"].pop(i, None)
        for i in (vias or []):
            self._state["vias"].pop(i, None)
        for i in (pours or []):
            self._state["pours"].pop(i, None)
        return {"before": before, "after": self.state(), "deleted": {"lines": True}, "err": None}

    def save(self, expect_lines=None, expect_vias=None, expect_pours=None, expect_gone=None):
        self.calls.append("save")
        err = self._maybe_fail("save", "*")
        if err:
            return {"saved": False, "err": err, "missing": [], "counts": {}, "disk": None}
        st = self._state
        missing = [f"line:{i}" for i in (expect_lines or []) if i not in st["lines"]]
        missing += [f"via:{i}" for i in (expect_vias or []) if i not in st["vias"]]
        missing += [f"pour:{i}" for i in (expect_pours or []) if i not in st["pours"]]
        missing += [f"still:{i}" for i in (expect_gone or [])
                    if i in st["lines"] or i in st["vias"] or i in st["pours"]]
        return {"saved": True, "err": None, "missing": missing,
                "counts": {"lines": len(st["lines"]), "vias": len(st["vias"]), "pours": len(st["pours"])},
                "disk": {"sim": True, "changed": True}}

    def outline(self):
        return self.outline_polygon

    def gates(self, nets=None, wait_ms=0):
        g = {"rebuilt": "sim", "ratStarted": True, "ratlines": 0, "ratSample": [],
             "drcRaw": [], "netLength": {n: 0.0 for n in (nets or [])},
             "counts": {"lines": len(self._state["lines"]), "vias": len(self._state["vias"]),
                        "pours": len(self._state["pours"])}}
        for k, v in self.gates_fixture.items():
            if k == "netLength":
                g["netLength"].update(v)
            else:
                g[k] = copy.deepcopy(v)
        return g

    def snapshot(self):
        return None  # sim 后端没有焊盘几何 → 离线 check 由 EdaBackend 提供

    def close(self):
        pass


class EdaBackend:
    """真实 EDA 后端：每个动作 = 1 次 invoke，动作内自带 before/after 回读。"""

    def __init__(self, session):
        self.session = session

    def state(self) -> dict:
        return self.session.state()

    def create_line(self, net, layer, x1, y1, x2, y2, width):
        r = self.session.create_line(net, layer, x1, y1, x2, y2, width)
        return {"before": r["before"], "after": r["after"], "created": r.get("created"), "err": r.get("err")}

    def create_via(self, net, x, y, hole, diameter):
        r = self.session.create_via(net, x, y, hole, diameter)
        return {"before": r["before"], "after": r["after"], "created": r.get("created"), "err": r.get("err")}

    def create_pour(self, net, layer, name, polygon, width=10.0):
        r = self.session.create_pour(net, layer, name, polygon, width)
        return {"before": r["before"], "after": r["after"], "created": r.get("created"), "err": r.get("err"),
                "rebuilt": r.get("rebuilt")}

    def delete(self, lines=None, vias=None, pours=None):
        r = self.session.delete(lines=lines, vias=vias, pours=pours)
        return {"before": r["before"], "after": r["after"], "deleted": r.get("deleted"), "err": r.get("err")}

    def save(self, expect_lines=None, expect_vias=None, expect_pours=None, expect_gone=None):
        return self.session.save(expect_lines, expect_vias, expect_pours, expect_gone)

    def outline(self):
        try:
            return self.session.outline_polygon()
        except Exception:
            return None

    def gates(self, nets=None, wait_ms=3000):
        return self.session.gates(nets=nets, wait_ms=wait_ms)

    def snapshot(self):
        return self.session.snapshot()

    def close(self):
        self.session.close()


# ---------------------------------------------------------------- 执行器

def _state_of_kind(state: dict, kind: str) -> dict:
    return state.get({"line": "lines", "via": "vias", "pour": "pours"}[kind], {})


def _rollback(backend, journal, step_entry, seq, phase, net, created_ids, kind, after_state, reason):
    """回退本次动作新增的铜（先删后画，不留半截铜）。"""
    kind_key = {"line": "lines", "via": "vias", "pour": "pours"}[kind]
    ids = sorted(i for i in created_ids if i in after_state.get(kind_key, {}))
    if not ids:
        return []
    kw = {"lines": None, "vias": None, "pours": None}
    kw[kind_key] = ids
    res = backend.delete(**kw)
    cls = classify_delete(res["before"], res["after"], ids)
    cls["ok"] = cls["ok"]
    add_round(journal, seq, phase, net, "delete", {"reason": reason, "rollback": True}, cls,
              status="ok" if cls["ok"] else "failed", error=None if cls["ok"] else "回退删除后仍有残留",
              note="回退：删除本次动作新增的铜")
    step_entry["actions"]["rollbacks"] += 1
    return ids


def _do_create(backend, journal, step_entry, seq, phase, net, kind, params, res, classify_fn, max_retries):
    """执行一个创建动作（带重试 + 回退 + 步进落盘）。返回 (ok, cls, rd)。"""
    attempt = 1
    last_err = None
    last_cls = None
    last_rd = None
    while attempt <= max_retries + 1:
        err = res.get("err")
        if err:
            after = res.get("after") or {}
            added = sorted(set(_state_of_kind(after, kind)) - set(_state_of_kind(res.get("before") or {}, kind)))
            last_cls = {"add": added, "removed": [], "resplit": [], "collision": [], "readback": {}, "ok": False}
            last_rd = add_round(journal, seq, phase, net, kind, params, last_cls, status="failed", attempt=attempt, error=err)
            _rollback(backend, journal, step_entry, seq, phase, net, added, kind, after, "create 失败后回退")
            last_err = err
        else:
            cls = classify_fn(res["before"], res["after"])
            last_cls = cls
            if cls["ok"]:
                expect = {"line": ("expect_lines", "lines"), "via": ("expect_vias", "vias"), "pour": ("expect_pours", "pours")}[kind]
                persist = backend.save(**{expect[0]: cls["add"]})
                ok_persist = bool(persist.get("saved")) and not persist.get("missing")
                rd = add_round(journal, seq, phase, net, kind, params, cls,
                               status="ok" if ok_persist else "failed", attempt=attempt, persist=persist,
                               error=None if ok_persist else (persist.get("err") or f"落盘后回读缺失：{persist.get('missing')}"))
                last_rd = rd
                if ok_persist:
                    if kind == "line" and cls.get("length_check") and not cls["length_check"]["consistent"]:
                        rd["note"] = "铜长增量与新增段长度不一致（可能同网重叠/合并），请复核"
                    return True, cls, rd
                last_err = rd.get("error")
                _rollback(backend, journal, step_entry, seq, phase, net, cls["add"], kind, res["after"], "落盘屏障失败后回退")
            else:
                if cls["collision"]:
                    last_err = (f"新段与异网铜相交/相接（异网线段被改写："
                                f"{', '.join(c['net'] + ':' + c['id'] for c in cls['collision'][:3])}）")
                else:
                    last_err = (f"回读未覆盖新段：覆盖 {cls['readback'].get('covered_mil')}/{cls['readback'].get('total_mil')}mil")
                last_rd = add_round(journal, seq, phase, net, kind, params, cls, status="failed", attempt=attempt, error=last_err)
                _rollback(backend, journal, step_entry, seq, phase, net, cls["add"], kind, res["after"], "回读不合格后回退")
        attempt += 1
        if attempt <= max_retries + 1:
            step_entry["actions"]["retries"] += 1
            res = _call_create(backend, kind, params)
    return False, last_cls, last_rd or (journal["rounds"][-1] if journal["rounds"] else {})


def _call_create(backend, kind, params):
    if kind == "line":
        return backend.create_line(params["net"], params["layer"], params["x1"], params["y1"],
                                   params["x2"], params["y2"], params["width"])
    if kind == "via":
        return backend.create_via(params["net"], params["x"], params["y"], params["hole"], params["diameter"])
    if kind == "pour":
        return backend.create_pour(params["net"], params["layer"], params["name"], params["polygon"], params.get("width", 10.0))
    raise RouteError(f"未知动作类型 {kind}")


def _do_delete(backend, journal, step_entry, seq, phase, net, ids, why):
    ids = sorted(ids)
    if not ids:
        return True
    res = backend.delete(lines=ids)
    cls = classify_delete(res["before"], res["after"], ids)
    persist = backend.save(expect_gone=ids) if cls["ok"] else {"saved": False, "missing": ids}
    ok = bool(cls["ok"] and persist.get("saved") and not persist.get("missing"))
    add_round(journal, seq, phase, net, "delete", {"reason": why, "ids": ids}, cls,
              status="ok" if ok else "failed", persist=persist,
              error=None if ok else (res.get("err") or f"删除后回读仍在：{cls['readback'].get('still_present')}"),
              note=why)
    step_entry["actions"]["deleted"] += len(ids)
    return ok


def run_gates(plan: dict, rules: dict | None, backend, journal: dict, final: dict,
              plan_rules: dict | None = None, check_fn=run_checks, wait_ms: int = 3000) -> dict:
    """收尾门禁（CHECK-GATE-01 五条，逐条给 PASS/FAIL/UNKNOWN，不静默跳过）。"""
    rbn = _rules_by_net(rules)
    diff_pairs = []
    seen = set()
    for net, r in sorted(rbn.items()):
        d = r.get("differential")
        if r.get("class") == "diff" and isinstance(d, dict):
            key = d.get("pair") or net
            if key in seen:
                continue
            seen.add(key)
            p = next((n for n, rr in rbn.items() if rr.get("class") == "diff"
                      and (rr.get("differential") or {}).get("pair") == key and (rr.get("differential") or {}).get("role") == "p"), None)
            n = next((n for n, rr in rbn.items() if rr.get("class") == "diff"
                      and (rr.get("differential") or {}).get("pair") == key and (rr.get("differential") or {}).get("role") == "n"), None)
            diff_pairs.append({"pair": key, "p": p, "n": n, "target_ohm": d.get("target_ohm"),
                               "tolerance_mil": float((plan_rules or load_plan_rules())["rules"].get("ROUTE-DIFF-01", {}).get("length_tolerance_mil", 10.0))})
    net_names = sorted({n for dp in diff_pairs for n in (dp["p"], dp["n"]) if n})
    native = backend.gates(nets=net_names, wait_ms=wait_ms) if hasattr(backend, "gates") else {}
    gates: dict = {}

    # G1 重算飞线
    rl = native.get("ratlines")
    if rl is None:
        gates["ratlines"] = {"status": "UNKNOWN", "value": None, "error": native.get("rlErr") or native.get("ratErr") or "未取到飞线数"}
    else:
        gates["ratlines"] = {"status": "PASS" if int(rl) == 0 else "FAIL", "value": int(rl),
                             "sample": native.get("ratSample") or []}

    # G2 原生 DRC
    drc_raw = native.get("drcRaw")
    n_drc, drc_leaves = _drc_violations(drc_raw) if "drcErr" not in native or native.get("drcRaw") is not None else (None, [])
    if native.get("drcErr") or n_drc is None:
        gates["drc"] = {"status": "UNKNOWN", "violations": None, "error": native.get("drcErr") or "未取到 DRC 结果"}
    else:
        gates["drc"] = {"status": "PASS" if n_drc == 0 else "FAIL", "violations": n_drc,
                        "leaves": [str(x)[:200] for x in drc_leaves[:10]]}

    # G3 官方等长
    if not diff_pairs:
        gates["net_length"] = {"status": "NA", "note": "rules.json 无差分对，跳过官方等长门禁"}
    else:
        nl = native.get("netLength") or {}
        rows = []
        st_all = "PASS"
        for dp in diff_pairs:
            lp, ln = nl.get(dp["p"]), nl.get(dp["n"])
            if lp is None or ln is None:
                rows.append({"pair": dp["pair"], "p": lp, "n": ln, "status": "UNKNOWN"})
                if st_all == "PASS":
                    st_all = "UNKNOWN"
                continue
            d = abs(float(lp) - float(ln))
            st = "PASS" if d <= dp["tolerance_mil"] else "FAIL"
            if st == "FAIL":
                st_all = "FAIL"
            rows.append({"pair": dp["pair"], "p": round(float(lp), 3), "n": round(float(ln), 3),
                         "delta_mil": round(d, 3), "tolerance_mil": dp["tolerance_mil"], "status": st})
        gates["net_length"] = {"status": st_all, "pairs": rows}

    # G4 回读复核（账本 ↔ 画布）
    rec = final["reconcile"]
    gates["readback"] = {"status": "PASS" if rec["ok"] else "FAIL", "reconcile": {
        "ledgerIds": rec["ledgerIds"], "actualIds": rec["actualIds"], "missing": rec["missing"][:20],
        "unexpected": rec["unexpected"][:20], "resplit_total": rec["resplit_total"]}}

    # 自有规则检查（离线，基于回读快照 + 原生 DRC）
    snap = None
    try:
        snap = backend.snapshot() if hasattr(backend, "snapshot") else None
    except Exception as e:  # pragma: no cover
        snap = None
        gates["offline_check"] = {"status": "UNKNOWN", "error": f"回读快照失败：{e}"}
    if "offline_check" not in gates:
        if snap is None:
            gates["offline_check"] = {"status": "NA", "note": "后端不提供焊盘快照（sim 演练）；合规校验用 xianling check 对真实快照执行"}
        elif rules is None:
            gates["offline_check"] = {"status": "UNKNOWN", "note": "未提供 rules.json，自有规则检查未执行"}
        else:
            rep = check_fn(snap, rules=rules, drc=drc_raw if native.get("drcRaw") is not None else None,
                           plan_rules=plan_rules)
            brief = [{"rule_id": it["rule_id"], "status": it["status"], "message": it["message"][:160]}
                     for it in rep["items"] if it["status"] in ("FAIL", "UNKNOWN", "WARN")][:12]
            gates["offline_check"] = {"status": rep["overall"], "counts": rep["counts"], "items": brief,
                                      "rulesChecked": rep["rulesChecked"], "report": rep}

    # 人工目检
    gates["manual"] = {"status": "TODO", "note": "人工目检（SOP §5 G6）：整板+局部放大看差分并行/无直角/缝合孔成网/过孔不贴焊盘"}
    machine = ["ratlines", "drc", "net_length", "readback", "offline_check"]
    ok = True
    for k in machine:
        st = gates[k]["status"]
        if st in ("FAIL", "UNKNOWN"):
            ok = False
    gates["ok"] = ok
    return gates


def run_route(plan: dict, rules: dict | None, backend, paths: dict | None = None,
              plan_rules: dict | None = None, max_retries: int = 2, on_error: str = "stop",
              stop_after: int | None = None, resume_journal: dict | None = None,
              project: str | None = None, mode: str = "sim", check_fn=run_checks,
              wait_ms: int = 3000) -> dict:
    """按 plan 逐步落笔，返回账本（journal/0.2）。不抛业务异常：失败写进账本。"""
    if on_error not in ("stop", "continue"):
        raise RouteError("on_error 只能是 stop / continue")
    pr = plan_rules or load_plan_rules()
    prepared = prepare_steps(plan, rules, load_paths(paths) if not (isinstance(paths, dict) and "digest" in paths) else paths, pr)
    state0 = backend.state()
    options = {"pathsDigest": (paths or {}).get("digest") if isinstance(paths, dict) else None,
               "max_retries": max_retries, "on_error": on_error}
    if resume_journal is not None:
        journal = copy.deepcopy(resume_journal)
        if journal.get("planDigest") != digest(plan):
            raise RouteError("账本与 plan 不一致（planDigest 不同），拒绝续跑")
        if rules is not None and journal.get("rulesDigest") != digest(rules):
            raise RouteError("账本与 rules 不一致（rulesDigest 不同），拒绝续跑")
        last_state = ((journal.get("final") or {}).get("state") or journal["baseline"]["state"])
        same, diffs = states_equal(last_state, state0)
        if not same:
            raise RouteError("画布现状与账本记录不一致，拒绝续跑（可能被其它操作改动）："
                             + json.dumps(diffs, ensure_ascii=False)[:300])
        done = {int(s["seq"]) for s in journal.get("steps", []) if s.get("status") == "done"}
    else:
        journal = new_journal(plan, rules, mode, options, state0, project=project)
        done = set()
    baseline_ids = set(state_index(state0).keys())
    baseline_line_ids = set(state0.get("lines", {}).keys())

    def remaining_steps() -> int:
        return sum(1 for p in prepared if p["seq"] not in done)

    interrupted = False
    completed_this_run = 0
    for prep in prepared:
        seq = prep["seq"]
        if seq in done:
            continue
        if stop_after is not None and completed_this_run >= stop_after:
            interrupted = True
            break
        phase = prep["phase"]
        net = prep["net"]
        step_entry = {"seq": seq, "kind": prep["kind"], "net": net, "class": (prep["step"].get("class") or ""),
                      "phase": phase, "status": "pending", "rounds": [], "detours": prep.get("detours") or [],
                      "paths_overridden": bool(prep.get("paths_overridden")),
                      "actions": {"segments": 0, "lines": 0, "vias": 0, "pours": 0, "deleted": 0,
                                  "retries": 0, "rollbacks": 0}}
        journal["steps"].append(step_entry)
        step_ok = True
        fail_msg = None

        if prep["kind"] == "route":
            # 先删后画：本网基线里已有的旧线先删（不叠画）
            cur = backend.state()
            old_ids = sorted(i for i, ln in cur["lines"].items()
                             if ln["net"] == net and int(ln["layer"]) == int(prep["layer"]) and i in baseline_line_ids)
            if old_ids:
                if not _do_delete(backend, journal, step_entry, seq, phase, net, old_ids, "先删后画：删除该网络基线旧线"):
                    step_ok = False
                    fail_msg = "删除基线旧线失败"
            if step_ok and not prep["ops"]:
                step_ok = False
                fail_msg = "路径点退化为 0 段"
            for op in prep["ops"] if step_ok else []:
                params = {"net": net, "layer": op["layer"], "x1": op["x1"], "y1": op["y1"],
                          "x2": op["x2"], "y2": op["y2"], "width": op["width"]}
                res = _call_create(backend, "line", params)
                cls_fn = lambda b, a, op=op, net=net, params=params: classify_line(b, a, net, op["layer"], op, None)
                ok, cls, rd = _do_create(backend, journal, step_entry, seq, phase, net, "line", params, res, cls_fn, max_retries)
                step_entry["actions"]["segments"] += 1
                if ok:
                    step_entry["actions"]["lines"] += 1
                else:
                    step_ok = False
                    fail_msg = f"线段 ({op['x1']:g},{op['y1']:g})→({op['x2']:g},{op['y2']:g}) 落笔失败：{rd.get('error')}"
                    # 整步回滚：只删除本步已成功落下的同网线段（先删后画，不留半截铜）
                    cur = backend.state()
                    step_added = sorted({i for rr in journal["rounds"] if rr["step"] == seq and rr["status"] == "ok"
                                         and rr["op"] == "line" for i in rr.get("add", []) if i in cur["lines"]})
                    if step_added:
                        _do_delete(backend, journal, step_entry, seq, phase, net, step_added, "整步失败回滚：删除本步已落线段")
                        step_entry["actions"]["rollbacks"] += 1
                    break

        elif prep["kind"] == "via":
            if prep.get("stub"):
                stub = prep["stub"]
                params = {"net": net, "layer": stub["layer"], "x1": stub["x1"], "y1": stub["y1"],
                          "x2": stub["x2"], "y2": stub["y2"], "width": stub["width"]}
                res = _call_create(backend, "line", params)
                cls_fn = lambda b, a, stub=stub, net=net: classify_line(b, a, net, stub["layer"], stub, None)
                ok, cls, rd = _do_create(backend, journal, step_entry, seq, phase, net, "line", params, res, cls_fn, max_retries)
                if ok:
                    step_entry["actions"]["lines"] += 1
                else:
                    step_ok = False
                    fail_msg = f"扇出短桩落笔失败：{rd.get('error')}"
            if step_ok:
                vparams = {"net": net, "x": prep["to"][0], "y": prep["to"][1],
                           "hole": prep["via"]["drill_mil"], "diameter": prep["via"]["diameter_mil"]}
                res = _call_create(backend, "via", vparams)
                cls_fn = lambda b, a, vp=vparams, net=net: classify_via(b, a, net, vp["x"], vp["y"], None)
                ok, cls, rd = _do_create(backend, journal, step_entry, seq, phase, net, "via", vparams, res, cls_fn, max_retries)
                if ok:
                    step_entry["actions"]["vias"] += 1
                else:
                    step_ok = False
                    fail_msg = f"过孔落笔失败：{rd.get('error')}"
                    # 回滚本步短桩
                    cur = backend.state()
                    step_added = sorted({i for rr in journal["rounds"] if rr["step"] == seq and rr["status"] == "ok"
                                         and rr["op"] == "line" for i in rr.get("add", []) if i in cur["lines"]})
                    if step_added:
                        _do_delete(backend, journal, step_entry, seq, phase, net, step_added, "整步失败回滚：删除本步短桩")
                        step_entry["actions"]["rollbacks"] += 1

        elif prep["kind"] == "pour":
            poly = prep.get("polygon")
            if poly is None:
                outline = backend.outline() if hasattr(backend, "outline") else None
                if first_outline_ok(outline):
                    poly = outline if isinstance(outline, list) else (outline or {}).get("polygon")
                else:
                    x0, y0, x1, y1 = prep["boundary"]
                    poly = ["R", x0, y0, x1 - x0, y1 - y0, 0, 0]
            pparams = {"net": net, "layer": prep["layer"], "name": prep["name"], "polygon": poly,
                       "width": float(prep["step"].get("width_mil") or 10.0)}
            notes = []
            if prep["keepout_refs"]:
                notes.append("铺铜范围覆盖禁布区 " + ", ".join(prep["keepout_refs"]) + "：重建后由 check 校验（KEEPOUT-IND-01 去铜）")
            res = _call_create(backend, "pour", pparams)
            cls_fn = lambda b, a, pp=pparams, net=net: classify_pour(b, a, net, pp["layer"], pp["name"], None)
            ok, cls, rd = _do_create(backend, journal, step_entry, seq, phase, net, "pour",
                                     {"net": net, "layer": prep["layer"], "name": prep["name"]}, res, cls_fn, max_retries)
            if notes and ok:
                rd["note"] = "；".join(notes)
            if ok:
                step_entry["actions"]["pours"] += 1
                if res.get("rebuilt") and str(res["rebuilt"]).startswith("ERR"):
                    rd["note"] = (rd.get("note", "") + " 铜区重建异常：" + str(res["rebuilt"])[:120]).strip()
            else:
                step_ok = False
                fail_msg = f"铺铜失败：{rd.get('error')}"

        elif prep["kind"] == "finish":
            state = backend.state()
            final = compute_final(plan, journal, state)
            journal["final"] = final
            gates = run_gates(plan, rules, backend, journal, final, pr, check_fn=check_fn, wait_ms=wait_ms)
            journal["gates"] = gates
            step_entry["gates_ok"] = bool(gates["ok"])
            step_entry["gates"] = {k: gates[k]["status"] for k in ("ratlines", "drc", "net_length", "readback", "offline_check", "manual")}
            if not gates["ok"]:
                step_ok = False
                bad = [f"{k}={gates[k]['status']}" for k in ("ratlines", "drc", "net_length", "readback", "offline_check")
                       if gates[k]["status"] in ("FAIL", "UNKNOWN")]
                fail_msg = "收尾门禁未过：" + ", ".join(bad)

        step_entry["status"] = "done" if step_ok else "failed"
        if not step_ok:
            step_entry["error"] = fail_msg
        step_entry["rounds"] = [rr["round"] for rr in journal["rounds"] if rr["step"] == seq]
        if not step_ok and on_error == "stop":
            interrupted = True
            break
        if step_ok:
            completed_this_run += 1
        # 每步结束把当前状态写进 final.state，便于中断后续跑核对
        cur_state = backend.state()
        journal["final"] = {"nets": None, "state": cur_state, "lineCount": len(cur_state["lines"]),
                            "viaCount": len(cur_state["vias"]), "pourCount": len(cur_state["pours"])}

    # 收尾：若未跑 finish（被中断/失败），仍要算一份对账，ok=False
    state_end = backend.state()
    if not journal.get("final") or not journal["final"].get("nets"):
        journal["final"] = compute_final(plan, journal, state_end)
    else:
        journal["final"] = compute_final(plan, journal, state_end)
    all_steps_done = all(s.get("status") == "done" for s in journal["steps"]) and len(journal["steps"]) == len(prepared)
    no_failed = not any(s.get("status") == "failed" for s in journal["steps"])
    gates_ok = bool(journal.get("gates") and journal["gates"].get("ok"))
    journal["interrupted"] = bool(interrupted)
    journal["ok"] = bool(all_steps_done and no_failed and gates_ok and journal["final"]["reconcile"]["ok"])
    return journal


def first_outline_ok(outline) -> bool:
    if not outline:
        return False
    if isinstance(outline, dict):
        outline = outline.get("polygon")
    if not isinstance(outline, list) or not outline:
        return False
    # EasyEDA 矩形板框：["R", x, y, w, h, 0, 0]（7 项，见 docs/cli-notes.md §板框）；折线板框为 [x1,y1,...]（≥8 项）
    if outline[0] == "R":
        return len(outline) >= 7
    return len(outline) >= 8


def dumps_paths(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"
