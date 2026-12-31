// 线灵 W2 验收：四层 USB 拓展坞 —— 规则驱动布线器（双外层走线 + 内层 GND/+5V 平面）
// 输入: pads_now_raw.txt（EDA 导出的焊盘真实几何）、rules_hub.json（xianling rule 输出）
// 输出: route_out.json
const fs = require('fs');
const HUB = process.env.HUB_DIR || (__dirname.replace(/\\/g, '/') + '/');
const G = 2.5, W = 2450, H = 1170;
const IX = Math.round(W / G) + 1, IY = Math.round(H / G) + 1, N = IX * IY;
const EDGE = 10;

const raw = fs.readFileSync(HUB + 'pads_now_raw.txt', 'utf8');
const padsRaw = JSON.parse(raw.slice(raw.indexOf('{'))).value.pads;
const comps = JSON.parse(raw.slice(raw.indexOf('{'))).value.comps;
const RULES_FILE = fs.existsSync(HUB + 'rules_hub.json') ? 'rules_hub.json' : 'rules.json';
const rulesDoc = JSON.parse(fs.readFileSync(HUB + RULES_FILE, 'utf8'));
const rules = {};
for (const r of rulesDoc.rules) rules[r.net] = r;

// ---------- nets ----------
const netNames = Object.keys(rules);
const dummy = { name: '', w: 0, s: 5, clr: 5 };
for (const n of netNames) {
  const r = rules[n];
  rules[n].clr = Math.max(r.spacing_mil, 6.0);
  rules[n].w = r.width_mil; rules[n].wN = r.width_mil;
  rules[n].cls = r.class;
  rules[n].hole = r.via.drill_mil;
  rules[n].dia = r.via.diameter_mil;
}
function ruleOf(name) { return rules[name] || dummy; }

// ---------- pads ----------
function normPad(p, i, compRot) {
  let kind = p.pad[0], w, h, shape;
  const swap = (compRot === 90 || compRot === 270);
  if (kind === 'POLYGON') {
    const nums = [];
    for (const v of p.pad[1]) if (typeof v === 'number') nums.push(v);
    let x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    for (let k = 0; k + 1 < nums.length; k += 2) {
      x0 = Math.min(x0, nums[k]); x1 = Math.max(x1, nums[k]);
      y0 = Math.min(y0, nums[k + 1]); y1 = Math.max(y1, nums[k + 1]);
    }
    w = x1 - x0; h = y1 - y0; shape = 'rect';
    var cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
  } else {
    w = p.pad[1]; h = p.pad[2]; shape = kind === 'RECT' ? 'rect' : 'stadium';
    if (swap) { const t = w; w = h; h = t; }
    cx = p.x; cy = p.y;
  }
  const layers = p.layer === 12 ? [0, 1] : (p.layer === 2 ? [1] : [0]);
  let hole = null;
  if (p.hole) {
    if (p.hole[0] === 'ROUND') hole = { type: 'ROUND', r: p.hole[1] / 2 };
    else hole = { type: 'SLOT', a: p.hole[1], b: p.hole[2], r: Math.max(p.hole[1], p.hole[2]) / 2 };
  }
  return { i, net: p.net || '', layer: p.layer, layers, shape, x: cx, y: cy, w, h, hole, num: p.num, raw: p };
}
// assign component designator (pad id = component primitive id + suffix)
const pads = padsRaw.map((rp, i) => {
  let des = '?', rot = 0;
  for (const c of comps) if (String(rp.id).startsWith(c.id)) { des = c.des; rot = c.rot; break; }
  const np = normPad(rp, i, rot);
  np.des = des; return np;
});
function padDist(pad, px, py) {
  const dx = Math.abs(px - pad.x), dy = Math.abs(py - pad.y);
  if (pad.shape === 'rect') {
    const ex = Math.max(dx - pad.w / 2, 0), ey = Math.max(dy - pad.h / 2, 0);
    return Math.hypot(ex, ey);
  }
  if (pad.w >= pad.h) {
    const hl = Math.max(0, (pad.w - pad.h) / 2), rr = pad.h / 2;
    return Math.hypot(Math.max(dx - hl, 0), dy) - rr;
  }
  const hl = Math.max(0, (pad.h - pad.w) / 2), rr = pad.w / 2;
  return Math.hypot(dx, Math.max(dy - hl, 0)) - rr;
}

// ---------- allow grids ----------
const allow = {};
for (const n of netNames) allow[n] = [new Uint8Array(N).fill(1), new Uint8Array(N).fill(1)];

function blockCircle(grid, cx, cy, r) {
  const r2 = r * r;
  const gx1 = Math.max(0, Math.floor((cx - r) / G)), gx2 = Math.min(IX - 1, Math.ceil((cx + r) / G));
  const gy1 = Math.max(0, Math.floor((cy - r) / G)), gy2 = Math.min(IY - 1, Math.ceil((cy + r) / G));
  for (let gy = gy1; gy <= gy2; gy++) for (let gx = gx1; gx <= gx2; gx++) {
    const dx = gx * G - cx, dy = gy * G - cy;
    if (dx * dx + dy * dy < r2) grid[gy * IX + gx] = 0;
  }
}
function blockSeg(grid, x1, y1, x2, y2, r) {
  const r2 = r * r;
  const ax = Math.min(x1, x2) - r, bx = Math.max(x1, x2) + r, ay = Math.min(y1, y2) - r, by = Math.max(y1, y2) + r;
  const gx1 = Math.max(0, Math.floor(ax / G)), gx2 = Math.min(IX - 1, Math.ceil(bx / G));
  const gy1 = Math.max(0, Math.floor(ay / G)), gy2 = Math.min(IY - 1, Math.ceil(by / G));
  const vx = x2 - x1, vy = y2 - y1, len2 = vx * vx + vy * vy || 1;
  for (let gy = gy1; gy <= gy2; gy++) for (let gx = gx1; gx <= gx2; gx++) {
    const px = gx * G, py = gy * G;
    let t = ((px - x1) * vx + (py - y1) * vy) / len2;
    t = Math.max(0, Math.min(1, t));
    const dx = px - (x1 + vx * t), dy = py - (y1 + vy * t);
    if (dx * dx + dy * dy < r2) grid[gy * IX + gx] = 0;
  }
}
function blockPad(grid, pad, r) {
  const gx1 = Math.max(0, Math.floor((pad.x - pad.w / 2 - r) / G)), gx2 = Math.min(IX - 1, Math.ceil((pad.x + pad.w / 2 + r) / G));
  const gy1 = Math.max(0, Math.floor((pad.y - pad.h / 2 - r) / G)), gy2 = Math.min(IY - 1, Math.ceil((pad.y + pad.h / 2 + r) / G));
  for (let gy = gy1; gy <= gy2; gy++) for (let gx = gx1; gx <= gx2; gx++) {
    if (padDist(pad, gx * G, gy * G) < r) grid[gy * IX + gx] = 0;
  }
}

// board edge + pads as obstacles for every routed net
for (const n of netNames) {
  const ni = rules[n];
  const m = EDGE + ni.w / 2;
  for (let l = 0; l < 2; l++) {
    const g = allow[n][l];
    for (let gy = 0; gy < IY; gy++) {
      const y = gy * G;
      for (let gx = 0; gx < IX; gx++) {
        const x = gx * G;
        if (x < m || x > W - m || y < m || y > H - m) g[gy * IX + gx] = 0;
      }
    }
  }
  for (const p of pads) {
    if (p.net === n) continue;
    let r = Math.max(ni.clr, ruleOf(p.net).clr) + ni.w / 2;
    // 槽孔焊盘的 EDA Slot Region 比焊盘外形大约 14mil 且要求 11.8mil 间距：额外扩 20mil 近似
    if (p.hole && p.hole.type === 'SLOT') r += 20;
    for (const l of p.layers) blockPad(allow[n][l], p, r);
  }
}

// VBUS_IN 顶层禁入 USB1 右后方区域（EDA 槽区规则）：强制 A4B9 左出/换层
{
  const g = allow['VBUS_IN'][0];
  const gx1 = Math.ceil(2231 / G), gx2 = IX - 1;
  const gy1 = Math.ceil(520 / G), gy2 = Math.floor(870 / G);
  for (let gy = gy1; gy <= gy2; gy++) for (let gx = gx1; gx <= gx2; gx++) g[gy * IX + gx] = 0;
  // 同时不允许 VBUS_IN 在 USB1 焊盘左侧逃生走廊（x>=2142, y 662..820）纵向穿行，避免封死差分/CC 逃生
  const bx1 = Math.ceil(2142 / G), bx2 = Math.ceil(2231 / G) - 1;
  const by1 = Math.ceil(662 / G), by2 = Math.floor(820 / G);
  for (let gy = by1; gy <= by2; gy++) for (let gx = bx1; gx <= bx2; gx++) g[gy * IX + gx] = 0;
}

// ---------- geometry store ----------
const geo = {}; for (const n of netNames) geo[n] = { segs: [], vias: [] };
const allVias = [];

function commitSegObstacles(name, l, x1, y1, x2, y2, w) {
  for (const n of netNames) {
    if (n === name) continue;
    const r = w / 2 + Math.max(rules[name].clr, rules[n].clr) + rules[n].w / 2 + 0.5; // +0.5 安全裕量
    blockSeg(allow[n][l], x1, y1, x2, y2, r);
  }
}
function commitViaObstacles(name, x, y, dv) {
  for (const n of netNames) {
    if (n === name) continue;
    const r = dv / 2 + Math.max(rules[name].clr, rules[n].clr) + rules[n].w / 2 + 0.5;
    blockCircle(allow[n][0], x, y, r);
    blockCircle(allow[n][1], x, y, r);
  }
}
function addTrace(name, l, x1, y1, x2, y2, w, noBlock) {
  if (Math.hypot(x2 - x1, y2 - y1) < 0.3) return;
  geo[name].segs.push({ l, x1, y1, x2, y2, w });
  if (!noBlock) commitSegObstacles(name, l, x1, y1, x2, y2, w);
}
function addVia(name, x, y, dv, dh) {
  for (const v of geo[name].vias) if (Math.hypot(v.x - x, v.y - y) < 3) return false;
  const v = { x, y, dv, dh };
  geo[name].vias.push(v); allVias.push(v);
  commitViaObstacles(name, x, y, dv);
  return true;
}

// ---------- stub / via feasibility ----------
function segAllowed(name, l, x1, y1, x2, y2) {
  const len = Math.hypot(x2 - x1, y2 - y1);
  const steps = Math.max(2, Math.ceil(len / (G * 0.5)));
  const g = allow[name][l];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps, x = x1 + (x2 - x1) * t, y = y1 + (y2 - y1) * t;
    const gx = Math.round(x / G), gy = Math.round(y / G);
    if (gx < 1 || gx >= IX - 1 || gy < 1 || gy >= IY - 1) return false;
    if (!g[gy * IX + gx]) return false;
  }
  return true;
}
function checkVia(name, ix, iy, dv, dh) {
  const ni = rules[name];
  const x = ix * G, y = iy * G;
  if (x < EDGE + dv / 2 || x > W - EDGE - dv / 2 || y < EDGE + dv / 2 || y > H - EDGE - dv / 2) return false;
  const rc = Math.max(0, Math.ceil((dv - ni.w) / 2 / G));
  for (const l of [0, 1]) {
    const g = allow[name][l];
    for (let dy = -rc; dy <= rc; dy++) for (let dx = -rc; dx <= rc; dx++) {
      const gx = ix + dx, gy = iy + dy;
      if (gx < 0 || gx >= IX || gy < 0 || gy >= IY) return false;
      if (!g[gy * IX + gx]) return false;
    }
  }
  for (const p of pads) {
    if (Math.abs(p.x - x) > p.w / 2 + dv / 2 + 30 || Math.abs(p.y - y) > p.h / 2 + dv / 2 + 30) continue;
    if (padDist(p, x, y) < dv / 2 + 2.0) return false;
    if (p.hole) {
      if (Math.hypot(x - p.x, y - p.y) < p.hole.r + dv / 2 + 6) return false;
    }
  }
  for (const v of allVias) {
    if (Math.abs(v.x - x) > 60 || Math.abs(v.y - y) > 60) continue;
    if (Math.hypot(v.x - x, v.y - y) < (dv + v.dv) / 2 + 5) return false;
  }
  return true;
}

// ---------- fanout vias for GND / +5V SMD pads ----------
const fanouts = [];
function fanoutPad(pad) {
  const name = pad.net, ni = rules[name];
  const dv = ni.dia, dh = ni.hole;
  const cx = Math.round(pad.x / G), cy = Math.round(pad.y / G);
  let best = null;
  for (let dy = -28; dy <= 28; dy++) for (let dx = -28; dx <= 28; dx++) {
    const ix = cx + dx, iy = cy + dy, x = ix * G, y = iy * G;
    const d = Math.hypot(x - pad.x, y - pad.y);
    if (d > 72) continue;
    if (d < dv / 2 - 2) continue;
    if (padDist(pad, x, y) < dv / 2 + 1.5) continue;
    const score = d + ((dx !== 0 && dy !== 0) ? 4 : 0) + (dx !== 0 && dy !== 0 ? 0 : 0);
    if (best && score >= best.score) continue;
    if (!segAllowed(name, 0, pad.x, pad.y, x, y)) continue;
    if (!checkVia(name, ix, iy, dv, dh)) continue;
    best = { score, ix, iy, x, y, d };
  }
  if (!best) { return { ok: false, des: pad.des, pin: pad.num, net: name }; }
  addTrace(name, 0, pad.x, pad.y, best.x, best.y, ni.w, false);
  addVia(name, best.x, best.y, dv, dh);
  fanouts.push({ des: pad.des, pin: pad.num, net: name, x: best.x, y: best.y, dv, dh, stubw: ni.w });
  return { ok: true, des: pad.des, pin: pad.num, net: name, x: best.x, y: best.y };
}

// ---------- A* ----------
class Heap {
  constructor() { this.id = []; this.f = []; }
  get size() { return this.id.length; }
  push(id, f) {
    const a = this.id, b = this.f; a.push(id); b.push(f);
    let i = a.length - 1;
    while (i > 0) {
      const p = (i - 1) >> 1;
      if (b[p] <= b[i]) break;
      [a[p], a[i]] = [a[i], a[p]]; [b[p], b[i]] = [b[i], b[p]]; i = p;
    }
  }
  pop() {
    const a = this.id, b = this.f;
    const top = { id: a[0], f: b[0] };
    const lid = a.pop(), lf = b.pop();
    if (a.length) {
      a[0] = lid; b[0] = lf; let i = 0;
      for (;;) {
        let l = 2 * i + 1, r = l + 1, s = i;
        if (l < a.length && b[l] < b[s]) s = l;
        if (r < a.length && b[r] < b[s]) s = r;
        if (s === i) break;
        [a[s], a[i]] = [a[i], a[s]]; [b[s], b[i]] = [b[i], b[s]]; i = s;
      }
    }
    return top;
  }
}

const A_PAIR = parseFloat(process.env.A_PAIR || '0.22'), D_CAP = parseInt(process.env.D_CAP || '26'), TURN = parseFloat(process.env.TURN || '1.1');
const SDIRS = [[1, 0], [-1, 0], [0, 1], [0, -1]];

function astar(name, srcPad, tm, bb, partnerDist) {
  const ni = rules[name];
  const NS = 8 * N; // layer(2) x dir(4) x cell
  const g = new Float32Array(NS).fill(Infinity);
  const par = new Int32Array(NS).fill(-1);
  const closed = new Uint8Array(NS);
  const viaCache = new Map();
  const heap = new Heap();
  const sgx = Math.round(srcPad.x / G), sgy = Math.round(srcPad.y / G);
  const h = (gx, gy) => (gx < bb.x1 ? bb.x1 - gx : gx > bb.x2 ? gx - bb.x2 : 0) + (gy < bb.y1 ? bb.y1 - gy : gy > bb.y2 ? gy - bb.y2 : 0);
  const hs = h(sgx, sgy);
  for (const l of srcPad.layers) for (let d = 0; d < 4; d++) {
    const idx = (l * 4 + d) * N + sgy * IX + sgx;
    g[idx] = 0; par[idx] = -2; heap.push(idx, hs);
  }
  let goal = -1, exp = 0;
  while (heap.size) {
    const cur = heap.pop(); const idx = cur.id;
    if (closed[idx]) continue;
    closed[idx] = 1;
    const c = idx % N; const ls = (idx - c) / N;
    if (tm[(ls >= 4 ? N : 0) + c]) { goal = idx; break; }
    exp++;
    const l = ls >= 4 ? 1 : 0, d = ls - l * 4;
    const gy = Math.floor(c / IX), gx = c - gy * IX;
    const cg = g[idx];
    const gL = allow[name][l];
    for (let nd = 0; nd < 4; nd++) {
      if ((nd ^ 1) === d && nd !== d) continue; // no U-turn
      const nx = gx + SDIRS[nd][0], ny = gy + SDIRS[nd][1];
      if (nx < 1 || nx >= IX - 1 || ny < 1 || ny >= IY - 1) continue;
      const flat = ny * IX + nx;
      if (!gL[flat]) continue;
      const nidx = (l * 4 + nd) * N + flat;
      if (closed[nidx]) continue;
      let step = l === 0 ? (nd < 2 ? 1.0 : 1.35) : (nd < 2 ? 1.35 : 1.0);
      if (nd !== d) step += TURN;
      if (partnerDist) { const dd = partnerDist[l][flat]; step += A_PAIR * (dd < D_CAP ? dd : D_CAP); }
      const ng = cg + step;
      if (ng < g[nidx]) { g[nidx] = ng; par[nidx] = idx; heap.push(nidx, ng + h(nx, ny)); }
    }
    // via: keep direction state
    const nl = 1 - l, vidx = (nl * 4 + d) * N + c;
    if (!closed[vidx]) {
      let ok = viaCache.get(c);
      if (ok === undefined) { ok = checkVia(name, gx, gy, ni.dia, ni.hole); viaCache.set(c, ok); }
      if (ok) {
        const ng = cg + 30;
        if (ng < g[vidx]) { g[vidx] = ng; par[vidx] = idx; heap.push(vidx, ng + h(gx, gy)); }
      }
    }
  }
  if (goal < 0) return null;
  const seq = [];
  for (let x = goal; x !== -2; x = par[x]) seq.push(x);
  seq.reverse();
  // runs by layer
  const runs = []; const vias = [];
  let curRun = null, prevCell = -1;
  for (const node of seq) {
    const c = node % N; const ls = (node - c) / N;
    const l = ls >= 4 ? 1 : 0;
    const gy = Math.floor(c / IX), gx = c - gy * IX;
    if (!curRun || curRun.l !== l) {
      if (curRun) vias.push({ x: gx * G, y: gy * G });
      curRun = { l, pts: [] }; runs.push(curRun);
    }
    curRun.pts.push([gx * G, gy * G]);
    prevCell = c;
  }
  return { runs, vias, exp };
}

// ---------- multi-pad routing ----------
function buildTarget(name, routedPads) {
  const tm = new Uint8Array(2 * N);
  let x1 = IX, y1 = IY, x2 = -1, y2 = -1;
  const mark = (gx, gy, l) => {
    if (gx < 0 || gx >= IX || gy < 0 || gy >= IY) return;
    tm[l * N + gy * IX + gx] = 1;
    if (gx < x1) x1 = gx; if (gx > x2) x2 = gx; if (gy < y1) y1 = gy; if (gy > y2) y2 = gy;
  };
  for (const p of routedPads) {
    const gx1 = Math.max(0, Math.floor((p.x - p.w / 2) / G)), gx2 = Math.min(IX - 1, Math.ceil((p.x + p.w / 2) / G));
    const gy1 = Math.max(0, Math.floor((p.y - p.h / 2) / G)), gy2 = Math.min(IY - 1, Math.ceil((p.y + p.h / 2) / G));
    for (let gy = gy1; gy <= gy2; gy++) for (let gx = gx1; gx <= gx2; gx++) {
      if (padDist(p, gx * G, gy * G) <= 0.01) for (const l of p.layers) mark(gx, gy, l);
    }
  }
  for (const s of geo[name].segs) {
    const len = Math.hypot(s.x2 - s.x1, s.y2 - s.y1);
    const steps = Math.max(1, Math.ceil(len / (G * 0.5)));
    for (let i = 0; i <= steps; i++) {
      const t = i / steps; mark(Math.round((s.x1 + (s.x2 - s.x1) * t) / G), Math.round((s.y1 + (s.y2 - s.y1) * t) / G), s.l);
    }
  }
  for (const v of geo[name].vias) { mark(Math.round(v.x / G), Math.round(v.y / G), 0); mark(Math.round(v.x / G), Math.round(v.y / G), 1); }
  return { tm, bb: { x1, y1, x2, y2 } };
}
function compress(pts) {
  const out = [pts[0]];
  for (let i = 1; i < pts.length - 1; i++) {
    const a = out[out.length - 1], b = pts[i], c = pts[i + 1];
    const cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0]);
    if (Math.abs(cross) > 1e-6) out.push(b);
  }
  out.push(pts[pts.length - 1]);
  return out;
}

const failures = [];
function routeNet(name, orderKeys) {
  const myPads = pads.filter(p => p.net === name);
  const keyOf = p => p.des + '.' + p.num;
  let pending = myPads.slice();
  // first pad = orderKeys[0]
  const firstKey = orderKeys[0];
  let idx0 = pending.findIndex(p => keyOf(p) === firstKey);
  if (idx0 < 0) { failures.push({ net: name, err: 'no pad ' + firstKey }); return false; }
  const routed = [pending.splice(idx0, 1)[0]];
  const partnerDist = partnerMap[name] ? getPartnerDist(partnerMap[name]) : null;
  let okAll = true;
  while (pending.length) {
    // choose nearest pending pad to any routed pad
    let bi = 0, bd = 1e18;
    for (let i = 0; i < pending.length; i++) {
      let dmin = 1e18;
      for (const r of routed) dmin = Math.min(dmin, Math.hypot(pending[i].x - r.x, pending[i].y - r.y));
      if (dmin < bd) { bd = dmin; bi = i; }
    }
    const p = pending[bi];
    const { tm, bb } = buildTarget(name, routed);
    const res = astar(name, p, tm, bb, partnerDist);
    if (!res) {
      if (process.env.DBG === name) {
        const dbgPad = pads.find(pp => pp.des + '.' + pp.num === keyOf(p));
        const dx0 = Math.floor((dbgPad.x - 70) / G), dx1 = Math.floor((dbgPad.x + 70) / G);
        const dy0 = Math.floor((dbgPad.y - 70) / G), dy1 = Math.floor((dbgPad.y + 70) / G);
        for (let l = 0; l < 2; l++) {
          const lines = [];
          for (let gy = dy0; gy <= dy1; gy++) {
            let row = String(gy * G).padStart(6) + ' ';
            for (let gx = dx0; gx <= dx1; gx++) {
              if (gx < 0 || gx >= IX || gy < 0 || gy >= IY) { row += ' '; continue; }
              const c = gy * IX + gx;
              row += allow[name][l][c] ? (tm[l * N + c] ? 'T' : '.') : '#';
            }
            lines.push(row);
          }
          console.log('LAYER ' + l + '\n' + lines.join('\n'));
        }
        const pc = pads.find(pp => pp.des + '.' + pp.num === keyOf(p));
        console.log('pad', keyOf(p), pc.x, pc.y, pc.w, pc.h, pc.layers);
      }
      failures.push({ net: name, pad: keyOf(p), err: 'no path' });
      pending.splice(bi, 1); okAll = false; continue;
    }
    for (const run of res.runs) {
      const cp = compress(run.pts);
      for (let i = 0; i + 1 < cp.length; i++) {
        addTrace(name, run.l, cp[i][0], cp[i][1], cp[i + 1][0], cp[i + 1][1], rules[name].w);
      }
    }
    for (const v of res.vias) addVia(name, v.x, v.y, rules[name].dia, rules[name].hole);
    pending.splice(bi, 1); routed.push(p);
  }
  return okAll;
}

// ---------- partner distance map ----------
const partnerMap = {};
for (const r of rulesDoc.rules) {
  if (r.class === 'diff' && r.differential && r.differential.role === 'n') {
    partnerMap[r.net] = r.differential.peer;
  }
}
const distCache = {};
function getPartnerDist(partner) {
  if (distCache[partner]) return distCache[partner];
  const out = [];
  for (let lay = 0; lay < 2; lay++) {
    const D = new Uint8Array(N).fill(255);
    const q = new Int32Array(N); let qh = 0, qt = 0;
    const push = (gx, gy) => {
      if (gx < 0 || gx >= IX || gy < 0 || gy >= IY) return;
      const i = gy * IX + gx; if (D[i] === 0) return; D[i] = 0; q[qt++] = i;
    };
    for (const s of geo[partner].segs) {
      if (s.l !== lay) continue;
      const len = Math.hypot(s.x2 - s.x1, s.y2 - s.y1);
      const steps = Math.max(1, Math.ceil(len / (G * 0.5)));
      for (let i = 0; i <= steps; i++) {
        const t = i / steps; push(Math.round((s.x1 + (s.x2 - s.x1) * t) / G), Math.round((s.y1 + (s.y2 - s.y1) * t) / G));
      }
    }
    for (const v of geo[partner].vias) push(Math.round(v.x / G), Math.round(v.y / G));
    for (const p of pads.filter(p => p.net === partner)) {
      if (!p.layers.includes(lay)) continue;
      const gx1 = Math.max(0, Math.floor((p.x - p.w / 2) / G)), gx2 = Math.min(IX - 1, Math.ceil((p.x + p.w / 2) / G));
      const gy1 = Math.max(0, Math.floor((p.y - p.h / 2) / G)), gy2 = Math.min(IY - 1, Math.ceil((p.y + p.h / 2) / G));
      for (let gy = gy1; gy <= gy2; gy++) for (let gx = gx1; gx <= gx2; gx++) if (padDist(p, gx * G, gy * G) <= 0.01) push(gx, gy);
    }
    while (qh < qt) {
      const c = q[qh++]; const d = D[c]; if (d >= D_CAP + 3) continue;
      const gy = Math.floor(c / IX), gx = c - gy * IX;
      const nb = [[gx + 1, gy], [gx - 1, gy], [gx, gy + 1], [gx, gy - 1]];
      for (const [nx, ny] of nb) {
        if (nx < 0 || nx >= IX || ny < 0 || ny >= IY) continue;
        const ni = ny * IX + nx;
        if (D[ni] === 255) { D[ni] = d + 1; q[qt++] = ni; }
      }
    }
    for (let i = 0; i < N; i++) if (D[i] === 255) D[i] = D_CAP + 3;
    out.push(D);
  }
  distCache[partner] = out; return out;
}


// ---------- differential pair length tuning (serpentine) ----------
function netLen(n) {
  let L = 0;
  for (const s of geo[n].segs) L += Math.hypot(s.x2 - s.x1, s.y2 - s.y1);
  return L;
}
function gridOk(n, l, x, y) {
  const gx = Math.round(x / G), gy = Math.round(y / G);
  if (Math.abs(gx * G - x) > 1e-6 || Math.abs(gy * G - y) > 1e-6) return false;
  if (gx < 1 || gx >= IX - 1 || gy < 1 || gy >= IY - 1) return false;
  return !!allow[n][l][gy * IX + gx];
}
function pathOk(n, l, pts) {
  for (let i = 0; i + 1 < pts.length; i++) {
    const [xa, ya] = pts[i], [xb, yb] = pts[i + 1];
    const len = Math.hypot(xb - xa, yb - ya);
    const steps = Math.max(1, Math.round(len / G));
    for (let k = 0; k <= steps; k++) {
      const t = k / steps;
      if (!gridOk(n, l, xa + (xb - xa) * t, ya + (yb - ya) * t)) return false;
    }
  }
  return true;
}
function tunePair(pn, nn) {
  const lp = netLen(pn), ln = netLen(nn);
  const shorter = ln > lp ? pn : nn;
  const delta = Math.abs(ln - lp);
  if (delta <= 5) { console.log('  tune', pn, nn, 'diff already', (ln - lp).toFixed(1)); return; }
  const cands = [];
  geo[shorter].segs.forEach((s, idx) => {
    if (s.l !== 0) return;
    const horiz = Math.abs(s.y2 - s.y1) < 0.01, vert = Math.abs(s.x2 - s.x1) < 0.01;
    if (!horiz && !vert) return;
    const L = Math.hypot(s.x2 - s.x1, s.y2 - s.y1);
    if (L < 40) return;
    cands.push({ idx, s, horiz, L });
  });
  cands.sort((a, b) => b.L - a.L);
  const W = 10, GAP = 7.5;
  let best = null;
  for (const cd of cands) {
    const { idx, s } = cd;
    const ux = (s.x2 - s.x1) / cd.L, uy = (s.y2 - s.y1) / cd.L;
    // scan k, side, position; prefer small k then small h
    for (let k = 4; k >= 1 && !best; k--) {
      const h0 = Math.round((delta / (2 * k)) / G) * G;
      for (const h of [h0, h0 + G, h0 - G]) {
        if (h < 10) continue;
        if (Math.abs(delta - 2 * k * h) > 7.5) continue;
        for (const side of [1, -1]) {
          const nx = -uy * side, ny = ux * side;
          const total = k * W + (k - 1) * GAP;
          if (cd.L - total < 20) continue;
          const base0 = Math.max(10, Math.floor((cd.L - total) / 2 / G) * G);
          for (let p0 = base0; p0 + total <= cd.L - 10 && !best; p0 += G) {
            const P = (p) => [s.x1 + ux * p, s.y1 + uy * p];
            const pts = [P(0), P(p0)];
            for (let i = 0; i < k; i++) {
              const a = p0 + i * (W + GAP), b = a + W;
              const [ax, ay] = P(a), [bx, by] = P(b);
              pts.push([ax + nx * h, ay + ny * h], [bx + nx * h, by + ny * h], [bx, by]);
              if (i < k - 1) pts.push(P(b + GAP));
            }
            pts.push(P(cd.L));
            // remove duplicate consecutive points
            const cl = [pts[0]];
            for (let i = 1; i < pts.length; i++) {
              const q = pts[i], r = cl[cl.length - 1];
              if (Math.hypot(q[0] - r[0], q[1] - r[1]) > 1e-6) cl.push(q);
            }
            // 仅检查新绕线段（基线原样保留的格子本就在 allow 内）
            if (!pathOk(shorter, 0, cl)) continue;
            best = { idx, cl, k, h, extra: 2 * k * h };
          }
          if (best) break;
        }
        if (best) break;
      }
    }
    if (best) break;
  }
  if (!best) { console.log('  tune FAILED', shorter, 'delta', delta.toFixed(1)); return; }
  const old = geo[shorter].segs[best.idx];
  geo[shorter].segs.splice(best.idx, 1);
  for (let i = 0; i + 1 < best.cl.length; i++) {
    const [x1, y1] = best.cl[i], [x2, y2] = best.cl[i + 1];
    const w = rules[shorter].w;
    geo[shorter].segs.push({ l: 0, x1, y1, x2, y2, w });
    commitSegObstacles(shorter, 0, x1, y1, x2, y2, w);
  }
  console.log('  tune', shorter, 'delta', delta.toFixed(1), 'extra', best.extra.toFixed(1), 'k', best.k, 'h', best.h, '-> new diff', (Math.abs(netLen(pn) - netLen(nn))).toFixed(1));
}

// ======================= PLAN =======================
const t0 = Date.now();
// 1) fanout vias for GND / +5V SMD pads
const fanoutOrder = [];
for (const p of pads) {
  if (p.net !== 'GND' && p.net !== '+5V') continue;
  if (!(p.layers.length === 1 && p.layers[0] === 0)) continue;
  const rank = { U1: 0, U2: 1, U3: 1, U4: 1, U5: 1, U6: 1, Y1: 2, USB1: 3, R1: 4, R2: 4, R3: 4, LED1: 4 }[p.des] ?? 5;
  const sub = p.net === '+5V' ? 0 : 1;
  fanoutOrder.push({ p, rank, sub });
}
fanoutOrder.sort((a, b) => a.rank - b.rank || a.sub - b.sub || (a.p.x - b.p.x) || (a.p.y - b.p.y));
const fanoutFails = [];
for (const f of fanoutOrder) {
  const r = fanoutPad(f.p);
  if (!r.ok) fanoutFails.push(r);
}
console.log('fanouts:', fanouts.length, 'fails:', JSON.stringify(fanoutFails));

// 2) route nets in order
const firstPad = {
  CC1: 'USB1.A5', CC2: 'USB1.B5', PWR_LED: 'R3.2',
  VDD33: 'C3.1', VDD18: 'C4.1', VBUS_IN: 'F1.1',
  OSC_IN: 'Y1.1', OSC_OUT: 'Y1.3',
  USB_DP: 'USB1.A6', USB_DN: 'USB1.B7',
  USB1_DP: 'U3.1', USB1_DN: 'U3.3',
  USB2_DP: 'U4.1', USB2_DN: 'U4.3',
  USB3_DP: 'U5.1', USB3_DN: 'U5.3',
  USB4_DP: 'U6.1', USB4_DN: 'U6.3',
};
if (process.env.FP) Object.assign(firstPad, JSON.parse(process.env.FP));
const order = process.argv[2] && process.argv[2] !== 'default' ? process.argv[2].split(',') : [
  'VBUS_IN', 'CC1', 'CC2', 'OSC_IN', 'OSC_OUT', 'PWR_LED', 'VDD33', 'VDD18',
  'USB4_DP', 'USB4_DN',
  'USB3_DP', 'USB3_DN',
  'USB2_DP', 'USB2_DN',
  'USB1_DP', 'USB1_DN',
  'USB_DP', 'USB_DN',
];
const report = [];
for (const name of order) {
  const tt = Date.now();
  const ok = routeNet(name, [firstPad[name]].concat(pads.filter(p => p.net === name && (p.des + '.' + p.num) !== firstPad[name]).map(p => p.des + '.' + p.num)));
  if (rules[name].cls === 'diff' && partnerMap[name]) tunePair(partnerMap[name], name);
  report.push({ net: name, ok, segs: geo[name].segs.length, vias: geo[name].vias.length, ms: Date.now() - tt });
  console.log(name, ok ? 'OK' : 'FAIL', 'segs', geo[name].segs.length, 'vias', geo[name].vias.length, (Date.now() - tt) + 'ms');
}
console.log('failures:', JSON.stringify(failures));

// export
const out = {
  grid: G, board: { W, H },
  segs: [], vias: [], fanouts, failures, fanoutFails, report,
};
for (const n of netNames) {
  for (const s of geo[n].segs) out.segs.push({ net: n, l: s.l, x1: s.x1, y1: s.y1, x2: s.x2, y2: s.y2, w: s.w });
  for (const v of geo[n].vias) out.vias.push({ net: n, x: v.x, y: v.y, dh: v.dh, dv: v.dv });
}
fs.writeFileSync(HUB + (process.env.OUT || 'route_out.json'), JSON.stringify(out));
console.log('done in', Date.now() - t0, 'ms; segs', out.segs.length, 'vias', out.vias.length);
