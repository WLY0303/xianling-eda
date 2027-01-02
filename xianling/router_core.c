/*
 * xianling/router_core.c — 网格 A* 布线内核（C99，无外部依赖，ctypes 调用）
 *
 * 设计：
 *   - 栅格：cell = g mil，布局 L 层 × H 行 × W 列，节点 = l*N + iy*W + ix
 *   - 三个 int16 数组（每层一平面）：
 *       blk  ：走线中心禁止表。0=自由；k>0=除网络 k 外都禁；-1=全禁；
 *              -2-ko = 禁布区 ko（按 ko_allow[ko][net] 放行）
 *       cop  ：铜（焊盘内 / 已布走线 / 过孔）。k>0 表示网络 k 的铜。
 *       vblk ：过孔中心禁止表（语义同 blk，但半径按过孔间隙烘）
 *   - src / dst：uint8 标志（Python 侧用 numpy 视图写入）
 *   - A*：8 邻域（对角要求两正交邻格可通）+ 过孔换层（via_cost）
 *      mode=0：目标 = dst 标志；mode=1：目标 = 任一「可打过孔」格（全层 passable+vpass）
 */

#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

#define MAX_KO 8

typedef struct {
    float f, g;
    int32_t node;
} HItem;

typedef struct {
    int W, H, L, N, total;
    double g, ox, oy;
    int16_t *blk, *cop, *vblk;
    float *pen, *penv;
    uint8_t *src, *dst;
    uint8_t ko_allow[MAX_KO][256];
    float *gsc;
    int32_t *par;
    uint32_t *stamp;
    uint32_t cur;
    HItem *heap;
    int hn, hcap;
    int32_t *path;
    int pn, pcap;
    int expanded;
} Router;

Router *rt_new(int W, int H, int L, double g, double ox, double oy) {
    Router *r = (Router *)calloc(1, sizeof(Router));
    if (!r) return NULL;
    r->W = W; r->H = H; r->L = L;
    r->N = W * H; r->total = L * W * H;
    r->g = g; r->ox = ox; r->oy = oy;
    int n = r->total;
    r->blk = (int16_t *)calloc((size_t)n, sizeof(int16_t));
    r->cop = (int16_t *)calloc((size_t)n, sizeof(int16_t));
    r->vblk = (int16_t *)calloc((size_t)n, sizeof(int16_t));
    r->pen = (float *)calloc((size_t)n, sizeof(float));
    r->penv = (float *)calloc((size_t)n, sizeof(float));
    r->src = (uint8_t *)calloc((size_t)n, 1);
    r->dst = (uint8_t *)calloc((size_t)n, 1);
    r->gsc = (float *)malloc((size_t)n * sizeof(float));
    r->par = (int32_t *)malloc((size_t)n * sizeof(int32_t));
    r->stamp = (uint32_t *)calloc((size_t)n, sizeof(uint32_t));
    r->hcap = 1 << 16;
    r->heap = (HItem *)malloc((size_t)r->hcap * sizeof(HItem));
    r->pcap = 1 << 14;
    r->path = (int32_t *)malloc((size_t)r->pcap * sizeof(int32_t));
    return r;
}

void rt_free(Router *r) {
    if (!r) return;
    free(r->blk); free(r->cop); free(r->vblk); free(r->pen); free(r->penv);
    free(r->src); free(r->dst);
    free(r->gsc); free(r->par); free(r->stamp);
    free(r->heap); free(r->path);
    free(r);
}

int16_t *rt_blk(Router *r) { return r->blk; }
int16_t *rt_cop(Router *r) { return r->cop; }
int16_t *rt_vblk(Router *r) { return r->vblk; }
uint8_t *rt_src(Router *r) { return r->src; }
uint8_t *rt_dst(Router *r) { return r->dst; }
float *rt_pen(Router *r) { return r->pen; }
float *rt_penv(Router *r) { return r->penv; }
int32_t *rt_path(Router *r) { return r->path; }
int rt_path_len(Router *r) { return r->pn; }
int rt_expanded(Router *r) { return r->expanded; }

void rt_set_ko(Router *r, int idx, const uint8_t *allow) {
    if (idx < 0 || idx >= MAX_KO) return;
    memcpy(r->ko_allow[idx], allow, 256);
}

void rt_clear_flags(Router *r) {
    memset(r->src, 0, (size_t)r->total);
    memset(r->dst, 0, (size_t)r->total);
}

static inline int pass(const Router *r, int idx, int net) {
    int16_t v = r->blk[idx];
    if (v == 0 || v == net) return 1;
    if (v > 0) return 0;
    if (v <= -2) {
        int ko = (int)(-v) - 2;
        if (ko >= 0 && ko < MAX_KO) return r->ko_allow[ko][net & 255] != 0;
        return 0;
    }
    /* v == -1：全禁（自家铜格也禁：避免从/向已违规的密集区再挤出违规铜） */
    return 0;
}

static inline int vpass(const Router *r, int idx, int net) {
    int16_t v = r->vblk[idx];
    if (v == 0 || v == net) return 1;
    if (v > 0) return 0;
    if (v <= -2) {
        int ko = (int)(-v) - 2;
        if (ko >= 0 && ko < MAX_KO) return r->ko_allow[ko][net & 255] != 0;
        return 0;
    }
    return 0;
}

static void hpush(Router *r, float f, float g, int32_t node) {
    if (r->hn >= r->hcap) {
        r->hcap *= 2;
        r->heap = (HItem *)realloc(r->heap, (size_t)r->hcap * sizeof(HItem));
    }
    HItem *h = r->heap;
    int i = r->hn++;
    while (i > 0) {
        int p = (i - 1) >> 1;
        if (h[p].f < f || (h[p].f == f && h[p].g >= g)) break;
        h[i] = h[p];
        i = p;
    }
    h[i].f = f; h[i].g = g; h[i].node = node;
}

static HItem hpop(Router *r) {
    HItem *h = r->heap;
    HItem top = h[0];
    int n = --r->hn;
    if (n > 0) {
        HItem x = h[n];
        int i = 0;
        for (;;) {
            int l = 2 * i + 1;
            if (l >= n) break;
            int rr = l + 1;
            if (rr < n && (h[rr].f < h[l].f || (h[rr].f == h[l].f && h[rr].g > h[l].g))) l = rr;
            if (h[l].f > x.f || (h[l].f == x.f && h[l].g <= x.g)) break;
            h[i] = h[l];
            i = l;
        }
        h[i] = x;
    }
    return top;
}

static inline float octile(int dx, int dy) {
    int a = dx < dy ? dx : dy;
    int b = dx < dy ? dy : dx;
    return (float)(b - a) + 1.41421356f * (float)a;
}

static void set_path(Router *r, int32_t node) {
    int n = 0;
    int32_t cur = node;
    while (cur >= 0 && n < 1000000) {
        if (n >= r->pcap) {
            r->pcap *= 2;
            r->path = (int32_t *)realloc(r->path, (size_t)r->pcap * sizeof(int32_t));
        }
        r->path[n++] = cur;
        cur = r->par[cur];
    }
    /* reverse */
    for (int i = 0; i < n / 2; i++) {
        int32_t t = r->path[i];
        r->path[i] = r->path[n - 1 - i];
        r->path[n - 1 - i] = t;
    }
    r->pn = n;
}

/* 返回：>0 = 路径节点数；-1 = 无解；-2 = 无目标；-3 = 超出展开上限 */
int rt_astar(Router *r, int net, int allow_mask, double via_cost,
             const double *layer_mult, int mode, int max_expand, double hw) {
    if (hw < 1.0) hw = 1.0;
    const int W = r->W, H = r->H, L = r->L, N = r->N;
    r->pn = 0;
    r->expanded = 0;
    r->cur++;
    if (r->cur == 0) {
        memset(r->stamp, 0, (size_t)r->total * sizeof(uint32_t));
        r->cur = 1;
    }
    uint32_t cur = r->cur;
    float lm[8];
    for (int l = 0; l < L; l++) lm[l] = layer_mult ? (float)layer_mult[l] : 1.0f;

    int bx0[8], bx1[8], by0[8], by1[8], has[8];
    for (int l = 0; l < L; l++) { bx0[l] = W; bx1[l] = -1; by0[l] = H; by1[l] = -1; has[l] = 0; }
    if (mode == 0) {
        int any = 0;
        for (int l = 0; l < L; l++) {
            if (!(allow_mask & (1 << l))) continue;
            const uint8_t *d = r->dst + (size_t)l * N;
            for (int iy = 0; iy < H; iy++) {
                const uint8_t *row = d + (size_t)iy * W;
                for (int ix = 0; ix < W; ix++) {
                    if (row[ix]) {
                        has[l] = 1; any = 1;
                        if (ix < bx0[l]) bx0[l] = ix;
                        if (ix > bx1[l]) bx1[l] = ix;
                        if (iy < by0[l]) by0[l] = iy;
                        if (iy > by1[l]) by1[l] = iy;
                    }
                }
            }
        }
        if (!any) return -2;
    }

    r->hn = 0;
    int start_pushed = 0;
    for (int l = 0; l < L; l++) {
        if (!(allow_mask & (1 << l))) continue;
        const uint8_t *s = r->src + (size_t)l * N;
        for (int iy = 0; iy < H; iy++) {
            const uint8_t *row = s + (size_t)iy * W;
            int base = l * N + iy * W;
            for (int ix = 0; ix < W; ix++) {
                if (!row[ix]) continue;
                int idx = base + ix;
                if (r->stamp[idx] == cur) continue;
                r->stamp[idx] = cur;
                r->gsc[idx] = 0.0f;
                r->par[idx] = -1;
                if (mode == 0 && r->dst[idx]) { set_path(r, idx); return r->pn; }
                float h = 0.0f;
                if (mode == 0) {
                    float best = 1e30f;
                    for (int l2 = 0; l2 < L; l2++) {
                        if (!has[l2]) continue;
                        int dx = ix < bx0[l2] ? bx0[l2] - ix : (ix > bx1[l2] ? ix - bx1[l2] : 0);
                        int dy = iy < by0[l2] ? by0[l2] - iy : (iy > by1[l2] ? iy - by1[l2] : 0);
                        float hh = octile(dx, dy) * lm[l2];
                        if (hh < best) best = hh;
                    }
                    h = best;
                }
                hpush(r, h * (float)hw, 0.0f, idx);
                start_pushed++;
            }
        }
    }
    if (!start_pushed) return -2;

    static const int DX[8] = {1, -1, 0, 0, 1, 1, -1, -1};
    static const int DY[8] = {0, 0, 1, -1, 1, -1, 1, -1};
    static const float DC[8] = {1.f, 1.f, 1.f, 1.f, 1.41421356f, 1.41421356f, 1.41421356f, 1.41421356f};

    while (r->hn > 0) {
        HItem it = hpop(r);
        int node = it.node;
        if (r->stamp[node] != cur) continue;
        if (it.g > r->gsc[node] + 1e-4f) continue; /* stale */
        if (mode == 0 && r->dst[node]) { set_path(r, node); return r->pn; }
        if (r->expanded >= max_expand) return -3;
        r->expanded++;

        int l = node / N;
        int rem = node - l * N;
        int iy = rem / W;
        int ix = rem - iy * W;

        if (mode == 1) {
            int ok = 1;
            for (int l2 = 0; l2 < L && ok; l2++) {
                int idx2 = l2 * N + iy * W + ix;
                if (!pass(r, idx2, net) || !vpass(r, idx2, net)) ok = 0;
            }
            if (ok) { set_path(r, node); return r->pn; }
        }

        /* 平面移动 */
        for (int k = 0; k < 8; k++) {
            int nx = ix + DX[k], ny = iy + DY[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int nidx = l * N + ny * W + nx;
            if (!pass(r, nidx, net)) continue;
            if (k >= 4) { /* 对角：两正交邻格都要可通 */
                if (!pass(r, l * N + iy * W + nx, net)) continue;
                if (!pass(r, l * N + ny * W + ix, net)) continue;
            }
            float ng = it.g + DC[k] * lm[l] + r->pen[nidx];
            if (r->stamp[nidx] != cur || ng < r->gsc[nidx] - 1e-5f) {
                r->stamp[nidx] = cur;
                r->gsc[nidx] = ng;
                r->par[nidx] = node;
                float h = 0.0f;
                if (mode == 0) {
                    float best = 1e30f;
                    for (int l2 = 0; l2 < L; l2++) {
                        if (!has[l2]) continue;
                        int dx = nx < bx0[l2] ? bx0[l2] - nx : (nx > bx1[l2] ? nx - bx1[l2] : 0);
                        int dy = ny < by0[l2] ? by0[l2] - ny : (ny > by1[l2] ? ny - by1[l2] : 0);
                        float hh = octile(dx, dy) * lm[l2];
                        if (hh < best) best = hh;
                    }
                    h = best;
                }
                hpush(r, ng + h * (float)hw, ng, nidx);
            }
        }

        /* 过孔换层 */
        if (via_cost > 0) {
            int vok = -1;
            for (int l2 = 0; l2 < L; l2++) {
                if (!(allow_mask & (1 << l2)) || l2 == l) continue;
                if (vok < 0) {
                    vok = 1;
                    for (int l3 = 0; l3 < L && vok; l3++) {
                        int idx3 = l3 * N + iy * W + ix;
                        if (!pass(r, idx3, net) || !vpass(r, idx3, net)) vok = 0;
                    }
                }
                if (!vok) break;
                int nidx = l2 * N + iy * W + ix;
                float ng = it.g + (float)via_cost + r->penv[l * N + iy * W + ix];
                if (r->stamp[nidx] != cur || ng < r->gsc[nidx] - 1e-5f) {
                    r->stamp[nidx] = cur;
                    r->gsc[nidx] = ng;
                    r->par[nidx] = node;
                    float h = 0.0f;
                    if (mode == 0) {
                        float best = 1e30f;
                        for (int l3 = 0; l3 < L; l3++) {
                            if (!has[l3]) continue;
                            int dx = ix < bx0[l3] ? bx0[l3] - ix : (ix > bx1[l3] ? ix - bx1[l3] : 0);
                            int dy = iy < by0[l3] ? by0[l3] - iy : (iy > by1[l3] ? iy - by1[l3] : 0);
                            float hh = octile(dx, dy) * lm[l3];
                            if (hh < best) best = hh;
                        }
                        h = best;
                    }
                    hpush(r, ng + h * (float)hw, ng, nidx);
                }
            }
        }
    }
    return -1;
}
