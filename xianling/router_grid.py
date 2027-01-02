"""xianling/router_grid.py — 网格 A* 布线引擎（Python 栅格化 + router_core.dll A*）

定位：给定板快照（components/lines/vias/outlines）与当前已有铜，针对某个网络
「把断开的铜岛连起来」（补线 / 打孔到内层平面），全部以 DRC 规则为硬约束：

  - 栅格 cell = 2mil，节点 = 层 × H × W（默认只布 1/2 两层；内层 15/16 为电源平面）
  - 走线中心线禁止区：距异网铜边 < clearance + 线半宽 + safe（异网焊盘/走线/过孔/板边/禁布区）
  - 过孔中心禁止区：距异网铜边 < clearance + 过孔半径 + safe
  - 本网铜（own）格在禁止区内仍可通行（A* 从焊盘内出发/落到目标铜上），但加 pen 代价避免沿着已有线走
  - 连通性由几何重叠保证：新线端点落在铜内（焊盘内/线芯/孔内），避免同名网共线重叠（OVERLAP）

对外只暴露 RouterGrid（离线/在线共用的纯计算层），不直接写工程。
"""
from __future__ import annotations

import ctypes
import math
import os

import numpy as np

from .check import pt_rect_dist, pt_seg_dist, seg_rect_hit, seg_seg_dist

# ---------------------------------------------------------------- 设计规则默认值
# 来自用户工程 pcb_Drc.getCurrentRuleConfiguration()（见 out/probe_layers_rules.json）
CELL = 2.0                 # 栅格步长 mil
CLEARANCE = 6.0            # 铜-铜安全间距 mil（Spacing/Safe Spacing 全表 6）
EDGE_CLEARANCE = 11.8      # 铜-板框 mil
TRACK_W = 6.0              # 信号线宽 mil（默认 6）
PWR_W = 10.0               # 电源线宽 mil（PWR 类默认 10）
VIA_DIA = 17.8             # 过孔外径（用户板既有 17.8/7.8）
VIA_HOLE = 7.8
SAFE = 1.5                 # 栅格离散余量 mil
PEN_OWN = 4.0              # 走自家已有铜的附加代价（避免沿旧线重叠）

POWER_NETS = {"GND", "3V3", "5V", "5V_DAP", "A3V3", "AGND", "VBAT"}
PLANE_NETS = {"GND", "3V3"}   # 内层平面网络名（GND→15、3V3→16）
# 四层板的两个内层是「整板平面」（15=GND 平面、16=3V3 平面）：SOP 明确禁止在内层平面布信号线
# （分割平面会切断回流路径）。任何 RouterGrid 都不允许把 15/16 当信号层，除非调用方显式越规。
PLANE_LAYERS = (15, 16)


# ---------------------------------------------------------------- ctypes 内核
_CORE = None


def _core():
    global _CORE
    if _CORE is not None:
        return _CORE
    dll = os.path.join(os.path.dirname(os.path.abspath(__file__)), "router_core.dll")
    lib = ctypes.CDLL(dll)
    ci, cd, cv, cp = ctypes.c_int, ctypes.c_double, ctypes.c_void_p, ctypes.POINTER(ctypes.c_double)
    lib.rt_new.argtypes = [ci, ci, ci, cd, cd, cd]
    lib.rt_new.restype = cv
    lib.rt_free.argtypes = [cv]
    lib.rt_free.restype = None
    for fn in ("rt_blk", "rt_cop", "rt_vblk", "rt_pen", "rt_penv", "rt_src", "rt_dst", "rt_path"):
        f = getattr(lib, fn)
        f.argtypes = [cv]
        f.restype = cv
    for fn in ("rt_path_len", "rt_expanded"):
        f = getattr(lib, fn)
        f.argtypes = [cv]
        f.restype = ci
    lib.rt_clear_flags.argtypes = [cv]
    lib.rt_clear_flags.restype = None
    lib.rt_set_ko.argtypes = [cv, ci, cv]
    lib.rt_set_ko.restype = None
    lib.rt_astar.argtypes = [cv, ci, ci, cd, cp, ci, ci, cd]
    lib.rt_astar.restype = ci
    _CORE = lib
    return lib


def _view(addr: int, dtype, n: int):
    """把 C 指针包成可写 numpy 视图。"""
    arr = (ctypes.c_char * (np.dtype(dtype).itemsize * n)).from_address(addr)
    return np.ctypeslib.as_array(arr).view(dtype)


# ---------------------------------------------------------------- 板框外形
class Outline:
    """支持圆角矩形外形（ARC/L 解析）；无 ARC 时退化为矩形（R=0）。"""

    def __init__(self, outlines):
        poly = None
        for o in outlines or []:
            if o.get("polygon"):
                poly = o["polygon"]
                break
        self.xmin, self.xmax, self.ymin, self.ymax = -1e9, 1e9, -1e9, 1e9
        self.r = 0.0
        if not poly:
            return
        pts = []
        chords = []
        i = 0
        cur = None
        while i < len(poly):
            t = poly[i]
            if t == "ARC":
                ang = float(poly[i + 1])
                x, y = float(poly[i + 2]), float(poly[i + 3])
                if cur is not None:
                    chords.append((cur, (x, y), ang))
                cur = (x, y)
                pts.append(cur)
                i += 4
            elif t == "L":
                x, y = float(poly[i + 1]), float(poly[i + 2])
                cur = (x, y)
                pts.append(cur)
                i += 3
            elif isinstance(t, (int, float)):
                cur = (float(poly[i]), float(poly[i + 1]))
                pts.append(cur)
                i += 2
            else:
                i += 1
        if not pts:
            return
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        self.xmin, self.xmax = min(xs), max(xs)
        self.ymin, self.ymax = min(ys), max(ys)
        if chords:
            (x0, y0), (x1, y1), ang = chords[0]
            chord = math.hypot(x1 - x0, y1 - y0)
            a = abs(ang) if abs(ang) > 0 else 90.0
            self.r = chord / (2.0 * math.sin(math.radians(a) / 2.0))

    def inside_margin(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        """板内点到板边的最小距离（内部为正、板外为负）。xs:(W,) ys:(H,) → (H,W)

        圆角矩形 = 内矩形 ⊕ 半径 r 的圆：内矩形外的点取 r - 到内矩形距离；
        内矩形内的点取 r + 到内矩形边界的距离（直边矩形 r=0 即到四条边的最近距离）。
        旧实现只算 r - d（内矩形内恒为 r），对 r=0 的直角矩形会把全板判成 0 → 全板禁布。
        """
        r = self.r
        cx0, cx1 = self.xmin + r, self.xmax - r
        cy0, cy1 = self.ymin + r, self.ymax - r
        X = xs[None, :]
        Y = ys[:, None]
        ox = np.maximum(np.maximum(cx0 - X, 0.0), X - cx1)
        oy = np.maximum(np.maximum(cy0 - Y, 0.0), Y - cy1)
        outside = (ox > 0.0) | (oy > 0.0)
        d_out = np.sqrt(ox * ox + oy * oy)
        d_in = np.minimum(np.minimum(X - cx0, cx1 - X), np.minimum(Y - cy0, cy1 - Y))
        return np.where(outside, r - d_out, r + d_in)


# ---------------------------------------------------------------- 距离工具（向量化）
def _seg_dist_grid(xs, ys, x1, y1, x2, y2):
    """网格点到线段距离：xs (nx,)，ys (ny,) → (ny,nx)"""
    dx = x2 - x1
    dy = y2 - y1
    l2 = dx * dx + dy * dy
    X = xs[None, :] - x1
    Y = ys[:, None] - y1
    if l2 <= 1e-12:
        return np.sqrt(X * X + Y * Y)
    t = np.clip((X * dx + Y * dy) / l2, 0.0, 1.0)
    ddx = X - t * dx
    ddy = Y - t * dy
    return np.sqrt(ddx * ddx + ddy * ddy)


# ---------------------------------------------------------------- 主类
class RouterGrid:
    def __init__(self, board: dict, *, cell: float = CELL, clearance: float = CLEARANCE,
                 edge: float = EDGE_CLEARANCE, safe: float = SAFE, layers=(1, 2),
                 via_dia: float = VIA_DIA, via_hole: float = VIA_HOLE, extra_ko=None,
                 plane_layers=PLANE_LAYERS, allow_plane_routing: bool = False):
        self.cell = float(cell)
        self.cl = float(clearance)
        self.edge = float(edge)
        self.safe = float(safe)
        self.layers = list(layers)
        self.plane_layers = tuple(int(x) for x in (plane_layers or ()))
        self.allow_plane_routing = bool(allow_plane_routing)
        # 守卫：内层整板平面（15/16）不得作为信号布线层。此前路由实验把 layers=(1,2,15,16)
        # 传入、仅用 layer_mult 加价而不禁，导致 356 条信号线落在内层平面层（违背 SOP）。
        bad_planes = [l for l in self.layers if l in self.plane_layers]
        if bad_planes and not self.allow_plane_routing:
            raise ValueError(
                "RouterGrid: layers=%s 含内层整板平面层 %s —— 禁止在平面层布信号（内层平面不得分割）。"
                "请只用外层 layers=(1, 2) 布线；确需越规请显式传 allow_plane_routing=True。"
                % (tuple(self.layers), tuple(bad_planes)))
        self.L = len(self.layers)
        self.via_dia = float(via_dia)
        self.via_hole = float(via_hole)

        self.outline = Outline(board.get("outlines"))
        self.ox = self.outline.xmin
        self.oy = self.outline.ymin
        self.W = int(math.ceil((self.outline.xmax - self.outline.xmin) / self.cell)) + 1
        self.H = int(math.ceil((self.outline.ymax - self.outline.ymin) / self.cell)) + 1
        self.N = self.W * self.H
        self.total = self.L * self.N
        self.xs = self.ox + np.arange(self.W) * self.cell
        self.ys = self.oy + np.arange(self.H) * self.cell
        self.margin = self.outline.inside_margin(self.xs, self.ys)  # (H,W)

        # 网络编号（0 = 无网）
        self._comp_pads = []
        names = set()
        for c in board.get("components") or []:
            for p in c.get("pads") or []:
                if p.get("net") and isinstance(p.get("x"), (int, float)):
                    names.add(p["net"])
        self.net_id = {n: i + 1 for i, n in enumerate(sorted(names))}
        self.net_name = {i + 1: n for i, n in enumerate(sorted(names))}

        # 静态焊盘（含无网焊盘 → net 0）
        self.pads = []
        for c in board.get("components") or []:
            cl = int(c.get("layer") or 1)
            for p in c.get("pads") or []:
                if not isinstance(p.get("x"), (int, float)) or p.get("w") is None:
                    continue
                through = bool(p.get("through"))
                li = [self.layers.index(l) for l in self.layers] if through else \
                     ([self.layers.index(cl)] if cl in self.layers else [])
                if not li:
                    continue
                self.pads.append(dict(kind="pad", net=self.net_id.get(p.get("net"), 0), li=tuple(li),
                                      x=float(p["x"]), y=float(p["y"]), w=float(p["w"]), h=float(p["h"]),
                                      shape=p.get("shape") or "RECT", ref=f"{c.get('designator')}.{p.get('padNumber')}",
                                      src="pad"))
        # 动态铜（可增删）
        self.lines = []
        self.vias = []
        for ln in board.get("lines") or []:
            if ln.get("layer") in self.layers:
                self.lines.append(dict(kind="line", net=self.net_id.get(ln.get("net"), 0),
                                       li=(self.layers.index(ln["layer"]),), x1=float(ln["x1"]), y1=float(ln["y1"]),
                                       x2=float(ln["x2"]), y2=float(ln["y2"]), w=float(ln["width"]),
                                       id=ln.get("id"), src="ref"))
        for v in board.get("vias") or []:
            self.vias.append(dict(kind="via", net=self.net_id.get(v.get("net"), 0),
                                  li=tuple(range(self.L)), x=float(v["x"]), y=float(v["y"]),
                                  dia=float(v["diameter"]), hole=float(v.get("hole") or VIA_HOLE),
                                  id=v.get("id"), src="ref"))

        # 禁布区（晶振 X*/Y*：仅自身网与 GND；电感 L\d：全禁）
        self.ko = []
        for c in board.get("components") or []:
            des = (c.get("designator") or "").upper()
            bb = c.get("bbox")
            if not bb or len(bb) != 4:
                continue
            allow = {self.net_id.get(p.get("net"), 0) for p in c.get("pads") or [] if p.get("net")} | \
                    {self.net_id.get("GND", 0)}
            if des[:1] == "X" or (des[:1] == "Y" and des[1:2].isdigit()):
                self.ko.append(dict(ref=des, rect=tuple(float(v) for v in bb), allow=allow))
            elif des[:1] == "L" and des[1:2].isdigit():
                prs = [(self.net_id.get(p.get("net"), 0), float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"]))
                       for p in c.get("pads") or [] if isinstance(p.get("x"), (int, float)) and p.get("w") is not None]
                self.ko.append(dict(ref=des, rect=tuple(float(v) for v in bb), allow=set(), pad_rects=prs))

        # 额外全禁矩形（槽区 Slot Region 等 API 未暴露的机械禁布，[(x0,y0,x1,y1), ...]）
        self.extra_ko = [tuple(float(v) for v in r[:4]) for r in (extra_ko or [])]

        self._rt = None
        self._views = None
        self.expanded = 0

    # ---------------------------------------------------------------- 网格坐标
    def w2i(self, x, y):
        return int(round((x - self.ox) / self.cell)), int(round((y - self.oy) / self.cell))

    def i2w(self, ix, iy):
        return self.ox + ix * self.cell, self.oy + iy * self.cell

    def _win(self, x0, x1, y0, y1):
        ix0 = max(0, int(math.floor((x0 - self.ox) / self.cell)))
        ix1 = min(self.W - 1, int(math.ceil((x1 - self.ox) / self.cell)))
        iy0 = max(0, int(math.floor((y0 - self.oy) / self.cell)))
        iy1 = min(self.H - 1, int(math.ceil((y1 - self.oy) / self.cell)))
        if ix1 < ix0 or iy1 < iy0:
            return None
        return iy0, iy1, ix0, ix1

    def _cell_box(self, x0, x1, y0, y1):
        """严格包含中心点落在 [x0,x1]×[y0,y1] 的格子（闭区间）。"""
        ix0 = max(0, int(math.ceil((x0 - self.ox) / self.cell - 1e-9)))
        ix1 = min(self.W - 1, int(math.floor((x1 - self.ox) / self.cell + 1e-9)))
        iy0 = max(0, int(math.ceil((y0 - self.oy) / self.cell - 1e-9)))
        iy1 = min(self.H - 1, int(math.floor((y1 - self.oy) / self.cell + 1e-9)))
        if ix1 < ix0 or iy1 < iy0:
            return None
        return iy0, iy1, ix0, ix1

    # ---------------------------------------------------------------- 铜形状栅格
    def item_masks(self, it: dict, rt: float, rv: float):
        """返回 (bt, bv, own) 列表 [(li, iy0,iy1, ix0,ix1, bt_win, bv_win, own_win)]。

        rt：走线禁止外扩 = clearance + track_half + safe
        rv：过孔禁止外扩 = clearance + via_radius + safe
        返回值里窗口与全局布尔切片对应（含越界裁剪）。
        """
        out = []
        kind = it["kind"]
        if kind == "pad":
            cx, cy, w, h = it["x"], it["y"], it["w"], it["h"]
            shape = it["shape"]
            if shape == "OVAL":
                # 胶囊：沿长轴线段 + 半径
                if w >= h:
                    r = h / 2.0
                    sx1, sy1, sx2, sy2 = cx - (w - h) / 2.0, cy, cx + (w - h) / 2.0, cy
                else:
                    r = w / 2.0
                    sx1, sy1, sx2, sy2 = cx, cy - (h - w) / 2.0, cx, cy + (h - w) / 2.0
                win = self._win(min(sx1, sx2) - r - max(rt, rv), max(sx1, sx2) + r + max(rt, rv),
                                min(sy1, sy2) - r - max(rt, rv), max(sy1, sy2) + r + max(rt, rv))
                if win is None:
                    return out
                iy0, iy1, ix0, ix1 = win
                xs = self.xs[ix0:ix1 + 1]
                ys = self.ys[iy0:iy1 + 1]
                d = _seg_dist_grid(xs, ys, sx1, sy1, sx2, sy2)
                bt = d <= r + rt
                bv = d <= r + rv
                own = d <= r
                out.append((iy0, iy1, ix0, ix1, bt, bv, own))
            elif shape == "ELLIPSE":
                # 本板 ELLIPSE 全为 w==h 圆形；异形按外接圆保守
                r = max(w, h) / 2.0
                win = self._win(cx - r - max(rt, rv), cx + r + max(rt, rv), cy - r - max(rt, rv), cy + r + max(rt, rv))
                if win is None:
                    return out
                iy0, iy1, ix0, ix1 = win
                X = self.xs[ix0:ix1 + 1][None, :] - cx
                Y = self.ys[iy0:iy1 + 1][:, None] - cy
                d = np.sqrt(X * X + Y * Y)
                bt = d <= r + rt
                bv = d <= r + rv
                a, b = w / 2.0, h / 2.0
                own = ((X / a) ** 2 + (Y / b) ** 2) <= 1.0
                out.append((iy0, iy1, ix0, ix1, bt, bv, own))
            else:  # RECT / POLYGON（快照按外接矩形）：按格心精确判断，不做窗口取整外扩
                R = max(rt, rv)
                win = self._win(cx - w / 2 - R, cx + w / 2 + R, cy - h / 2 - R, cy + h / 2 + R)
                if win is not None:
                    iy0, iy1, ix0, ix1 = win
                    X = self.xs[ix0:ix1 + 1][None, :]
                    Y = self.ys[iy0:iy1 + 1][:, None]
                    ax = np.abs(X - cx)
                    ay = np.abs(Y - cy)
                    bt = (ax <= w / 2 + rt) & (ay <= h / 2 + rt)
                    bv = (ax <= w / 2 + rv) & (ay <= h / 2 + rv)
                    own = (ax <= w / 2) & (ay <= h / 2)
                    out.append((iy0, iy1, ix0, ix1, bt, bv, own))
        elif kind == "line":
            x1, y1, x2, y2, w = it["x1"], it["y1"], it["x2"], it["y2"], it["w"]
            r = w / 2.0
            R = max(rt, rv)
            win = self._win(min(x1, x2) - r - R, max(x1, x2) + r + R, min(y1, y2) - r - R, max(y1, y2) + r + R)
            if win is None:
                return out
            iy0, iy1, ix0, ix1 = win
            xs = self.xs[ix0:ix1 + 1]
            ys = self.ys[iy0:iy1 + 1]
            if abs(x1 - x2) < 1e-9 or abs(y1 - y2) < 1e-9:
                # 轴对齐：矩形窗口直填（含端点圆角忽略 → 与胶囊等价：矩形即胶囊的方形外扩）
                X = xs[None, :]
                Y = ys[:, None]
                dx = np.maximum(np.maximum(min(x1, x2) - X, 0.0), X - max(x1, x2))
                dy = np.maximum(np.maximum(min(y1, y2) - Y, 0.0), Y - max(y1, y2))
                d = np.sqrt(dx * dx + dy * dy)
                bt = d <= r + rt
                bv = d <= r + rv
                own = d <= r
            else:
                d = _seg_dist_grid(xs, ys, x1, y1, x2, y2)
                bt = d <= r + rt
                bv = d <= r + rv
                own = d <= r
            out.append((iy0, iy1, ix0, ix1, bt, bv, own))
        elif kind == "via":
            cx, cy, r = it["x"], it["y"], it["dia"] / 2.0
            win = self._win(cx - r - max(rt, rv), cx + r + max(rt, rv), cy - r - max(rt, rv), cy + r + max(rt, rv))
            if win is None:
                return out
            iy0, iy1, ix0, ix1 = win
            X = self.xs[ix0:ix1 + 1][None, :] - cx
            Y = self.ys[iy0:iy1 + 1][:, None] - cy
            d = np.sqrt(X * X + Y * Y)
            bt = d <= r + rt
            bv = d <= r + rv
            own = d <= r
            out.append((iy0, iy1, ix0, ix1, bt, bv, own))
        return out

    def item_cells(self, it: dict):
        """本网铜内格子：返回 [(li, iy_idx(1D), ix_idx(1D))]（own 掩码为真处）。"""
        res = []
        masks = self.item_masks(it, rt=0.0, rv=0.0)
        # 对 pad(rect) 的 ownonly 形式也兼容：统一重算 own
        for li in it["li"]:
            for m in masks:
                if m[0] == "bvonly":
                    continue
                if m[0] == "ownonly":
                    iy0, iy1, ix0, ix1 = m[1:]
                    iy, ix = np.mgrid[iy0:iy1 + 1, ix0:ix1 + 1]
                    if iy.size:
                        res.append((li, iy.ravel(), ix.ravel()))
                else:
                    iy0, iy1, ix0, ix1, _bt, _bv, own, = m
                    if own.any():
                        iy, ix = np.nonzero(own)
                        res.append((li, iy + iy0, ix + ix0))
        return res

    # ---------------------------------------------------------------- 掩码构建
    def build(self, net: int, track_w: float, pen_on=True):
        """为指定网络构建 blk/cop/vblk/pen 并写入内核。"""
        L, H, W = self.L, self.H, self.W
        bt = np.zeros((L, H, W), bool)
        bv = np.zeros((L, H, W), bool)
        own = np.zeros((L, H, W), bool)
        rt = self.cl + track_w / 2.0 + self.safe
        rv = self.cl + self.via_dia / 2.0 + self.safe
        own_items = []
        for it in self._iter_items():
            if it["net"] == net and net != 0:
                own_items.append(it)
                for li in it["li"]:
                    for m in self.item_masks(it, rt=0.0, rv=0.0):
                        if m[0] == "bvonly":
                            continue
                        if m[0] == "ownonly":
                            iy0, iy1, ix0, ix1 = m[1:]
                            own[li, iy0:iy1 + 1, ix0:ix1 + 1] = True
                        else:
                            iy0, iy1, ix0, ix1, _bt, _bv, om = m
                            own[li, iy0:iy1 + 1, ix0:ix1 + 1] |= om
                if it["kind"] == "via":
                    # 同网既有过孔：孔-孔间距 11.8、孔-线间距 6 仍要满足
                    cx, cy, hr = it["x"], it["y"], it["hole"] / 2.0
                    r_v = 2.0 * hr + 11.8 + self.safe
                    r_t = hr + self.cl + track_w / 2.0 + self.safe
                    R = max(r_v, r_t)
                    win = self._win(cx - R, cx + R, cy - R, cy + R)
                    if win is not None:
                        iy0, iy1, ix0, ix1 = win
                        X = self.xs[ix0:ix1 + 1][None, :] - cx
                        Y = self.ys[iy0:iy1 + 1][:, None] - cy
                        d = np.sqrt(X * X + Y * Y)
                        for li in it["li"]:
                            bv[li, iy0:iy1 + 1, ix0:ix1 + 1] |= d <= r_v
                            bt[li, iy0:iy1 + 1, ix0:ix1 + 1] |= d <= r_t
                continue
            for li in it["li"]:
                for m in self.item_masks(it, rt=rt, rv=rv):
                    if m[0] == "bvonly":
                        _, iy0, iy1, ix0, ix1 = m
                        bv[li, iy0:iy1 + 1, ix0:ix1 + 1] = True
                    elif m[0] == "ownonly":
                        continue
                    else:
                        iy0, iy1, ix0, ix1, mt, mv, _om = m
                        if mt.any():
                            bt[li, iy0:iy1 + 1, ix0:ix1 + 1] |= mt
                        if mv.any():
                            bv[li, iy0:iy1 + 1, ix0:ix1 + 1] |= mv
        # 板边
        m = self.margin
        for li in range(L):
            bt[li] |= m < (self.edge + track_w / 2.0 + 0.5)
            bv[li] |= m < (self.edge + self.via_dia / 2.0 + 0.5)
        # 禁布区（晶振：仅自身网+GND；电感：全禁，但允许其焊盘自身网络在焊盘外扩 ACCESS 的走廊内接线）
        for k in self.ko:
            if net != 0 and net in k["allow"]:
                continue
            x0, y0, x1, y1 = k["rect"]
            prs = k.get("pad_rects") or []

            def _ko_mask(expand, access):
                win = self._cell_box(x0 - expand, x1 + expand, y0 - expand, y1 + expand)
                if win is None:
                    return None
                iy0, iy1, ix0, ix1 = win
                m = np.ones((iy1 - iy0 + 1, ix1 - ix0 + 1), bool)
                if prs and net != 0:
                    X = self.xs[ix0:ix1 + 1][None, :]
                    Y = self.ys[iy0:iy1 + 1][:, None]
                    acc = np.zeros_like(m)
                    for (pn, px, py, pw, ph) in prs:
                        if pn != net:
                            continue
                        acc |= (X >= px - pw / 2 - access) & (X <= px + pw / 2 + access) & \
                               (Y >= py - ph / 2 - access) & (Y <= py + ph / 2 + access)
                    m &= ~acc
                return iy0, iy1, ix0, ix1, m

            r = _ko_mask(track_w / 2.0 + 0.5, 24.0)
            if r is not None:
                iy0, iy1, ix0, ix1, m = r
                for li in range(L):
                    bt[li, iy0:iy1 + 1, ix0:ix1 + 1] |= m
            r = _ko_mask(0.0, 24.0)
            if r is not None:
                iy0, iy1, ix0, ix1, m = r
                for li in range(L):
                    bv[li, iy0:iy1 + 1, ix0:ix1 + 1] |= m

        # 额外全禁矩形（槽区）
        for (x0, y0, x1, y1) in self.extra_ko:
            for expand, arr in ((track_w / 2.0 + 0.5, bt), (0.0, bv)):
                win = self._cell_box(x0 - expand, x1 + expand, y0 - expand, y1 + expand)
                if win is not None:
                    iy0, iy1, ix0, ix1 = win
                    for li in range(L):
                        arr[li, iy0:iy1 + 1, ix0:ix1 + 1] = True

        # 本网铜在禁止区可通行（cop=net），禁止区外常规为 0
        blk = np.where(bt, np.int16(-1), np.int16(0))
        cop = np.where(own, np.int16(net), np.int16(0))
        vblk = np.where(bv, np.int16(-1), np.int16(0))
        pen = np.where(own, np.float32(PEN_OWN if pen_on else 0.0), np.float32(0.0))
        self._ensure_core()
        views = self._views
        views["blk"][:] = blk.reshape(-1)
        views["cop"][:] = cop.reshape(-1)
        views["vblk"][:] = vblk.reshape(-1)
        views["pen"][:] = pen.reshape(-1)
        self._own = own
        self._bt = bt
        self._bv = bv
        return own

    def _iter_items(self):
        yield from self.pads
        yield from self.lines
        yield from self.vias

    def _ensure_core(self):
        if self._rt is not None:
            return
        lib = _core()
        self._rt = lib.rt_new(self.W, self.H, self.L, self.cell, self.ox, self.oy)
        if not self._rt:
            raise MemoryError("rt_new 失败（栅格过大）")
        n = self.total
        self._views = dict(
            blk=_view(lib.rt_blk(self._rt), np.int16, n),
            cop=_view(lib.rt_cop(self._rt), np.int16, n),
            vblk=_view(lib.rt_vblk(self._rt), np.int16, n),
            pen=_view(lib.rt_pen(self._rt), np.float32, n),
            penv=_view(lib.rt_penv(self._rt), np.float32, n),
            src=_view(lib.rt_src(self._rt), np.uint8, n),
            dst=_view(lib.rt_dst(self._rt), np.uint8, n),
            path=_view(lib.rt_path(self._rt), np.int32, 1),
        )

    def close(self):
        if self._rt is not None:
            _core().rt_free(self._rt)
            self._rt = None
            self._views = None

    # ---------------------------------------------------------------- A*
    def _flags(self, items):
        """把 items 的铜内格子写进 src 标志（清零 dst）。返回 node 索引数组。"""
        L, H, W = self.L, self.H, self.W
        self._ensure_core()
        v = self._views
        v["src"][:] = 0
        v["dst"][:] = 0
        src3 = v["src"].reshape(L, H, W)
        dst3 = v["dst"].reshape(L, H, W)
        for it in items:
            for li, iy, ix in self.item_cells(it):
                src3[li, iy, ix] = 1

    def _set_dst(self, items):
        L, H, W = self.L, self.H, self.W
        dst3 = self._views["dst"].reshape(L, H, W)
        for it in items:
            for li, iy, ix in self.item_cells(it):
                dst3[li, iy, ix] = 1

    def astar(self, net: int, src_items, dst_items, *, mode=0, via_cost=8.0,
              layer_mult=None, max_expand=2_500_000, dst_layers_mask=None, hw=1.0):
        """跑一次 A*。mode=0：src→dst；mode=1：src→任一可打孔格（dst_items 忽略）。"""
        lib = _core()
        self._ensure_core()
        self._flags(src_items)
        if mode == 0:
            self._set_dst(dst_items)
        mask = (1 << self.L) - 1
        lm = None
        if layer_mult:
            arr = (ctypes.c_double * self.L)(*[float(v) for v in layer_mult])
            lm = arr
        res = lib.rt_astar(self._rt, int(net), mask, float(via_cost), lm, int(mode), int(max_expand), float(hw))
        self.expanded = lib.rt_expanded(self._rt)
        if res <= 0:
            return None, res
        path = self._views["path"]  # 仅 1 个元素视图，重新取
        path = _view(lib.rt_path(self._rt), np.int32, res).copy()
        return path, res

    # ---------------------------------------------------------------- 路径 → 几何
    def decode(self, path: np.ndarray):
        L, H, W = self.L, self.H, self.W
        N = self.N
        nodes = []
        for nd in path.tolist():
            l = nd // N
            r = nd - l * N
            iy = r // W
            ix = r - iy * W
            nodes.append((l, ix, iy))
        return nodes

    def path_geometry(self, path: np.ndarray, target_via=False):
        """把路径节点序列变成 [(layer_idx, [(x,y),...]), ...] + vias [(x,y)]。"""
        nodes = self.decode(path)
        runs = []
        vias = []
        cur = []
        prev = None
        for (l, ix, iy) in nodes:
            x, y = self.i2w(ix, iy)
            if prev is not None and l != prev[0]:
                # 换层：前一节点处打孔
                vias.append(prev[1])
                runs.append((prev[0], cur))
                cur = []
            if not cur:
                cur.append((x, y))
            else:
                if (x, y) != cur[-1]:
                    cur.append((x, y))
            prev = (l, (x, y))
        if cur:
            runs.append((prev[0], cur))
        if target_via:
            vias.append(prev[1])
        # 合并同层相邻 runs（换层后又换回会分开，几何上没问题）
        return runs, vias


# ---------------------------------------------------------------- 几何连通（铜岛）
def _shape_dist(a: dict, b: dict) -> float:
    """同层两铜形状最小边到边距离（>=0）；不共享层返回 inf。"""
    if not (set(a["li"]) & set(b["li"])):
        return float("inf")
    ka, kb = a["kind"], b["kind"]
    if ka != "pad" and kb == "pad":
        a, b = b, a
        ka, kb = kb, ka

    def pad_rect(p):
        return (p["x"] - p["w"] / 2.0, p["y"] - p["h"] / 2.0, p["x"] + p["w"] / 2.0, p["y"] + p["h"] / 2.0)

    if ka == "pad":
        r = pad_rect(a)
        if kb == "pad":
            r2 = pad_rect(b)
            dx = max(0.0, max(r[0] - r2[2], r2[0] - r[2]))
            dy = max(0.0, max(r[1] - r2[3], r2[1] - r[3]))
            return math.hypot(dx, dy)
        if kb == "line":
            seg = (b["x1"], b["y1"], b["x2"], b["y2"])
            w = b["w"]
            if seg_rect_hit(seg, (r[0] - w / 2.0, r[1] - w / 2.0, r[2] + w / 2.0, r[3] + w / 2.0)):
                return 0.0
            d = min(pt_rect_dist(b["x1"], b["y1"], r), pt_rect_dist(b["x2"], b["y2"], r))
            for c in ((r[0], r[1]), (r[0], r[3]), (r[2], r[1]), (r[2], r[3])):
                d = min(d, pt_seg_dist(c[0], c[1], seg[0], seg[1], seg[2], seg[3]))
            return max(0.0, d - w / 2.0)
        # via
        return max(0.0, pt_rect_dist(b["x"], b["y"], r) - b["dia"] / 2.0)
    if ka == "line" and kb == "line":
        d = seg_seg_dist((a["x1"], a["y1"], a["x2"], a["y2"]), (b["x1"], b["y1"], b["x2"], b["y2"]))
        return max(0.0, d - a["w"] / 2.0 - b["w"] / 2.0)
    if ka == "line" and kb == "via":
        d = pt_seg_dist(b["x"], b["y"], a["x1"], a["y1"], a["x2"], a["y2"])
        return max(0.0, d - a["w"] / 2.0 - b["dia"] / 2.0)
    if ka == "via" and kb == "line":
        return _shape_dist(b, a)
    # via-via
    return max(0.0, math.hypot(a["x"] - b["x"], a["y"] - b["y"]) - a["dia"] / 2.0 - b["dia"] / 2.0)


def net_islands(grid: RouterGrid, net: int, tol: float = 0.15):
    """返回 (islands, items)：islands = [(items_list, has_plane)]；items = 本网铜列表。

    GND/3V3 的过孔与通孔焊盘与内层平面相连：把它们并入「平面岛」。
    """
    net_name = grid.net_name.get(net, "")
    items = [it for it in grid._iter_items() if it["net"] == net]
    n = len(items)
    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        a, b = find(i), find(j)
        if a != b:
            parent[a] = b

    # 包围盒粗筛 + 精确距离
    boxes = []
    for it in items:
        if it["kind"] == "pad":
            boxes.append((it["x"] - it["w"] / 2, it["y"] - it["h"] / 2, it["x"] + it["w"] / 2, it["y"] + it["h"] / 2))
        elif it["kind"] == "line":
            r = it["w"] / 2
            boxes.append((min(it["x1"], it["x2"]) - r, min(it["y1"], it["y2"]) - r,
                          max(it["x1"], it["x2"]) + r, max(it["y1"], it["y2"]) + r))
        else:
            r = it["dia"] / 2
            boxes.append((it["x"] - r, it["y"] - r, it["x"] + r, it["y"] + r))
    for i in range(n):
        bi = boxes[i]
        for j in range(i + 1, n):
            bj = boxes[j]
            if bi[0] > bj[2] + tol or bj[0] > bi[2] + tol or bi[1] > bj[3] + tol or bj[1] > bi[3] + tol:
                continue
            if not (set(items[i]["li"]) & set(items[j]["li"])):
                continue
            if _shape_dist(items[i], items[j]) <= tol:
                union(i, j)
    plane_idx = None
    if net_name in PLANE_NETS:
        for i, it in enumerate(items):
            if it["kind"] == "via" or (it["kind"] == "pad" and len(it["li"]) > 1):
                if plane_idx is None:
                    plane_idx = i
                else:
                    union(plane_idx, i)
    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)
    islands = []
    for root, idxs in groups.items():
        islands.append(dict(items=[items[i] for i in idxs], has_plane=(plane_idx is not None and find(plane_idx) == root),
                            ids=idxs))
    islands.sort(key=lambda g: (-len(g["items"])))
    return islands, items


# ---------------------------------------------------------------- 断网修复器
class NetRouter:
    """在 RouterGrid 上逐网补连：把断开的铜岛接到主岛/平面（A* 布线 + 打孔）。"""

    def __init__(self, grid: RouterGrid, *, track_w: float = TRACK_W, pwr_w: float = PWR_W,
                 via_dia: float = VIA_DIA, via_hole: float = VIA_HOLE, prefix: str = "new"):
        self.g = grid
        self.track_w = float(track_w)
        self.pwr_w = float(pwr_w)
        self.via_dia = float(via_dia)
        self.via_hole = float(via_hole)
        self.prefix = prefix
        self._seq = 0
        self.added_lines = []
        self.added_vias = []

    def width_for(self, net: int) -> float:
        name = self.g.net_name.get(net, "")
        return self.pwr_w if name in POWER_NETS else self.track_w

    # ---- 内部：节点 → 几何
    def _emit(self, net: int, nodes, w: float, *, target_via: bool, own: np.ndarray,
              tree_items):
        """nodes: [(l,ix,iy)]（已裁剪）；返回 (lines, vias) 新增几何（board 格式）。"""
        g = self.g
        L, H, W = g.L, g.H, g.W
        # 前缀/后缀裁剪：把「落在自家铜里的连续段」压到最后一个入铜节点/第一个入铜节点
        def in_own(nd):
            return bool(own[nd[0], nd[2], nd[1]])

        k = 0
        while k + 1 < len(nodes) and in_own(nodes[k + 1]):
            k += 1
        pre_nodes = nodes[:k + 1]
        j = len(nodes) - 1
        if not target_via:
            while j - 1 > k and in_own(nodes[j - 1]):
                j -= 1
        nodes = nodes[k:j + 1]

        # 拆层 runs + 换层过孔
        runs = []
        vias = []
        # 前缀裁剪若跨过换层（如底层去耦焊盘直接打孔接顶层同网铜），补回被裁掉的换层过孔
        for _t in range(1, len(pre_nodes)):
            if pre_nodes[_t][0] != pre_nodes[_t - 1][0]:
                vias.append(g.i2w(pre_nodes[_t][1], pre_nodes[_t][2]))
        cur_l = nodes[0][0]
        cur = [g.i2w(nodes[0][1], nodes[0][2])]
        for nd in nodes[1:]:
            x, y = g.i2w(nd[1], nd[2])
            if nd[0] != cur_l:
                vias.append(cur[-1])
                runs.append((cur_l, cur))
                cur_l = nd[0]
                cur = [(x, y)]
            else:
                cur.append((x, y))
        runs.append((cur_l, cur))
        if target_via:
            vias.append(cur[-1])

        layer_of = {li: lv for li, lv in enumerate(g.layers)}

        def tree_lines(li):
            return [it for it in tree_items if it["kind"] == "line" and it["li"][0] == li]

        # 起点吸附：若起点在自家旧线内且与出线同向 → 移到该旧线沿出线方向的端点（避免共线重叠）
        li0, pts0 = runs[0]
        if len(pts0) >= 2:
            p0, p1 = pts0[0], pts0[1]
            d = (p1[0] - p0[0], p1[1] - p0[1])
            dl = math.hypot(*d)
            if dl > 1e-9:
                for ln in tree_lines(li0):
                    if pt_seg_dist(p0[0], p0[1], ln["x1"], ln["y1"], ln["x2"], ln["y2"]) > ln["w"] / 2.0 + 1e-6:
                        continue
                    ldx, ldy = ln["x2"] - ln["x1"], ln["y2"] - ln["y1"]
                    ll = math.hypot(ldx, ldy)
                    if ll < 1e-9:
                        continue
                    cosang = abs(ldx * d[0] + ldy * d[1]) / (ll * dl)
                    if cosang < 0.9995:  # 不平行
                        continue
                    cand = [(ln["x1"], ln["y1"]), (ln["x2"], ln["y2"])]
                    # 找沿 d 方向最远的端点
                    cand.sort(key=lambda e: -((e[0] - p0[0]) * d[0] + (e[1] - p0[1]) * d[1]))
                    e = cand[0]
                    if (e[0] - p0[0]) * d[0] + (e[1] - p0[1]) * d[1] > 0:
                        pts0[0] = e
                    break
        # 终点吸附（mode0：落到目标铜）
        if not target_via:
            li1, pts1 = runs[-1]
            if len(pts1) >= 2:
                q0, q1 = pts1[-1], pts1[-2]
                d = (q0[0] - q1[0], q0[1] - q1[1])
                dl = math.hypot(*d)
                if dl > 1e-9:
                    for ln in tree_lines(li1):
                        if pt_seg_dist(q0[0], q0[1], ln["x1"], ln["y1"], ln["x2"], ln["y2"]) > ln["w"] / 2.0 + 1e-6:
                            continue
                        ldx, ldy = ln["x2"] - ln["x1"], ln["y2"] - ln["y1"]
                        ll = math.hypot(ldx, ldy)
                        if ll < 1e-9:
                            continue
                        cosang = abs(ldx * d[0] + ldy * d[1]) / (ll * dl)
                        if cosang < 0.9995:
                            continue
                        cand = [(ln["x1"], ln["y1"]), (ln["x2"], ln["y2"])]
                        cand.sort(key=lambda e: (e[0] - q0[0]) * d[0] + (e[1] - q0[1]) * d[1])
                        e = cand[0]
                        if (e[0] - q0[0]) * d[0] + (e[1] - q0[1]) * d[1] < 0:
                            pts1[-1] = e
                        break

        # 发射：每层折线 → 直线段（共线合并）；过孔
        new_lines = []
        for li, pts in runs:
            pts = self._simplify(pts)
            for a, b in zip(pts, pts[1:]):
                if abs(a[0] - b[0]) < 1e-9 and abs(a[1] - b[1]) < 1e-9:
                    continue
                self._seq += 1
                new_lines.append(dict(kind="line", net=net, li=(li,), x1=a[0], y1=a[1], x2=b[0], y2=b[1],
                                      w=w, id=f"{self.prefix}L{self._seq}", src="new", layer=layer_of[li]))
        new_vias = []
        seen = set()
        for (x, y) in vias:
            key = (round(x, 3), round(y, 3))
            if key in seen:
                continue
            seen.add(key)
            self._seq += 1
            new_vias.append(dict(kind="via", net=net, li=tuple(range(g.L)), x=x, y=y, dia=self.via_dia,
                                 hole=self.via_hole, id=f"{self.prefix}V{self._seq}", src="new"))
        return new_lines, new_vias

    @staticmethod
    def _simplify(pts):
        out = []
        for p in pts:
            if out and abs(out[-1][0] - p[0]) < 1e-9 and abs(out[-1][1] - p[1]) < 1e-9:
                continue
            out.append(p)
        res = []
        for p in out:
            while len(res) >= 2:
                a, b = res[-2], res[-1]
                cr = (b[0] - a[0]) * (p[1] - b[1]) - (b[1] - a[1]) * (p[0] - b[0])
                if abs(cr) < 1e-6:
                    res.pop()
                else:
                    break
            res.append(p)
        return res

    def _commit(self, net, new_lines, new_vias):
        self.g.lines.extend(new_lines)
        self.g.vias.extend(new_vias)
        self.added_lines.extend(new_lines)
        self.added_vias.extend(new_vias)

    # ---- 对外
    def connect_net(self, net: int, *, max_expand: int = 2_500_000, via_cost: float = 8.0,
                    max_steps: int = 80, log=None):
        """把 net 的所有铜岛连通；返回 stats dict。"""
        g = self.g
        name = g.net_name.get(net, str(net))
        w0 = self.width_for(net)
        widths = sorted({w0, 8.0}, reverse=True) if name in POWER_NETS else [w0]
        is_plane = name in PLANE_NETS
        stats = dict(net=name, ok=True, modes=[], fails=[], added_lines=0, added_vias=0, steps=0)
        for _ in range(max_steps):
            isl, items = net_islands(g, net)
            if len(isl) <= 1:
                break
            plane = [i for i in isl if i["has_plane"]]
            if is_plane and plane:
                todo = [i for i in isl if not i["has_plane"]]
                if not todo:
                    break
                progress = False
                for island in todo:
                    tree = [it for it in g._iter_items() if it["net"] == net]
                    done = False
                    for w in widths:
                        for vc in (0.0, via_cost):
                            g.build(net, w)
                            own = g._own
                            path, res = g.astar(net, island["items"], None, mode=1, via_cost=vc,
                                                max_expand=max_expand)
                            if path is None:
                                if vc == 0.0 and via_cost > 0:
                                    continue
                                stats["fails"].append(dict(island=len(island["items"]), res=int(res), kind="via", w=w, vc=vc))
                                continue
                            nodes = [tuple(int(v) for v in t) for t in _decode_nodes(g, path)]
                            lines, vias = self._emit(net, nodes, w, target_via=True, own=own, tree_items=tree)
                            if not lines and not vias:
                                stats["fails"].append(dict(island=len(island["items"]), res=0, kind="empty"))
                                continue
                            self._commit(net, lines, vias)
                            stats["added_lines"] += len(lines)
                            stats["added_vias"] += len(vias)
                            stats["modes"].append(("via", w, len(lines), len(vias), g.expanded))
                            progress = True
                            done = True
                            break
                        if done:
                            break
                    if done:
                        break  # 铜岛变化 → 重算 islands
                stats["steps"] += 1
                if not progress:
                    ok = self._connect_best(net, widths, isl, via_cost, max_expand, stats)
                    stats["steps"] += 1
                    if not ok:
                        stats["ok"] = False
                        break
                continue
            # 非平面网：选一个可连通的岛做主干，其余逐个并入
            ok = self._connect_best(net, widths, isl, via_cost, max_expand, stats)
            stats["steps"] += 1
            if not ok:
                stats["ok"] = False
                break
        if stats["steps"] >= max_steps:
            stats["ok"] = False
            stats["fails"].append(dict(kind="max_steps"))
        return stats

    def _connect_best(self, net, widths, isl, via_cost, max_expand, stats):
        """按岛大小依次作为主干尝试连到其余岛；任一成功即返回 True。"""
        cands = sorted(isl, key=lambda i: -len(i["items"]))
        saved_fails = []
        for main in cands[:4]:
            others = [i for i in isl if i is not main]
            dst_items = [it for i in others for it in i["items"]]
            f0 = len(stats["fails"])
            if self._connect_once(net, widths, main, dst_items, via_cost, max_expand, stats):
                stats["fails"] = stats["fails"][:f0] if len(stats["fails"]) > f0 else stats["fails"]
                return True
            saved_fails.extend(stats["fails"][f0:])
            stats["fails"] = stats["fails"][:f0]
        stats["fails"].extend(saved_fails)
        return False

    def _connect_once(self, net, widths, main_island, dst_items, via_cost, max_expand, stats):
        g = self.g
        tree = list(main_island["items"])
        for w in widths:
            own = g.build(net, w)
            path, res = g.astar(net, tree, dst_items, mode=0, via_cost=via_cost, max_expand=max_expand)
            if path is None:
                stats["fails"].append(dict(kind="path", res=int(res), src=len(tree), dst=len(dst_items), w=w))
                continue
            nodes = [tuple(int(v) for v in t) for t in _decode_nodes(g, path)]
            lines, vias = self._emit(net, nodes, w, target_via=False, own=own, tree_items=tree)
            if not lines and not vias:
                stats["fails"].append(dict(kind="empty"))
                continue
            self._commit(net, lines, vias)
            stats["added_lines"] += len(lines)
            stats["added_vias"] += len(vias)
            stats["modes"].append(("path", w, len(lines), len(vias), g.expanded))
            return True
        return False


def _decode_nodes(g: "RouterGrid", path: np.ndarray):
    L, H, W = g.L, g.H, g.W
    N = g.N
    out = []
    for nd in path.tolist():
        l = nd // N
        r = nd - l * N
        iy = r // W
        ix = r - iy * W
        out.append((l, ix, iy))
    return out
