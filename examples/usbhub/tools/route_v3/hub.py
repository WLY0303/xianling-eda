# -*- coding: utf-8 -*-
"""线灵 USB 拓展坞 PCB 重布线：几何/规则/校验基础库（离线，mil 单位）"""
import json, math, os

# HUB = 示例目录（含 pads_now_raw.txt / rules.json / route_v3.json）
HUB = os.environ.get('HUB_DIR') or (os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')) + os.sep)
W, H = 2450.0, 1170.0
OUTLINE = [(50, 0), (2400, 0), (2450, 50), (2450, 1120), (2400, 1170), (50, 1170), (0, 1120), (0, 50)]
OUTLINE_SEGS = [(OUTLINE[i], OUTLINE[(i + 1) % len(OUTLINE)]) for i in range(len(OUTLINE))]

_txt = open(HUB + 'pads_now_raw.txt', encoding='utf-8', errors='ignore').read()
_raw = json.loads(_txt[_txt.index('{"ok"'):].split('\n')[0])
padsRaw = _raw['value']['pads']
comps = _raw['value']['comps']
_rulesDoc = json.load(open(HUB + 'rules.json', encoding='utf-8'))
RULES = {r['net']: r for r in _rulesDoc['rules']}
NETS = list(RULES.keys())


class Pad:
    def __init__(self, rp):
        comp = None
        for c in comps:
            if str(rp['id']).startswith(c['id']):
                comp = c
                break
        self.id = rp['id']
        self.net = rp['net'] or ''
        self.num = rp['num']
        self.des = comp['des'] if comp else '?'
        kind = rp['pad'][0]
        if kind == 'POLYGON':
            nums = [v for v in rp['pad'][1] if isinstance(v, (int, float))]
            xs, ys = nums[0::2], nums[1::2]
            self.x, self.y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
            self.w, self.h = max(xs) - min(xs), max(ys) - min(ys)
            self.shape = 'rect'
            self.poly = list(zip(xs, ys))
        else:
            w, h = rp['pad'][1], rp['pad'][2]
            if comp and comp['rot'] in (90, 270):
                w, h = h, w
            self.x, self.y, self.w, self.h = rp['x'], rp['y'], w, h
            self.shape = 'rect' if kind == 'RECT' else 'stadium'
            self.poly = None
        self.layer = rp['layer']
        self.layers = [0, 1] if rp['layer'] == 12 else ([1] if rp['layer'] == 2 else [0])
        self.hole = rp['hole']
        self.slot = bool(self.hole and self.hole[0] == 'SLOT')
        self.copper_r = None
        self.hole_rect = None
        self.hole_r = None
        if self.hole and self.hole[0] == 'ROUND':
            self.copper_r = self.hole[1]
            self.hole_r = self.hole[1] / 2.0
        elif self.hole and self.hole[0] == 'SLOT':
            self.hole_rect = (self.hole[1] / 2.0, self.hole[2] / 2.0)


pads = [Pad(rp) for rp in padsRaw]


def pad_dist(p, x, y):
    dx, dy = abs(x - p.x), abs(y - p.y)
    if p.shape == 'rect':
        return math.hypot(max(dx - p.w / 2, 0), max(dy - p.h / 2, 0))
    if p.w >= p.h:
        hl, rr = max(0, (p.w - p.h) / 2), p.h / 2
        return math.hypot(max(dx - hl, 0), dy) - rr
    hl, rr = max(0, (p.h - p.w) / 2), p.w / 2
    return math.hypot(dx, max(dy - hl, 0)) - rr


def hole_dist(p, x, y):
    if p.hole_rect:
        hx, hy = p.hole_rect
        return math.hypot(max(abs(x - p.x) - hx, 0.0), max(abs(y - p.y) - hy, 0.0))
    if p.hole_r is not None:
        return math.hypot(x - p.x, y - p.y) - p.hole_r
    return 1e9


def pt_seg(px, py, x1, y1, x2, y2):
    vx, vy = x2 - x1, y2 - y1
    l2 = vx * vx + vy * vy
    if l2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0, min(1, ((px - x1) * vx + (py - y1) * vy) / l2))
    return math.hypot(px - (x1 + vx * t), py - (y1 + vy * t))


def seg_seg(a, b):
    def inter(o, p, q, r):
        d1 = (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])
        d2 = (p[0] - o[0]) * (r[1] - o[1]) - (p[1] - o[1]) * (r[0] - o[0])
        d3 = (r[0] - q[0]) * (o[1] - q[1]) - (r[1] - q[1]) * (o[0] - q[0])
        d4 = (r[0] - q[0]) * (p[1] - q[1]) - (r[1] - q[1]) * (p[0] - q[0])
        return (d1 * d2 < 0) and (d3 * d4 < 0)
    A = ((a['x1'], a['y1']), (a['x2'], a['y2']))
    B = ((b['x1'], b['y1']), (b['x2'], b['y2']))
    if inter(A[0], A[1], B[0], B[1]):
        return 0.0
    return min(pt_seg(*A[0], *B[0], *B[1]), pt_seg(*A[1], *B[0], *B[1]),
               pt_seg(*B[0], *A[0], *A[1]), pt_seg(*B[1], *A[0], *A[1]))


def pt_outline_dist(x, y):
    return min(pt_seg(x, y, a[0], a[1], b[0], b[1]) for a, b in OUTLINE_SEGS)


def req_gap(na, nb):
    """两不同网络间最小间距（mil）"""
    if na == nb:
        return None
    g = 6.0
    for n in (na, nb):
        r = RULES.get(n)
        if r:
            g = max(g, r['spacing_mil'])
    return g


# ---------------- route container ----------------
class Route:
    def __init__(self):
        self.segs = []   # {net,l,x1,y1,x2,y2,w}
        self.vias = []   # {net,x,y,dh,dv,role}

    def add_seg(self, net, l, x1, y1, x2, y2, w, role=''):
        if math.hypot(x2 - x1, y2 - y1) < 1e-6:
            return
        self.segs.append(dict(net=net, l=l, x1=x1, y1=y1, x2=x2, y2=y2, w=w, role=role))

    def add_poly(self, net, l, pts, w, role=''):
        for i in range(len(pts) - 1):
            self.add_seg(net, l, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], w, role)
        return pts

    def add_via(self, net, x, y, dh, dv, role=''):
        self.vias.append(dict(net=net, x=x, y=y, dh=dh, dv=dv, role=role))


# ---------------- polyline helpers ----------------
def offset_polyline(pts, d):
    """向左偏移 d（左法线 = 行进方向逆时针 90°）；斜接 join。"""
    # 去重
    P = [tuple(p) for p in pts]
    Q = [P[0]]
    for p in P[1:]:
        if math.hypot(p[0] - Q[-1][0], p[1] - Q[-1][1]) > 1e-7:
            Q.append(p)
    P = Q
    segs = []
    for i in range(len(P) - 1):
        x1, y1 = P[i]; x2, y2 = P[i + 1]
        L = math.hypot(x2 - x1, y2 - y1)
        ux, uy = (x2 - x1) / L, (y2 - y1) / L
        nx, ny = -uy, ux
        segs.append((x1 + nx * d, y1 + ny * d, x2 + nx * d, y2 + ny * d, ux, uy))
    out = [(segs[0][0], segs[0][1])]
    for i in range(len(segs) - 1):
        a = segs[i]; b = segs[i + 1]
        # 相交
        x1, y1, x2, y2 = a[0], a[1], a[2], a[3]
        x3, y3, x4, y4 = b[0], b[1], b[2], b[3]
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(den) < 1e-9:
            out.append((x2, y2))
        else:
            t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
            out.append((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
    out.append((segs[-1][2], segs[-1][3]))
    return out


def chamfer(pts, c):
    """把折线拐角切成 45° 斜切（c 为斜切边长）；只处理直角拐角。"""
    P = [tuple(p) for p in pts]
    out = [P[0]]
    for i in range(1, len(P) - 1):
        a, b, cc = out[-1], P[i], P[i + 1]
        v1 = (b[0] - a[0], b[1] - a[1]); v2 = (cc[0] - b[0], cc[1] - b[1])
        l1 = math.hypot(*v1); l2 = math.hypot(*v2)
        u1 = (v1[0] / l1, v1[1] / l1); u2 = (v2[0] / l2, v2[1] / l2)
        cross = u1[0] * u2[1] - u1[1] * u2[0]
        dot = u1[0] * u2[0] + u1[1] * u2[1]
        if abs(cross) > 0.2 and abs(dot) < 0.1 and min(l1, l2) > c * 1.2:
            out.append((b[0] - u1[0] * c, b[1] - u1[1] * c))
            out.append((b[0] + u2[0] * c, b[1] + u2[1] * c))
        else:
            out.append(b)
    out.append(P[-1])
    return out


def path_len(pts):
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))


def net_len(route, net):
    return sum(math.hypot(s['x2'] - s['x1'], s['y2'] - s['y1']) for s in route.segs if s['net'] == net)


# ---------------- checker ----------------
def check(route, verbose=True, max_report=60, near_only=True):
    segs = route.segs; vias = route.vias
    viol = []
    # pad-pad 只预检一次：固定板子，跳过（已知 0）
    # pad - seg
    for a in pads:
        for s in segs:
            if a.net == s['net']:
                continue
            if s['l'] not in a.layers:
                continue
            if (min(s['x1'], s['x2']) - a.w / 2 - 40 > a.x + a.w / 2 or max(s['x1'], s['x2']) + a.w / 2 + 40 < a.x - a.w / 2 or
                    min(s['y1'], s['y2']) - a.h / 2 - 40 > a.y + a.h / 2 or max(s['y1'], s['y2']) + a.h / 2 + 40 < a.y - a.h / 2):
                continue
            L = math.hypot(s['x2'] - s['x1'], s['y2'] - s['y1'])
            n = max(1, int(L / 0.5))
            best = 1e9
            for k in range(n + 1):
                t = k / n
                x = s['x1'] + (s['x2'] - s['x1']) * t
                y = s['y1'] + (s['y2'] - s['y1']) * t
                d = pad_dist(a, x, y) - s['w'] / 2
                if d < best:
                    best = d
            r = req_gap(a.net, s['net'])
            if r is not None and best < r - 1e-6:
                viol.append((round(best, 2), r, 'pad-seg', f'{a.des}.{a.num}({a.net})', f"{s['net']} L{s['l']} ({s['x1']:.1f},{s['y1']:.1f})-({s['x2']:.1f},{s['y2']:.1f}) w{s['w']}"))
            if a.hole:
                bh = 1e9
                for k in range(n + 1):
                    t = k / n
                    x = s['x1'] + (s['x2'] - s['x1']) * t
                    y = s['y1'] + (s['y2'] - s['y1']) * t
                    d = hole_dist(a, x, y) - s['w'] / 2
                    if d < bh:
                        bh = d
                if bh < 6.9 - 1e-6:
                    viol.append((round(bh, 2), 6.9, 'hole-seg', f'{a.des}.{a.num}({a.net})', f"{s['net']} L{s['l']} ({s['x1']:.1f},{s['y1']:.1f})-({s['x2']:.1f},{s['y2']:.1f}) w{s['w']}"))
    # seg - seg
    for i in range(len(segs)):
        a = segs[i]
        for j in range(i + 1, len(segs)):
            b = segs[j]
            if a['net'] == b['net'] or a['l'] != b['l']:
                continue
            if (max(a['x1'], a['x2']) + 40 < min(b['x1'], b['x2']) or max(b['x1'], b['x2']) + 40 < min(a['x1'], a['x2']) or
                    max(a['y1'], a['y2']) + 40 < min(b['y1'], b['y2']) or max(b['y1'], b['y2']) + 40 < min(a['y1'], a['y2'])):
                continue
            d = seg_seg(a, b) - a['w'] / 2 - b['w'] / 2
            r = req_gap(a['net'], b['net'])
            if d < r - 1e-6:
                viol.append((round(d, 2), r, 'seg-seg', f"{a['net']} L{a['l']} ({a['x1']:.1f},{a['y1']:.1f})-({a['x2']:.1f},{a['y2']:.1f})", f"{b['net']} L{b['l']} ({b['x1']:.1f},{b['y1']:.1f})-({b['x2']:.1f},{b['y2']:.1f})"))
    # via - pad / seg / via / outline
    for v in vias:
        vn, vr = v['net'], v['dv'] / 2
        # outline
        do = pt_outline_dist(v['x'], v['y']) - vr
        if do < 12.0:
            viol.append((round(do, 2), 12.0, 'via-outline', f"via {vn} ({v['x']},{v['y']})", ''))
        for a in pads:
            if a.net == vn:
                continue
            if abs(a.x - v['x']) > a.w / 2 + vr + 40 or abs(a.y - v['y']) > a.h / 2 + vr + 40:
                continue
            d = pad_dist(a, v['x'], v['y']) - vr
            r = req_gap(a.net, vn)
            if d < r - 1e-6:
                viol.append((round(d, 2), r, 'via-pad', f"via {vn} ({v['x']},{v['y']}) {v['dv']}", f'{a.des}.{a.num}({a.net})'))
            if a.hole:
                hd = hole_dist(a, v['x'], v['y']) - v['dh'] / 2.0
                if hd < 11.8 - 1e-6:
                    viol.append((round(hd, 2), 11.8, 'hole-via', f"via {vn} ({v['x']},{v['y']})", f'{a.des}.{a.num}({a.net})'))
        for s in segs:
            if s['net'] == vn:
                continue
            if (min(s['x1'], s['x2']) - vr - 40 > v['x'] or max(s['x1'], s['x2']) + vr + 40 < v['x'] or
                    min(s['y1'], s['y2']) - vr - 40 > v['y'] or max(s['y1'], s['y2']) + vr + 40 < v['y']):
                continue
            d = pt_seg(v['x'], v['y'], s['x1'], s['y1'], s['x2'], s['y2']) - vr - s['w'] / 2
            r = req_gap(s['net'], vn)
            if d < r - 1e-6:
                viol.append((round(d, 2), r, 'via-seg', f"via {vn} ({v['x']},{v['y']}) {v['dv']}", f"{s['net']} L{s['l']} ({s['x1']:.1f},{s['y1']:.1f})-({s['x2']:.1f},{s['y2']:.1f})"))
    for i in range(len(vias)):
        a = vias[i]
        for j in range(i + 1, len(vias)):
            b = vias[j]
            if a['net'] == b['net']:
                continue
            if abs(a['x'] - b['x']) > 60 or abs(a['y'] - b['y']) > 60:
                continue
            d = math.hypot(a['x'] - b['x'], a['y'] - b['y']) - a['dv'] / 2 - b['dv'] / 2
            r = req_gap(a['net'], b['net'])
            if d < r - 1e-6:
                viol.append((round(d, 2), r, 'via-via', f"via {a['net']} ({a['x']},{a['y']})", f"via {b['net']} ({b['x']},{b['y']})"))
    # seg - outline
    for s in segs:
        d = min(seg_seg(dict(x1=s['x1'], y1=s['y1'], x2=s['x2'], y2=s['y2']),
                         dict(x1=a[0], y1=a[1], x2=b[0], y2=b[1])) for a, b in OUTLINE_SEGS) - s['w'] / 2
        if d < 11.8:
            viol.append((round(d, 2), 11.8, 'seg-outline', f"{s['net']} ({s['x1']:.1f},{s['y1']:.1f})-({s['x2']:.1f},{s['y2']:.1f})", ''))
    # seg - hole/other-net TH pad copper ring 已由 pad 处理；槽孔额外区域
    if verbose:
        print('violations:', len(viol))
        for v in viol[:max_report]:
            print('  ', v)
    return viol


def connectivity(route):
    """并查集：同网络 pad/seg/via 接触即连通；返回每网络连通块。"""
    segs, vias = route.segs, route.vias
    nodes = [('p', p) for p in pads] + [('s', s) for s in segs] + [('v', v) for v in vias]
    parent = list(range(len(nodes)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    def netof(o):
        return o.net if isinstance(o, Pad) else o['net']

    for i in range(len(nodes)):
        ti, a = nodes[i]
        for j in range(i + 1, len(nodes)):
            tj, b = nodes[j]
            if netof(a) != netof(b) or netof(a) == '':
                continue
            if ti == 'p' and tj == 'p':
                if not (set(a.layers) & set(b.layers)):
                    continue
                ok = False
                for k in range(max(2, int(b.w)) + 1):
                    for m in range(max(2, int(b.h)) + 1):
                        x = b.x - b.w / 2 + b.w * k / max(2, int(b.w))
                        y = b.y - b.h / 2 + b.h * m / max(2, int(b.h))
                        if pad_dist(b, x, y) <= 0.3 and pad_dist(a, x, y) <= 0.05:
                            ok = True; break
                    if ok: break
                if ok: union(i, j)
            elif ti == 'p' and tj == 's':
                if b['l'] not in a.layers: continue
                L = math.hypot(b['x2'] - b['x1'], b['y2'] - b['y1'])
                n = max(1, int(L))
                if pad_dist(a, b['x1'], b['y1']) <= b['w'] / 2 + 0.05 or pad_dist(a, b['x2'], b['y2']) <= b['w'] / 2 + 0.05:
                    union(i, j)
                else:
                    for k in range(n + 1):
                        t = k / n
                        if pad_dist(a, b['x1'] + (b['x2'] - b['x1']) * t, b['y1'] + (b['y2'] - b['y1']) * t) <= b['w'] / 2 + 0.05:
                            union(i, j); break
            elif ti == 'p' and tj == 'v':
                if pad_dist(a, b['x'], b['y']) <= b['dv'] / 2 + 0.05:
                    union(i, j)
            elif ti == 's' and tj == 's':
                if a['l'] != b['l']: continue
                if seg_seg(a, b) <= (a['w'] + b['w']) / 2 + 0.05:
                    union(i, j)
            elif ti == 's' and tj == 'v':
                if pt_seg(b['x'], b['y'], a['x1'], a['y1'], a['x2'], a['y2']) <= a['w'] / 2 + b['dv'] / 2 + 0.05:
                    union(i, j)
    from collections import defaultdict
    comp = defaultdict(lambda: defaultdict(list))
    has_plane = defaultdict(set)
    for i, (t, o) in enumerate(nodes):
        n = netof(o)
        if n not in RULES:
            continue
        if t == 'p':
            comp[n][find(i)].append(f'{o.des}.{o.num}')
            if o.layer == 12:
                has_plane[n].add(find(i))
        elif t == 'v':
            has_plane[n].add(find(i))
    bad = []
    for n in RULES:
        blocks = comp[n]
        if len(blocks) > 1:
            if n in ('GND', '+5V'):
                for root, members in blocks.items():
                    if root not in has_plane[n]:
                        bad.append((n, members))
            else:
                bad.append((n, list(blocks.values())))
    return bad
