"""xianling/repair.py — 断网/间距修复流水线（基于 RouterGrid + NetRouter）

职责：
  - 管理「当前有效铜」：原始走线/过孔（保留原 id）+ 本次新增（src='new'，id 形如 newL12/newV3）
  - 断网补连：connect_all()（平面网逐岛打孔 / 信号网逐岛 A*）
  - 拆网重布：rip_net(name) 删除该网全部走线/过孔（保留焊盘），随后 connect_net(name) 全量重布
  - 产出差异：diff() → 删除的原 id、新增的线/孔（board 快照格式），供在线会话落笔与账本记账
"""
from __future__ import annotations

from .router_grid import NetRouter, POWER_NETS, RouterGrid, net_islands


class BoardRepair:
    def __init__(self, board: dict, **grid_kw):
        self.board = board
        self.grid = RouterGrid(board, **grid_kw)
        self.nr = NetRouter(self.grid)
        self.orig_line_ids = {it["id"] for it in self.grid.lines if it.get("src") == "ref" and it.get("id")}
        self.orig_via_ids = {it["id"] for it in self.grid.vias if it.get("src") == "ref" and it.get("id")}

    # ------------------------------------------------------------ 查询
    def nid(self, name: str) -> int:
        return self.grid.net_id[name]

    def name(self, nid: int) -> str:
        return self.grid.net_name.get(nid, str(nid))

    def islands(self, name: str):
        return net_islands(self.grid, self.nid(name))

    def broken(self) -> list:
        """返回 [(net_name, island_count)]（按岛数降序）。"""
        out = []
        for name in sorted(self.grid.net_id):
            isl, _ = net_islands(self.grid, self.nid(name))
            if len(isl) > 1:
                out.append((name, len(isl)))
        out.sort(key=lambda t: (-t[1], t[0]))
        return out

    # ------------------------------------------------------------ 修复动作
    def connect_net(self, name: str, **kw):
        return self.nr.connect_net(self.nid(name), **kw)

    def connect_all(self, names=None, order=None, max_expand=1_500_000, via_cost=10.0, max_steps=60, log=None):
        """把所有断网尽量补连；返回 stats 列表。"""
        if names is None:
            names = [n for n, _ in self.broken()]
        if order is not None:
            names = sorted(names, key=order)
        res = []
        for nm in names:
            before = len(self.islands(nm)[0])
            if before <= 1:
                continue
            st = self.connect_net(nm, max_expand=max_expand, via_cost=via_cost, max_steps=max_steps)
            after = len(self.islands(nm)[0])
            st["before"] = before
            st["after"] = after
            res.append(st)
            if log:
                log(f"{nm}: {before}->{after} lines={st['added_lines']} vias={st['added_vias']}")
        return res

    def rip_net(self, name: str):
        """删掉该网所有走线/过孔（保留焊盘）；返回 (删线数, 删孔数)。"""
        nid = self.nid(name)
        nl = sum(1 for it in self.grid.lines if it["net"] == nid)
        nv = sum(1 for it in self.grid.vias if it["net"] == nid)
        self.grid.lines = [it for it in self.grid.lines if it["net"] != nid]
        self.grid.vias = [it for it in self.grid.vias if it["net"] != nid]
        return nl, nv

    # ------------------------------------------------------------ 结果
    def lines_out(self) -> list:
        res = []
        for it in self.grid.lines:
            res.append(dict(id=it.get("id"), net=self.name(it["net"]), layer=int(self.grid.layers[it["li"][0]]),
                            x1=round(float(it["x1"]), 3), y1=round(float(it["y1"]), 3),
                            x2=round(float(it["x2"]), 3), y2=round(float(it["y2"]), 3),
                            width=round(float(it["w"]), 3), new=(it.get("src") == "new")))
        return res

    def vias_out(self) -> list:
        res = []
        for it in self.grid.vias:
            res.append(dict(id=it.get("id"), net=self.name(it["net"]), x=round(float(it["x"]), 3),
                            y=round(float(it["y"]), 3), hole=round(float(it["hole"]), 3),
                            diameter=round(float(it["dia"]), 3), new=(it.get("src") == "new")))
        return res

    def diff(self) -> dict:
        cur_line_ids = {it["id"] for it in self.grid.lines if it.get("src") == "ref"}
        cur_via_ids = {it["id"] for it in self.grid.vias if it.get("src") == "ref"}
        new_lines = [l for l in self.lines_out() if l["new"]]
        new_vias = [v for v in self.vias_out() if v["new"]]
        return dict(
            deleted_lines=sorted(self.orig_line_ids - cur_line_ids),
            deleted_vias=sorted(self.orig_via_ids - cur_via_ids),
            new_lines=[{k: l[k] for k in ("net", "layer", "x1", "y1", "x2", "y2", "width")} for l in new_lines],
            new_vias=[{k: v[k] for k in ("net", "x", "y", "hole", "diameter")} for v in new_vias],
            new_line_ids=[l["id"] for l in new_lines],
            new_via_ids=[v["id"] for v in new_vias],
        )
