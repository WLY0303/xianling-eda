"""xianling/preflight.py — 开工前体检 + 产出完整性守门（只读纯函数）。

把离线/在线两次真实事故固化成可复跑的守卫，防止同类问题再次发生：
  1. 违规层：把 15/16 内层「整板平面」当信号层用（356 条 6mil 信号线落内层，违背内层平面不分割 SOP）
     → `preflight_board()` 报出平面层走线；`RouterGrid` 构造时直接拒绝；
  2. 假收敛：被拆空的网不再重布（66/133 网无走线）却报 conflict 0 / failed 2
     → `NegRouter.state()` / `orphan_nets()` 用画布几何兜底；`verify_routing()` 落盘前核对每个网都有铜；
  3. 错基准/贴边几何：工程被整体镜像后焊盘网络错位；贴边/出框焊盘既产生固有 Board Outline 违规、
     又可能把连接围死 → `preflight_board()` 开工前先量焊盘铜边到板框的距离，把固有残差和可修项分开；
  4. 下界比对：落盘后 DRC 分类计数应逐类 ≤ 删光铜下界；超出部分才是本次布线新增的违规
     → `compare_drc_to_floor()`；
  5. 布局越权：固定布局的板被挪了器件去"凑过检" → `verify_layout_unchanged()` 逐位号核对
     坐标/旋转/层/焊盘，固定布局只许布线、不许动件。
"""
from __future__ import annotations

import math

from .router_grid import EDGE_CLEARANCE, PLANE_LAYERS, PLANE_NETS


# ---------------------------------------------------------------- 板框几何
def outline_points(outlines, *, arc_seg: int = 6) -> list:
    """按 RouterGrid 的 polygon 词法解析板框顶点（L/ARC/坐标对），ARC 按真圆弧采样加密。

    polygon 只记圆弧两端点（如四角 90° 圆角），直接用顶点连线会把圆角切成弦、把角落里的
    焊盘误判成板外；这里按 ARC 容差角 + 弦长复原圆心并沿弧采样。
    """
    for o in outlines or []:
        poly = o.get("polygon") if isinstance(o, dict) else None
        if not poly:
            continue
        verts: list = []
        segs: list = []
        cur = None
        i = 0
        while i < len(poly):
            t = poly[i]
            if t == "ARC":
                p = (float(poly[i + 2]), float(poly[i + 3]))
                segs.append(("ARC", float(poly[i + 1]), p))
                verts.append(p)
                cur = p
                i += 4
            elif t == "L":
                p = (float(poly[i + 1]), float(poly[i + 2]))
                segs.append(("L", 0.0, p))
                verts.append(p)
                cur = p
                i += 3
            elif isinstance(t, (int, float)):
                p = (float(poly[i]), float(poly[i + 1]))
                cur = p
                i += 2
                if not verts:
                    verts.append(p)           # 起点
                else:
                    segs.append(("L", 0.0, p))
                    verts.append(p)
            else:
                i += 1
        if len(verts) < 3:
            continue
        cx = sum(v[0] for v in verts) / len(verts)
        cy = sum(v[1] for v in verts) / len(verts)
        pts = [verts[0]]
        cur = verts[0]
        for kind, ang, p in segs:
            if kind == "ARC":
                chord = math.hypot(p[0] - cur[0], p[1] - cur[1])
                adeg = abs(ang) if abs(ang) > 0 else 90.0
                if chord > 1e-9 and adeg < 180.0:
                    sweeps = math.sin(math.radians(adeg) / 2.0)
                    r = chord / (2.0 * sweeps)
                    ap = math.sqrt(max(r * r - (chord / 2.0) ** 2, 0.0))
                    mx, my = (cur[0] + p[0]) / 2.0, (cur[1] + p[1]) / 2.0
                    nx, ny = -(p[1] - cur[1]) / chord, (p[0] - cur[0]) / chord
                    c1 = (mx + nx * ap, my + ny * ap)
                    c2 = (mx - nx * ap, my - ny * ap)
                    # 圆心在板内侧（离中心点更近的那一侧）
                    c = c1 if math.hypot(c1[0] - cx, c1[1] - cy) < math.hypot(c2[0] - cx, c2[1] - cy) else c2
                    th0 = math.atan2(cur[1] - c[1], cur[0] - c[0])
                    th1 = math.atan2(p[1] - c[1], p[0] - c[0])
                    dth = (th1 - th0 + math.pi) % (2 * math.pi) - math.pi
                    for k in range(1, max(1, arc_seg)):
                        th = th0 + dth * k / arc_seg
                        pts.append((c[0] + r * math.cos(th), c[1] + r * math.sin(th)))
            pts.append(p)
            cur = p
        if len(pts) >= 3:
            return pts
    return []


def _pt_in_poly(x: float, y: float, pts: list) -> bool:
    n = len(pts)
    inside = False
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xi = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xi:
                inside = not inside
    return inside


def _seg_dist(px, py, x1, y1, x2, y2) -> float:
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy
    if l2 <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / l2))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def outline_margin(pts: list, x: float, y: float) -> float:
    """点到板框边界的最小距离（板内为正、板外为负）。"""
    n = len(pts)
    d = min(_seg_dist(x, y, pts[i][0], pts[i][1], pts[(i + 1) % n][0], pts[(i + 1) % n][1])
            for i in range(n))
    return d if _pt_in_poly(x, y, pts) else -d


def _pad_margin(pts: list, p: dict) -> float:
    """焊盘铜边到板框的最近有符号距离（按形状取点：椭圆按半径、跑道取四向顶点、矩形四角）。"""
    x, y = float(p["x"]), float(p["y"])
    hw, hh = 0.5 * float(p["w"]), 0.5 * float(p["h"])
    sh = str(p.get("shape") or "RECT").upper()
    if sh in ("ELLIPSE", "CIRCLE"):
        return outline_margin(pts, x, y) - max(hw, hh)
    if sh == "OVAL":
        cand = [(x - hw, y), (x + hw, y), (x, y - hh), (x, y + hh)]
    else:
        cand = [(x - hw, y - hh), (x - hw, y + hh), (x + hw, y - hh), (x + hw, y + hh)]
    return min(outline_margin(pts, px, py) for px, py in cand)


# ---------------------------------------------------------------- 开工前体检
def preflight_board(board: dict, *, edge: float = EDGE_CLEARANCE, plane_layers=PLANE_LAYERS) -> dict:
    """开工前体检：焊盘铜边到板框净距 + 平面层上的走线。不修改任何输入。

    净距为近似判别（形状/旋转按外接估），用于开工前发现贴边风险；最终以原生 DRC 为准。
    未联网焊盘（安装孔等）单列 `unnetted_edge_pads`，不计入 ok。
    """
    pts = outline_points(board.get("outlines"))
    pads = []
    for c in board.get("components") or []:
        for p in c.get("pads") or []:
            if isinstance(p.get("x"), (int, float)) and isinstance(p.get("y"), (int, float)) \
                    and p.get("w") is not None and p.get("h") is not None:
                pads.append((c.get("designator"), p))
    viol = []
    loose = []
    if pts:
        for des, p in pads:
            m = _pad_margin(pts, p)
            if m < edge:
                row = dict(ref=f"{des}.{p.get('padNumber')}", net=p.get("net"),
                           x=round(float(p["x"]), 3), y=round(float(p["y"]), 3), margin=round(m, 3),
                           need=float(edge), outside=bool(m < 0.0),
                           kind="TH" if p.get("through") else "SMD")
                (viol if p.get("net") else loose).append(row)
    viol.sort(key=lambda v: (v["margin"], v["ref"]))
    loose.sort(key=lambda v: (v["margin"], v["ref"]))
    pl = set(int(x) for x in (plane_layers or ()))
    plane_lines = [dict(id=l.get("id"), net=l.get("net"), layer=l.get("layer"))
                   for l in board.get("lines") or [] if l.get("layer") in pl]
    return dict(ok=not viol and not plane_lines,
                outline=bool(pts), edge_clearance=float(edge), pads=len(pads),
                pad_edge_violations=viol,
                unnetted_edge_pads=loose,
                plane_layers=sorted(pl),
                plane_layer_lines=plane_lines,
                plane_layer_line_nets=sorted({l["net"] for l in plane_lines if l.get("net")}))


# ---------------------------------------------------------------- 落盘前核对
def verify_routing(board: dict, sim: dict, *, allowed_empty=(), plane_layers=PLANE_LAYERS) -> dict:
    """落盘前核对路由产出 sim（lines/vias）与网表。

    需要走线的网：≥2 个焊盘，或平面网（GND/3V3）且有贴片焊盘（需打过孔进平面）。
    `allowed_empty`：事先确认的固有不可布网（例如被板边/异网焊盘围死的物理死连接）。
    返回 ok / empty_nets / plane_layer_lines / unknown_nets，任何一项非空都不得落盘。
    """
    pads_by_net: dict = {}
    for c in board.get("components") or []:
        for p in c.get("pads") or []:
            nm = p.get("net")
            if nm and isinstance(p.get("x"), (int, float)):
                pads_by_net.setdefault(nm, []).append(p)
    need = {}
    for nm, lst in pads_by_net.items():
        if len(lst) >= 2 or (nm in PLANE_NETS and any(not p.get("through") for p in lst)):
            need[nm] = len(lst)
    got = set()
    for l in sim.get("lines") or []:
        if l.get("net"):
            got.add(l["net"])
    for v in sim.get("vias") or []:
        if v.get("net"):
            got.add(v["net"])
    allow = set(allowed_empty or ())
    empty = sorted(n for n in need if n not in got and n not in allow)
    pl = set(int(x) for x in (plane_layers or ()))
    plane_lines = [dict(id=l.get("id"), net=l.get("net"), layer=l.get("layer"))
                   for l in sim.get("lines") or [] if l.get("layer") in pl]
    unknown = sorted(got - set(pads_by_net))
    return dict(ok=not empty and not plane_lines and not unknown,
                nets_need=len(need), nets_with_copper=len(got & set(need)),
                empty_nets=empty,
                allowed_empty=sorted(n for n in allow if n in need),
                plane_layer_lines=plane_lines, unknown_nets=unknown)


# ---------------------------------------------------------------- 布局固定守卫
def _comp_index(board: dict) -> dict:
    """按位号索引器件的布局指纹：坐标/旋转/层 + 焊盘（脚号, 网名, 坐标）。"""
    idx = {}
    for c in board.get("components") or []:
        des = str(c.get("designator") or "")
        if not des:
            continue
        pads = tuple(sorted(
            (str(p.get("padNumber")), str(p.get("net") or ""),
             round(float(p.get("x", 0.0)), 3), round(float(p.get("y", 0.0)), 3))
            for p in (c.get("pads") or [])))
        idx[des] = dict(x=float(c.get("x") or 0.0), y=float(c.get("y") or 0.0),
                        rotation=float(c.get("rotation") or 0.0),
                        layer=str(c.get("layer")), pads=pads)
    return idx


def verify_layout_unchanged(base: dict, new: dict, *, tol: float = 0.01) -> dict:
    """布局固定守卫：固定布局的板，布线前后器件位号/坐标/旋转/层/焊盘必须一字不改。

    用户规则：布局未定（新板/待摆件）可做最优布局调整；布局已给定/确认（固定布局）则一个器件都不许挪，
    只完成布线。贴边/出框焊盘与由此围死的连接是固定布局下的固有残差，如实报告，不得擅自挪件。
    返回 ok / moved / added / removed / pads_changed / counts。
    """
    a, b = _comp_index(base), _comp_index(new)
    moved, pads_changed = [], []
    for des in sorted(set(a) & set(b)):
        ca, cb = a[des], b[des]
        dx, dy = cb["x"] - ca["x"], cb["y"] - ca["y"]
        drot = abs(((cb["rotation"] - ca["rotation"] + 180.0) % 360.0) - 180.0)
        if abs(dx) > tol or abs(dy) > tol or drot > tol or ca["layer"] != cb["layer"]:
            moved.append(dict(designator=des, dx=round(dx, 3), dy=round(dy, 3),
                              drot=round(drot, 3), layer_from=ca["layer"], layer_to=cb["layer"]))
        if ca["pads"] != cb["pads"]:
            pads_changed.append(dict(designator=des,
                                     base_pads=len(ca["pads"]), new_pads=len(cb["pads"])))
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    return dict(ok=not (moved or pads_changed or added or removed),
                moved=moved, added=added, removed=removed, pads_changed=pads_changed,
                counts=dict(base=len(a), new=len(b)))


# ---------------------------------------------------------------- 下界比对
def compare_drc_to_floor(actual: dict, floor: dict) -> dict:
    """实际 DRC 分类计数 vs 删光铜下界：逐类算超出量，extra_total==0 才算「只剩固有残差」。"""
    a = {str(k): int(v) for k, v in (actual or {}).items()}
    f = {str(k): int(v) for k, v in (floor or {}).items()}
    rows = []
    extra_total = 0
    for k in sorted(set(a) | set(f)):
        av, fv = a.get(k, 0), f.get(k, 0)
        extra = max(0, av - fv)
        extra_total += extra
        rows.append(dict(category=k, actual=av, floor=fv, extra=extra, worse=av > fv))
    return dict(ok=extra_total == 0, extra_total=extra_total, rows=rows)
