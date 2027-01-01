# -*- coding: utf-8 -*-
"""GND 缝合孔布置：沿板框 4mm(157.5mil) 等距网格 + 差分换层/关键回流路径旁就近回流孔。
接口：place(R) -> [(x, y, role), ...]，全部为 GND 过孔 12/24mil。
避让：板框(中心距>=32)、任意焊盘铜距/孔距、任意网络走线、任意过孔（不同网 6mil、同网孔-孔>=13）。
"""
import math
from hub import pads, pad_dist, hole_dist, pt_seg, pt_outline_dist, req_gap

PITCH = 157.5  # 4mm
VIA_R = 12.0
VIA_HR = 6.0


def _clear(R, cands, x, y):
    """检查 (x,y) 处放 GND 缝合孔是否安全（含与 cands 中已选缝合孔的间距）。"""
    if pt_outline_dist(x, y) - VIA_R < 24.0:
        return False
    for p in pads:
        if abs(p.x - x) > p.w / 2 + 60 or abs(p.y - y) > p.h / 2 + 60:
            continue
        d = pad_dist(p, x, y) - VIA_R
        if p.net == 'GND':
            if d < 3.0:            # 同网也不压焊盘
                return False
            if p.hole:
                hd = hole_dist(p, x, y) - VIA_HR
                if hd < 13.0:      # 孔-孔 >= 0.3mm+余量
                    return False
        else:
            if d < req_gap('GND', p.net) + 3.0:
                return False
            if p.hole:
                if hole_dist(p, x, y) - VIA_HR < 13.0:
                    return False
    for s in R.segs:
        if (min(s['x1'], s['x2']) - 40 > x or max(s['x1'], s['x2']) + 40 < x or
                min(s['y1'], s['y2']) - 40 > y or max(s['y1'], s['y2']) + 40 < y):
            continue
        d = pt_seg(x, y, s['x1'], s['y1'], s['x2'], s['y2']) - s['w'] / 2 - VIA_R
        if s['net'] == 'GND':
            if d < 3.0:            # 同网走线不穿过孔
                return False
        elif d < req_gap('GND', s['net']) + 3.0:
            return False
    for v in R.vias:
        if abs(v['x'] - x) > 60 or abs(v['y'] - y) > 60:
            continue
        dd = math.hypot(v['x'] - x, v['y'] - y)
        if v['net'] == 'GND':
            if dd - VIA_HR - v['dh'] / 2 < 14.0:   # 孔-孔
                return False
        elif dd - VIA_R - v['dv'] / 2 < req_gap('GND', v['net']) + 3.0:
            return False
    for cx, cy in cands:
        if math.hypot(cx - x, cy - y) < 2 * VIA_HR + 14.0:
            return False
    return True


def _snap(v, step, c, half=True):
    """把候选坐标吸附到关于板中心 c 对称的等距网格上（间距 step，取半格相位）。"""
    n = round((v - c) / step)
    return c + n * step


def place(R):
    cx, cy = 1225.0, 585.0
    out = []

    def try_add(x, y, role):
        if _clear(R, [(a, b) for a, b, _ in out], x, y):
            out.append((x, y, role))
            return True
        return False

    # ---- 1) 板框周边一圈：距边 40mil，4mm 等距，关于中轴对称 ----
    for x in [cx + k * PITCH for k in range(-7, 8)]:
        for y in (40.0, 1130.0):
            if 40 < x < 2410:
                try_add(x, y, 'edge')
    for y in [cy + k * PITCH for k in range(-3, 4)]:
        for x in (40.0, 2410.0):
            if 40 < y < 1130:
                try_add(x, y, 'edge')

    # ---- 2) 板内 4mm 均匀网格（与周边环同相位，避免重复） ----
    xs = [78.75 + k * PITCH for k in range(0, 15)]   # 78.75 .. 2283.75
    ys = [112.5 + k * PITCH for k in range(0, 7)]    # 112.5 .. 1057.5
    for y in ys:
        for x in xs:
            try_add(x, y, 'grid')

    # ---- 3) 关键回流点就近加孔：换层差分过孔旁 & 屏蔽地/ESD 地附近 ----
    targets = [
        ((1835, 760), 75, 'ret:USB_DP'),      # USB_DP 两换层孔之间
        ((2100, 734), 90, 'ret:USB_DN'),      # USB_DN 换层孔旁
        ((1270, 770), 60, 'ret:U1'),          # U1 地脚回流
        ((1020, 600), 60, 'ret:ESD'),         # ESD 阵列地
    ]
    for (tx, ty), rmax, role in targets:
        if any(math.hypot(ox - tx, oy - ty) < 80 for ox, oy, r_ in out if r_ == role):
            continue
        best = None
        for k in range(0, 36):
            rad = 30 + k * 4
            if rad > rmax:
                break
            for ang in range(0, 360, 15):
                x = tx + rad * math.cos(math.radians(ang))
                y = ty + rad * math.sin(math.radians(ang))
                if _clear(R, [(a, b) for a, b, _ in out], x, y):
                    d = math.hypot(x - tx, y - ty)
                    if best is None or d < best[0]:
                        best = (d, x, y)
            if best:
                break
        if best:
            out.append((round(best[1], 2), round(best[2], 2), role))
    return out
