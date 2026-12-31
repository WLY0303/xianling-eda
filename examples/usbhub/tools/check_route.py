import json, math, sys

import os
HUB = os.environ.get('HUB_DIR') or (os.path.dirname(os.path.abspath(__file__)).replace('\\', '/') + '/')
import re as _re
_txt = open(HUB + 'pads_now_raw.txt', encoding='utf-8', errors='ignore').read()
raw = json.loads(_txt[_txt.index('{"ok"'):].split('\n')[0])
padsRaw = raw['value']['pads']
comps = raw['value']['comps']
rulesDoc = json.load(open(HUB + ('rules_hub.json' if os.path.exists(HUB + 'rules_hub.json') else 'rules.json')))
rules = {r['net']: r for r in rulesDoc['rules']}
import os
route = json.load(open(HUB + (os.environ.get('ROUTE') or 'route_out.json')))

cid2 = {}
for c in comps:
    cid2[c['id']] = c


class Pad:
    pass


pads = []
for rp in padsRaw:
    comp = None
    for c in comps:
        if str(rp['id']).startswith(c['id']):
            comp = c
            break
    p = Pad()
    p.net = rp['net'] or ''
    p.num = rp['num']
    p.des = comp['des'] if comp else '?'
    kind = rp['pad'][0]
    if kind == 'POLYGON':
        nums = [v for v in rp['pad'][1] if isinstance(v, (int, float))]
        xs, ys = nums[0::2], nums[1::2]
        p.x, p.y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        p.w, p.h = max(xs) - min(xs), max(ys) - min(ys)
        p.shape = 'rect'
    else:
        w, h = rp['pad'][1], rp['pad'][2]
        if comp and comp['rot'] in (90, 270):
            w, h = h, w
        p.x, p.y, p.w, p.h = rp['x'], rp['y'], w, h
        p.shape = 'rect' if kind == 'RECT' else 'stadium'
    p.layer = rp['layer']
    p.layers = [0, 1] if rp['layer'] == 12 else ([1] if rp['layer'] == 2 else [0])
    p.hole = rp['hole']
    pads.append(p)

segs = route['segs']
vias = route['vias']


def pad_dist(p, x, y):
    dx, dy = abs(x - p.x), abs(y - p.y)
    if p.shape == 'rect':
        return math.hypot(max(dx - p.w / 2, 0), max(dy - p.h / 2, 0))
    if p.w >= p.h:
        hl, rr = max(0, (p.w - p.h) / 2), p.h / 2
        return math.hypot(max(dx - hl, 0), dy) - rr
    hl, rr = max(0, (p.h - p.w) / 2), p.w / 2
    return math.hypot(dx, max(dy - hl, 0)) - rr


def pt_seg(px, py, x1, y1, x2, y2):
    vx, vy = x2 - x1, y2 - y1
    l2 = vx * vx + vy * vy
    if l2 == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0, min(1, ((px - x1) * vx + (py - y1) * vy) / l2))
    return math.hypot(px - (x1 + vx * t), py - (y1 + vy * t))


def seg_seg(a, b):
    # min distance between two segments (2D)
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


def req(netA, netB):
    if netA == netB:
        return None
    sa = rules[netA]['spacing_mil'] if netA in rules else 4.0
    sb = rules[netB]['spacing_mil'] if netB in rules else 4.0
    return max(sa, sb)


viol = []
min_gap = {}
pairs = []

# pad - pad
for i in range(len(pads)):
    for j in range(i + 1, len(pads)):
        a, b = pads[i], pads[j]
        if a.net == b.net and a.net != '':
            continue
        if not (set(a.layers) & set(b.layers)):
            continue
        if abs(a.x - b.x) > a.w / 2 + b.w / 2 + 30 or abs(a.y - b.y) > a.h / 2 + b.h / 2 + 30:
            continue
        # sample boundary of smaller pad
        best = 1e9
        for p, q in ((a, b), (b, a)):
            # sample p perimeter/grid
            nx = max(2, int(p.w / 1.0) + 1)
            ny = max(2, int(p.h / 1.0) + 1)
            for k in range(nx + 1):
                for m in range(ny + 1):
                    x = p.x - p.w / 2 + p.w * k / nx
                    y = p.y - p.h / 2 + p.h * m / ny
                    if pad_dist(p, x, y) > 0.3:
                        continue
                    d = pad_dist(q, x, y)
                    if d < best:
                        best = d
        r = req(a.net, b.net)
        if r is not None:
            key = 'pad-pad'
            if best < r - 0.15:
                viol.append((round(best, 2), r, key, f'{a.des}.{a.num}({a.net})', f'{b.des}.{b.num}({b.net})'))

# pad - seg
for a in pads:
    for s in segs:
        if a.net == s['net'] and a.net != '':
            continue
        if s['l'] not in a.layers:
            continue
        if (min(s['x1'], s['x2']) - a.w / 2 - 30 > a.x + a.w / 2 or max(s['x1'], s['x2']) + a.w / 2 + 30 < a.x - a.w / 2 or
                min(s['y1'], s['y2']) - a.h / 2 - 30 > a.y + a.h / 2 or max(s['y1'], s['y2']) + a.h / 2 + 30 < a.y - a.h / 2):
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
        r = req(a.net, s['net'])
        if r is not None and best < r - 0.15:
            viol.append((round(best, 2), r, 'pad-seg', f'{a.des}.{a.num}({a.net})', f"seg {s['net']} L{s['l']+1} ({s['x1']},{s['y1']})-({s['x2']},{s['y2']})"))

# seg - seg
for i in range(len(segs)):
    for j in range(i + 1, len(segs)):
        a, b = segs[i], segs[j]
        if a['net'] == b['net'] and a['net'] != '':
            continue
        if a['l'] != b['l']:
            continue
        if (max(a['x1'], a['x2']) + 40 < min(b['x1'], b['x2']) or max(b['x1'], b['x2']) + 40 < min(a['x1'], a['x2']) or
                max(a['y1'], a['y2']) + 40 < min(b['y1'], b['y2']) or max(b['y1'], b['y2']) + 40 < min(a['y1'], a['y2'])):
            continue
        d = seg_seg(a, b) - a['w'] / 2 - b['w'] / 2
        r = req(a['net'], b['net'])
        if r is not None:
            k = (a['net'], b['net']) if a['net'] < b['net'] else (b['net'], a['net'])
            if k not in min_gap or d < min_gap[k][0]:
                min_gap[k] = (round(d, 2), r, f"seg {a['net']} ({a['x1']},{a['y1']})-({a['x2']},{a['y2']}) L{a['l']+1} vs seg {b['net']} ({b['x1']},{b['y1']})-({b['x2']},{b['y2']}) L{b['l']+1}")
            if d < r - 0.15:
                viol.append((round(d, 2), r, 'seg-seg', f"{a['net']} L{a['l']+1} ({a['x1']},{a['y1']})-({a['x2']},{a['y2']})", f"{b['net']} L{b['l']+1} ({b['x1']},{b['y1']})-({b['x2']},{b['y2']})"))

# via - anything
for v in vias:
    vn, vr = v['net'], v['dv'] / 2
    for a in pads:
        if a.net == vn and a.net != '':
            continue
        if abs(a.x - v['x']) > a.w / 2 + vr + 30 or abs(a.y - v['y']) > a.h / 2 + vr + 30:
            continue
        d = pad_dist(a, v['x'], v['y']) - vr
        r = req(a.net, vn)
        if r is not None and d < r - 0.15:
            viol.append((round(d, 2), r, 'via-pad', f"via {vn} ({v['x']},{v['y']}) {v['dv']}", f'{a.des}.{a.num}({a.net})'))
    for s in segs:
        if s['net'] == vn and vn != '':
            continue
        if (min(s['x1'], s['x2']) - vr - 30 > v['x'] or max(s['x1'], s['x2']) + vr + 30 < v['x'] or
                min(s['y1'], s['y2']) - vr - 30 > v['y'] or max(s['y1'], s['y2']) + vr + 30 < v['y']):
            continue
        d = pt_seg(v['x'], v['y'], s['x1'], s['y1'], s['x2'], s['y2']) - vr - s['w'] / 2
        r = req(s['net'], vn)
        if r is not None and d < r - 0.15:
            viol.append((round(d, 2), r, 'via-seg', f"via {vn} ({v['x']},{v['y']}) {v['dv']}", f"seg {s['net']} L{s['l']+1} ({s['x1']},{s['y1']})-({s['x2']},{s['y2']})"))

# via - via (different net)
for i in range(len(vias)):
    for j in range(i + 1, len(vias)):
        a, b = vias[i], vias[j]
        if a['net'] == b['net']:
            continue
        d = math.hypot(a['x'] - b['x'], a['y'] - b['y']) - a['dv'] / 2 - b['dv'] / 2
        r = req(a['net'], b['net'])
        if r is not None and d < r - 0.15:
            viol.append((round(d, 2), r, 'via-via', f"via {a['net']} ({a['x']},{a['y']})", f"via {b['net']} ({b['x']},{b['y']})"))

print('violations:', len(viol))
for v in viol[:40]:
    print('  ', v)

# ---- connectivity ----
# nodes: pads(0..), segs, vias ; union same-net touching copper
nP, nS, nV = len(pads), len(segs), len(vias)
parent = list(range(nP + nS + nV))


def find(x):
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def union(a, b):
    ra, rb = find(a), find(b)
    if ra != rb:
        parent[ra] = rb


def NO(o):
    return o.net if isinstance(o, Pad) else o['net']


def touch_pad_pad(a, b):
    if a.net != b.net or a.net == '':
        return False
    if not (set(a.layers) & set(b.layers)):
        return False
    # gap <= 0.05
    for k in range(int(b.w) + 1):
        pass
    # quick: distance between pads via pads bbox sample
    best = 1e9
    nx, ny = max(2, int(b.w) + 1), max(2, int(b.h) + 1)
    for k in range(nx + 1):
        for m in range(ny + 1):
            x = b.x - b.w / 2 + b.w * k / nx
            y = b.y - b.h / 2 + b.h * m / ny
            if pad_dist(b, x, y) > 0.3:
                continue
            best = min(best, pad_dist(a, x, y))
    return best <= 0.05


# spatial simple O(n^2) ~ (124+128+51)^2 fine
allnodes = []
for p in pads:
    allnodes.append(('p', p))
for s in segs:
    allnodes.append(('s', s))
for v in vias:
    allnodes.append(('v', v))

for i in range(len(allnodes)):
    ti, a = allnodes[i]
    for j in range(i + 1, len(allnodes)):
        tj, b = allnodes[j]
        if ti == 'p' and tj == 'p':
            if NO(a) == NO(b) and NO(a) != '' and touch_pad_pad(a, b):
                union(i, j)
        elif ti == 'p' and tj == 's':
            if NO(a) == NO(b) and NO(a) != '' and b['l'] in a.layers:
                if pad_dist(a, b['x1'], b['y1']) <= b['w'] / 2 + 0.05 or pad_dist(a, b['x2'], b['y2']) <= b['w'] / 2 + 0.05:
                    union(i, j)
                else:
                    L = math.hypot(b['x2'] - b['x1'], b['y2'] - b['y1'])
                    n = max(1, int(L))
                    for k in range(n + 1):
                        t = k / n
                        if pad_dist(a, b['x1'] + (b['x2'] - b['x1']) * t, b['y1'] + (b['y2'] - b['y1']) * t) <= b['w'] / 2 + 0.05:
                            union(i, j)
                            break
        elif ti == 'p' and tj == 'v':
            if NO(a) == NO(b) and NO(a) != '':
                if pad_dist(a, b['x'], b['y']) <= b['dv'] / 2 + 0.05:
                    # via copper touches pad: via on top and pad top only -> ok (both top or TH)
                    union(i, j)
        elif ti == 's' and tj == 's':
            if NO(a) == NO(b) and NO(a) != '' and a['l'] == b['l']:
                if seg_seg(a, b) <= (a['w'] + b['w']) / 2 + 0.05:
                    # need actually overlapping endpoints; seg_seg 0 also when crossing (same net ok)
                    union(i, j)
        elif ti == 's' and tj == 'v':
            if NO(a) == NO(b) and NO(a) != '':
                if pt_seg(b['x'], b['y'], a['x1'], a['y1'], a['x2'], a['y2']) <= a['w'] / 2 + b['dv'] / 2 + 0.05:
                    union(i, j)

# report connectivity per net
from collections import defaultdict
comp_pads = defaultdict(lambda: defaultdict(list))
for i, (t, o) in enumerate(allnodes):
    if t == 'p':
        if NO(o) in rules:
            comp_pads[NO(o)][find(i)].append(f'{o.des}.{o.num}')
bad = []
for net in rules:
    comps_net = comp_pads[net]
    if len(comps_net) > 1:
        if net in ('GND', '+5V'):
            # each component must contain a via or a TH pad (connected to plane)
            for root, members in comps_net.items():
                has_plane = False
                for i, (t, o) in enumerate(allnodes):
                    if t == 'v' and o['net'] == net and find(i) == root:
                        has_plane = True
                        break
                    if t == 'p' and NO(o) == net and find(i) == root and o.layer == 12:
                        has_plane = True
                        break
                if not has_plane:
                    bad.append((net, members))
        else:
            bad.append((net, list(comps_net.values())))
print('connectivity issues:', bad)
print('total nets checked:', len(rules))

# ---- pair coupling stats ----
diffpairs = {}
for r in rulesDoc['rules']:
    if r.get('differential'):
        diffpairs.setdefault(r['differential']['pair'], {})[r['differential']['role']] = r['net']
print('--- diff pair coupling (gap between P and N copper along P) ---')
for pair, m in sorted(diffpairs.items()):
    pn, nn = m['p'], m['n']
    # gather N copper (segs + pads)
    gaps = []
    plen = 0
    for s in segs:
        if s['net'] != pn:
            continue
        L = math.hypot(s['x2'] - s['x1'], s['y2'] - s['y1'])
        plen += L
        n = max(1, int(L / 5))
        for k in range(n + 1):
            t = k / n
            x = s['x1'] + (s['x2'] - s['x1']) * t
            y = s['y1'] + (s['y2'] - s['y1']) * t
            best = 1e9
            for b in segs:
                if NO(b) != nn or b['l'] != s['l']:
                    continue
                if abs(b['x1'] - x) > 80 and abs(b['x2'] - x) > 80:
                    continue
                if abs(b['y1'] - y) > 80 and abs(b['y2'] - y) > 80:
                    continue
                d = pt_seg(x, y, b['x1'], b['y1'], b['x2'], b['y2']) - b['w'] / 2 - s['w'] / 2
                if d < best:
                    best = d
            if best < 1e8:
                gaps.append(best)
    if gaps:
        gaps.sort()
        med = gaps[len(gaps) // 2]
        hug = sum(1 for g in gaps if g <= 9.0) / len(gaps)
        print(f'  {pair:5s} P={pn:8s} len={plen:6.1f}mil  gap min={gaps[0]:.1f} med={med:.1f}  hugged(<=9mil)={hug*100:.0f}%')
    else:
        print(f'  {pair:5s} NO N-SEGMENTS FOUND')
