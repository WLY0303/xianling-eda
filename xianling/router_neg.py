"""xianling/router_neg.py — 协商拥塞布线器（PathFinder 风格：软冲突代价 + 历史惩罚 + 拆线重布）

与 router_grid.NetRouter（硬障碍、逐网补连）的分工：
  - NetRouter：障碍 = 硬禁（异网铜外扩 clearance+半线宽+safe），适合「只补几根断线」
  - NegRouter：动态铜只作软代价（occ 占位表 + hist 历史惩罚），允许临时挤占，
    多轮「拆掉有冲突的网 → 重布 → 冲突格加历史代价」迭代，直到 0 冲突。
    适合参照板未过检时整板重布。

占位模型（6/10mil 两档线宽，过孔 17.8/7.8）：
  - 线-线：中心距 ≥ wi/2 + wj/2 + (clearance + safe)   [safe=1.5 离散余量]
  - 线-孔：中心距 ≥ w/2 + via_r + (clearance + safe)
  - 孔-孔：中心距 ≥ 2*via_r + (clearance + safe)
  - 孔-孔（同网 drilled）：额外 ≥ 2*hole_r + 11.8 + safe
  记 r(w) = w/2 + (cl+safe)/2，则「谁的什么占着格」按半径落表：
    occ6 : 6mil 线中心落此地即冲突（半径 = 对方足迹半径 + r(6)）
    occ10: 10mil 线中心落此地即冲突（半径 = 对方足迹半径 + r(10)）
    occv : 过孔中心落此地即冲突（半径 = 对方足迹半径 + r_v，r_v = via_r + (cl+safe)/2）
  静态铜（焊盘、原板固定线/孔）、板边、禁布区仍是硬障碍（blk/vblk=-1）。
"""
from __future__ import annotations

import math
import time
from collections import defaultdict

import numpy as np

from .router_grid import (NetRouter, PLANE_NETS, POWER_NETS, RouterGrid, _decode_nodes,
                          CLEARANCE, SAFE, TRACK_W, PWR_W, VIA_DIA, VIA_HOLE, EDGE_CLEARANCE,
                          _seg_dist_grid)

M_MARGIN = CLEARANCE + SAFE          # 7.5 mil：中心距规则里 clearance+safe 合并项


def _radii(track_w: float, via_dia: float = VIA_DIA):
    """返回该线宽下 落 occ6/occ10/occv 的半径（mil）与过孔足迹半径。"""
    r = lambda w: w / 2.0 + M_MARGIN / 2.0
    rv = via_dia / 2.0 + M_MARGIN / 2.0
    return dict(t6=r(track_w) + r(TRACK_W), t10=r(track_w) + r(PWR_W), tv=r(track_w) + rv,
                v6=rv + r(TRACK_W), v10=rv + r(PWR_W), vv=rv + rv, rv=rv)


class NegRouter:
    def __init__(self, grid: RouterGrid, *, width_for=None, via_cost: float = 12.0,
                 layer_mult=None, pf: float = 150.0, vpf: float = 400.0, h_inc: float = 40.0,
                 via_dia: float = VIA_DIA, via_hole: float = VIA_HOLE, cell: float | None = None,
                 hw: float = 1.0, retry_expand: int | None = None):
        self.g = grid
        self.L, self.H, self.W = grid.L, grid.H, grid.W
        self.cell = float(cell or grid.cell)
        self.via_cost = float(via_cost)
        self.hw = float(hw)
        self.retry_expand = int(retry_expand) if retry_expand else max(2_400_000, 1_200_000 * self.L)
        self.layer_mult = layer_mult
        self.pf = float(pf)
        self.vpf = float(vpf)
        self.h_inc = float(h_inc)
        self.via_dia = float(via_dia)
        self.nr = NetRouter(grid, via_dia=via_dia, via_hole=via_hole, track_w=TRACK_W, pwr_w=PWR_W)
        self._wf = width_for or self.nr.width_for
        shape = (self.L, self.H, self.W)
        self.occ6 = np.zeros(shape, np.int16)
        self.occ10 = np.zeros(shape, np.int16)
        self.occv = np.zeros(shape, np.int16)
        self.hist = np.zeros(shape, np.float32)
        self.histv = np.zeros(shape, np.float32)
        self._masks = {}
        # 状态
        self.conns = {}          # nid -> [conn...]
        self.route = {}          # nid -> [result...]（与 conns 对应）
        self.conflicts = {}      # nid -> 冲突格数
        self.failed = {}         # nid -> 失败连接数
        self.hot = []
        self.hotv = []
        self.conf_pos = {}
        self.log = []
        self._ver = 0
        self._buckets = None
        self.stats = dict(iterations=0, route_calls=0, a_star_time=0.0, stamp_time=0.0)
        self.probe_none = 0      # 软探测 astar 失败次数（多为固定障碍围死）
        self.probe_empty = 0     # 软探测有路但路径上无异网占位（不该发生 → 诊断用）

    # ------------------------------------------------------------ 掩码/落表工具
    def _disk(self, radius_mil: float, sign: int = 1):
        key = (round(radius_mil, 4), sign)
        got = self._masks.get(key)
        if got is not None:
            return got
        r = radius_mil / self.cell
        k = int(math.floor(r))
        yy, xx = np.mgrid[-k:k + 1, -k:k + 1]
        m = (np.hypot(yy, xx) <= r + 1e-9)
        arr = (m.astype(np.int16)) * sign
        got = (k, arr)
        self._masks[key] = got
        return got

    def _apply(self, arr, li_list, iy, ix, radius_mil, sign):
        k, m = self._disk(radius_mil, sign)
        H, W = self.H, self.W
        y0, y1 = iy - k, iy + k + 1
        x0, x1 = ix - k, ix + k + 1
        sy0 = y0 if y0 > 0 else 0
        sx0 = x0 if x0 > 0 else 0
        sy1 = y1 if y1 < H else H
        sx1 = x1 if x1 < W else W
        if sy1 <= sy0 or sx1 <= sx0:
            return
        sub = m[sy0 - y0:sy0 - y0 + (sy1 - sy0), sx0 - x0:sx0 - x0 + (sx1 - sx0)]
        for l in li_list:
            dst = arr[l, sy0:sy1, sx0:sx1]
            np.add(dst, sub, out=dst)

    def _stamp(self, nodes, vias, w, sign):
        """把一条连接的足迹落表（sign=+1 占位 / -1 释放）。nodes:[(l,ix,iy)] vias:[(ix,iy)]"""
        rd = _radii(w, self.via_dia)
        for (l, ix, iy) in nodes:
            self._apply(self.occ6, (l,), iy, ix, rd["t6"], sign)
            self._apply(self.occ10, (l,), iy, ix, rd["t10"], sign)
            self._apply(self.occv, (l,), iy, ix, rd["tv"], sign)
        all_l = range(self.L)
        for (ix, iy) in vias:
            self._apply(self.occ6, all_l, iy, ix, rd["v6"], sign)
            self._apply(self.occ10, all_l, iy, ix, rd["v10"], sign)
            self._apply(self.occv, all_l, iy, ix, rd["vv"], sign)

    # ------------------------------------------------------------ 掩码构建（软模式）
    def _build(self, net: int, w: float, hard: bool = False):
        g = self.g
        L, H, W = self.L, self.H, self.W
        bt = np.zeros((L, H, W), bool)
        bv = np.zeros((L, H, W), bool)
        own = np.zeros((L, H, W), bool)
        own_pad = np.zeros((L, H, W), bool)
        rt = w / 2.0 + M_MARGIN
        rv = self.via_dia / 2.0 + M_MARGIN
        for it in g._iter_items():
            if it["net"] == net and net != 0:
                is_pad = it["kind"] == "pad"
                for li in it["li"]:
                    for m in g.item_masks(it, 0.0, 0.0):
                        if m[0] == "bvonly":
                            continue
                        if m[0] == "ownonly":
                            iy0, iy1, ix0, ix1 = m[1:]
                            own[li, iy0:iy1 + 1, ix0:ix1 + 1] = True
                            if is_pad:
                                own_pad[li, iy0:iy1 + 1, ix0:ix1 + 1] = True
                        else:
                            iy0, iy1, ix0, ix1, _a, _b, om = m
                            own[li, iy0:iy1 + 1, ix0:ix1 + 1] |= om
                            if is_pad:
                                own_pad[li, iy0:iy1 + 1, ix0:ix1 + 1] |= om
                continue
            # 异网：焊盘、原板固定线/孔 = 硬障碍；新增动态线/孔 = 软（由 occ 表承担）
            if it["kind"] != "pad" and it.get("src") != "ref":
                continue
            for li in it["li"]:
                for m in g.item_masks(it, rt, rv):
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
        mg = g.margin
        lim_t = g.edge + w / 2.0 + 0.5
        lim_v = g.edge + self.via_dia / 2.0 + 0.5
        for li in range(L):
            bt[li] |= mg < lim_t
            bv[li] |= mg < lim_v
        # 禁布区（晶振允许自身网+GND；电感全禁但焊盘走廊允许自身网）
        for k in g.ko:
            if net != 0 and net in k["allow"]:
                continue
            x0, y0, x1, y1 = k["rect"]
            prs = k.get("pad_rects") or []

            def _ko(expand, access):
                win = g._cell_box(x0 - expand, x1 + expand, y0 - expand, y1 + expand)
                if win is None:
                    return None
                iy0, iy1, ix0, ix1 = win
                m = np.ones((iy1 - iy0 + 1, ix1 - ix0 + 1), bool)
                if prs and net != 0:
                    X = g.xs[ix0:ix1 + 1][None, :]
                    Y = g.ys[iy0:iy1 + 1][:, None]
                    acc = np.zeros_like(m)
                    for (pn, px, py, pw, ph) in prs:
                        if pn != net:
                            continue
                        acc |= (X >= px - pw / 2 - access) & (X <= px + pw / 2 + access) & \
                               (Y >= py - ph / 2 - access) & (Y <= py + ph / 2 + access)
                    m &= ~acc
                return iy0, iy1, ix0, ix1, m

            r = _ko(w / 2.0 + 0.5, 24.0)
            if r is not None:
                iy0, iy1, ix0, ix1, m = r
                for li in range(L):
                    bt[li, iy0:iy1 + 1, ix0:ix1 + 1] |= m
            r = _ko(0.0, 24.0)
            if r is not None:
                iy0, iy1, ix0, ix1, m = r
                for li in range(L):
                    bv[li, iy0:iy1 + 1, ix0:ix1 + 1] |= m
        # 槽区等额外硬禁
        for (x0, y0, x1, y1) in g.extra_ko:
            for expand, arr in ((w / 2.0 + 0.5, bt), (0.0, bv)):
                win = g._cell_box(x0 - expand, x1 + expand, y0 - expand, y1 + expand)
                if win is not None:
                    iy0, iy1, ix0, ix1 = win
                    for li in range(L):
                        arr[li, iy0:iy1 + 1, ix0:ix1 + 1] = True

        occ_own = self.occ6 if w <= (TRACK_W + PWR_W) / 2.0 else self.occ10
        confl = occ_own > 0
        confv = self.occv > 0
        # 注意：own（自家焊盘格）不再豁免 blk/pen —— 走线中心落在自家焊盘格时，
        # 若该格被异网铜的足迹覆盖（confl/bt），铜会从焊盘边缘探出去与异网过近（实测 5.88 < 6mil）。
        if hard:
            # 硬障碍模式：异网新增铜的占位足迹也当硬禁（rip-up 顺序布线用）
            blk = np.where(bt | confl, np.int16(-1), np.int16(0))
            vblk = np.where(bv | own_pad | confv, np.int16(-1), np.int16(0))
            pen = np.zeros((L, H, W), np.float32)
            penv = np.zeros((L, H, W), np.float32)
        else:
            blk = np.where(bt, np.int16(-1), np.int16(0))
            vblk = np.where(bv | own_pad, np.int16(-1), np.int16(0))
            cnt = np.minimum(occ_own, np.int16(5)).astype(np.float32)
            pen = self.hist + np.float32(self.pf) * cnt
            cntv = np.minimum(self.occv, np.int16(5)).astype(np.float32)
            penv = self.histv + np.float32(self.vpf) * cntv

        g._ensure_core()
        v = g._views
        v["blk"][:] = blk.reshape(-1)
        v["vblk"][:] = vblk.reshape(-1)
        v["pen"][:] = pen.reshape(-1)
        v["penv"][:] = penv.reshape(-1)
        self.own_last = own
        return own, confl, confv

    # ------------------------------------------------------------ 连接规划
    @staticmethod
    def _mst(pads):
        """Prim MST（曼哈顿距离）返回 (a,b) 焊盘对列表（按长度升序）。"""
        n = len(pads)
        if n <= 1:
            return []
        INF = float("inf")
        in_tree = [False] * n
        best = [INF] * n
        par = [-1] * n
        best[0] = 0.0
        edges = []
        for _ in range(n):
            u = -1
            bu = INF
            for i in range(n):
                if not in_tree[i] and best[i] < bu:
                    bu = best[i]
                    u = i
            in_tree[u] = True
            if par[u] >= 0:
                d = abs(pads[u]["x"] - pads[par[u]]["x"]) + abs(pads[u]["y"] - pads[par[u]]["y"])
                edges.append((d, pads[par[u]], pads[u]))
            for v in range(n):
                if not in_tree[v]:
                    d = abs(pads[u]["x"] - pads[v]["x"]) + abs(pads[u]["y"] - pads[v]["y"])
                    if d < best[v]:
                        best[v] = d
                        par[v] = u
        edges.sort(key=lambda e: (e[0], e[1]["ref"], e[2]["ref"]))
        return [(a, b) for _d, a, b in edges]

    def build_connections(self):
        g = self.g
        pads_by_net = defaultdict(list)
        for p in g.pads:
            if p["net"]:
                pads_by_net[p["net"]].append(p)
        self.conns = {}
        for nid, pads in pads_by_net.items():
            name = g.net_name.get(nid, "")
            L_all = len(g.layers)
            if name in PLANE_NETS:
                lst = [dict(kind="plane", a=p, b=None) for p in pads if len(p["li"]) < L_all]
            else:
                lst = [dict(kind="pad", a=a, b=b) for a, b in self._mst(pads)]
            # 排序稳定：plane 短桩优先；MST 已按长度升序
            self.conns[nid] = lst
        self.route = {nid: [] for nid in self.conns}
        self.conflicts = {nid: 0 for nid in self.conns}
        self.failed = {nid: 0 for nid in self.conns}
        return self.conns

    def total_connections(self):
        return sum(len(v) for v in self.conns.values())

    # ------------------------------------------------------------ 单连接布线
    def _rip(self, nid):
        g = self.g
        for res in self.route.get(nid, []):
            if res and res.get("ok"):
                self._stamp(res["nodes"], res["vias"], res["w"], -1)
        if self.route.get(nid):
            g.lines = [it for it in g.lines if not (it["net"] == nid and it.get("src") == "new")]
            g.vias = [it for it in g.vias if not (it["net"] == nid and it.get("src") == "new")]
        self.route[nid] = []

    def _restamp(self, nid, sign):
        """把该网已成功连接整体落表 / 撤销（用于只补部分连接的 route_missing）。"""
        for r in self.route.get(nid) or []:
            if r and r.get("ok"):
                self._stamp(r["nodes"], r["vias"], r["w"], sign)

    def _rip_conn(self, nid, ci):
        """只拆掉某网第 ci 个连接（保留该网其余连接），用于连接粒度的拆堵点。"""
        res = self.route.get(nid) or []
        if ci >= len(res):
            return False
        r = res[ci]
        if not r or not r.get("ok"):
            return False
        self._stamp(r["nodes"], r["vias"], r["w"], -1)
        lids = {id(x) for x in (r.get("_lines") or [])}
        vids = {id(x) for x in (r.get("_vias") or [])}
        if lids:
            self.g.lines = [it for it in self.g.lines if id(it) not in lids]
        if vids:
            self.g.vias = [it for it in self.g.vias if id(it) not in vids]
        res[ci] = dict(ok=False, res=-9, w=r["w"], kind=r.get("kind"), ref=r.get("ref"), ripped=True)
        self.failed[nid] = sum(1 for x in res if not x or not x.get("ok"))
        return True

    def _route_conn(self, nid, conn, max_expand, via_cost, hard=False):
        g = self.g
        H, W = self.H, self.W
        w = self._wf(nid)
        own, confl, confv = self._build(nid, w, hard=hard)
        mode = 1 if conn["kind"] == "plane" else 0
        src = [conn["a"]]
        dst = [conn["b"]] if mode == 0 else None
        t0 = time.time()
        path, res = g.astar(nid, src, dst, mode=mode, via_cost=via_cost, max_expand=max_expand,
                            layer_mult=self.layer_mult, hw=self.hw)
        if path is None and res == -3 and max_expand < self.retry_expand:
            path, res = g.astar(nid, src, dst, mode=mode, via_cost=via_cost, max_expand=self.retry_expand,
                                layer_mult=self.layer_mult, hw=self.hw)
        self.stats["a_star_time"] += time.time() - t0
        self.stats["route_calls"] += 1
        if path is None:
            return dict(ok=False, res=int(res), expanded=int(g.expanded), w=w, kind=conn["kind"],
                        ref=conn["a"].get("ref"))
        nodes = _decode_nodes(g, path)          # [(l, ix, iy)]
        tree = [it for it in g._iter_items() if it["net"] == nid]
        lines, vias = self.nr._emit(nid, nodes, w, target_via=(mode == 1), own=own, tree_items=tree)
        self.nr._commit(nid, lines, vias)
        # 过孔位置（层变化的节点 + mode1 末尾）
        via_cells = []
        for i in range(1, len(nodes)):
            if nodes[i][0] != nodes[i - 1][0]:
                via_cells.append((nodes[i][1], nodes[i][2]))
        if mode == 1 and nodes:
            via_cells.append((nodes[-1][1], nodes[-1][2]))
        # 冲突统计
        t0 = time.time()
        arr_flat = (self.occ6 if w <= (TRACK_W + PWR_W) / 2.0 else self.occ10).reshape(-1)
        nidx = np.array([(l * H + iy) * W + ix for (l, ix, iy) in nodes], dtype=np.int64)
        bad = nidx[arr_flat[nidx] > 0]
        badv = np.empty(0, np.int64)
        if via_cells:
            ov_flat = self.occv.reshape(-1)
            v_idx = []
            for (ix, iy) in via_cells:
                for l in range(self.L):
                    v_idx.append((l * H + iy) * W + ix)
            v_idx = np.array(v_idx, dtype=np.int64)
            badv = v_idx[ov_flat[v_idx] > 0]
        if bad.size:
            self.hot.append(bad)
        if badv.size:
            self.hotv.append(badv)
        self.stats["stamp_time"] += time.time() - t0
        return dict(ok=True, w=w, nodes=nodes, vias=via_cells, n_lines=len(lines), n_vias=len(vias),
                    conflicts=int(bad.size + badv.size), conflict_cells=int(bad.size), conflict_via=int(badv.size),
                    expanded=int(g.expanded), kind=conn["kind"], length=len(nodes),
                    _lines=lines, _vias=vias)

    def route_net(self, nid, max_expand=1_500_000, via_cost=None, hard=False):
        vc = self.via_cost if via_cost is None else via_cost
        self._rip(nid)
        res_list = []
        conf = 0
        fails = 0
        for conn in self.conns[nid]:
            r = self._route_conn(nid, conn, max_expand, vc, hard=hard)
            res_list.append(r)
            if not r["ok"]:
                fails += 1
            else:
                conf += r["conflicts"]
        # 整网布完再统一落表（网内多连接之间的重叠不算冲突）
        t0 = time.time()
        for r in res_list:
            if r["ok"]:
                self._stamp(r["nodes"], r["vias"], r["w"], +1)
        self.stats["stamp_time"] += time.time() - t0
        self.route[nid] = res_list
        self.conflicts[nid] = conf
        self.failed[nid] = fails
        return conf, fails

    # ------------------------------------------------------------ 硬布 / 拆堵点（rip-up & reroute）
    def route_missing(self, nid, max_expand=1_500_000, via_cost=None, hard=False):
        """只补该网失败的连接（成功连接保留原位），与 route_net 一样整网先撤表、布完统一落表。"""
        vc = self.via_cost if via_cost is None else via_cost
        res = self.route.get(nid) or []
        conns = self.conns[nid]
        if len(res) < len(conns):
            res = res + [None] * (len(conns) - len(res))
        self.route[nid] = res
        self._restamp(nid, -1)
        for i, conn in enumerate(conns):
            r = res[i]
            if r is not None and r.get("ok"):
                continue
            res[i] = self._route_conn(nid, conn, max_expand, vc, hard=hard)
        self._restamp(nid, +1)
        fails = sum(1 for x in res if not x or not x.get("ok"))
        self.failed[nid] = fails
        return fails

    def default_order(self):
        g = self.g
        nets = [nid for nid in self.conns if self.conns[nid]]

        def _span(nid):
            tot = 0.0
            for c in self.conns[nid]:
                a = c["a"]
                if c["kind"] == "pad":
                    b = c["b"]
                    tot += abs(a["x"] - b["x"]) + abs(a["y"] - b["y"])
            return tot

        def key(nid):
            name = g.net_name.get(nid, "")
            return (0 if name in PLANE_NETS else 1, _span(nid), name)
        return sorted(nets, key=key)

    def _inc_ver(self):
        self._ver = getattr(self, "_ver", 0) + 1
        self._buckets = None

    def _coarse_buckets(self):
        if getattr(self, "_buckets", None) is not None:
            return self._buckets
        from collections import defaultdict
        b = defaultdict(set)
        for nid, res in self.route.items():
            if not res:
                continue
            for r in res:
                if not r.get("ok"):
                    continue
                for (l, ix, iy) in r["nodes"]:
                    b[(l, ix // 16, iy // 16)].add(nid)
                for (ix, iy) in r["vias"]:
                    for l in range(self.L):
                        b[(l, ix // 16, iy // 16)].add(nid)
        self._buckets = b
        return b

    def _probe_soft(self, nid, conn, max_expand, via_cost):
        """软障碍找路：返回路径上「落在异网足迹里」的节点 [(l,ix,iy)]（不提交几何）。"""
        g = self.g
        w = self._wf(nid)
        own, confl, confv = self._build(nid, w, hard=False)
        mode = 1 if conn["kind"] == "plane" else 0
        path, res = g.astar(nid, [conn["a"]], [conn["b"]] if mode == 0 else None, mode=mode,
                            via_cost=via_cost, max_expand=max_expand, layer_mult=self.layer_mult, hw=self.hw)
        if path is None and res == -3 and max_expand < self.retry_expand:
            path, res = g.astar(nid, [conn["a"]], [conn["b"]] if mode == 0 else None, mode=mode,
                                via_cost=via_cost, max_expand=self.retry_expand,
                                layer_mult=self.layer_mult, hw=self.hw)
        if path is None:
            self.probe_none += 1
            return None, int(res)
        nodes = _decode_nodes(g, path)
        arr = self.occ6 if w <= (TRACK_W + PWR_W) / 2.0 else self.occ10
        flat = arr.reshape(-1)
        oflat = own.reshape(-1)
        ovflat = self.occv.reshape(-1)
        H, W = self.H, self.W
        out = []
        for (l, ix, iy) in nodes:
            idx = (l * H + iy) * W + ix
            if flat[idx] > 0 and not oflat[idx]:
                out.append((l, ix, iy))
        # 过孔位置：路径换层节点 + mode1 终点。occv 在四层同格都记过，任一格被占即冲突
        vnodes = [(nodes[i][1], nodes[i][2]) for i in range(1, len(nodes)) if nodes[i][0] != nodes[i - 1][0]]
        if mode == 1 and nodes:
            vnodes.append((nodes[-1][1], nodes[-1][2]))
        for (ix, iy) in vnodes:
            for ll in range(self.L):
                if ovflat[(ll * H + iy) * W + ix] > 0:
                    out.append((ll, ix, iy))
                    break
        if not out:
            self.probe_empty += 1
        return out, int(res)

    def _find_blockers(self, nid, max_expand, via_cost, limit=4):
        """对未连通连接做软探测，返回建议拆掉的 [(阻挡网 b, 连接号 ci)]（按拆除代价升序）。"""
        cells = []
        res = self.route.get(nid) or []
        for i, conn in enumerate(self.conns[nid]):
            r = res[i] if i < len(res) else None
            if r is not None and r.get("ok"):
                continue
            c, rc = self._probe_soft(nid, conn, max_expand, via_cost)
            if c:
                cells.extend(c)
            if len(cells) > 60:
                break
        if not cells:
            return []
        # 与探测格处于同一 / 相邻 16 格粗桶的节点都视为「可能占位」；同网只取最短的候选连接
        keys = set()
        for (l, ix, iy) in cells:
            bx, by = ix // 16, iy // 16
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    keys.add((l, bx + dx, by + dy))
        out = []
        for b, bres in self.route.items():
            if b == nid or not bres:
                continue
            best = None
            for ci, r in enumerate(bres):
                if not r or not r.get("ok"):
                    continue
                nodes = r["nodes"]
                if not any((nd[0], nd[1] // 16, nd[2] // 16) in keys for nd in nodes):
                    continue
                cost = len(nodes)
                if best is None or cost < best[0]:
                    best = (cost, ci)
            if best is not None:
                out.append((best[0], b, best[1]))
        out.sort(key=lambda t: (t[0], t[1]))
        return [(b, ci) for _c, b, ci in out[:limit]]

    def run_ripup(self, *, order=None, max_expand=1_200_000, via_cost=40.0,
                  max_attempts=8, max_rips_total=400, time_limit=1800.0, verbose=True,
                  callback=None, polish_iters=0, polish_pf=120.0, polish_via_cost=None,
                  rip_k=1, polish_time_limit=600.0):
        """硬障碍顺序布线 + 失败网拆堵点重布 + 收尾软协商微调（polish）。"""
        from collections import deque, defaultdict
        t_start = time.time()
        if not self.conns:
            self.build_connections()
        if order is None:
            order = self.default_order()
        nets = [nid for nid in self.conns if self.conns[nid]]
        for nid in order:
            self.route_net(nid, max_expand=max_expand, via_cost=via_cost, hard=True)
        hot, hotv = self.recompute_conflicts()
        hist_flat = self.hist.reshape(-1)
        if hot:
            hist_flat[np.unique(np.concatenate(hot))] += self.h_inc

        def _snap(tag):
            nconf = sum(1 for n in nets if self.conflicts.get(n, 0) > 0)
            nfail = sum(self.failed.get(n, 0) for n in nets)
            bad = sum(self.conflicts.get(n, 0) for n in nets)
            msg = ("%s conflict_nets=%3d conflict_cells=%5d failed_nets=%3d failed_conns=%3d t=%.1fs"
                   % (tag, nconf, bad, sum(1 for n in nets if self.failed.get(n, 0)), nfail, time.time() - t_start))
            if verbose:
                print(msg, flush=True)
                self.log.append(msg)
            return nconf, nfail

        _snap("hard-init")
        retry = deque(sorted([n for n in nets if self.failed.get(n, 0) > 0], key=lambda n: self.failed[n]))
        attempts = defaultdict(int)
        ripped = 0
        npass = 0
        n_noblk = 0
        t_log = time.time()
        while retry and time.time() - t_start < time_limit and ripped < max_rips_total:
            if time.time() - t_log > 30.0:
                t_log = time.time()
                msg = ("progress retryq=%3d ripped=%4d npass=%4d noblockers=%4d attempts=%4d failed_conns=%3d "
                       "pnone=%d pempty=%d t=%.1fs"
                       % (len(retry), ripped, npass, n_noblk, sum(attempts.values()),
                          sum(self.failed.get(n, 0) for n in nets), self.probe_none, self.probe_empty,
                          time.time() - t_start))
                if verbose:
                    print(msg, flush=True)
                self.log.append(msg)
            nid = retry.popleft()
            needs = self.failed.get(nid, 0) > 0 or self.conflicts.get(nid, 0) > 0
            if not needs:
                continue
            # 去重保护只针对「本品仍有成功走线」的网；走线被拆空的网必须继续重布，
            # 否则会永久空网。
            has_ok = any(r and r.get("ok") for r in (self.route.get(nid) or []))
            if attempts[nid] >= max_attempts and has_ok:
                continue
            attempts[nid] += 1
            self.route_missing(nid, max_expand=max_expand, via_cost=via_cost, hard=True)
            self._inc_ver()
            if self.failed.get(nid, 0) == 0 and self.conflicts.get(nid, 0) == 0:
                continue
            if self.failed.get(nid, 0) == 0:
                # 仍有冲突：下一轮再来
                retry.append(nid)
                continue
            blockers = self._find_blockers(nid, max_expand, via_cost)
            if not blockers:
                n_noblk += 1
                retry.append(nid)
                continue
            ripped_any = False
            for b, ci in blockers[:max(1, int(rip_k))]:
                if self._rip_conn(b, ci):
                    self._inc_ver()
                    ripped += 1
                    ripped_any = True
                    retry.append(b)
            if not ripped_any:
                retry.append(nid)
                continue
            self.route_missing(nid, max_expand=max_expand, via_cost=via_cost, hard=True)
            self._inc_ver()
            if self.failed.get(nid, 0) > 0:
                retry.append(nid)
            npass += 1
            if npass % 25 == 0:
                hot, hotv = self.recompute_conflicts()
                _snap("ripup    ")
                if callback:
                    callback(npass, self)
        hot, hotv = self.recompute_conflicts()
        # 兜底：任何「有连接但没有任何成功走线」的网（被拆堵点后没轮到 / 被跳过 / 整网布空）
        # 强制补布，保证不会静默丢网。补不上的网会如实计入 failed。
        for _mop in range(2):
            geo = self.geometry_nets()
            orphans = [n for n in nets if n not in geo or
                       not any(r and r.get("ok") for r in (self.route.get(n) or []))]
            if not orphans or time.time() - t_start >= time_limit:
                break
            if verbose:
                print("mopup    orphans=%d" % len(orphans), flush=True)
            for n in orphans:
                self.route_missing(n, max_expand=max_expand, via_cost=via_cost, hard=True)
            self._inc_ver()
            hot, hotv = self.recompute_conflicts()
        if hot:
            hist_flat[np.unique(np.concatenate(hot))] += self.h_inc
        _snap("done     ")

        # ---- 收尾：软协商微调（只动仍不干净的小信号网；平面网/多端大网不做软重布，
        #      它们只在硬障碍阶段由拆堵点处理，避免 46 根 GND 短桩被软重布放大成全局冲突）
        if polish_iters > 0:
            old_pf, old_vc = self.pf, self.via_cost
            self.pf = float(polish_pf)
            pvc = self.via_cost if polish_via_cost is None else float(polish_via_cost)
            t_pol = time.time()

            def _soft_ok(n):
                nm = self.g.net_name.get(n, "")
                return nm not in PLANE_NETS and len(self.conns[n]) <= 8

            for kit in range(int(polish_iters)):
                bad = [n for n in nets if (self.conflicts.get(n, 0) > 0 or self.failed.get(n, 0) > 0)
                       and _soft_ok(n)]
                if not bad:
                    break
                for n in bad:
                    if self.failed.get(n, 0) > 0:
                        self.route_missing(n, max_expand=max_expand, via_cost=pvc, hard=False)
                for n in [n for n in nets if (self.conflicts.get(n, 0) > 0 or self.failed.get(n, 0) > 0)
                          and _soft_ok(n)]:
                    self.route_net(n, max_expand=max_expand, via_cost=pvc, hard=False)
                hot, hotv = self.recompute_conflicts()
                if hot:
                    hist_flat[np.unique(np.concatenate(hot))] += self.h_inc * 2.0
                if hotv:
                    self.histv.reshape(-1)[np.unique(np.concatenate(hotv))] += self.h_inc * 3.0
                _snap("polish  %2d" % (kit + 1))
                if time.time() - t_pol > polish_time_limit:
                    break
            self.pf, self.via_cost = old_pf, old_vc

        _snap("done     ")
        self.stats["iterations"] = npass
        return self.state()

    # ------------------------------------------------------------ 冲突复算 / 主循环
    def recompute_conflicts(self):
        """按当前全部走线几何重算每网冲突节点（线中心 + 过孔），返回 (hot6/hot10, hotv)。"""
        H, W = self.H, self.W
        all_hot = []
        all_hotv = []
        self.conf_pos = {}
        for nid, results in self.route.items():
            if not results:
                # route=[] 对有连接的网 = 被拆掉后尚未重布，failed 必须如实计满，
                # 否则会误判「已干净」而永久丢网。
                self.conflicts[nid] = 0
                self.failed[nid] = len(self.conns.get(nid, ()))
                continue
            # 先拆掉本网足迹（网内重叠不算冲突）
            for r in results:
                if r.get("ok"):
                    self._stamp(r["nodes"], r["vias"], r["w"], -1)
            conf = 0
            fails = 0
            pos = []
            for r in results:
                if not r.get("ok"):
                    fails += 1
                    continue
                arr = self.occ6 if r["w"] <= (TRACK_W + PWR_W) / 2.0 else self.occ10
                flat = arr.reshape(-1)
                nodes = r["nodes"]
                idx = np.array([(l * H + iy) * W + ix for (l, ix, iy) in nodes], dtype=np.int64)
                bad = idx[flat[idx] > 0]
                if bad.size:
                    conf += int(bad.size)
                    all_hot.append(bad)
                    for b in bad[:6].tolist():
                        l = b // (H * W)
                        rem = b - l * H * W
                        iy = rem // W
                        ix = rem - iy * W
                        pos.append((int(ix), int(iy), int(l)))
                if r["vias"]:
                    ov = self.occv.reshape(-1)
                    vidx = np.array([(l * H + iy) * W + ix for (ix, iy) in r["vias"] for l in range(self.L)],
                                    dtype=np.int64)
                    badv = vidx[ov[vidx] > 0]
                    if badv.size:
                        conf += int(badv.size)
                        all_hotv.append(badv)
            for r in results:
                if r.get("ok"):
                    self._stamp(r["nodes"], r["vias"], r["w"], +1)
            self.conflicts[nid] = conf
            self.failed[nid] = fails
            self.conf_pos[nid] = pos
        return all_hot, all_hotv

    def run(self, *, max_iter=30, max_expand=1_500_000, order=None, verbose=True,
            time_limit=3600.0, callback=None, only_bad=False):
        t_start = time.time()
        if not self.conns:
            self.build_connections()
        nets = [nid for nid in self.conns if self.conns[nid]]
        if order is None:
            g = self.g

            def _span(nid):
                tot = 0.0
                for c in self.conns[nid]:
                    a = c["a"]
                    if c["kind"] == "pad":
                        b = c["b"]
                        tot += abs(a["x"] - b["x"]) + abs(a["y"] - b["y"])
                return tot

            def key(nid):
                name = g.net_name.get(nid, "")
                p0 = 0 if name in PLANE_NETS else 1
                return (p0, _span(nid), name)
            order = sorted(nets, key=key)
        hist_flat = self.hist.reshape(-1)
        histv_flat = self.histv.reshape(-1)
        for it in range(max_iter):
            if it == 0 and not only_bad:
                todo = list(order)
            else:
                todo = [nid for nid in order if self.conflicts.get(nid, 0) > 0 or self.failed.get(nid, 0) > 0]
                todo.sort(key=lambda n: (-self.conflicts.get(n, 0), -self.failed.get(n, 0), n))
                if not todo:
                    break
            t_it = time.time()
            for nid in todo:
                self.route_net(nid, max_expand=max_expand)
            hot, hotv = self.recompute_conflicts()
            if hot:
                hist_flat[np.unique(np.concatenate(hot))] += self.h_inc
            if hotv:
                histv_flat[np.unique(np.concatenate(hotv))] += self.h_inc * 2.0
            self.stats["iterations"] = it + 1
            nconf = sum(1 for nid in nets if self.conflicts.get(nid, 0) > 0)
            nfail = sum(self.failed.get(nid, 0) for nid in nets)
            bad_c = sum(self.conflicts.get(nid, 0) for nid in nets)
            if verbose:
                msg = ("iter %2d todo=%3d conflict_nets=%3d conflict_cells=%6d failed_conns=%3d t=%.1fs"
                       % (it + 1, len(todo), nconf, bad_c, nfail, time.time() - t_it))
                print(msg, flush=True)
                self.log.append(msg)
            if callback:
                callback(it, self)
            if nconf == 0 and nfail == 0:
                break
            if time.time() - t_start > time_limit:
                if verbose:
                    print("time limit", flush=True)
                break
        return self.state()

    def geometry_nets(self):
        """画布上真实存在「本次新增铜」的网集合（src='new' 的线或孔）。"""
        s = {it["net"] for it in self.g.lines if it.get("src") == "new"}
        s |= {it["net"] for it in self.g.vias if it.get("src") == "new"}
        return s

    def orphan_nets(self):
        """有连接（conns 非空）但画布上没有任何新铜的网（被 _rip 拆空后丢线 / 整网未落笔）。

        这是对「假收敛」的硬探测：route 表可以被拆空、failed 可能被误清零，但画布不会说谎。
        state() 永远把 orphan 计入坏网，任何导出/落盘前都不得把它当作干净。
        """
        have = self.geometry_nets()
        return sorted(n for n, cs in self.conns.items() if cs and n not in have)

    def state(self):
        nets = list(self.conns)
        orphan = set(self.orphan_nets())
        bad = [nid for nid in nets
               if self.conflicts.get(nid, 0) > 0 or self.failed.get(nid, 0) > 0 or nid in orphan]
        total_c = self.total_connections()
        ok_c = sum(1 for nid in nets for r in (self.route.get(nid) or []) if r and r.get("ok"))
        return dict(
            iterations=self.stats["iterations"],
            conflict_nets=len([n for n in bad if self.conflicts.get(n, 0) > 0]),
            failed_nets=len([n for n in bad if self.failed.get(n, 0) > 0 or n in orphan]),
            conflict_cells=sum(self.conflicts.get(n, 0) for n in nets),
            failed_conns=sum(self.failed.get(n, 0) for n in nets),
            total_conns=total_c,
            ok_conns=ok_c,
            orphan_nets=[self.g.net_name.get(n, str(n)) for n in sorted(orphan)],
            names=[dict(net=self.g.net_name.get(n, str(n)), conflicts=self.conflicts.get(n, 0),
                        failed=(self.failed.get(n, 0) if n not in orphan else max(self.failed.get(n, 0),
                                                                                  len(self.conns.get(n, ())))),
                        orphan=(n in orphan)) for n in bad],
        )

    # ------------------------------------------------------------ 结果导出
    def lines_out(self):
        out = []
        for it in self.g.lines:
            if it.get("src") != "new":
                continue
            out.append(dict(id=it["id"], net=self.g.net_name.get(it["net"], ""), layer=int(self.g.layers[it["li"][0]]),
                            x1=round(float(it["x1"]), 3), y1=round(float(it["y1"]), 3),
                            x2=round(float(it["x2"]), 3), y2=round(float(it["y2"]), 3),
                            width=round(float(it["w"]), 3)))
        return out

    def vias_out(self):
        out = []
        for it in self.g.vias:
            if it.get("src") != "new":
                continue
            out.append(dict(id=it["id"], net=self.g.net_name.get(it["net"], ""), x=round(float(it["x"]), 3),
                            y=round(float(it["y"]), 3), hole=round(float(it["hole"]), 3),
                            diameter=round(float(it["dia"]), 3)))
        return out

    def export(self):
        """导出结果并做完整性自检：{state, lines, vias, orphans}。

        落盘前必须检查 orphans（有连接但画布无新铜的网）为空或在白名单内；
        state.failed_conns / failed_nets 已把 orphan 计入，不得只看 conflict_nets==0 就宣称通过。
        """
        st = self.state()
        return dict(state=st, lines=self.lines_out(), vias=self.vias_out(), orphans=st["orphan_nets"])
