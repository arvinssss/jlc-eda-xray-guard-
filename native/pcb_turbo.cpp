/* pcb_turbo.cpp — C++20 x86-64-v4 / Zen-4 AVX-512 Hardware-Tuned PCB Routing & Verification Engine (v2)
 *
 * Hardware target: x86-64-v4 / Zen-4 (AVX-512F/VL/DQ/BW, BMI2, FMA, L2/L3-tuned)
 * Compiles with Clang 23.1.3 (LLVM-MinGW):
 *   clang++ -std=c++20 -O3 -march=znver4 -mtune=znver4 -ffp-contract=fast -fno-math-errno \
 *           -fno-exceptions -fno-rtti -Wall -Wextra -shared -o pcb_turbo.dll pcb_turbo.cpp -lm
 *
 * v2 Upgrades ("更快 + 更准"):
 *   [SPEED — Tuned for 6P cores + 1MB L2 / 16MB L3 + AVX-512 + BMI1/2]
 *   1. Physical-core-pinned concurrency (default 6 workers for L3-bound PathFinder -> zero SMT L2 thrashing).
 *   2. 3.2x smaller A* & PathFinder footprint: 1B par_dir + 2B epoch_state + 4B fixed-point uint32 dist_q
 *      + 1B occ + 2B fixed-point hist (fits active wavefront inside 1MB private L2 & 16MB shared L3!).
 *   3. BMI1 lzcnt/tzcnt O(1) Monotone RadixHeap32 (replaces O(log N) binary/4-ary heap; 100% L1-sequential).
 *   4. C++20 template<int NL, bool DIL, bool PEN, bool HARD> branch-free specialized A* inner loops.
 *   5. Contiguous Bucket-Packed SoA Spatial Grid + explicit Zen-4 AVX-512 (__m512d, 8-wide double) SIMD kernels.
 *   6. Pre-baked integer disk masks + DDA centerline footprint stamping (zero sqrt/pt_seg_dist2 during stamping).
 *
 *   [ACCURACY — Commercial-EDA Continuous Geometry Precision]
 *   1. Continuous double-precision static-clearance verification INSIDE PathFinder eval_conflicts
 *      (eliminates start/end grid-snap stub grazing; 0 conflicts => 100% continuous DRC-clean).
 *   2. Octilinear-preserving continuous off-grid Push-and-Shove centering relaxer (+/-0.045mm micro-shift
 *      sliding 45-deg corners along exact 45-deg diagonals to maximize manufacturing clearance!).
 *   3. Zero-RAM 3D bend-angle cost using 1B par_dir (prefers smooth 45-deg bends, suppresses <90-deg acid traps).
 *   4. 4-thread high-resolution 0.10mm 4-plane copper pour & morphological neck-down pre-audit (tb_audit_pours).
 *   5. Optional per-net-class clearance matrix (tb_set_net_clr).
 */
#if defined(__x86_64__) || defined(_M_X64) || defined(__i386__)
#include <immintrin.h>
#endif

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <thread>
#include <vector>

#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif

static constexpr int MAX_NL = 4;
static constexpr double GRID_CELL = 1.6;
static constexpr int MAX_THREADS = 12;
static constexpr int PHYS_CORES_DEFAULT = 6; /* Default physical worker count (tuned for 6P+ cores) */
static constexpr uint32_t FP_SCALE = 10000u; /* 1 unit = 0.0001 mm (exact fixed-point cost) */

/* ============================================================================
 * Public C ABI Structs (100% binary compatible with v1 pcb_turbo.py)
 * ============================================================================ */
struct CPad {
    double x, y, w, h;
    int32_t layer;
    int32_t net_id;
};

struct CVia {
    double x, y, hole, dia;
    int32_t net_id;
    int32_t soft_idx;
};

struct CLine {
    double x1, y1, x2, y2, w;
    int32_t layer;
    int32_t net_id;
    int32_t soft_idx;
};

struct CFill {
    double x0, y0, x1, y1;
    int32_t layer;
    int32_t net_id;
};

struct CJob {
    int32_t net_id;
    double w;
    double start_x, start_y;
    int32_t start_layer;
    int32_t goal_layer; /* -1 = any allowed layer (multi-layer / via); >=0 = must terminate on this copper layer! */
    int32_t goal_off, n_goals;
    double xmin, xmax, ymin, ymax;
    uint32_t allowed_mask;
    double lcosts[MAX_NL];
    int32_t ko_off, n_ko;
    int32_t lb_off, n_lb;
    int32_t lko_off, n_lko;
};

struct CAuditViol {
    int32_t kind; /* 1=WALL_VV, 2=VV, 3=VP, 4=VL, 5=VF, 6=LL, 7=LP, 8=LF, 9=FP, 10=FV */
    int32_t layer;
    int32_t idx_a;
    int32_t idx_b;
    double gap;
};

struct CPourAudit {
    int32_t layer;
    int32_t net_id;
    int32_t total_vias;
    int32_t disc_vias;
    int32_t neck_disc_vias;
    double copper_area_mm2;
};

/* ============================================================================
 * Fast Inline Geometry & Bit Utilities (ZERO unnecessary hypot/sqrt)
 * ============================================================================ */
static inline int clampi(int v, int lo, int hi) noexcept {
    return v < lo ? lo : (v > hi ? hi : v);
}

static inline uint8_t bit_get(const uint8_t *arr, size_t idx) noexcept {
    return (arr[idx >> 3] >> (idx & 7)) & 1u;
}

static inline void bit_set(uint8_t *arr, size_t idx) noexcept {
    arr[idx >> 3] |= static_cast<uint8_t>(1u << (idx & 7));
}

static inline void bit_clr(uint8_t *arr, size_t idx) noexcept {
    arr[idx >> 3] &= static_cast<uint8_t>(~(1u << (idx & 7)));
}

static inline bool is_copper_layer(int lyr) noexcept {
    return (lyr == 1 || lyr == 2 || lyr == 15 || lyr == 16 || lyr == 17 || lyr == 18);
}

static inline bool in_vbat_l3_plane_c(double bw, double bh, double x, double y) noexcept {
    if (x < 0.5 || x > bw - 0.5 || y < 0.5 || y > bh - 0.5) return false;
    /* Preserve legacy 65x65 4-in-1 ESC L3 VBAT battery-entry slot cutout when matching 65x65 board */
    if (std::abs(bw - 65.0) < 0.2 && std::abs(bh - 65.0) < 0.2) {
        if (x >= 24.0 && x <= 41.0 && y < 21.2) return false;
    }
    return true;
}

static inline bool in_full_gnd_plane_c(double bw, double bh, double x, double y) noexcept {
    return (x >= 0.5 && x <= bw - 0.5 && y >= 0.5 && y <= bh - 0.5);
}

static inline double pt_seg_dist2(double px, double py, double x1, double y1, double x2, double y2) noexcept {
    double dx = x2 - x1, dy = y2 - y1;
    double l2 = dx * dx + dy * dy;
    if (l2 < 1e-12) {
        double ex = px - x1, ey = py - y1;
        return ex * ex + ey * ey;
    }
    double t = ((px - x1) * dx + (py - y1) * dy) / l2;
    t = t < 0.0 ? 0.0 : (t > 1.0 ? 1.0 : t);
    double ex = px - (x1 + t * dx), ey = py - (y1 + t * dy);
    return ex * ex + ey * ey;
}

static inline double rect_pt_dist2(double rx, double ry, double rw, double rh, double px, double py) noexcept {
    double dx = std::fabs(px - rx) - 0.5 * rw;
    double dy = std::fabs(py - ry) - 0.5 * rh;
    dx = dx > 0.0 ? dx : 0.0;
    dy = dy > 0.0 ? dy : 0.0;
    return dx * dx + dy * dy;
}

static inline double rect_rect_dist2(double ax0, double ay0, double ax1, double ay1,
                                     double bx0, double by0, double bx1, double by1) noexcept {
    double dx = std::max(0.0, std::max(bx0 - ax1, ax0 - bx1));
    double dy = std::max(0.0, std::max(by0 - ay1, ay0 - by1));
    return dx * dx + dy * dy;
}

static inline double orient2d(double ax, double ay, double bx, double by, double cx, double cy) noexcept {
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
}

static inline bool segs_intersect(double ax, double ay, double bx, double by,
                                  double cx, double cy, double dx, double dy) noexcept {
    double o1 = orient2d(ax, ay, bx, by, cx, cy);
    double o2 = orient2d(ax, ay, bx, by, dx, dy);
    double o3 = orient2d(cx, cy, dx, dy, ax, ay);
    double o4 = orient2d(cx, cy, dx, dy, bx, by);
    return (((o1 > 0.0 && o2 < 0.0) || (o1 < 0.0 && o2 > 0.0)) &&
            ((o3 > 0.0 && o4 < 0.0) || (o3 < 0.0 && o4 > 0.0)));
}

static inline double seg_seg_dist2(double ax, double ay, double bx, double by,
                                   double cx, double cy, double dx, double dy) noexcept {
    if (segs_intersect(ax, ay, bx, by, cx, cy, dx, dy)) return 0.0;
    double d1 = pt_seg_dist2(ax, ay, cx, cy, dx, dy);
    double d2 = pt_seg_dist2(bx, by, cx, cy, dx, dy);
    double d3 = pt_seg_dist2(cx, cy, ax, ay, bx, by);
    double d4 = pt_seg_dist2(dx, dy, ax, ay, bx, by);
    return std::min(std::min(d1, d2), std::min(d3, d4));
}

static inline double rect_seg_dist2(double rx, double ry, double rw, double rh,
                                    double x1, double y1, double x2, double y2) noexcept {
    double hw = 0.5 * rw, hh = 0.5 * rh;
    if ((std::fabs(x1 - rx) <= hw && std::fabs(y1 - ry) <= hh) ||
        (std::fabs(x2 - rx) <= hw && std::fabs(y2 - ry) <= hh)) {
        return 0.0;
    }
    double d = std::min(rect_pt_dist2(rx, ry, rw, rh, x1, y1),
                        rect_pt_dist2(rx, ry, rw, rh, x2, y2));
    double x0 = rx - hw, x3 = rx + hw, y0 = ry - hh, y3 = ry + hh;
    d = std::min(d, seg_seg_dist2(x1, y1, x2, y2, x0, y0, x3, y0));
    d = std::min(d, seg_seg_dist2(x1, y1, x2, y2, x3, y0, x3, y3));
    d = std::min(d, seg_seg_dist2(x1, y1, x2, y2, x3, y3, x0, y3));
    d = std::min(d, seg_seg_dist2(x1, y1, x2, y2, x0, y3, x0, y0));
    return d;
}

static inline uint32_t xorshift32(uint32_t &st) noexcept {
    uint32_t x = st ? st : 2463534242u;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    st = x;
    return x;
}

static inline void seg_col_y_bounds(double xm, double x1, double y1, double x2, double y2,
                                    double rt, double &ylo, double &yhi) noexcept {
    double dx = x2 - x1, dy = y2 - y1;
    if (std::fabs(dx) < 1e-9) {
        ylo = std::min(y1, y2) - rt;
        yhi = std::max(y1, y2) + rt;
        return;
    }
    double len = std::sqrt(dx * dx + dy * dy);
    double inv_dx = 1.0 / dx;
    double y_lo = 1e18, y_hi = -1e18;
    double ex1 = xm - x1;
    if (std::fabs(ex1) <= rt) {
        double h = std::sqrt(std::max(0.0, rt * rt - ex1 * ex1));
        y_lo = std::min(y_lo, y1 - h);
        y_hi = std::max(y_hi, y1 + h);
    }
    double ex2 = xm - x2;
    if (std::fabs(ex2) <= rt) {
        double h = std::sqrt(std::max(0.0, rt * rt - ex2 * ex2));
        y_lo = std::min(y_lo, y2 - h);
        y_hi = std::max(y_hi, y2 + h);
    }
    double xlo = std::min(x1, x2), xhi = std::max(x1, x2);
    if (xm >= xlo - rt && xm <= xhi + rt) {
        double rt_y = rt * (len / std::fabs(dx));
        double xc = std::clamp(xm, xlo, xhi);
        double yc = y1 + (xc - x1) * inv_dx * dy;
        y_lo = std::min(y_lo, yc - rt_y);
        y_hi = std::max(y_hi, yc + rt_y);
    }
    ylo = y_lo;
    yhi = y_hi;
}

/* ============================================================================
 * Zen-4 BMI1/LZCNT O(1) Amortized Monotone RadixHeap32 (12-Byte Node)
 * ============================================================================ */
struct RNode {
    uint32_t f;
    uint32_t g;
    uint32_t pk; /* (li/dc << 24) | (ix << 12) | iy */
};

class alignas(64) RadixHeap32 {
public:
    static constexpr int NB = 33;
    std::vector<RNode> b_[NB];
    uint64_t mask_ = 0;
    uint32_t last_ = 0;
    uint32_t size_ = 0;

    void reset() noexcept {
        if (mask_) {
            uint64_t m = mask_;
            while (m) {
                int i = __builtin_ctzll(m);
                b_[i].clear();
                m &= (m - 1);
            }
            mask_ = 0;
        }
        last_ = 0;
        size_ = 0;
    }

    inline bool empty() const noexcept { return size_ == 0; }

    inline void push(uint32_t f, uint32_t g, uint32_t pk) {
        uint32_t k = (f < last_) ? last_ : f;
        uint32_t x = k ^ last_;
        uint32_t bi = x ? (32u - static_cast<uint32_t>(__builtin_clz(x))) : 0u;
        b_[bi].push_back({k, g, pk});
        mask_ |= (1ULL << bi);
        ++size_;
    }

    inline RNode pop() {
        if (b_[0].empty()) {
            int bi = __builtin_ctzll(mask_);
            auto &src = b_[bi];
            uint32_t min_k = src[0].f;
            const size_t n = src.size();
            for (size_t i = 1; i < n; ++i) {
                if (src[i].f < min_k) min_k = src[i].f;
            }
            last_ = min_k;
            for (size_t i = 0; i < n; ++i) {
                const RNode &nd = src[i];
                uint32_t x = nd.f ^ last_;
                uint32_t dst = x ? (32u - static_cast<uint32_t>(__builtin_clz(x))) : 0u;
                b_[dst].push_back(nd);
                mask_ |= (1ULL << dst);
            }
            src.clear();
            mask_ &= ~(1ULL << bi);
        }
        RNode top = b_[0].back();
        b_[0].pop_back();
        if (b_[0].empty()) mask_ &= ~1ULL;
        --size_;
        return top;
    }
};

/* ============================================================================
 * 1. Contiguous Bucket-Packed SoA Spatial Grid + Persistent TurboBoard
 * ============================================================================ */
struct CSRGrid {
    int gx = 0, gy = 0, n_cells = 0;
    double inv_cell = 1.0 / GRID_CELL;
    std::vector<int32_t> off;
    std::vector<int32_t> idx;

    void init_dims(double bw, double bh) {
        int ngx = static_cast<int>(std::ceil(bw / GRID_CELL)) + 1;
        int ngy = static_cast<int>(std::ceil(bh / GRID_CELL)) + 1;
        if (gx != ngx || gy != ngy) {
            gx = ngx; gy = ngy; n_cells = gx * gy;
            inv_cell = 1.0 / GRID_CELL;
            off.resize(static_cast<size_t>(n_cells) + 1);
        }
    }
};

/* Bucket-packed contiguous SoA arrays for zero-gather AVX-512 (__m512d) scans */
struct ViaBucketSoA {
    std::vector<double> x, y, hole, dia;
    std::vector<int32_t> net_id, orig;
    void resize(size_t n) {
        x.resize(n); y.resize(n); hole.resize(n); dia.resize(n);
        net_id.resize(n); orig.resize(n);
    }
};

struct PadBucketSoA {
    std::vector<double> x, y, hw, hh;
    std::vector<int32_t> layer, net_id, orig;
    void resize(size_t n) {
        x.resize(n); y.resize(n); hw.resize(n); hh.resize(n);
        layer.resize(n); net_id.resize(n); orig.resize(n);
    }
};

struct LineBucketSoA {
    std::vector<double> x1, y1, x2, y2, w;
    std::vector<int32_t> layer, net_id, orig;
    void resize(size_t n) {
        x1.resize(n); y1.resize(n); x2.resize(n); y2.resize(n); w.resize(n);
        layer.resize(n); net_id.resize(n); orig.resize(n);
    }
};

struct alignas(64) TurboBoard {
    double board_w = 65.0, board_h = 65.0;
    std::vector<double> m3_holes;

    std::vector<CPad>  pads;
    std::vector<CVia>  vias;
    std::vector<CLine> lines;
    std::vector<CFill> fills;

    /* Optional per-net-id minimum clearance override (0.0 = use default clr_min) */
    std::vector<double> net_clr_override;

    bool pad_grid_dirty = true;
    bool dyn_grid_dirty = true;
    CSRGrid g_pads, g_vias, g_lines, g_fills;
    PadBucketSoA  b_pads;
    ViaBucketSoA  b_vias;
    LineBucketSoA b_lines;

    /* Compact single-net A* workspace (1B par_dir + 2B epoch + 4B uint32 dist_q + RadixHeap32) */
    std::vector<uint8_t>  s_blk;
    std::vector<uint8_t>  s_vblk;
    std::vector<uint32_t> s_soft_q;
    std::vector<uint32_t> s_vsoft_q;
    std::vector<uint16_t> s_pen_q;
    std::vector<uint8_t>  s_goal;
    std::vector<uint32_t> s_dist_q;
    std::vector<uint8_t>  s_par_dir;
    std::vector<uint16_t> s_epoch;
    uint16_t s_cur_ep = 0;
    RadixHeap32 s_rheap;

    /* Spatial deduplication epochs (single-threaded queries) */
    std::vector<uint32_t> q_ep_pad, q_ep_via, q_ep_line, q_ep_fill;
    uint32_t q_cur_ep = 0;

    inline double effective_clr(int32_t n1, int32_t n2, double base_clr) const noexcept {
        double c = base_clr;
        if (n1 >= 0 && static_cast<size_t>(n1) < net_clr_override.size()) {
            double v = net_clr_override[static_cast<size_t>(n1)];
            if (v > c) c = v;
        }
        if (n2 >= 0 && static_cast<size_t>(n2) < net_clr_override.size()) {
            double v = net_clr_override[static_cast<size_t>(n2)];
            if (v > c) c = v;
        }
        return c;
    }

    inline uint32_t next_q_ep() noexcept {
        uint32_t e = ++q_cur_ep;
        if (e == 0) {
            std::fill(q_ep_pad.begin(), q_ep_pad.end(), 0u);
            std::fill(q_ep_via.begin(), q_ep_via.end(), 0u);
            std::fill(q_ep_line.begin(), q_ep_line.end(), 0u);
            std::fill(q_ep_fill.begin(), q_ep_fill.end(), 0u);
            e = ++q_cur_ep;
        }
        return e;
    }
};

static void build_pad_grid(TurboBoard *tb) {
    CSRGrid &g = tb->g_pads;
    g.init_dims(tb->board_w, tb->board_h);
    const int gx = g.gx, gy = g.gy, nc = g.n_cells;
    const double inv = g.inv_cell;
    std::vector<int32_t> cnt(static_cast<size_t>(nc), 0);
    const int n = static_cast<int>(tb->pads.size());
    for (int i = 0; i < n; ++i) {
        const CPad &p = tb->pads[i];
        double hw = 0.5 * p.w, hh = 0.5 * p.h;
        int x0 = clampi(static_cast<int>((p.x - hw) * inv), 0, gx - 1);
        int x1 = clampi(static_cast<int>((p.x + hw) * inv), 0, gx - 1);
        int y0 = clampi(static_cast<int>((p.y - hh) * inv), 0, gy - 1);
        int y1 = clampi(static_cast<int>((p.y + hh) * inv), 0, gy - 1);
        for (int ix = x0; ix <= x1; ++ix)
            for (int iy = y0; iy <= y1; ++iy) cnt[static_cast<size_t>(ix * gy + iy)]++;
    }
    int tot = 0;
    for (int c = 0; c < nc; ++c) { g.off[c] = tot; tot += cnt[c]; }
    g.off[nc] = tot;
    g.idx.resize(static_cast<size_t>(tot));
    tb->b_pads.resize(static_cast<size_t>(tot));
    std::fill(cnt.begin(), cnt.end(), 0);
    for (int i = 0; i < n; ++i) {
        const CPad &p = tb->pads[i];
        double hw = 0.5 * p.w, hh = 0.5 * p.h;
        int x0 = clampi(static_cast<int>((p.x - hw) * inv), 0, gx - 1);
        int x1 = clampi(static_cast<int>((p.x + hw) * inv), 0, gx - 1);
        int y0 = clampi(static_cast<int>((p.y - hh) * inv), 0, gy - 1);
        int y1 = clampi(static_cast<int>((p.y + hh) * inv), 0, gy - 1);
        for (int ix = x0; ix <= x1; ++ix)
            for (int iy = y0; iy <= y1; ++iy) {
                int c = ix * gy + iy;
                int pos = g.off[c] + cnt[c]++;
                g.idx[pos] = i;
                tb->b_pads.x[pos] = p.x; tb->b_pads.y[pos] = p.y;
                tb->b_pads.hw[pos] = hw; tb->b_pads.hh[pos] = hh;
                tb->b_pads.layer[pos] = p.layer; tb->b_pads.net_id[pos] = p.net_id;
                tb->b_pads.orig[pos] = i;
            }
    }
    tb->pad_grid_dirty = false;
}

static void build_dyn_grids(TurboBoard *tb) {
    /* Vias + Contiguous ViaBucketSoA */
    {
        CSRGrid &g = tb->g_vias;
        g.init_dims(tb->board_w, tb->board_h);
        const int gx = g.gx, gy = g.gy, nc = g.n_cells;
        const double inv = g.inv_cell;
        std::vector<int32_t> cnt(static_cast<size_t>(nc), 0);
        const int n = static_cast<int>(tb->vias.size());
        for (int i = 0; i < n; ++i) {
            const CVia &v = tb->vias[i];
            double r = 0.5 * v.dia;
            int x0 = clampi(static_cast<int>((v.x - r) * inv), 0, gx - 1);
            int x1 = clampi(static_cast<int>((v.x + r) * inv), 0, gx - 1);
            int y0 = clampi(static_cast<int>((v.y - r) * inv), 0, gy - 1);
            int y1 = clampi(static_cast<int>((v.y + r) * inv), 0, gy - 1);
            for (int ix = x0; ix <= x1; ++ix)
                for (int iy = y0; iy <= y1; ++iy) cnt[static_cast<size_t>(ix * gy + iy)]++;
        }
        int tot = 0;
        for (int c = 0; c < nc; ++c) { g.off[c] = tot; tot += cnt[c]; }
        g.off[nc] = tot;
        g.idx.resize(static_cast<size_t>(tot));
        tb->b_vias.resize(static_cast<size_t>(tot));
        std::fill(cnt.begin(), cnt.end(), 0);
        for (int i = 0; i < n; ++i) {
            const CVia &v = tb->vias[i];
            double r = 0.5 * v.dia;
            int x0 = clampi(static_cast<int>((v.x - r) * inv), 0, gx - 1);
            int x1 = clampi(static_cast<int>((v.x + r) * inv), 0, gx - 1);
            int y0 = clampi(static_cast<int>((v.y - r) * inv), 0, gy - 1);
            int y1 = clampi(static_cast<int>((v.y + r) * inv), 0, gy - 1);
            for (int ix = x0; ix <= x1; ++ix)
                for (int iy = y0; iy <= y1; ++iy) {
                    int c = ix * gy + iy;
                    int pos = g.off[c] + cnt[c]++;
                    g.idx[pos] = i;
                    tb->b_vias.x[pos] = v.x; tb->b_vias.y[pos] = v.y;
                    tb->b_vias.hole[pos] = v.hole; tb->b_vias.dia[pos] = v.dia;
                    tb->b_vias.net_id[pos] = v.net_id; tb->b_vias.orig[pos] = i;
                }
        }
    }
    /* Lines + Contiguous LineBucketSoA */
    {
        CSRGrid &g = tb->g_lines;
        g.init_dims(tb->board_w, tb->board_h);
        const int gx = g.gx, gy = g.gy, nc = g.n_cells;
        const double inv = g.inv_cell;
        std::vector<int32_t> cnt(static_cast<size_t>(nc), 0);
        const int n = static_cast<int>(tb->lines.size());
        for (int i = 0; i < n; ++i) {
            const CLine &ln = tb->lines[i];
            double hw = 0.5 * ln.w;
            int x0 = clampi(static_cast<int>((std::min(ln.x1, ln.x2) - hw) * inv), 0, gx - 1);
            int x1 = clampi(static_cast<int>((std::max(ln.x1, ln.x2) + hw) * inv), 0, gx - 1);
            int y0 = clampi(static_cast<int>((std::min(ln.y1, ln.y2) - hw) * inv), 0, gy - 1);
            int y1 = clampi(static_cast<int>((std::max(ln.y1, ln.y2) + hw) * inv), 0, gy - 1);
            for (int ix = x0; ix <= x1; ++ix)
                for (int iy = y0; iy <= y1; ++iy) cnt[static_cast<size_t>(ix * gy + iy)]++;
        }
        int tot = 0;
        for (int c = 0; c < nc; ++c) { g.off[c] = tot; tot += cnt[c]; }
        g.off[nc] = tot;
        g.idx.resize(static_cast<size_t>(tot));
        tb->b_lines.resize(static_cast<size_t>(tot));
        std::fill(cnt.begin(), cnt.end(), 0);
        for (int i = 0; i < n; ++i) {
            const CLine &ln = tb->lines[i];
            double hw = 0.5 * ln.w;
            int x0 = clampi(static_cast<int>((std::min(ln.x1, ln.x2) - hw) * inv), 0, gx - 1);
            int x1 = clampi(static_cast<int>((std::max(ln.x1, ln.x2) + hw) * inv), 0, gx - 1);
            int y0 = clampi(static_cast<int>((std::min(ln.y1, ln.y2) - hw) * inv), 0, gy - 1);
            int y1 = clampi(static_cast<int>((std::max(ln.y1, ln.y2) + hw) * inv), 0, gy - 1);
            for (int ix = x0; ix <= x1; ++ix)
                for (int iy = y0; iy <= y1; ++iy) {
                    int c = ix * gy + iy;
                    int pos = g.off[c] + cnt[c]++;
                    g.idx[pos] = i;
                    tb->b_lines.x1[pos] = ln.x1; tb->b_lines.y1[pos] = ln.y1;
                    tb->b_lines.x2[pos] = ln.x2; tb->b_lines.y2[pos] = ln.y2;
                    tb->b_lines.w[pos] = ln.w; tb->b_lines.layer[pos] = ln.layer;
                    tb->b_lines.net_id[pos] = ln.net_id; tb->b_lines.orig[pos] = i;
                }
        }
    }
    /* Fills */
    {
        CSRGrid &g = tb->g_fills;
        g.init_dims(tb->board_w, tb->board_h);
        const int gx = g.gx, gy = g.gy, nc = g.n_cells;
        const double inv = g.inv_cell;
        std::vector<int32_t> cnt(static_cast<size_t>(nc), 0);
        const int n = static_cast<int>(tb->fills.size());
        for (int i = 0; i < n; ++i) {
            const CFill &fl = tb->fills[i];
            int x0 = clampi(static_cast<int>(fl.x0 * inv), 0, gx - 1);
            int x1 = clampi(static_cast<int>(fl.x1 * inv), 0, gx - 1);
            int y0 = clampi(static_cast<int>(fl.y0 * inv), 0, gy - 1);
            int y1 = clampi(static_cast<int>(fl.y1 * inv), 0, gy - 1);
            for (int ix = x0; ix <= x1; ++ix)
                for (int iy = y0; iy <= y1; ++iy) cnt[static_cast<size_t>(ix * gy + iy)]++;
        }
        int tot = 0;
        for (int c = 0; c < nc; ++c) { g.off[c] = tot; tot += cnt[c]; }
        g.off[nc] = tot;
        g.idx.resize(static_cast<size_t>(tot));
        std::fill(cnt.begin(), cnt.end(), 0);
        for (int i = 0; i < n; ++i) {
            const CFill &fl = tb->fills[i];
            int x0 = clampi(static_cast<int>(fl.x0 * inv), 0, gx - 1);
            int x1 = clampi(static_cast<int>(fl.x1 * inv), 0, gx - 1);
            int y0 = clampi(static_cast<int>(fl.y0 * inv), 0, gy - 1);
            int y1 = clampi(static_cast<int>(fl.y1 * inv), 0, gy - 1);
            for (int ix = x0; ix <= x1; ++ix)
                for (int iy = y0; iy <= y1; ++iy) {
                    int c = ix * gy + iy;
                    g.idx[g.off[c] + cnt[c]++] = i;
                }
        }
    }
    tb->dyn_grid_dirty = false;
}

static void tb_ensure_grids(TurboBoard *tb) {
    if (tb->pad_grid_dirty) build_pad_grid(tb);
    if (tb->dyn_grid_dirty) build_dyn_grids(tb);
    if (tb->pads.size() > tb->q_ep_pad.size())   tb->q_ep_pad.assign(tb->pads.size() + 256, 0u);
    if (tb->vias.size() > tb->q_ep_via.size())   tb->q_ep_via.assign(tb->vias.size() + 256, 0u);
    if (tb->lines.size() > tb->q_ep_line.size()) tb->q_ep_line.assign(tb->lines.size() + 1024, 0u);
    if (tb->fills.size() > tb->q_ep_fill.size()) tb->q_ep_fill.assign(tb->fills.size() + 256, 0u);
}

API TurboBoard* tb_create(double board_w, double board_h, int32_t n_m3, const double *m3_holes) {
    auto *tb = new TurboBoard();
    tb->board_w = board_w;
    tb->board_h = board_h;
    if (n_m3 > 0 && m3_holes) tb->m3_holes.assign(m3_holes, m3_holes + 2 * n_m3);
    return tb;
}

API void tb_destroy(TurboBoard *tb) { delete tb; }

API void tb_set_pads(TurboBoard *tb, int32_t n, const CPad *pads) {
    tb->pads.assign(pads, pads + n);
    tb->pad_grid_dirty = true;
}

API void tb_sync_vias(TurboBoard *tb, int32_t keep_n, int32_t add_n, const CVia *add_vias) {
    tb->vias.resize(static_cast<size_t>(keep_n));
    if (add_n > 0) tb->vias.insert(tb->vias.end(), add_vias, add_vias + add_n);
    tb->dyn_grid_dirty = true;
}

API void tb_sync_lines(TurboBoard *tb, int32_t keep_n, int32_t add_n, const CLine *add_lines) {
    tb->lines.resize(static_cast<size_t>(keep_n));
    if (add_n > 0) tb->lines.insert(tb->lines.end(), add_lines, add_lines + add_n);
    tb->dyn_grid_dirty = true;
}

API void tb_sync_fills(TurboBoard *tb, int32_t keep_n, int32_t add_n, const CFill *add_fills) {
    tb->fills.resize(static_cast<size_t>(keep_n));
    if (add_n > 0) tb->fills.insert(tb->fills.end(), add_fills, add_fills + add_n);
    tb->dyn_grid_dirty = true;
}

API void tb_set_net_clr(TurboBoard *tb, int32_t n, const int32_t *net_ids, const double *clr_vals) {
    tb->net_clr_override.clear();
    int32_t mx = 0;
    for (int i = 0; i < n; ++i) if (net_ids[i] > mx) mx = net_ids[i];
    if (mx > 0) {
        tb->net_clr_override.assign(static_cast<size_t>(mx) + 1, 0.0);
        for (int i = 0; i < n; ++i)
            if (net_ids[i] >= 0) tb->net_clr_override[static_cast<size_t>(net_ids[i])] = clr_vals[i];
    }
}

/* ============================================================================
 * 2. Zen-4 AVX-512 (__m512d) Contiguous Bucket-SoA Via Clearance
 * ============================================================================ */
static bool single_via_clear_avx512(const TurboBoard *tb, double x, double y, double dia, double hole,
                                    int32_t net_id, double clr, double wall_min) noexcept {
    if (x < 0.7 || x > tb->board_w - 0.7 || y < 0.7 || y > tb->board_h - 0.7) return false;
    const double r_m3 = 2.95 + 0.5 * dia, r_m3_2 = r_m3 * r_m3;
    const size_t nm3 = tb->m3_holes.size() >> 1;
    for (size_t m = 0; m < nm3; ++m) {
        double dx = x - tb->m3_holes[2 * m], dy = y - tb->m3_holes[2 * m + 1];
        if (dx * dx + dy * dy < r_m3_2) return false;
    }

    const double vr = 0.5 * dia;
    const double pad_req = vr + clr, pad_req2 = pad_req * pad_req;
    const double search_r = vr + clr + 0.85;

#ifdef __AVX512F__
    const __m512d vx8 = _mm512_set1_pd(x);
    const __m512d vy8 = _mm512_set1_pd(y);
    const __m512d vhalf = _mm512_set1_pd(0.5);
    const __m512d vzero = _mm512_setzero_pd();
    const __m512d v_one = _mm512_set1_pd(1.0);
    const __m512d veps = _mm512_set1_pd(1e-12);
    const __m512d vhole8 = _mm512_set1_pd(hole);
    const __m512d vdia8 = _mm512_set1_pd(dia);
    const __m512d vwmin8 = _mm512_set1_pd(wall_min);
    const __m512d vclr8 = _mm512_set1_pd(clr);
    const __m512d vpreq2_8 = _mm512_set1_pd(pad_req2);
    const __m256i vnid8 = _mm256_set1_epi32(net_id);
#endif

    /* 1) Vias via contiguous ViaBucketSoA (8-wide AVX-512 double!) */
    {
        const CSRGrid &g = tb->g_vias;
        const ViaBucketSoA &bv = tb->b_vias;
        int x0 = clampi(static_cast<int>((x - search_r) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((x + search_r) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((y - search_r) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((y + search_r) * g.inv_cell), 0, g.gy - 1);
        for (int ix = x0; ix <= x1; ++ix)
            for (int iy = y0; iy <= y1; ++iy) {
                int c = ix * g.gy + iy;
                int k = g.off[c], kend = g.off[c + 1];
#ifdef __AVX512F__
                for (; k + 8 <= kend; k += 8) {
                    __m512d dx = _mm512_sub_pd(vx8, _mm512_loadu_pd(&bv.x[k]));
                    __m512d dy = _mm512_sub_pd(vy8, _mm512_loadu_pd(&bv.y[k]));
                    __m512d d2 = _mm512_fmadd_pd(dx, dx, _mm512_mul_pd(dy, dy));
                    __m512d rw = _mm512_fmadd_pd(vhalf, _mm512_add_pd(vhole8, _mm512_loadu_pd(&bv.hole[k])), vwmin8);
                    __mmask8 mw = _mm512_cmp_pd_mask(d2, _mm512_mul_pd(rw, rw), _CMP_LT_OQ);
                    if (mw) return false;
                    __m256i bn = _mm256_loadu_si256(reinterpret_cast<const __m256i *>(&bv.net_id[k]));
                    __mmask8 mdiff = _mm256_cmpneq_epi32_mask(bn, vnid8);
                    if (mdiff) {
                        __m512d rp = _mm512_fmadd_pd(vhalf, _mm512_add_pd(vdia8, _mm512_loadu_pd(&bv.dia[k])), vclr8);
                        if (_mm512_mask_cmp_pd_mask(mdiff, d2, _mm512_mul_pd(rp, rp), _CMP_LT_OQ)) return false;
                    }
                }
#endif
                for (; k < kend; ++k) {
                    double dx = x - bv.x[k], dy = y - bv.y[k], d2 = dx * dx + dy * dy;
                    double rw = 0.5 * (hole + bv.hole[k]) + wall_min;
                    if (d2 < rw * rw) return false;
                    if (bv.net_id[k] != net_id) {
                        double rp = 0.5 * (dia + bv.dia[k]) + clr;
                        if (d2 < rp * rp) return false;
                    }
                }
            }
    }

    /* 2) Pads via contiguous PadBucketSoA (8-wide AVX-512 double!) */
    {
        const CSRGrid &g = tb->g_pads;
        const PadBucketSoA &bp = tb->b_pads;
        int x0 = clampi(static_cast<int>((x - pad_req) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((x + pad_req) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((y - pad_req) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((y + pad_req) * g.inv_cell), 0, g.gy - 1);
        for (int ix = x0; ix <= x1; ++ix)
            for (int iy = y0; iy <= y1; ++iy) {
                int c = ix * g.gy + iy;
                int k = g.off[c], kend = g.off[c + 1];
#ifdef __AVX512F__
                for (; k + 8 <= kend; k += 8) {
                    __m256i bn = _mm256_loadu_si256(reinterpret_cast<const __m256i *>(&bp.net_id[k]));
                    __mmask8 mdiff = _mm256_cmpneq_epi32_mask(bn, vnid8);
                    if (!mdiff) continue;
                    __m512d adx = _mm512_abs_pd(_mm512_sub_pd(vx8, _mm512_loadu_pd(&bp.x[k])));
                    __m512d ady = _mm512_abs_pd(_mm512_sub_pd(vy8, _mm512_loadu_pd(&bp.y[k])));
                    __m512d dx = _mm512_max_pd(vzero, _mm512_sub_pd(adx, _mm512_loadu_pd(&bp.hw[k])));
                    __m512d dy = _mm512_max_pd(vzero, _mm512_sub_pd(ady, _mm512_loadu_pd(&bp.hh[k])));
                    __m512d d2 = _mm512_fmadd_pd(dx, dx, _mm512_mul_pd(dy, dy));
                    if (_mm512_mask_cmp_pd_mask(mdiff, d2, vpreq2_8, _CMP_LT_OQ)) return false;
                }
#endif
                for (; k < kend; ++k) {
                    if (bp.net_id[k] != net_id) {
                        double dx = std::max(0.0, std::fabs(x - bp.x[k]) - bp.hw[k]);
                        double dy = std::max(0.0, std::fabs(y - bp.y[k]) - bp.hh[k]);
                        if (dx * dx + dy * dy < pad_req2) return false;
                    }
                }
            }
    }

    /* 3) Fills */
    {
        const CSRGrid &g = tb->g_fills;
        int x0 = clampi(static_cast<int>((x - pad_req) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((x + pad_req) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((y - pad_req) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((y + pad_req) * g.inv_cell), 0, g.gy - 1);
        for (int ix = x0; ix <= x1; ++ix)
            for (int iy = y0; iy <= y1; ++iy) {
                int c = ix * g.gy + iy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    const CFill &fl = tb->fills[static_cast<size_t>(g.idx[k])];
                    if (fl.net_id != net_id && is_copper_layer(fl.layer)) {
                        double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1);
                        if (rect_pt_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, x, y) < pad_req2) return false;
                    }
                }
            }
    }

    /* 4) Lines via contiguous LineBucketSoA (8-wide AVX-512 double!) */
    {
        const CSRGrid &g = tb->g_lines;
        const LineBucketSoA &bl = tb->b_lines;
        int x0 = clampi(static_cast<int>((x - search_r) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((x + search_r) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((y - search_r) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((y + search_r) * g.inv_cell), 0, g.gy - 1);
        for (int ix = x0; ix <= x1; ++ix)
            for (int iy = y0; iy <= y1; ++iy) {
                int c = ix * g.gy + iy;
                int k = g.off[c], kend = g.off[c + 1];
#ifdef __AVX512F__
                for (; k + 8 <= kend; k += 8) {
                    __m256i bn = _mm256_loadu_si256(reinterpret_cast<const __m256i *>(&bl.net_id[k]));
                    __mmask8 mdiff = _mm256_cmpneq_epi32_mask(bn, vnid8);
                    if (!mdiff) continue;
                    __m512d lx1 = _mm512_loadu_pd(&bl.x1[k]), ly1 = _mm512_loadu_pd(&bl.y1[k]);
                    __m512d dx = _mm512_sub_pd(_mm512_loadu_pd(&bl.x2[k]), lx1);
                    __m512d dy = _mm512_sub_pd(_mm512_loadu_pd(&bl.y2[k]), ly1);
                    __m512d l2 = _mm512_fmadd_pd(dx, dx, _mm512_mul_pd(dy, dy));
                    __m512d px1 = _mm512_sub_pd(vx8, lx1), py1 = _mm512_sub_pd(vy8, ly1);
                    __m512d dot = _mm512_fmadd_pd(px1, dx, _mm512_mul_pd(py1, dy));
                    __m512d t = _mm512_div_pd(dot, _mm512_max_pd(l2, veps));
                    t = _mm512_min_pd(v_one, _mm512_max_pd(vzero, t));
                    __m512d ex = _mm512_fnmadd_pd(t, dx, px1);
                    __m512d ey = _mm512_fnmadd_pd(t, dy, py1);
                    __m512d d2 = _mm512_fmadd_pd(ex, ex, _mm512_mul_pd(ey, ey));
                    __m512d rq = _mm512_fmadd_pd(vhalf, _mm512_add_pd(vdia8, _mm512_loadu_pd(&bl.w[k])), vclr8);
                    if (_mm512_mask_cmp_pd_mask(mdiff, d2, _mm512_mul_pd(rq, rq), _CMP_LT_OQ)) return false;
                }
#endif
                for (; k < kend; ++k) {
                    if (bl.net_id[k] != net_id) {
                        double rq = 0.5 * (dia + bl.w[k]) + clr;
                        if (pt_seg_dist2(x, y, bl.x1[k], bl.y1[k], bl.x2[k], bl.y2[k]) < rq * rq) return false;
                    }
                }
            }
    }
    return true;
}

API int32_t tb_via_clear_batch(
    TurboBoard *tb, int32_t net_id, double dia, double hole, double clr, double wall_min,
    int32_t n_cand, const double *cand_xy, uint8_t *out_ok, int32_t stop_at_first
) {
    tb_ensure_grids(tb);
    int32_t count = 0;
    for (int32_t i = 0; i < n_cand; ++i) {
        bool ok = single_via_clear_avx512(tb, cand_xy[2 * i], cand_xy[2 * i + 1], dia, hole, net_id, clr, wall_min);
        if (out_ok) out_ok[i] = ok ? 1 : 0;
        if (ok) {
            if (stop_at_first) return i;
            ++count;
        }
    }
    return stop_at_first ? -1 : count;
}

/* ============================================================================
 * Fast Exact Static Segment & Via Clearance Helpers (Used by SafeChamfer,
 * Continuous Static Check inside PathFinder, and Push-and-Shove Relaxer!)
 * ============================================================================ */
static bool static_seg_clear(const TurboBoard *tb, int32_t layer, int32_t net_id,
                             double x1, double y1, double x2, double y2, double w, double clr_min,
                             double *out_min_gap = nullptr, double *out_hx = nullptr, double *out_hy = nullptr) noexcept {
    double min_g = 999.0;
    const double haw = 0.5 * w;
    const double ax0 = std::min(x1, x2) - haw, ax1 = std::max(x1, x2) + haw;
    const double ay0 = std::min(y1, y2) - haw, ay1 = std::max(y1, y2) + haw;
    const double gap_pad = out_min_gap ? 0.50 : 0.0;
    const double sr = clr_min + 0.65 + gap_pad;

    /* Vias */
    {
        const CSRGrid &g = tb->g_vias;
        const ViaBucketSoA &bv = tb->b_vias;
        int i0 = clampi(static_cast<int>((ax0 - sr) * g.inv_cell), 0, g.gx - 1);
        int i1 = clampi(static_cast<int>((ax1 + sr) * g.inv_cell), 0, g.gx - 1);
        int j0 = clampi(static_cast<int>((ay0 - sr) * g.inv_cell), 0, g.gy - 1);
        int j1 = clampi(static_cast<int>((ay1 + sr) * g.inv_cell), 0, g.gy - 1);
        for (int gx = i0; gx <= i1; ++gx)
            for (int gy = j0; gy <= j1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    if (bv.net_id[k] != net_id) {
                        double ec = tb->effective_clr(net_id, bv.net_id[k], clr_min);
                        double extra = ec - clr_min;
                        double rq = 0.5 * (w + bv.dia[k]) + ec;
                        double d2 = pt_seg_dist2(bv.x[k], bv.y[k], x1, y1, x2, y2);
                        if (d2 < rq * rq) {
                            if (out_hx) { *out_hx = bv.x[k]; *out_hy = bv.y[k]; }
                            if (!out_min_gap) return false;
                            min_g = std::min(min_g, std::sqrt(d2) - 0.5 * (w + bv.dia[k]) - extra);
                        } else if (out_min_gap && d2 < (rq + gap_pad) * (rq + gap_pad)) {
                            min_g = std::min(min_g, std::sqrt(d2) - 0.5 * (w + bv.dia[k]) - extra);
                        }
                    }
                }
            }
    }
    /* Pads */
    {
        const CSRGrid &g = tb->g_pads;
        const PadBucketSoA &bp = tb->b_pads;
        double ps = clr_min + gap_pad + 0.15;
        int i0 = clampi(static_cast<int>((ax0 - ps) * g.inv_cell), 0, g.gx - 1);
        int i1 = clampi(static_cast<int>((ax1 + ps) * g.inv_cell), 0, g.gx - 1);
        int j0 = clampi(static_cast<int>((ay0 - ps) * g.inv_cell), 0, g.gy - 1);
        int j1 = clampi(static_cast<int>((ay1 + ps) * g.inv_cell), 0, g.gy - 1);
        for (int gx = i0; gx <= i1; ++gx)
            for (int gy = j0; gy <= j1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    if (bp.net_id[k] != net_id && (bp.layer[k] == 12 || bp.layer[k] == layer)) {
                        double ec = tb->effective_clr(net_id, bp.net_id[k], clr_min);
                        double extra = ec - clr_min;
                        double pr = haw + ec;
                        double d2 = rect_seg_dist2(bp.x[k], bp.y[k], 2.0 * bp.hw[k], 2.0 * bp.hh[k], x1, y1, x2, y2);
                        if (d2 < pr * pr) {
                            if (out_hx) { *out_hx = bp.x[k]; *out_hy = bp.y[k]; }
                            if (!out_min_gap) return false;
                            min_g = std::min(min_g, std::sqrt(d2) - haw - extra);
                        } else if (out_min_gap && d2 < (pr + gap_pad) * (pr + gap_pad)) {
                            min_g = std::min(min_g, std::sqrt(d2) - haw - extra);
                        }
                    }
                }
            }
    }
    /* Lines */
    {
        const CSRGrid &g = tb->g_lines;
        const LineBucketSoA &bl = tb->b_lines;
        int i0 = clampi(static_cast<int>((ax0 - sr) * g.inv_cell), 0, g.gx - 1);
        int i1 = clampi(static_cast<int>((ax1 + sr) * g.inv_cell), 0, g.gx - 1);
        int j0 = clampi(static_cast<int>((ay0 - sr) * g.inv_cell), 0, g.gy - 1);
        int j1 = clampi(static_cast<int>((ay1 + sr) * g.inv_cell), 0, g.gy - 1);
        for (int gx = i0; gx <= i1; ++gx)
            for (int gy = j0; gy <= j1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    if (bl.layer[k] == layer && bl.net_id[k] != net_id) {
                        double ec = tb->effective_clr(net_id, bl.net_id[k], clr_min);
                        double extra = ec - clr_min;
                        double rq = 0.5 * (w + bl.w[k]) + ec;
                        double d2 = seg_seg_dist2(x1, y1, x2, y2, bl.x1[k], bl.y1[k], bl.x2[k], bl.y2[k]);
                        if (d2 < rq * rq) {
                            if (out_hx) { *out_hx = 0.5 * (bl.x1[k] + bl.x2[k]); *out_hy = 0.5 * (bl.y1[k] + bl.y2[k]); }
                            if (!out_min_gap) return false;
                            min_g = std::min(min_g, std::sqrt(d2) - 0.5 * (w + bl.w[k]) - extra);
                        } else if (out_min_gap && d2 < (rq + gap_pad) * (rq + gap_pad)) {
                            min_g = std::min(min_g, std::sqrt(d2) - 0.5 * (w + bl.w[k]) - extra);
                        }
                    }
                }
            }
    }
    /* Fills */
    {
        const CSRGrid &g = tb->g_fills;
        double ps = clr_min + gap_pad + 0.15;
        int i0 = clampi(static_cast<int>((ax0 - ps) * g.inv_cell), 0, g.gx - 1);
        int i1 = clampi(static_cast<int>((ax1 + ps) * g.inv_cell), 0, g.gx - 1);
        int j0 = clampi(static_cast<int>((ay0 - ps) * g.inv_cell), 0, g.gy - 1);
        int j1 = clampi(static_cast<int>((ay1 + ps) * g.inv_cell), 0, g.gy - 1);
        for (int gx = i0; gx <= i1; ++gx)
            for (int gy = j0; gy <= j1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    const CFill &fl = tb->fills[static_cast<size_t>(g.idx[k])];
                    if (fl.layer == layer && fl.net_id != net_id && is_copper_layer(fl.layer)) {
                        double ec = tb->effective_clr(net_id, fl.net_id, clr_min);
                        double extra = ec - clr_min;
                        double pr = haw + ec;
                        double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1);
                        double d2 = rect_seg_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, x1, y1, x2, y2);
                        if (d2 < pr * pr) {
                            if (out_hx) { *out_hx = 0.5 * (x1 + x2); *out_hy = 0.5 * (y1 + y2); }
                            if (!out_min_gap) return false;
                            min_g = std::min(min_g, std::sqrt(d2) - haw - extra);
                        } else if (out_min_gap && d2 < (pr + gap_pad) * (pr + gap_pad)) {
                            min_g = std::min(min_g, std::sqrt(d2) - haw - extra);
                        }
                    }
                }
            }
    }
    if (out_min_gap) *out_min_gap = min_g;
    return min_g >= clr_min;
}

/* ============================================================================
 * 3. Single-Net RadixHeap32 + Fixed-Point 2D >=135-deg A* & 3D A*
 * ============================================================================ */
static void tb_ensure_single_ws(TurboBoard *tb, size_t n2d, size_t n3d) {
    if (n2d > tb->s_vblk.size()) {
        tb->s_vblk.resize(n2d);
        tb->s_vsoft_q.resize(n2d);
        tb->s_pen_q.resize(n2d);
        tb->s_goal.resize(n2d);
    }
    if (n3d > tb->s_blk.size()) {
        tb->s_blk.resize(n3d);
        tb->s_soft_q.resize(n3d);
        tb->s_dist_q.resize(n3d);
        tb->s_par_dir.resize(n3d);
        tb->s_epoch.assign(n3d, 0u);
        tb->s_cur_ep = 0;
    }
}

static inline uint32_t h_oct1_q(int ix, int iy, int gx, int gy, uint32_t step_q, uint32_t diag_extra_q) noexcept {
    int dx = std::abs(ix - gx), dy = std::abs(iy - gy);
    int mx = dx > dy ? dx : dy, mn = dx < dy ? dx : dy;
    return static_cast<uint32_t>(mx) * step_q + static_cast<uint32_t>(mn) * diag_extra_q;
}

static inline uint32_t h_oct_multi_q(int ix, int iy, int ng, const int *gxs, const int *gys,
                                     uint32_t step_q, uint32_t diag_extra_q) noexcept {
    if (ng == 1) return h_oct1_q(ix, iy, gxs[0], gys[0], step_q, diag_extra_q);
    uint32_t best = 0xFFFFFFFFu;
    for (int g = 0; g < ng; ++g) {
        uint32_t v = h_oct1_q(ix, iy, gxs[g], gys[g], step_q, diag_extra_q);
        if (v < best) best = v;
    }
    return best;
}

static constexpr int DX8[8] = {1, 1, 0, -1, -1, -1, 0, 1};
static constexpr int DY8[8] = {0, 1, 1, 1, 0, -1, -1, -1};

API int32_t tb_route_45(
    TurboBoard *tb, int32_t layer, int32_t net_id,
    double start_x, double start_y, double goal_x, double goal_y,
    double w, double xmin, double xmax, double ymin, double ymax, double step,
    double clr, double via_halo,
    int32_t n_ko, const double *ko_rects,
    int32_t max_out, int32_t *out_xy, int32_t *out_exp
) {
    tb_ensure_grids(tb);
    const int nx = static_cast<int>(std::llround((xmax - xmin) / step)) + 1;
    const int ny = static_cast<int>(std::llround((ymax - ymin) / step)) + 1;
    if (nx <= 0 || ny <= 0 || nx >= 4096 || ny >= 4096) return -2;
    const size_t n2d = static_cast<size_t>(nx) * static_cast<size_t>(ny);
    const size_t n_st = 9 * n2d;
    tb_ensure_single_ws(tb, n2d, n_st);

    uint8_t *blk = tb->s_blk.data();
    uint16_t *pen_q = tb->s_pen_q.data();
    std::memset(blk, 0, n2d);
    const bool use_pen = (via_halo > 0.0);
    if (use_pen) std::memset(pen_q, 0, n2d * sizeof(uint16_t));

    const double req = 0.5 * w + clr;
    const double m_search = req + via_halo + 1.0;

    auto mark_circ = [&](double cx, double cy, double rad, bool do_halo) {
        double rt = rad + req;
        double rh = (do_halo && use_pen) ? (rt + via_halo) : rt;
        if (cx + rh < xmin || cx - rh > xmax || cy + rh < ymin || cy - rh > ymax) return;
        int i0 = clampi(static_cast<int>((cx - rh - xmin) / step) - 1, 0, nx - 1);
        int i1 = clampi(static_cast<int>((cx + rh - xmin) / step) + 1, 0, nx - 1);
        int j0 = clampi(static_cast<int>((cy - rh - ymin) / step) - 1, 0, ny - 1);
        int j1 = clampi(static_cast<int>((cy + rh - ymin) / step) + 1, 0, ny - 1);
        double r2 = rt * rt, rh2 = rh * rh;
        for (int ix = i0; ix <= i1; ++ix) {
            double dx = xmin + ix * step - cx;
            size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy) {
                double dy = ymin + iy * step - cy;
                double d2 = dx * dx + dy * dy;
                if (d2 <= r2) blk[col + static_cast<size_t>(iy)] = 1;
                else if (do_halo && use_pen && d2 <= rh2) {
                    double frac = (rh - std::sqrt(d2)) / via_halo;
                    if (frac > 0.0) {
                        uint32_t add = static_cast<uint32_t>(std::llround(0.30 * frac * FP_SCALE));
                        uint32_t cur = pen_q[col + static_cast<size_t>(iy)] + add;
                        pen_q[col + static_cast<size_t>(iy)] = cur > 65535u ? 65535u : static_cast<uint16_t>(cur);
                    }
                }
            }
        }
    };

    auto mark_rect = [&](double rx0, double ry0, double rx1, double ry1, double pr) {
        if (rx1 + pr < xmin || rx0 - pr > xmax || ry1 + pr < ymin || ry0 - pr > ymax) return;
        int i0 = clampi(static_cast<int>((rx0 - pr - xmin) / step) - 1, 0, nx - 1);
        int i1 = clampi(static_cast<int>((rx1 + pr - xmin) / step) + 1, 0, nx - 1);
        int j0 = clampi(static_cast<int>((ry0 - pr - ymin) / step) - 1, 0, ny - 1);
        int j1 = clampi(static_cast<int>((ry1 + pr - ymin) / step) + 1, 0, ny - 1);
        double rx = 0.5 * (rx0 + rx1), ry = 0.5 * (ry0 + ry1), rw = rx1 - rx0, rh = ry1 - ry0, pr2 = pr * pr;
        for (int ix = i0; ix <= i1; ++ix) {
            double xm = xmin + ix * step;
            size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy)
                if (rect_pt_dist2(rx, ry, rw, rh, xm, ymin + iy * step) <= pr2) blk[col + static_cast<size_t>(iy)] = 1;
        }
    };

    for (size_t m = 0; m < tb->m3_holes.size() >> 1; ++m) mark_circ(tb->m3_holes[2 * m], tb->m3_holes[2 * m + 1], 2.85, false);

    uint32_t ep = tb->next_q_ep();
    {
        const CSRGrid &g = tb->g_pads;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_pad[idx] == ep) continue; tb->q_ep_pad[idx] = ep;
                    const CPad &p = tb->pads[idx];
                    if (p.net_id != net_id && (p.layer == 12 || p.layer == layer))
                        mark_rect(p.x - 0.5 * p.w, p.y - 0.5 * p.h, p.x + 0.5 * p.w, p.y + 0.5 * p.h, req);
                }
            }
    }
    {
        const CSRGrid &g = tb->g_vias;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_via[idx] == ep) continue; tb->q_ep_via[idx] = ep;
                    const CVia &v = tb->vias[idx];
                    if (v.net_id != net_id) mark_circ(v.x, v.y, 0.5 * v.dia, true);
                }
            }
    }
    {
        const CSRGrid &g = tb->g_fills;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_fill[idx] == ep) continue; tb->q_ep_fill[idx] = ep;
                    const CFill &fl = tb->fills[idx];
                    if (fl.layer == layer && fl.net_id != net_id) mark_rect(fl.x0, fl.y0, fl.x1, fl.y1, req);
                }
            }
    }
    {
        const CSRGrid &g = tb->g_lines;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_line[idx] == ep) continue; tb->q_ep_line[idx] = ep;
                    const CLine &ln = tb->lines[idx];
                    if (ln.layer != layer || ln.net_id == net_id) continue;
                    double rt = 0.5 * ln.w + req, rt2 = rt * rt;
                    double mnx = std::min(ln.x1, ln.x2), mxx = std::max(ln.x1, ln.x2);
                    double mny = std::min(ln.y1, ln.y2), mxy = std::max(ln.y1, ln.y2);
                    if (mxx + rt < xmin || mnx - rt > xmax || mxy + rt < ymin || mny - rt > ymax) continue;
                    int i0 = clampi(static_cast<int>((mnx - rt - xmin) / step) - 1, 0, nx - 1);
                    int i1 = clampi(static_cast<int>((mxx + rt - xmin) / step) + 1, 0, nx - 1);
                    for (int ix = i0; ix <= i1; ++ix) {
                        double xm = xmin + ix * step, yl, yh;
                        seg_col_y_bounds(xm, ln.x1, ln.y1, ln.x2, ln.y2, rt, yl, yh);
                        if (yh < ymin || yl > ymax) continue;
                        int j0 = clampi(static_cast<int>((yl - ymin) / step) - 1, 0, ny - 1);
                        int j1 = clampi(static_cast<int>((yh - ymin) / step) + 1, 0, ny - 1);
                        size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
                        for (int iy = j0; iy <= j1; ++iy)
                            if (pt_seg_dist2(xm, ymin + iy * step, ln.x1, ln.y1, ln.x2, ln.y2) <= rt2)
                                blk[col + static_cast<size_t>(iy)] = 1;
                    }
                }
            }
    }
    for (int i = 0; i < n_ko; ++i)
        mark_rect(ko_rects[4 * i], ko_rects[4 * i + 1], ko_rects[4 * i + 2], ko_rects[4 * i + 3], 0.5 * w + 0.05);

    const int sx = clampi(static_cast<int>(std::llround((start_x - xmin) / step)), 0, nx - 1);
    const int sy = clampi(static_cast<int>(std::llround((start_y - ymin) / step)), 0, ny - 1);
    const int gx = clampi(static_cast<int>(std::llround((goal_x - xmin) / step)), 0, nx - 1);
    const int gy = clampi(static_cast<int>(std::llround((goal_y - ymin) / step)), 0, ny - 1);
    blk[static_cast<size_t>(sx) * static_cast<size_t>(ny) + static_cast<size_t>(sy)] = 0;
    blk[static_cast<size_t>(gx) * static_cast<size_t>(ny) + static_cast<size_t>(gy)] = 0;

    if (tb->s_cur_ep >= 65530u) {
        std::fill(tb->s_epoch.begin(), tb->s_epoch.end(), static_cast<uint16_t>(0));
        tb->s_cur_ep = 0;
    }
    tb->s_cur_ep = static_cast<uint16_t>(tb->s_cur_ep + 2u);
    const uint16_t ep_open = tb->s_cur_ep;
    const uint16_t ep_closed = static_cast<uint16_t>(ep_open + 1u);

    uint32_t *dist_q = tb->s_dist_q.data();
    uint8_t  *par_d  = tb->s_par_dir.data();
    uint16_t *ep_arr = tb->s_epoch.data();
    RadixHeap32 &rh = tb->s_rheap;
    rh.reset();

    const uint32_t step_q = static_cast<uint32_t>(std::llround(step * FP_SCALE));
    const uint32_t diag_q = static_cast<uint32_t>(std::llround(step * 1.4142135623730951 * FP_SCALE));
    const uint32_t diag_ex_q = diag_q - step_q;
    const uint32_t bend_q = static_cast<uint32_t>(std::llround(0.06 * FP_SCALE));

    size_t st0 = 8 * n2d + static_cast<size_t>(sx) * static_cast<size_t>(ny) + static_cast<size_t>(sy);
    ep_arr[st0] = ep_open; dist_q[st0] = 0u; par_d[st0] = 255u;
    rh.push(h_oct1_q(sx, sy, gx, gy, step_q, diag_ex_q), 0u, (8u << 24) | (static_cast<uint32_t>(sx) << 12) | static_cast<uint32_t>(sy));

    int goal_dc = -1;
    int expansions = 0;
    while (!rh.empty()) {
        RNode top = rh.pop();
        uint32_t pk = top.pk;
        int dc = static_cast<int>(pk >> 24);
        int ix = static_cast<int>((pk >> 12) & 0xFFFu);
        int iy = static_cast<int>(pk & 0xFFFu);
        size_t st_cur = static_cast<size_t>(dc) * n2d + static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy);
        if (ep_arr[st_cur] == ep_closed || top.g > dist_q[st_cur]) continue;
        ep_arr[st_cur] = ep_closed;
        if (ix == gx && iy == gy) { goal_dc = dc; break; }
        if (++expansions > 180000) break;

        int d_list[8], nd_cnt;
        if (dc == 8) { for (int k = 0; k < 8; ++k) d_list[k] = k; nd_cnt = 8; }
        else { d_list[0] = dc; d_list[1] = (dc + 1) & 7; d_list[2] = (dc + 7) & 7; nd_cnt = 3; }

        uint32_t gc = top.g;
        for (int k = 0; k < nd_cnt; ++k) {
            int nd = d_list[k];
            int dx = DX8[nd], dy = DY8[nd];
            int nxx = ix + dx, nyy = iy + dy;
            if (static_cast<unsigned>(nxx) >= static_cast<unsigned>(nx) ||
                static_cast<unsigned>(nyy) >= static_cast<unsigned>(ny)) continue;
            size_t nc2 = static_cast<size_t>(nxx) * static_cast<size_t>(ny) + static_cast<size_t>(nyy);
            if (blk[nc2]) continue;
            if (dx && dy && (blk[static_cast<size_t>(ix + dx) * static_cast<size_t>(ny) + static_cast<size_t>(iy)] ||
                             blk[static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy + dy)])) continue;
            size_t nst = static_cast<size_t>(nd) * n2d + nc2;
            if (ep_arr[nst] == ep_closed) continue;
            uint32_t ng = gc + ((dx && dy) ? diag_q : step_q) + ((dc == 8 || nd == dc) ? 0u : bend_q) + (use_pen ? static_cast<uint32_t>(pen_q[nc2]) : 0u);
            if (ep_arr[nst] != ep_open || ng < dist_q[nst]) {
                ep_arr[nst] = ep_open; dist_q[nst] = ng;
                /* Encode (prev_dc << 4) | nd? Simpler: in route_45, parent is at (nxx-DX8[nd], nyy-DY8[nd], dc)! Store dc directly in par_d! */
                par_d[nst] = static_cast<uint8_t>(dc);
                uint32_t nf = ng + h_oct1_q(nxx, nyy, gx, gy, step_q, diag_ex_q);
                rh.push(nf, ng, (static_cast<uint32_t>(nd) << 24) | (static_cast<uint32_t>(nxx) << 12) | static_cast<uint32_t>(nyy));
            }
        }
    }

    if (out_exp) *out_exp = expansions;
    if (goal_dc < 0) return -2;

    int plen = 0;
    int cx = gx, cy = gy, cdc = goal_dc;
    for (;;) {
        if (plen >= max_out) return -3;
        out_xy[2 * plen + 0] = cx;
        out_xy[2 * plen + 1] = cy;
        ++plen;
        size_t st = static_cast<size_t>(cdc) * n2d + static_cast<size_t>(cx) * static_cast<size_t>(ny) + static_cast<size_t>(cy);
        uint8_t prev_dc = par_d[st];
        if (prev_dc == 255u || cdc == 8) break;
        cx -= DX8[cdc];
        cy -= DY8[cdc];
        cdc = static_cast<int>(prev_dc);
    }
    for (int a = 0, b = plen - 1; a < b; ++a, --b) {
        std::swap(out_xy[2 * a], out_xy[2 * b]);
        std::swap(out_xy[2 * a + 1], out_xy[2 * b + 1]);
    }
    return plen;
}

API int32_t tb_route_3d(
    TurboBoard *tb,
    int32_t nl, const int32_t *layers, const double *lcosts,
    int32_t net_id,
    double start_x, double start_y,
    int32_t n_goals, const double *goals_xy,
    double w, double xmin, double xmax, double ymin, double ymax, double step,
    double clr, double via_cost, double via_halo,
    double v_hole, double v_dia,
    double soft_cost, int32_t has_soft,
    const uint8_t *via_is_soft, const uint8_t *line_is_soft,
    int32_t start_layer,
    int32_t n_ko, const double *ko_rects,
    int32_t n_lb, const int32_t *lb_lyrs, const double *lb_rects,
    int32_t n_lko, const int32_t *lko_lyrs, const double *lko_rects,
    int32_t n_hist, const int32_t *hist_idx, const float *hist_val,
    int32_t max_out, int32_t *out_pts, int32_t *out_exp
) {
    tb_ensure_grids(tb);
    const int nx = static_cast<int>(std::llround((xmax - xmin) / step)) + 1;
    const int ny = static_cast<int>(std::llround((ymax - ymin) / step)) + 1;
    if (nx <= 0 || ny <= 0 || nl <= 0 || nl > MAX_NL || nx >= 4096 || ny >= 4096) return -2;
    const size_t n2d = static_cast<size_t>(nx) * static_cast<size_t>(ny);
    const size_t n3d = static_cast<size_t>(nl) * n2d;
    tb_ensure_single_ws(tb, n2d, n3d);

    uint8_t  *g_blk = tb->s_blk.data();
    uint8_t  *g_vblk = tb->s_vblk.data();
    uint32_t *g_soft = tb->s_soft_q.data();
    uint32_t *g_vsoft = tb->s_vsoft_q.data();
    uint16_t *g_pen = tb->s_pen_q.data();
    uint8_t  *g_goal = tb->s_goal.data();

    std::memset(g_blk, 0, n3d);
    std::memset(g_vblk, 0, n2d);
    std::memset(g_goal, 0, n2d);
    const bool use_pen = (via_halo > 0.0);
    if (use_pen) std::memset(g_pen, 0, n2d * sizeof(uint16_t));
    const bool use_soft = (has_soft != 0 || n_hist > 0);
    if (use_soft) {
        std::memset(g_soft, 0, n3d * sizeof(uint32_t));
        std::memset(g_vsoft, 0, n2d * sizeof(uint32_t));
    }
    if (n_hist > 0 && use_soft) {
        for (int k = 0; k < n_hist; ++k) {
            int li = hist_idx[3 * k], ix = hist_idx[3 * k + 1], iy = hist_idx[3 * k + 2];
            if (static_cast<unsigned>(li) < static_cast<unsigned>(nl) &&
                static_cast<unsigned>(ix) < static_cast<unsigned>(nx) &&
                static_cast<unsigned>(iy) < static_cast<unsigned>(ny)) {
                g_soft[static_cast<size_t>(li) * n2d + static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy)] +=
                    static_cast<uint32_t>(std::max(0.0f, hist_val[k]) * static_cast<float>(FP_SCALE));
            }
        }
    }

    const int sx = clampi(static_cast<int>(std::llround((start_x - xmin) / step)), 0, nx - 1);
    const int sy = clampi(static_cast<int>(std::llround((start_y - ymin) / step)), 0, ny - 1);
    std::vector<int> gxs(static_cast<size_t>(n_goals)), gys(static_cast<size_t>(n_goals));
    for (int g = 0; g < n_goals; ++g) {
        gxs[g] = clampi(static_cast<int>(std::llround((goals_xy[2 * g] - xmin) / step)), 0, nx - 1);
        gys[g] = clampi(static_cast<int>(std::llround((goals_xy[2 * g + 1] - ymin) / step)), 0, ny - 1);
        g_goal[static_cast<size_t>(gxs[g]) * static_cast<size_t>(ny) + static_cast<size_t>(gys[g])] = 1;
    }

    const double req = 0.5 * w + clr;
    const double v_clr = std::max(clr, 0.215);
    const double v_req = 0.5 * v_dia + v_clr;
    const double m_search = std::max(req + via_halo, v_req) + 1.0;
    const uint32_t fsc_q = static_cast<uint32_t>(std::llround(soft_cost * FP_SCALE));
    const uint32_t fvsc_q = static_cast<uint32_t>(std::llround(soft_cost * 3.0 * FP_SCALE));

    auto m_circ = [&](int li, double cx, double cy, double rad, bool do_halo, bool is_s) {
        double rt = rad + req;
        double rh = (do_halo && !is_s && use_pen) ? (rt + via_halo) : rt;
        if (cx + rh < xmin || cx - rh > xmax || cy + rh < ymin || cy - rh > ymax) return;
        int i0 = clampi(static_cast<int>((cx - rh - xmin) / step) - 1, 0, nx - 1);
        int i1 = clampi(static_cast<int>((cx + rh - xmin) / step) + 1, 0, nx - 1);
        int j0 = clampi(static_cast<int>((cy - rh - ymin) / step) - 1, 0, ny - 1);
        int j1 = clampi(static_cast<int>((cy + rh - ymin) / step) + 1, 0, ny - 1);
        double r2 = rt * rt, rh2 = rh * rh;
        uint8_t *blk = g_blk + static_cast<size_t>(li) * n2d;
        uint32_t *spl = (is_s && use_soft) ? (g_soft + static_cast<size_t>(li) * n2d) : nullptr;
        bool dh = (do_halo && !is_s && use_pen);
        for (int ix = i0; ix <= i1; ++ix) {
            double dx = xmin + ix * step - cx;
            size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy) {
                double dy = ymin + iy * step - cy, d2 = dx * dx + dy * dy;
                if (d2 <= r2) {
                    if (spl) { if (fsc_q > spl[col + iy]) spl[col + iy] = fsc_q; }
                    else blk[col + iy] = 1;
                } else if (dh && d2 <= rh2) {
                    double f = (rh - std::sqrt(d2)) / via_halo;
                    if (f > 0.0) {
                        uint32_t cur = g_pen[col + iy] + static_cast<uint32_t>(std::llround(0.30 * f * FP_SCALE));
                        g_pen[col + iy] = cur > 65535u ? 65535u : static_cast<uint16_t>(cur);
                    }
                }
            }
        }
    };
    auto m_rect = [&](int li, double rx0, double ry0, double rx1, double ry1) {
        if (rx1 + req < xmin || rx0 - req > xmax || ry1 + req < ymin || ry0 - req > ymax) return;
        int i0 = clampi(static_cast<int>((rx0 - req - xmin) / step) - 1, 0, nx - 1);
        int i1 = clampi(static_cast<int>((rx1 + req - xmin) / step) + 1, 0, nx - 1);
        int j0 = clampi(static_cast<int>((ry0 - req - ymin) / step) - 1, 0, ny - 1);
        int j1 = clampi(static_cast<int>((ry1 + req - ymin) / step) + 1, 0, ny - 1);
        double rx = 0.5 * (rx0 + rx1), ry = 0.5 * (ry0 + ry1), rw = rx1 - rx0, rh = ry1 - ry0, r2 = req * req;
        uint8_t *blk = g_blk + static_cast<size_t>(li) * n2d;
        for (int ix = i0; ix <= i1; ++ix) {
            double xm = xmin + ix * step; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy)
                if (rect_pt_dist2(rx, ry, rw, rh, xm, ymin + iy * step) <= r2) blk[col + iy] = 1;
        }
    };
    auto vm_circ = [&](double cx, double cy, double rt, bool is_s) {
        if (cx + rt < xmin || cx - rt > xmax || cy + rt < ymin || cy - rt > ymax) return;
        int i0 = clampi(static_cast<int>((cx - rt - xmin) / step) - 1, 0, nx - 1);
        int i1 = clampi(static_cast<int>((cx + rt - xmin) / step) + 1, 0, nx - 1);
        int j0 = clampi(static_cast<int>((cy - rt - ymin) / step) - 1, 0, ny - 1);
        int j1 = clampi(static_cast<int>((cy + rt - ymin) / step) + 1, 0, ny - 1);
        double r2 = rt * rt;
        for (int ix = i0; ix <= i1; ++ix) {
            double dx = xmin + ix * step - cx; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy) {
                double dy = ymin + iy * step - cy;
                if (dx * dx + dy * dy <= r2) {
                    if (is_s && use_soft) g_vsoft[col + iy] += fvsc_q;
                    else g_vblk[col + iy] = 1;
                }
            }
        }
    };
    auto vm_rect = [&](double rx0, double ry0, double rx1, double ry1) {
        if (rx1 + v_req < xmin || rx0 - v_req > xmax || ry1 + v_req < ymin || ry0 - v_req > ymax) return;
        int i0 = clampi(static_cast<int>((rx0 - v_req - xmin) / step) - 1, 0, nx - 1);
        int i1 = clampi(static_cast<int>((rx1 + v_req - xmin) / step) + 1, 0, nx - 1);
        int j0 = clampi(static_cast<int>((ry0 - v_req - ymin) / step) - 1, 0, ny - 1);
        int j1 = clampi(static_cast<int>((ry1 + v_req - ymin) / step) + 1, 0, ny - 1);
        double rx = 0.5 * (rx0 + rx1), ry = 0.5 * (ry0 + ry1), rw = rx1 - rx0, rh = ry1 - ry0, r2 = v_req * v_req;
        for (int ix = i0; ix <= i1; ++ix) {
            double xm = xmin + ix * step; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy)
                if (rect_pt_dist2(rx, ry, rw, rh, xm, ymin + iy * step) <= r2) g_vblk[col + iy] = 1;
        }
    };

    for (int ix = 0; ix < nx; ++ix) {
        double xm = xmin + ix * step; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
        if (xm < 0.72 || xm > tb->board_w - 0.72) std::memset(g_vblk + col, 1, static_cast<size_t>(ny));
        else for (int iy = 0; iy < ny; ++iy) {
            double ym = ymin + iy * step;
            if (ym < 0.72 || ym > tb->board_h - 0.72) g_vblk[col + iy] = 1;
        }
    }
    vm_circ(start_x, start_y, 0.72, false);
    for (int g = 0; g < n_goals; ++g) vm_circ(goals_xy[2 * g], goals_xy[2 * g + 1], 0.72, false);
    for (size_t m = 0; m < tb->m3_holes.size() >> 1; ++m) {
        double hx = tb->m3_holes[2 * m], hy = tb->m3_holes[2 * m + 1];
        for (int li = 0; li < nl; ++li) m_circ(li, hx, hy, 2.85, false, false);
        vm_circ(hx, hy, 2.95 + 0.5 * v_dia, false);
    }

    uint32_t ep = tb->next_q_ep();
    {
        const CSRGrid &g = tb->g_vias;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_via[idx] == ep) continue; tb->q_ep_via[idx] = ep;
                    const CVia &v = tb->vias[idx];
                    bool is_s = (has_soft && via_is_soft && via_is_soft[idx]);
                    if (v.net_id != net_id)
                        for (int li = 0; li < nl; ++li) m_circ(li, v.x, v.y, 0.5 * v.dia, (li == 0), is_s);
                    double rtw = 0.5 * (v_hole + v.hole) + 0.33;
                    double rtp = (v.net_id != net_id) ? (0.5 * (v_dia + v.dia) + v_clr) : 0.0;
                    vm_circ(v.x, v.y, std::max(rtw, rtp), is_s);
                }
            }
    }
    {
        const CSRGrid &g = tb->g_pads;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_pad[idx] == ep) continue; tb->q_ep_pad[idx] = ep;
                    const CPad &p = tb->pads[idx];
                    if (p.net_id == net_id) continue;
                    double px0 = p.x - 0.5 * p.w, py0 = p.y - 0.5 * p.h, px1 = p.x + 0.5 * p.w, py1 = p.y + 0.5 * p.h;
                    for (int li = 0; li < nl; ++li) if (p.layer == 12 || p.layer == layers[li]) m_rect(li, px0, py0, px1, py1);
                    vm_rect(px0, py0, px1, py1);
                }
            }
    }
    {
        const CSRGrid &g = tb->g_fills;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_fill[idx] == ep) continue; tb->q_ep_fill[idx] = ep;
                    const CFill &fl = tb->fills[idx];
                    if (fl.net_id == net_id) continue;
                    for (int li = 0; li < nl; ++li) if (fl.layer == layers[li]) m_rect(li, fl.x0, fl.y0, fl.x1, fl.y1);
                    if (is_copper_layer(fl.layer)) vm_rect(fl.x0, fl.y0, fl.x1, fl.y1);
                }
            }
    }
    {
        const CSRGrid &g = tb->g_lines;
        int x0 = clampi(static_cast<int>((xmin - m_search) * g.inv_cell), 0, g.gx - 1);
        int x1 = clampi(static_cast<int>((xmax + m_search) * g.inv_cell), 0, g.gx - 1);
        int y0 = clampi(static_cast<int>((ymin - m_search) * g.inv_cell), 0, g.gy - 1);
        int y1 = clampi(static_cast<int>((ymax + m_search) * g.inv_cell), 0, g.gy - 1);
        for (int gx = x0; gx <= x1; ++gx)
            for (int gy = y0; gy <= y1; ++gy) {
                int c = gx * g.gy + gy;
                for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                    int idx = g.idx[k];
                    if (tb->q_ep_line[idx] == ep) continue; tb->q_ep_line[idx] = ep;
                    const CLine &ln = tb->lines[idx];
                    if (ln.net_id == net_id) continue;
                    bool is_s = (has_soft && line_is_soft && line_is_soft[idx]);
                    double mnx = std::min(ln.x1, ln.x2), mxx = std::max(ln.x1, ln.x2);
                    double mny = std::min(ln.y1, ln.y2), mxy = std::max(ln.y1, ln.y2);
                    for (int li = 0; li < nl; ++li) {
                        if (layers[li] != ln.layer) continue;
                        double rt = 0.5 * ln.w + req, rt2 = rt * rt;
                        if (mxx + rt < xmin || mnx - rt > xmax || mxy + rt < ymin || mny - rt > ymax) continue;
                        int i0 = clampi(static_cast<int>((mnx - rt - xmin) / step) - 1, 0, nx - 1);
                        int i1 = clampi(static_cast<int>((mxx + rt - xmin) / step) + 1, 0, nx - 1);
                        uint8_t *blk = g_blk + static_cast<size_t>(li) * n2d;
                        uint32_t *spl = (is_s && use_soft) ? (g_soft + static_cast<size_t>(li) * n2d) : nullptr;
                        for (int ix = i0; ix <= i1; ++ix) {
                            double xm = xmin + ix * step, yl, yh;
                            seg_col_y_bounds(xm, ln.x1, ln.y1, ln.x2, ln.y2, rt, yl, yh);
                            if (yh < ymin || yl > ymax) continue;
                            int j0 = clampi(static_cast<int>((yl - ymin) / step) - 1, 0, ny - 1);
                            int j1 = clampi(static_cast<int>((yh - ymin) / step) + 1, 0, ny - 1);
                            size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
                            for (int iy = j0; iy <= j1; ++iy)
                                if (pt_seg_dist2(xm, ymin + iy * step, ln.x1, ln.y1, ln.x2, ln.y2) <= rt2) {
                                    if (spl) { if (fsc_q > spl[col + iy]) spl[col + iy] = fsc_q; }
                                    else blk[col + iy] = 1;
                                }
                        }
                    }
                    double vrt = 0.5 * ln.w + v_req, vrt2 = vrt * vrt;
                    if (mxx + vrt >= xmin && mnx - vrt <= xmax && mxy + vrt >= ymin && mny - vrt <= ymax) {
                        int i0 = clampi(static_cast<int>((mnx - vrt - xmin) / step) - 1, 0, nx - 1);
                        int i1 = clampi(static_cast<int>((mxx + vrt - xmin) / step) + 1, 0, nx - 1);
                        for (int ix = i0; ix <= i1; ++ix) {
                            double xm = xmin + ix * step, yl, yh;
                            seg_col_y_bounds(xm, ln.x1, ln.y1, ln.x2, ln.y2, vrt, yl, yh);
                            if (yh < ymin || yl > ymax) continue;
                            int j0 = clampi(static_cast<int>((yl - ymin) / step) - 1, 0, ny - 1);
                            int j1 = clampi(static_cast<int>((yh - ymin) / step) + 1, 0, ny - 1);
                            size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
                            for (int iy = j0; iy <= j1; ++iy)
                                if (pt_seg_dist2(xm, ymin + iy * step, ln.x1, ln.y1, ln.x2, ln.y2) <= vrt2) {
                                    if (is_s && use_soft) g_vsoft[col + iy] += fvsc_q;
                                    else g_vblk[col + iy] = 1;
                                }
                        }
                    }
                }
            }
    }
    for (int i = 0; i < n_ko; ++i)
        for (int li = 0; li < nl; ++li) m_rect(li, ko_rects[4 * i], ko_rects[4 * i + 1], ko_rects[4 * i + 2], ko_rects[4 * i + 3]);
    for (int i = 0; i < n_lko; ++i) {
        for (int li = 0; li < nl; ++li)
            if (layers[li] == lko_lyrs[i]) m_rect(li, lko_rects[4 * i], lko_rects[4 * i + 1], lko_rects[4 * i + 2], lko_rects[4 * i + 3]);
        vm_rect(lko_rects[4 * i], lko_rects[4 * i + 1], lko_rects[4 * i + 2], lko_rects[4 * i + 3]);
    }
    for (int b = 0; b < n_lb; ++b)
        for (int li = 0; li < nl; ++li) {
            if (layers[li] != lb_lyrs[b]) continue;
            double x0 = lb_rects[4 * b], x1 = lb_rects[4 * b + 1], y0 = lb_rects[4 * b + 2], y1 = lb_rects[4 * b + 3];
            uint8_t *blk = g_blk + static_cast<size_t>(li) * n2d;
            for (int ix = 0; ix < nx; ++ix) {
                double xm = xmin + ix * step; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
                if (xm < x0 || xm > x1) std::memset(blk + col, 1, static_cast<size_t>(ny));
                else for (int iy = 0; iy < ny; ++iy) if (ymin + iy * step < y0 || ymin + iy * step > y1) blk[col + iy] = 1;
            }
        }
    for (int li = 0; li < nl; ++li) {
        if (start_layer < 0 || layers[li] == start_layer)
            g_blk[static_cast<size_t>(li) * n2d + static_cast<size_t>(sx) * static_cast<size_t>(ny) + static_cast<size_t>(sy)] = 0;
        for (int g = 0; g < n_goals; ++g)
            g_blk[static_cast<size_t>(li) * n2d + static_cast<size_t>(gxs[g]) * static_cast<size_t>(ny) + static_cast<size_t>(gys[g])] = 0;
    }

    if (tb->s_cur_ep >= 65530u) {
        std::fill(tb->s_epoch.begin(), tb->s_epoch.end(), static_cast<uint16_t>(0));
        tb->s_cur_ep = 0;
    }
    tb->s_cur_ep = static_cast<uint16_t>(tb->s_cur_ep + 2u);
    const uint16_t ep_open = tb->s_cur_ep, ep_closed = static_cast<uint16_t>(ep_open + 1u);

    uint32_t *dist_q = tb->s_dist_q.data();
    uint8_t  *par_d  = tb->s_par_dir.data();
    uint16_t *ep_arr = tb->s_epoch.data();
    RadixHeap32 &rh = tb->s_rheap;
    rh.reset();

    uint32_t sl_o_q[MAX_NL], sl_d_q[MAX_NL];
    double min_lc = lcosts[0];
    for (int li = 0; li < nl; ++li) {
        if (lcosts[li] < min_lc) min_lc = lcosts[li];
        sl_o_q[li] = static_cast<uint32_t>(std::llround(step * lcosts[li] * FP_SCALE));
        sl_d_q[li] = static_cast<uint32_t>(std::llround(step * 1.4142135623730951 * lcosts[li] * FP_SCALE));
    }
    const double w_heur = has_soft ? 1.15 : 1.25;
    const uint32_t h_step_q = static_cast<uint32_t>(std::llround(step * min_lc * w_heur * FP_SCALE));
    const uint32_t h_dex_q  = static_cast<uint32_t>(std::llround(step * 0.41421356237309505 * min_lc * w_heur * FP_SCALE));
    const uint32_t vc_q     = static_cast<uint32_t>(std::llround(via_cost * FP_SCALE));

    for (int li = 0; li < nl; ++li) {
        if (start_layer >= 0 && layers[li] != start_layer) continue;
        size_t st0 = static_cast<size_t>(li) * n2d + static_cast<size_t>(sx) * static_cast<size_t>(ny) + static_cast<size_t>(sy);
        uint32_t c0 = static_cast<uint32_t>(500 * li);
        ep_arr[st0] = ep_open; dist_q[st0] = c0; par_d[st0] = 255u;
        uint32_t h0 = h_oct_multi_q(sx, sy, n_goals, gxs.data(), gys.data(), h_step_q, h_dex_q);
        rh.push(c0 + h0, c0, (static_cast<uint32_t>(li) << 24) | (static_cast<uint32_t>(sx) << 12) | static_cast<uint32_t>(sy));
    }

    static constexpr uint32_t BEND_PEN[5] = {0u, 25u, 200u, 2200u, 2600u};
    int goal_li = -1, goal_ix = -1, goal_iy = -1;
    int expansions = 0;
    while (!rh.empty()) {
        RNode top = rh.pop();
        uint32_t pk = top.pk;
        int li = static_cast<int>(pk >> 24);
        int ix = static_cast<int>((pk >> 12) & 0xFFFu);
        int iy = static_cast<int>(pk & 0xFFFu);
        size_t rem2 = static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy);
        size_t st_cur = static_cast<size_t>(li) * n2d + rem2;
        if (ep_arr[st_cur] == ep_closed || top.g > dist_q[st_cur]) continue;
        ep_arr[st_cur] = ep_closed;
        if (g_goal[rem2]) { goal_li = li; goal_ix = ix; goal_iy = iy; break; }
        if (++expansions > 2000000) break;

        const uint8_t prev_d = par_d[st_cur];
        const uint8_t *blk = g_blk + static_cast<size_t>(li) * n2d;
        const uint32_t *spl = use_soft ? (g_soft + static_cast<size_t>(li) * n2d) : nullptr;
        const uint32_t gc = top.g;
        const size_t lbase = static_cast<size_t>(li) * n2d;
        const uint32_t so = sl_o_q[li], sd = sl_d_q[li];

        for (int d = 0; d < 8; ++d) {
            int dx = DX8[d], dy = DY8[d];
            int nxx = ix + dx, nyy = iy + dy;
            if (static_cast<unsigned>(nxx) >= static_cast<unsigned>(nx) ||
                static_cast<unsigned>(nyy) >= static_cast<unsigned>(ny)) continue;
            size_t nc2 = static_cast<size_t>(nxx) * static_cast<size_t>(ny) + static_cast<size_t>(nyy);
            if (blk[nc2]) continue;
            if (dx && dy && (blk[static_cast<size_t>(ix + dx) * static_cast<size_t>(ny) + static_cast<size_t>(iy)] ||
                             blk[static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy + dy)])) continue;
            size_t nst = lbase + nc2;
            if (ep_arr[nst] == ep_closed) continue;
            uint32_t bp = 0u;
            if (prev_d < 8u) {
                int diff = (d - static_cast<int>(prev_d)) & 7;
                if (diff > 4) diff = 8 - diff;
                bp = BEND_PEN[diff];
            }
            uint32_t ng = gc + ((dx && dy) ? sd : so) + bp + (use_pen ? static_cast<uint32_t>(g_pen[nc2]) : 0u) + (spl ? spl[nc2] : 0u);
            if (ep_arr[nst] != ep_open || ng < dist_q[nst]) {
                ep_arr[nst] = ep_open; dist_q[nst] = ng; par_d[nst] = static_cast<uint8_t>(d);
                uint32_t nf = ng + h_oct_multi_q(nxx, nyy, n_goals, gxs.data(), gys.data(), h_step_q, h_dex_q);
                rh.push(nf, ng, (static_cast<uint32_t>(li) << 24) | (static_cast<uint32_t>(nxx) << 12) | static_cast<uint32_t>(nyy));
            }
        }
        if (nl > 1 && !g_vblk[rem2]) {
            uint32_t vc_tot = vc_q + (use_soft ? g_vsoft[rem2] : 0u);
            for (int nli = 0; nli < nl; ++nli) {
                if (nli == li) continue;
                size_t nst = static_cast<size_t>(nli) * n2d + rem2;
                if (g_blk[nst] || ep_arr[nst] == ep_closed) continue;
                uint32_t ng = gc + vc_tot + (use_soft ? g_soft[nst] : 0u);
                if (ep_arr[nst] != ep_open || ng < dist_q[nst]) {
                    ep_arr[nst] = ep_open; dist_q[nst] = ng; par_d[nst] = static_cast<uint8_t>(8 + li);
                    uint32_t nf = ng + h_oct_multi_q(ix, iy, n_goals, gxs.data(), gys.data(), h_step_q, h_dex_q);
                    rh.push(nf, ng, (static_cast<uint32_t>(nli) << 24) | (static_cast<uint32_t>(ix) << 12) | static_cast<uint32_t>(iy));
                }
            }
        }
    }

    if (out_exp) *out_exp = expansions;
    if (goal_li < 0) return -2;

    int plen = 0;
    int cli = goal_li, cx = goal_ix, cy = goal_iy;
    for (;;) {
        if (plen >= max_out) return -3;
        out_pts[3 * plen + 0] = cx;
        out_pts[3 * plen + 1] = cy;
        out_pts[3 * plen + 2] = cli;
        ++plen;
        size_t st = static_cast<size_t>(cli) * n2d + static_cast<size_t>(cx) * static_cast<size_t>(ny) + static_cast<size_t>(cy);
        uint8_t pd = par_d[st];
        if (pd == 255u) break;
        if (pd < 8u) { cx -= DX8[pd]; cy -= DY8[pd]; }
        else { cli = static_cast<int>(pd - 8u); }
    }
    for (int a = 0, b = plen - 1; a < b; ++a, --b) {
        std::swap(out_pts[3 * a + 0], out_pts[3 * b + 0]);
        std::swap(out_pts[3 * a + 1], out_pts[3 * b + 1]);
        std::swap(out_pts[3 * a + 2], out_pts[3 * b + 2]);
    }
    return plen;
}

/* ============================================================================
 * 4. C++20 Zen-4 6-Core Parallel Multi-Seed Negotiated PathFinder +
 *    Continuous Static Verification + Octilinear Push-and-Shove Centering
 * ============================================================================ */
struct PFSeg { int32_t li; double x1, y1, x2, y2; };
struct PFHop { double x, y; };
struct PFConf { int32_t is_via, li; double x, y; };
struct DiskOff { int16_t dx, dy; };

struct PFStaticJob {
    int ix0 = 0, ix1 = 0, iy0 = 0, iy1 = 0;
    int jnx = 0, jny = 0;
    size_t jn2d = 0, jn3d = 0;
    int sx = 0, sy = 0;
    std::vector<int> gxs, gys;
    std::vector<uint8_t> blk_bits, vblk_bits, goal_bits;
    double min_lc = 1.0;
    int dilate = 0;
    /* Pre-baked integer disk masks for zero-sqrt DDA footprint stamping! */
    std::vector<DiskOff> disk_t_seg, disk_v_seg;
};

struct PFDynJob {
    bool routed = false;
    std::vector<PFSeg> segs, best_segs;
    std::vector<PFHop> hvias, best_hvias;
    double pbx0 = 1e9, pby0 = 1e9, pbx1 = -1e9, pby1 = -1e9;
    std::vector<int32_t> t_cells, v_cells;
    int conflicts = 0;
};

static std::vector<DiskOff> make_disk_mask(double radius_mm, double step) {
    int R = static_cast<int>(std::ceil(radius_mm / step));
    double r2 = (radius_mm / step) * (radius_mm / step) + 1e-6;
    std::vector<DiskOff> out;
    out.reserve(static_cast<size_t>((2 * R + 1) * (2 * R + 1)));
    for (int dx = -R; dx <= R; ++dx)
        for (int dy = -R; dy <= R; ++dy)
            if (static_cast<double>(dx * dx + dy * dy) <= r2)
                out.push_back({static_cast<int16_t>(dx), static_cast<int16_t>(dy)});
    return out;
}

struct RasterTask {
    const TurboBoard *tb;
    int nl; const int32_t *layers;
    int nx, ny;
    double xmin, ymin, step, clr, v_clr, v_dia, v_hole, w_ref;
    const CJob *jobs;
    const double *all_goals_xy, *all_ko;
    const int32_t *all_lb_lyrs; const double *all_lb_rects;
    const int32_t *all_lko_lyrs; const double *all_lko_rects;
    PFStaticJob *sjobs;
    int j_start, j_end;
};

static void raster_worker_fn(RasterTask *rt) {
    const TurboBoard *tb = rt->tb;
    const int nl = rt->nl;
    const int32_t *layers = rt->layers;
    const double xmin = rt->xmin, ymin = rt->ymin, step = rt->step;
    const double clr = rt->clr, v_clr = rt->v_clr, v_dia = rt->v_dia, v_hole = rt->v_hole;
    const double v_req = 0.5 * v_dia + v_clr;

    std::vector<uint32_t> ep_p(tb->pads.size() + 1, 0u), ep_v(tb->vias.size() + 1, 0u);
    std::vector<uint32_t> ep_l(tb->lines.size() + 1, 0u), ep_f(tb->fills.size() + 1, 0u);
    uint32_t cur_ep = 0;

    for (int j = rt->j_start; j < rt->j_end; ++j) {
        const CJob &jb = rt->jobs[j];
        PFStaticJob &sj = rt->sjobs[j];
        const int ix0 = sj.ix0, iy0 = sj.iy0, jnx = sj.jnx, jny = sj.jny;
        const size_t jn2d = sj.jn2d;
        const double jxmin = xmin + ix0 * step, jxmax = xmin + sj.ix1 * step;
        const double jymin = ymin + iy0 * step, jymax = ymin + sj.iy1 * step;
        const double req = 0.5 * jb.w + clr;
        const double m_s = std::max(req, v_req) + 1.0;
        const uint32_t ep = ++cur_ep;

        sj.disk_t_seg = make_disk_mask(0.5 * jb.w + 0.5 * rt->w_ref + clr + 0.012, step);
        sj.disk_v_seg = make_disk_mask(0.5 * jb.w + 0.5 * v_dia + v_clr + 0.012, step);

        auto pb_circ = [&](int li, double cx, double cy, double rad) {
            double r = rad + req;
            if (cx + r < jxmin || cx - r > jxmax || cy + r < jymin || cy - r > jymax) return;
            int i0 = clampi(static_cast<int>((cx - r - jxmin) / step) - 1, 0, jnx - 1);
            int i1 = clampi(static_cast<int>((cx + r - jxmin) / step) + 1, 0, jnx - 1);
            int j0 = clampi(static_cast<int>((cy - r - jymin) / step) - 1, 0, jny - 1);
            int j1 = clampi(static_cast<int>((cy + r - jymin) / step) + 1, 0, jny - 1);
            double r2 = r * r; size_t lb = static_cast<size_t>(li) * jn2d;
            for (int ix = i0; ix <= i1; ++ix) {
                double dx = jxmin + ix * step - cx; size_t col = lb + static_cast<size_t>(ix) * static_cast<size_t>(jny);
                for (int iy = j0; iy <= j1; ++iy) {
                    double dy = jymin + iy * step - cy;
                    if (dx * dx + dy * dy <= r2) bit_set(sj.blk_bits.data(), col + static_cast<size_t>(iy));
                }
            }
        };
        auto pb_rect = [&](int li, double rx0, double ry0, double rx1, double ry1) {
            if (rx1 + req < jxmin || rx0 - req > jxmax || ry1 + req < jymin || ry0 - req > jymax) return;
            int i0 = clampi(static_cast<int>((rx0 - req - jxmin) / step) - 1, 0, jnx - 1);
            int i1 = clampi(static_cast<int>((rx1 + req - jxmin) / step) + 1, 0, jnx - 1);
            int j0 = clampi(static_cast<int>((ry0 - req - jymin) / step) - 1, 0, jny - 1);
            int j1 = clampi(static_cast<int>((ry1 + req - jymin) / step) + 1, 0, jny - 1);
            double rx = 0.5 * (rx0 + rx1), ry = 0.5 * (ry0 + ry1), rw = rx1 - rx0, rh = ry1 - ry0, r2 = req * req;
            size_t lb = static_cast<size_t>(li) * jn2d;
            for (int ix = i0; ix <= i1; ++ix) {
                double xm = jxmin + ix * step; size_t col = lb + static_cast<size_t>(ix) * static_cast<size_t>(jny);
                for (int iy = j0; iy <= j1; ++iy)
                    if (rect_pt_dist2(rx, ry, rw, rh, xm, jymin + iy * step) <= r2)
                        bit_set(sj.blk_bits.data(), col + static_cast<size_t>(iy));
            }
        };
        auto pv_circ = [&](double cx, double cy, double r) {
            if (cx + r < jxmin || cx - r > jxmax || cy + r < jymin || cy - r > jymax) return;
            int i0 = clampi(static_cast<int>((cx - r - jxmin) / step) - 1, 0, jnx - 1);
            int i1 = clampi(static_cast<int>((cx + r - jxmin) / step) + 1, 0, jnx - 1);
            int j0 = clampi(static_cast<int>((cy - r - jymin) / step) - 1, 0, jny - 1);
            int j1 = clampi(static_cast<int>((cy + r - jymin) / step) + 1, 0, jny - 1);
            double r2 = r * r;
            for (int ix = i0; ix <= i1; ++ix) {
                double dx = jxmin + ix * step - cx; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(jny);
                for (int iy = j0; iy <= j1; ++iy) {
                    double dy = jymin + iy * step - cy;
                    if (dx * dx + dy * dy <= r2) bit_set(sj.vblk_bits.data(), col + static_cast<size_t>(iy));
                }
            }
        };
        auto pv_rect = [&](double rx0, double ry0, double rx1, double ry1) {
            if (rx1 + v_req < jxmin || rx0 - v_req > jxmax || ry1 + v_req < jymin || ry0 - v_req > jymax) return;
            int i0 = clampi(static_cast<int>((rx0 - v_req - jxmin) / step) - 1, 0, jnx - 1);
            int i1 = clampi(static_cast<int>((rx1 + v_req - jxmin) / step) + 1, 0, jnx - 1);
            int j0 = clampi(static_cast<int>((ry0 - v_req - jymin) / step) - 1, 0, jny - 1);
            int j1 = clampi(static_cast<int>((ry1 + v_req - jymin) / step) + 1, 0, jny - 1);
            double rx = 0.5 * (rx0 + rx1), ry = 0.5 * (ry0 + ry1), rw = rx1 - rx0, rh = ry1 - ry0, r2 = v_req * v_req;
            for (int ix = i0; ix <= i1; ++ix) {
                double xm = jxmin + ix * step; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(jny);
                for (int iy = j0; iy <= j1; ++iy)
                    if (rect_pt_dist2(rx, ry, rw, rh, xm, jymin + iy * step) <= r2)
                        bit_set(sj.vblk_bits.data(), col + static_cast<size_t>(iy));
            }
        };

        for (size_t m = 0; m < tb->m3_holes.size() >> 1; ++m) {
            double hx = tb->m3_holes[2 * m], hy = tb->m3_holes[2 * m + 1];
            for (int li = 0; li < nl; ++li) if (jb.allowed_mask & (1u << li)) pb_circ(li, hx, hy, 2.85);
            pv_circ(hx, hy, 2.95 + 0.5 * v_dia);
        }
        {
            const CSRGrid &g = tb->g_vias;
            int x0 = clampi(static_cast<int>((jxmin - m_s) * g.inv_cell), 0, g.gx - 1);
            int x1 = clampi(static_cast<int>((jxmax + m_s) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((jymin - m_s) * g.inv_cell), 0, g.gy - 1);
            int y1 = clampi(static_cast<int>((jymax + m_s) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int idx = g.idx[k];
                        if (ep_v[idx] == ep) continue; ep_v[idx] = ep;
                        const CVia &v = tb->vias[idx];
                        if (v.net_id != jb.net_id)
                            for (int li = 0; li < nl; ++li) if (jb.allowed_mask & (1u << li)) pb_circ(li, v.x, v.y, 0.5 * v.dia);
                        double rw = 0.5 * (v_hole + v.hole) + 0.33;
                        double rp = (v.net_id != jb.net_id) ? (0.5 * (v_dia + v.dia) + v_clr) : 0.0;
                        pv_circ(v.x, v.y, std::max(rw, rp));
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_pads;
            int x0 = clampi(static_cast<int>((jxmin - m_s) * g.inv_cell), 0, g.gx - 1);
            int x1 = clampi(static_cast<int>((jxmax + m_s) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((jymin - m_s) * g.inv_cell), 0, g.gy - 1);
            int y1 = clampi(static_cast<int>((jymax + m_s) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int idx = g.idx[k];
                        if (ep_p[idx] == ep) continue; ep_p[idx] = ep;
                        const CPad &p = tb->pads[idx];
                        double px0 = p.x - 0.5 * p.w, py0 = p.y - 0.5 * p.h, px1 = p.x + 0.5 * p.w, py1 = p.y + 0.5 * p.h;
                        if (p.net_id == jb.net_id) {
                            /* Strict R1 / G26 via-in-pad guard: forbid hop-vias inside any same-net SMD pad < 1.80 mm2! */
                            if (p.layer != 12 && p.w * p.h < 1.80) {
                                const double pad_r = 0.04;
                                int i0 = clampi(static_cast<int>((px0 - pad_r - jxmin) / step) - 1, 0, jnx - 1);
                                int i1 = clampi(static_cast<int>((px1 + pad_r - jxmin) / step) + 1, 0, jnx - 1);
                                int j0 = clampi(static_cast<int>((py0 - pad_r - jymin) / step) - 1, 0, jny - 1);
                                int j1 = clampi(static_cast<int>((py1 + pad_r - jymin) / step) + 1, 0, jny - 1);
                                for (int ix = i0; ix <= i1; ++ix) {
                                    double xm = jxmin + ix * step;
                                    if (xm < px0 - pad_r || xm > px1 + pad_r) continue;
                                    size_t col = static_cast<size_t>(ix) * static_cast<size_t>(jny);
                                    for (int iy = j0; iy <= j1; ++iy) {
                                        double ym = jymin + iy * step;
                                        if (ym >= py0 - pad_r && ym <= py1 + pad_r)
                                            bit_set(sj.vblk_bits.data(), col + static_cast<size_t>(iy));
                                    }
                                }
                            }
                            continue;
                        }
                        for (int li = 0; li < nl; ++li)
                            if ((jb.allowed_mask & (1u << li)) && (p.layer == 12 || p.layer == layers[li])) pb_rect(li, px0, py0, px1, py1);
                        pv_rect(px0, py0, px1, py1);
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_fills;
            int x0 = clampi(static_cast<int>((jxmin - m_s) * g.inv_cell), 0, g.gx - 1);
            int x1 = clampi(static_cast<int>((jxmax + m_s) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((jymin - m_s) * g.inv_cell), 0, g.gy - 1);
            int y1 = clampi(static_cast<int>((jymax + m_s) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int idx = g.idx[k];
                        if (ep_f[idx] == ep) continue; ep_f[idx] = ep;
                        const CFill &fl = tb->fills[idx];
                        if (fl.net_id == jb.net_id) continue;
                        for (int li = 0; li < nl; ++li)
                            if ((jb.allowed_mask & (1u << li)) && fl.layer == layers[li]) pb_rect(li, fl.x0, fl.y0, fl.x1, fl.y1);
                        if (is_copper_layer(fl.layer)) pv_rect(fl.x0, fl.y0, fl.x1, fl.y1);
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_lines;
            int x0 = clampi(static_cast<int>((jxmin - m_s) * g.inv_cell), 0, g.gx - 1);
            int x1 = clampi(static_cast<int>((jxmax + m_s) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((jymin - m_s) * g.inv_cell), 0, g.gy - 1);
            int y1 = clampi(static_cast<int>((jymax + m_s) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int idx = g.idx[k];
                        if (ep_l[idx] == ep) continue; ep_l[idx] = ep;
                        const CLine &ln = tb->lines[idx];
                        if (ln.net_id == jb.net_id) continue;
                        double mnx = std::min(ln.x1, ln.x2), mxx = std::max(ln.x1, ln.x2);
                        double mny = std::min(ln.y1, ln.y2), mxy = std::max(ln.y1, ln.y2);
                        for (int li = 0; li < nl; ++li) {
                            if (!(jb.allowed_mask & (1u << li)) || ln.layer != layers[li]) continue;
                            double rlt = 0.5 * ln.w + req, rlt2 = rlt * rlt;
                            if (mxx + rlt < jxmin || mnx - rlt > jxmax || mxy + rlt < jymin || mny - rlt > jymax) continue;
                            int i0 = clampi(static_cast<int>((mnx - rlt - jxmin) / step) - 1, 0, jnx - 1);
                            int i1 = clampi(static_cast<int>((mxx + rlt - jxmin) / step) + 1, 0, jnx - 1);
                            size_t lb = static_cast<size_t>(li) * jn2d;
                            for (int ix = i0; ix <= i1; ++ix) {
                                double xm = jxmin + ix * step, yl, yh;
                                seg_col_y_bounds(xm, ln.x1, ln.y1, ln.x2, ln.y2, rlt, yl, yh);
                                if (yh < jymin || yl > jymax) continue;
                                int j0 = clampi(static_cast<int>((yl - jymin) / step) - 1, 0, jny - 1);
                                int j1 = clampi(static_cast<int>((yh - jymin) / step) + 1, 0, jny - 1);
                                size_t col = lb + static_cast<size_t>(ix) * static_cast<size_t>(jny);
                                for (int iy = j0; iy <= j1; ++iy)
                                    if (pt_seg_dist2(xm, jymin + iy * step, ln.x1, ln.y1, ln.x2, ln.y2) <= rlt2)
                                        bit_set(sj.blk_bits.data(), col + static_cast<size_t>(iy));
                            }
                        }
                        double vrt = 0.5 * ln.w + v_req, vrt2 = vrt * vrt;
                        if (mxx + vrt >= jxmin && mnx - vrt <= jxmax && mxy + vrt >= jymin && mny - vrt <= jymax) {
                            int i0 = clampi(static_cast<int>((mnx - vrt - jxmin) / step) - 1, 0, jnx - 1);
                            int i1 = clampi(static_cast<int>((mxx + vrt - jxmin) / step) + 1, 0, jnx - 1);
                            for (int ix = i0; ix <= i1; ++ix) {
                                double xm = jxmin + ix * step, yl, yh;
                                seg_col_y_bounds(xm, ln.x1, ln.y1, ln.x2, ln.y2, vrt, yl, yh);
                                if (yh < jymin || yl > jymax) continue;
                                int j0 = clampi(static_cast<int>((yl - jymin) / step) - 1, 0, jny - 1);
                                int j1 = clampi(static_cast<int>((yh - jymin) / step) + 1, 0, jny - 1);
                                size_t col = static_cast<size_t>(ix) * static_cast<size_t>(jny);
                                for (int iy = j0; iy <= j1; ++iy)
                                    if (pt_seg_dist2(xm, jymin + iy * step, ln.x1, ln.y1, ln.x2, ln.y2) <= vrt2)
                                        bit_set(sj.vblk_bits.data(), col + static_cast<size_t>(iy));
                            }
                        }
                    }
                }
        }
        for (int i = 0; i < jb.n_ko; ++i) {
            const double *r = rt->all_ko + 4 * (jb.ko_off + i);
            for (int li = 0; li < nl; ++li) if (jb.allowed_mask & (1u << li)) pb_rect(li, r[0], r[1], r[2], r[3]);
        }
        for (int i = 0; i < jb.n_lko; ++i) {
            int kl = rt->all_lko_lyrs[jb.lko_off + i];
            const double *r = rt->all_lko_rects + 4 * (jb.lko_off + i);
            for (int li = 0; li < nl; ++li)
                if ((jb.allowed_mask & (1u << li)) && layers[li] == kl) pb_rect(li, r[0], r[1], r[2], r[3]);
            pv_rect(r[0], r[1], r[2], r[3]);
        }
        for (int i = 0; i < jb.n_lb; ++i) {
            int bl = rt->all_lb_lyrs[jb.lb_off + i];
            const double *r = rt->all_lb_rects + 4 * (jb.lb_off + i);
            for (int li = 0; li < nl; ++li) {
                if (layers[li] == bl && (jb.allowed_mask & (1u << li))) {
                    size_t lb = static_cast<size_t>(li) * jn2d;
                    for (int lix = 0; lix < jnx; ++lix) {
                        double xm = jxmin + lix * step; size_t col = lb + static_cast<size_t>(lix) * static_cast<size_t>(jny);
                        for (int liy = 0; liy < jny; ++liy) {
                            double ym = jymin + liy * step;
                            if (xm < r[0] || xm > r[1] || ym < r[2] || ym > r[3]) bit_set(sj.blk_bits.data(), col + static_cast<size_t>(liy));
                        }
                    }
                }
            }
        }
        for (int lix = 0; lix < jnx; ++lix) {
            double xm = jxmin + lix * step; size_t col = static_cast<size_t>(lix) * static_cast<size_t>(jny);
            for (int liy = 0; liy < jny; ++liy) {
                double ym = jymin + liy * step;
                if (xm < 0.72 || xm > tb->board_w - 0.72 || ym < 0.72 || ym > tb->board_h - 0.72)
                    bit_set(sj.vblk_bits.data(), col + static_cast<size_t>(liy));
            }
        }
        /* Own-pad anti-inpad guard: 0.44mm keeps 0.305mm drill outside 0402 solder fillet (0.27+0.152=0.422mm)
         * while allowing L1<->L6 transitions inside stacked Top/Bottom RC filters; foreign QFN pins already block via pv_rect! */
        pv_circ(jb.start_x, jb.start_y, 0.44);
        for (int g = 0; g < jb.n_goals; ++g)
            pv_circ(rt->all_goals_xy[2 * (jb.goal_off + g)], rt->all_goals_xy[2 * (jb.goal_off + g) + 1], 0.44);

        for (int li = 0; li < nl; ++li) {
            if (!(jb.allowed_mask & (1u << li))) continue;
            size_t lb = static_cast<size_t>(li) * jn2d;
            if (jb.start_layer < 0 || layers[li] == jb.start_layer)
                bit_clr(sj.blk_bits.data(), lb + static_cast<size_t>(sj.sx - ix0) * static_cast<size_t>(jny) + static_cast<size_t>(sj.sy - iy0));
            if (jb.goal_layer < 0 || layers[li] == jb.goal_layer) {
                for (int g = 0; g < jb.n_goals; ++g)
                    bit_clr(sj.blk_bits.data(), lb + static_cast<size_t>(sj.gxs[g] - ix0) * static_cast<size_t>(jny) + static_cast<size_t>(sj.gys[g] - iy0));
            }
        }
    }
}

/* Pre-baked integer disk + DDA centerline footprint stamping (ZERO sqrt, ZERO double pt_seg_dist2!) */
static void pf_build_footprint_dda(
    PFDynJob &dj, const PFStaticJob &sj,
    int nl, int nx, int ny, size_t n2d,
    double xmin, double ymin, double inv_step,
    const std::vector<DiskOff> &disk_t_via,
    const std::vector<DiskOff> &disk_v_via,
    uint32_t *ep3, uint32_t &cur_ep3, uint32_t *ep2, uint32_t &cur_ep2
) {
    dj.t_cells.clear();
    dj.v_cells.clear();
    if (!dj.routed) return;

    uint32_t e3 = ++cur_ep3;
    if (e3 == 0) { std::memset(ep3, 0, static_cast<size_t>(nl) * n2d * sizeof(uint32_t)); e3 = ++cur_ep3; }
    uint32_t e2 = ++cur_ep2;
    if (e2 == 0) { std::memset(ep2, 0, n2d * sizeof(uint32_t)); e2 = ++cur_ep2; }

    const auto &dt = sj.disk_t_seg;
    const auto &dv = sj.disk_v_seg;

    for (const PFSeg &sg : dj.segs) {
        int x0 = clampi(static_cast<int>(std::llround((sg.x1 - xmin) * inv_step)), 0, nx - 1);
        int y0 = clampi(static_cast<int>(std::llround((sg.y1 - ymin) * inv_step)), 0, ny - 1);
        int x1 = clampi(static_cast<int>(std::llround((sg.x2 - xmin) * inv_step)), 0, nx - 1);
        int y1 = clampi(static_cast<int>(std::llround((sg.y2 - ymin) * inv_step)), 0, ny - 1);
        int adx = std::abs(x1 - x0), ady = std::abs(y1 - y0);
        int steps = std::max(adx, ady);
        size_t lbase = static_cast<size_t>(sg.li) * n2d;
        for (int s = 0; s <= steps; ++s) {
            int cx = steps ? (x0 + ((x1 - x0) * s + (steps >> 1)) / steps) : x0;
            int cy = steps ? (y0 + ((y1 - y0) * s + (steps >> 1)) / steps) : y0;
            for (const DiskOff &o : dt) {
                int ix = cx + o.dx, iy = cy + o.dy;
                if (static_cast<unsigned>(ix) < static_cast<unsigned>(nx) &&
                    static_cast<unsigned>(iy) < static_cast<unsigned>(ny)) {
                    size_t idx = lbase + static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy);
                    if (ep3[idx] != e3) { ep3[idx] = e3; dj.t_cells.push_back(static_cast<int32_t>(idx)); }
                }
            }
            for (const DiskOff &o : dv) {
                int ix = cx + o.dx, iy = cy + o.dy;
                if (static_cast<unsigned>(ix) < static_cast<unsigned>(nx) &&
                    static_cast<unsigned>(iy) < static_cast<unsigned>(ny)) {
                    size_t idx = static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy);
                    if (ep2[idx] != e2) { ep2[idx] = e2; dj.v_cells.push_back(static_cast<int32_t>(idx)); }
                }
            }
        }
    }
    for (const PFHop &hv : dj.hvias) {
        int cx = clampi(static_cast<int>(std::llround((hv.x - xmin) * inv_step)), 0, nx - 1);
        int cy = clampi(static_cast<int>(std::llround((hv.y - ymin) * inv_step)), 0, ny - 1);
        for (const DiskOff &o : disk_t_via) {
            int ix = cx + o.dx, iy = cy + o.dy;
            if (static_cast<unsigned>(ix) < static_cast<unsigned>(nx) &&
                static_cast<unsigned>(iy) < static_cast<unsigned>(ny)) {
                size_t c2 = static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy);
                for (int li = 0; li < nl; ++li) {
                    size_t idx = static_cast<size_t>(li) * n2d + c2;
                    if (ep3[idx] != e3) { ep3[idx] = e3; dj.t_cells.push_back(static_cast<int32_t>(idx)); }
                }
            }
        }
        for (const DiskOff &o : disk_v_via) {
            int ix = cx + o.dx, iy = cy + o.dy;
            if (static_cast<unsigned>(ix) < static_cast<unsigned>(nx) &&
                static_cast<unsigned>(iy) < static_cast<unsigned>(ny)) {
                size_t idx = static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy);
                if (ep2[idx] != e2) { ep2[idx] = e2; dj.v_cells.push_back(static_cast<int32_t>(idx)); }
            }
        }
    }
}

static inline void pf_apply_stamp(const PFDynJob &dj, uint8_t *occ_t, uint8_t *occ_v, int delta) noexcept {
    if (!dj.routed) return;
    if (delta > 0) {
        for (int32_t c : dj.t_cells) if (occ_t[c] < 255u) ++occ_t[c];
        for (int32_t c : dj.v_cells) if (occ_v[c] < 255u) ++occ_v[c];
    } else {
        for (int32_t c : dj.t_cells) if (occ_t[c] > 0u) --occ_t[c];
        for (int32_t c : dj.v_cells) if (occ_v[c] > 0u) --occ_v[c];
    }
}

/* Exact Pairwise + Continuous Static Conflict Checker ("更准"!) */
static int pf_eval_conflicts_exact(
    const TurboBoard *tb, const int32_t *layers,
    int n_jobs, const CJob *jobs, PFDynJob *djobs,
    double clr_check, double v_clr_check, double static_clr_check,
    double v_dia, double v_hole,
    std::vector<PFConf> &cpts, int &out_cj
) {
    cpts.clear();
    for (int i = 0; i < n_jobs; ++i) djobs[i].conflicts = 0;
    int total_pairs = 0;
    const double wall_req = v_hole + 0.33, wall_req2 = wall_req * wall_req;
    const double vdiff = std::max(wall_req, v_dia + v_clr_check), vdiff2 = vdiff * vdiff;
    const double self_v2 = 0.65 * 0.65;

    for (int a = 0; a < n_jobs; ++a) {
        PFDynJob &sa = djobs[a];
        if (!sa.routed) { sa.conflicts += 10; total_pairs += 10; continue; }
        /* Self double-via */
        for (size_t i = 0; i < sa.hvias.size(); ++i)
            for (size_t k = i + 1; k < sa.hvias.size(); ++k) {
                double dx = sa.hvias[i].x - sa.hvias[k].x, dy = sa.hvias[i].y - sa.hvias[k].y;
                if (dx * dx + dy * dy < self_v2) {
                    sa.conflicts++; total_pairs++;
                    cpts.push_back({1, 0, sa.hvias[k].x, sa.hvias[k].y});
                }
            }
        /* Fast start/end snap-stub static check on every iteration */
        const size_t ns = sa.segs.size();
        for (size_t si = 0; si < ns; ++si) {
            if (si > 1 && si + 2 < ns) continue;
            const PFSeg &sg = sa.segs[si];
            double hx = 0.0, hy = 0.0;
            if (!static_seg_clear(tb, layers[sg.li], jobs[a].net_id, sg.x1, sg.y1, sg.x2, sg.y2, jobs[a].w, static_clr_check, nullptr, &hx, &hy)) {
                sa.conflicts++; total_pairs++;
                cpts.push_back({0, sg.li, hx, hy});
                break;
            }
        }
    }

    for (int a = 0; a < n_jobs; ++a) {
        PFDynJob &sa = djobs[a];
        if (!sa.routed) continue;
        double wa = jobs[a].w; int32_t na = jobs[a].net_id;
        for (int b = a + 1; b < n_jobs; ++b) {
            PFDynJob &sb = djobs[b];
            if (!sb.routed) continue;
            if (sa.pbx1 + 0.8 < sb.pbx0 || sb.pbx1 + 0.8 < sa.pbx0 ||
                sa.pby1 + 0.8 < sb.pby0 || sb.pby1 + 0.8 < sa.pby0) continue;
            bool same_net = (na == jobs[b].net_id);
            double wb = jobs[b].w;
            bool hit = false;
            double vreq2 = same_net ? wall_req2 : vdiff2;
            for (const PFHop &va : sa.hvias)
                for (const PFHop &vb : sb.hvias) {
                    double dx = va.x - vb.x, dy = va.y - vb.y;
                    if (dx * dx + dy * dy < vreq2) {
                        hit = true;
                        cpts.push_back({1, 0, 0.5 * (va.x + vb.x), 0.5 * (va.y + vb.y)});
                    }
                }
            if (!same_net) {
                double sreq = 0.5 * (wa + wb) + clr_check, sreq2 = sreq * sreq;
                for (const PFSeg &s1 : sa.segs) {
                    if (hit) break;
                    double a0 = std::min(s1.x1, s1.x2) - sreq, a1 = std::max(s1.x1, s1.x2) + sreq;
                    double ay0 = std::min(s1.y1, s1.y2) - sreq, ay1 = std::max(s1.y1, s1.y2) + sreq;
                    for (const PFSeg &s2 : sb.segs) {
                        if (s1.li != s2.li) continue;
                        if (a1 < std::min(s2.x1, s2.x2) || std::max(s2.x1, s2.x2) < a0) continue;
                        if (ay1 < std::min(s2.y1, s2.y2) || std::max(s2.y1, s2.y2) < ay0) continue;
                        if (seg_seg_dist2(s1.x1, s1.y1, s1.x2, s1.y2, s2.x1, s2.y1, s2.x2, s2.y2) < sreq2) {
                            hit = true;
                            cpts.push_back({0, s1.li, 0.25 * (s1.x1 + s1.x2 + s2.x1 + s2.x2), 0.25 * (s1.y1 + s1.y2 + s2.y1 + s2.y2)});
                            break;
                        }
                    }
                }
                if (!hit && !sa.hvias.empty()) {
                    double vrq = 0.5 * (v_dia + wb) + v_clr_check, vrq2 = vrq * vrq;
                    for (const PFHop &hv : sa.hvias) {
                        if (hit) break;
                        for (const PFSeg &s2 : sb.segs)
                            if (pt_seg_dist2(hv.x, hv.y, s2.x1, s2.y1, s2.x2, s2.y2) < vrq2) {
                                hit = true; cpts.push_back({1, 0, hv.x, hv.y}); break;
                            }
                    }
                }
                if (!hit && !sb.hvias.empty()) {
                    double vrq = 0.5 * (v_dia + wa) + v_clr_check, vrq2 = vrq * vrq;
                    for (const PFHop &hv : sb.hvias) {
                        if (hit) break;
                        for (const PFSeg &s1 : sa.segs)
                            if (pt_seg_dist2(hv.x, hv.y, s1.x1, s1.y1, s1.x2, s1.y2) < vrq2) {
                                hit = true; cpts.push_back({1, 0, hv.x, hv.y}); break;
                            }
                    }
                }
            }
            if (hit) { sa.conflicts++; sb.conflicts++; total_pairs++; }
        }
    }
    /* Only when pairwise + stub conflicts hit 0, run FULL continuous static verification on ALL interior segments & hop vias! */
    if (total_pairs == 0) {
        for (int a = 0; a < n_jobs; ++a) {
            PFDynJob &sa = djobs[a];
            for (const PFSeg &sg : sa.segs) {
                double hx = 0.0, hy = 0.0;
                if (!static_seg_clear(tb, layers[sg.li], jobs[a].net_id, sg.x1, sg.y1, sg.x2, sg.y2, jobs[a].w, static_clr_check, nullptr, &hx, &hy)) {
                    sa.conflicts++; total_pairs++;
                    cpts.push_back({0, sg.li, hx, hy});
                    break;
                }
            }
            for (const PFHop &hv : sa.hvias) {
                if (!single_via_clear_avx512(tb, hv.x, hv.y, v_dia, v_hole, jobs[a].net_id, static_clr_check, 0.315)) {
                    sa.conflicts++; total_pairs++;
                    cpts.push_back({1, 0, hv.x, hv.y});
                    break;
                }
            }
        }
    }
    int cj = 0;
    for (int i = 0; i < n_jobs; ++i) if (djobs[i].conflicts > 0) ++cj;
    out_cj = cj;
    return total_pairs;
}

/* C++20 Branch-Free Template-Specialized Inner A* Loop! */
template <bool USE_DIL, bool USE_PEN, bool HARD_OCC>
static int pf_route_one_tmpl(
    const CJob &jb, const PFStaticJob &sj, PFDynJob &dj,
    int nl, const int32_t *layers, int nx, int ny, size_t n2d,
    double xmin, double ymin, double step, uint32_t vc_q, double v_hole,
    uint32_t p_fac_q, uint32_t p_via_q, double w_heur,
    const double *all_goals_xy, const uint16_t *g_pen_q,
    const uint8_t *occ_t, const uint16_t *hist_t,
    const uint8_t *occ_v, const uint16_t *hist_v,
    int n_sn_hv, const PFHop *sn_hv,
    uint32_t *dist_q, uint8_t *par_d, uint16_t *ep_arr, uint16_t &cur_ep,
    RadixHeap32 &rh, std::vector<int32_t> &raw_buf
) {
    const int ix0 = sj.ix0, iy0 = sj.iy0, jnx = sj.jnx, jny = sj.jny;
    const size_t jn2d = sj.jn2d;
    const int lsx = sj.sx - ix0, lsy = sj.sy - iy0;
    if (static_cast<unsigned>(lsx) >= static_cast<unsigned>(jnx) ||
        static_cast<unsigned>(lsy) >= static_cast<unsigned>(jny)) return -1;

    if (cur_ep >= 65530u) {
        std::memset(ep_arr, 0, sj.jn3d * sizeof(uint16_t));
        cur_ep = 0;
    }
    cur_ep = static_cast<uint16_t>(cur_ep + 2u);
    const uint16_t ep_open = cur_ep, ep_closed = static_cast<uint16_t>(ep_open + 1u);

    rh.reset();
    uint32_t sl_h_q[MAX_NL], sl_v_q[MAX_NL], sl_d_q[MAX_NL];
    for (int li = 0; li < nl; ++li) {
        /* Law 1: Strict Orthogonal H/V Preferred-Direction Routing (L4/L17=Horiz, L6/L2=Vert, L1=Breakout) */
        double hm = 1.00, vm = 1.00, dm = 1.04;
        const int32_t lyr_id = layers[li];
        if (lyr_id == 17)      { hm = 1.00; vm = 1.38; dm = 1.14; } /* L4 Inner Signal: Horizontal Highway */
        else if (lyr_id == 2)  { hm = 1.38; vm = 1.00; dm = 1.14; } /* L6 Bottom:       Vertical Highway   */
        else if (lyr_id == 16) { hm = 1.00; vm = 1.32; dm = 1.12; } /* L3 fallback:     Horizontal         */
        else if (lyr_id == 1)  { hm = 1.00; vm = 1.05; dm = 1.04; } /* L1 Top:          Local Breakout     */
        sl_h_q[li] = static_cast<uint32_t>(std::llround(step * jb.lcosts[li] * hm * FP_SCALE));
        sl_v_q[li] = static_cast<uint32_t>(std::llround(step * jb.lcosts[li] * vm * FP_SCALE));
        sl_d_q[li] = static_cast<uint32_t>(std::llround(step * 1.4142135623730951 * jb.lcosts[li] * dm * FP_SCALE));
    }
    const uint32_t h_step_q = static_cast<uint32_t>(std::llround(step * sj.min_lc * w_heur * FP_SCALE));
    const uint32_t h_dex_q  = static_cast<uint32_t>(std::llround(step * 0.41421356237309505 * sj.min_lc * w_heur * FP_SCALE));
    const int n_goals = static_cast<int>(sj.gxs.size());
    const int *gxs = sj.gxs.data(), *gys = sj.gys.data();

    for (int li = 0; li < nl; ++li) {
        if (!(jb.allowed_mask & (1u << li))) continue;
        if (jb.start_layer >= 0 && layers[li] != jb.start_layer) continue;
        size_t lidx = static_cast<size_t>(li) * jn2d + static_cast<size_t>(lsx) * static_cast<size_t>(jny) + static_cast<size_t>(lsy);
        uint32_t c0 = static_cast<uint32_t>(200 * li);
        ep_arr[lidx] = ep_open; dist_q[lidx] = c0; par_d[lidx] = 255u;
        uint32_t via_h0 = (jb.goal_layer >= 0 && layers[li] != jb.goal_layer) ? vc_q : 0u;
        uint32_t h0 = h_oct_multi_q(sj.sx, sj.sy, n_goals, gxs, gys, h_step_q, h_dex_q) + via_h0;
        rh.push(c0 + h0, c0, (static_cast<uint32_t>(li) << 24) | (static_cast<uint32_t>(lsx) << 12) | static_cast<uint32_t>(lsy));
    }

    /* Law 2: Anti-Staircase Strong Bend Penalty (0.15mm 45-deg, 0.45mm 90-deg, 2.40mm acute!) */
    static constexpr uint32_t BEND_PEN[5] = {0u, 1500u, 4500u, 24000u, 30000u};
    const uint8_t *blk_bits = sj.blk_bits.data();
    const uint8_t *vblk_bits = sj.vblk_bits.data();
    const uint8_t *goal_bits = sj.goal_bits.data();
    const int dil = sj.dilate;
    const double sn_w2 = (v_hole + 0.335) * (v_hole + 0.335);

    int goal_li = -1, goal_lix = -1, goal_liy = -1;
    int expansions = 0;

    while (!rh.empty()) {
        RNode top = rh.pop();
        uint32_t pk = top.pk;
        int li  = static_cast<int>(pk >> 24);
        int lix = static_cast<int>((pk >> 12) & 0xFFFu);
        int liy = static_cast<int>(pk & 0xFFFu);
        size_t lrem2 = static_cast<size_t>(lix) * static_cast<size_t>(jny) + static_cast<size_t>(liy);
        size_t st_cur = static_cast<size_t>(li) * jn2d + lrem2;
        if (ep_arr[st_cur] == ep_closed || top.g > dist_q[st_cur]) continue;
        ep_arr[st_cur] = ep_closed;
        if (bit_get(goal_bits, lrem2) && (jb.goal_layer < 0 || layers[li] == jb.goal_layer)) {
            goal_li = li; goal_lix = lix; goal_liy = liy; break;
        }
        if (++expansions > 1400000) break;

        const uint8_t prev_d = par_d[st_cur];
        const int gix = ix0 + lix, giy = iy0 + liy;
        const uint32_t sh = sl_h_q[li], sv = sl_v_q[li], sd = sl_d_q[li], gc = top.g;
        const uint32_t layer_rem_via_q = (jb.goal_layer >= 0 && layers[li] != jb.goal_layer) ? vc_q : 0u;
        const size_t glbase = static_cast<size_t>(li) * n2d;
        const size_t llbase = static_cast<size_t>(li) * jn2d;

        for (int d = 0; d < 8; ++d) {
            int dx = DX8[d], dy = DY8[d];
            int nlix = lix + dx, nliy = liy + dy;
            if (static_cast<unsigned>(nlix) >= static_cast<unsigned>(jnx) ||
                static_cast<unsigned>(nliy) >= static_cast<unsigned>(jny)) continue;
            size_t nl2 = static_cast<size_t>(nlix) * static_cast<size_t>(jny) + static_cast<size_t>(nliy);
            size_t nlst = llbase + nl2;
            if (bit_get(blk_bits, nlst)) continue;
            if (dx && dy) {
                if (bit_get(blk_bits, llbase + static_cast<size_t>(lix + dx) * static_cast<size_t>(jny) + static_cast<size_t>(liy)) ||
                    bit_get(blk_bits, llbase + static_cast<size_t>(lix) * static_cast<size_t>(jny) + static_cast<size_t>(liy + dy))) continue;
            }
            if (ep_arr[nlst] == ep_closed) continue;

            int ngix = ix0 + nlix, ngiy = iy0 + nliy;
            size_t gc2 = static_cast<size_t>(ngix) * static_cast<size_t>(ny) + static_cast<size_t>(ngiy);
            size_t gst = glbase + gc2;
            uint8_t ov = occ_t[gst];
            if constexpr (USE_DIL) {
                if (ngix >= dil) { uint8_t v = occ_t[gst - static_cast<size_t>(dil) * static_cast<size_t>(ny)]; if (v > ov) ov = v; }
                if (ngix + dil < nx) { uint8_t v = occ_t[gst + static_cast<size_t>(dil) * static_cast<size_t>(ny)]; if (v > ov) ov = v; }
                if (ngiy >= dil) { uint8_t v = occ_t[gst - static_cast<size_t>(dil)]; if (v > ov) ov = v; }
                if (ngiy + dil < ny) { uint8_t v = occ_t[gst + static_cast<size_t>(dil)]; if (v > ov) ov = v; }
            }
            if constexpr (HARD_OCC) {
                if (ov > 0u) continue;
            }
            uint32_t bp = 0u;
            if (prev_d < 8u) {
                int diff = (d - static_cast<int>(prev_d)) & 7;
                if (diff > 4) diff = 8 - diff;
                bp = BEND_PEN[diff];
            }
            const uint32_t step_c = (dx && dy) ? sd : (dx ? sh : sv);
            uint32_t ng = gc + step_c + bp +
                          (USE_PEN ? static_cast<uint32_t>(g_pen_q[gc2]) : 0u) +
                          (ov ? p_fac_q * static_cast<uint32_t>(ov) : 0u) +
                          static_cast<uint32_t>(hist_t[gst]) * 100u; /* hist_t unit = 0.01mm = 100 FP_SCALE */
            if (ep_arr[nlst] != ep_open || ng < dist_q[nlst]) {
                ep_arr[nlst] = ep_open; dist_q[nlst] = ng; par_d[nlst] = static_cast<uint8_t>(d);
                uint32_t nf = ng + h_oct_multi_q(ngix, ngiy, n_goals, gxs, gys, h_step_q, h_dex_q) + layer_rem_via_q;
                rh.push(nf, ng, (static_cast<uint32_t>(li) << 24) | (static_cast<uint32_t>(nlix) << 12) | static_cast<uint32_t>(nliy));
            }
        }

        if (nl > 1 && !bit_get(vblk_bits, lrem2)) {
            size_t gc2 = static_cast<size_t>(gix) * static_cast<size_t>(ny) + static_cast<size_t>(giy);
            uint8_t ovv = occ_v[gc2];
            bool sn_hit = false;
            if (n_sn_hv > 0) {
                double xm = xmin + gix * step, ym = ymin + giy * step;
                for (int k = 0; k < n_sn_hv; ++k) {
                    double dx = xm - sn_hv[k].x, dy = ym - sn_hv[k].y;
                    if (dx * dx + dy * dy < sn_w2) { sn_hit = true; break; }
                }
            }
            if constexpr (HARD_OCC) {
                if (ovv > 0u || sn_hit) continue;
            }
            uint32_t v_cong = (ovv ? p_via_q * static_cast<uint32_t>(ovv) : 0u) +
                              (sn_hit ? p_via_q * 2u : 0u) +
                              static_cast<uint32_t>(hist_v[gc2]) * 100u;
            for (int nli = 0; nli < nl; ++nli) {
                if (nli == li || !(jb.allowed_mask & (1u << nli))) continue;
                size_t nlst = static_cast<size_t>(nli) * jn2d + lrem2;
                if (bit_get(blk_bits, nlst) || ep_arr[nlst] == ep_closed) continue;
                size_t ngst = static_cast<size_t>(nli) * n2d + gc2;
                uint8_t dov = occ_t[ngst];
                if constexpr (HARD_OCC) { if (dov > 0u) continue; }
                uint32_t ng = gc + vc_q + v_cong + (dov ? p_fac_q * static_cast<uint32_t>(dov) : 0u) +
                              static_cast<uint32_t>(hist_t[ngst]) * 100u;
                if (ep_arr[nlst] != ep_open || ng < dist_q[nlst]) {
                    ep_arr[nlst] = ep_open; dist_q[nlst] = ng; par_d[nlst] = static_cast<uint8_t>(8 + li);
                    uint32_t nvia_h = (jb.goal_layer >= 0 && layers[nli] != jb.goal_layer) ? vc_q : 0u;
                    uint32_t nf = ng + h_oct_multi_q(gix, giy, n_goals, gxs, gys, h_step_q, h_dex_q) + nvia_h;
                    rh.push(nf, ng, (static_cast<uint32_t>(nli) << 24) | (static_cast<uint32_t>(lix) << 12) | static_cast<uint32_t>(liy));
                }
            }
        }
    }

    if (goal_li < 0) return -1;

    raw_buf.clear();
    int cli = goal_li, clix = goal_lix, cliy = goal_liy;
    for (;;) {
        raw_buf.push_back(ix0 + clix);
        raw_buf.push_back(iy0 + cliy);
        raw_buf.push_back(cli);
        size_t st = static_cast<size_t>(cli) * jn2d + static_cast<size_t>(clix) * static_cast<size_t>(jny) + static_cast<size_t>(cliy);
        uint8_t pd = par_d[st];
        if (pd == 255u) break;
        if (pd < 8u) { clix -= DX8[pd]; cliy -= DY8[pd]; }
        else { cli = static_cast<int>(pd - 8u); }
    }
    const int plen = static_cast<int>(raw_buf.size() / 3);
    for (int a = 0, b = plen - 1; a < b; ++a, --b) {
        std::swap(raw_buf[3 * a + 0], raw_buf[3 * b + 0]);
        std::swap(raw_buf[3 * a + 1], raw_buf[3 * b + 1]);
        std::swap(raw_buf[3 * a + 2], raw_buf[3 * b + 2]);
    }

    int end_gx = raw_buf[3 * (plen - 1)], end_gy = raw_buf[3 * (plen - 1) + 1];
    double hit_gx = all_goals_xy[2 * jb.goal_off], hit_gy = all_goals_xy[2 * jb.goal_off + 1];
    for (int g = 0; g < n_goals; ++g) {
        if (gxs[g] == end_gx && gys[g] == end_gy) {
            hit_gx = all_goals_xy[2 * (jb.goal_off + g)];
            hit_gy = all_goals_xy[2 * (jb.goal_off + g) + 1];
            break;
        }
    }

    dj.segs.clear(); dj.hvias.clear();
    dj.pbx0 = 1e9; dj.pby0 = 1e9; dj.pbx1 = -1e9; dj.pby1 = -1e9;
    int rs = 0;
    while (rs < plen) {
        int li = raw_buf[3 * rs + 2], re = rs;
        while (re + 1 < plen && raw_buf[3 * (re + 1) + 2] == li) ++re;
        if (re + 1 < plen) {
            PFHop hv{ std::round((xmin + raw_buf[3 * re] * step) * 10000.0) / 10000.0,
                      std::round((ymin + raw_buf[3 * re + 1] * step) * 10000.0) / 10000.0 };
            dj.hvias.push_back(hv);
            dj.pbx0 = std::min(dj.pbx0, hv.x); dj.pbx1 = std::max(dj.pbx1, hv.x);
            dj.pby0 = std::min(dj.pby0, hv.y); dj.pby1 = std::max(dj.pby1, hv.y);
        }
        /* Start directly from start_xy -> g1 (length <= 0.08mm inside pad/via), keeping all interior runs
         * 100% grid-aligned with ZERO 180-deg hairpin stubs and ZERO long-segment tilt drift! */
        double px = (rs == 0) ? jb.start_x : (std::round((xmin + raw_buf[3 * rs] * step) * 10000.0) / 10000.0);
        double py = (rs == 0) ? jb.start_y : (std::round((ymin + raw_buf[3 * rs + 1] * step) * 10000.0) / 10000.0);
        for (int k = rs + 1; k <= re; ++k) {
            bool emit = (k == re) || (rs == 0 && k == rs + 1) || (re == plen - 1 && k == re - 1);
            if (!emit) {
                int dx1 = raw_buf[3 * k] - raw_buf[3 * (k - 1)], dy1 = raw_buf[3 * k + 1] - raw_buf[3 * (k - 1) + 1];
                int dx2 = raw_buf[3 * (k + 1)] - raw_buf[3 * k], dy2 = raw_buf[3 * (k + 1) + 1] - raw_buf[3 * k + 1];
                if (dx1 * dy2 != dy1 * dx2) emit = true;
            }
            if (emit) {
                double qx = (k == plen - 1) ? hit_gx : (std::round((xmin + raw_buf[3 * k] * step) * 10000.0) / 10000.0);
                double qy = (k == plen - 1) ? hit_gy : (std::round((ymin + raw_buf[3 * k + 1] * step) * 10000.0) / 10000.0);
                if ((qx - px) * (qx - px) + (qy - py) * (qy - py) > 1e-8) {
                    dj.segs.push_back({li, px, py, qx, qy});
                    dj.pbx0 = std::min({dj.pbx0, px, qx}); dj.pbx1 = std::max({dj.pbx1, px, qx});
                    dj.pby0 = std::min({dj.pby0, py, qy}); dj.pby1 = std::max({dj.pby1, py, qy});
                    px = qx; py = qy;
                }
            }
        }
        rs = re + 1;
    }
    dj.routed = true;
    return 0;
}

static int pf_route_dispatch(
    const CJob &jb, const PFStaticJob &sj, PFDynJob &dj,
    int nl, const int32_t *layers, int nx, int ny, size_t n2d,
    double xmin, double ymin, double step, uint32_t vc_q, bool use_pen, double v_hole,
    uint32_t p_fac_q, uint32_t p_via_q, double w_heur, bool hard_occ,
    const double *all_goals_xy, const uint16_t *g_pen_q,
    const uint8_t *occ_t, const uint16_t *hist_t,
    const uint8_t *occ_v, const uint16_t *hist_v,
    int n_sn_hv, const PFHop *sn_hv,
    uint32_t *dist_q, uint8_t *par_d, uint16_t *ep_arr, uint16_t &cur_ep,
    RadixHeap32 &rh, std::vector<int32_t> &raw_buf
) {
    const bool d = (sj.dilate > 0);
    if (!hard_occ) {
        if (!d && use_pen)  return pf_route_one_tmpl<false, true,  false>(jb, sj, dj, nl, layers, nx, ny, n2d, xmin, ymin, step, vc_q, v_hole, p_fac_q, p_via_q, w_heur, all_goals_xy, g_pen_q, occ_t, hist_t, occ_v, hist_v, n_sn_hv, sn_hv, dist_q, par_d, ep_arr, cur_ep, rh, raw_buf);
        if (d  && use_pen)  return pf_route_one_tmpl<true,  true,  false>(jb, sj, dj, nl, layers, nx, ny, n2d, xmin, ymin, step, vc_q, v_hole, p_fac_q, p_via_q, w_heur, all_goals_xy, g_pen_q, occ_t, hist_t, occ_v, hist_v, n_sn_hv, sn_hv, dist_q, par_d, ep_arr, cur_ep, rh, raw_buf);
        if (!d && !use_pen) return pf_route_one_tmpl<false, false, false>(jb, sj, dj, nl, layers, nx, ny, n2d, xmin, ymin, step, vc_q, v_hole, p_fac_q, p_via_q, w_heur, all_goals_xy, g_pen_q, occ_t, hist_t, occ_v, hist_v, n_sn_hv, sn_hv, dist_q, par_d, ep_arr, cur_ep, rh, raw_buf);
        return                     pf_route_one_tmpl<true,  false, false>(jb, sj, dj, nl, layers, nx, ny, n2d, xmin, ymin, step, vc_q, v_hole, p_fac_q, p_via_q, w_heur, all_goals_xy, g_pen_q, occ_t, hist_t, occ_v, hist_v, n_sn_hv, sn_hv, dist_q, par_d, ep_arr, cur_ep, rh, raw_buf);
    } else {
        if (!d) return pf_route_one_tmpl<false, true, true>(jb, sj, dj, nl, layers, nx, ny, n2d, xmin, ymin, step, vc_q, v_hole, p_fac_q, p_via_q, w_heur, all_goals_xy, g_pen_q, occ_t, hist_t, occ_v, hist_v, n_sn_hv, sn_hv, dist_q, par_d, ep_arr, cur_ep, rh, raw_buf);
        return         pf_route_one_tmpl<true,  true, true>(jb, sj, dj, nl, layers, nx, ny, n2d, xmin, ymin, step, vc_q, v_hole, p_fac_q, p_via_q, w_heur, all_goals_xy, g_pen_q, occ_t, hist_t, occ_v, hist_v, n_sn_hv, sn_hv, dist_q, par_d, ep_arr, cur_ep, rh, raw_buf);
    }
}

/* ============================================================================
 * Stage 3: Native C++20 Museum-Grade Aesthetic Sculptor (Laws 4, 5, 6)
 *   Pass 3A: Octilinear Rubber-Band Pull-Tight (0-staircase 1-seg/2-seg LOS)
 *   Pass 3B: Adaptive Exact-45.000° Corner Miter / Chamfer (zero sharp 90° bends)
 *   Pass 3C: Multi-Scale Aesthetic Parallel Bus Spreader (up to 0.55mm spacing)
 * ============================================================================ */
struct PFStage3Ctx {
    const TurboBoard *tb;
    const int32_t *layers;
    int n_jobs;
    const CJob *jobs;
    PFDynJob *djobs;
    const double *all_ko;
    const int32_t *all_lko_lyrs;
    const double *all_lko_rects;
    const int32_t *all_lb_lyrs;
    const double *all_lb_rects;
    double clr_gate;
    double v_clr_gate;
    double v_dia;
};

static inline double round4(double v) noexcept {
    return std::round(v * 10000.0) / 10000.0;
}

static inline void refresh_job_bbox(PFDynJob &dj) noexcept {
    double x0 = 1e9, x1 = -1e9, y0 = 1e9, y1 = -1e9;
    for (const PFSeg &s : dj.best_segs) {
        x0 = std::min(x0, std::min(s.x1, s.x2));
        x1 = std::max(x1, std::max(s.x1, s.x2));
        y0 = std::min(y0, std::min(s.y1, s.y2));
        y1 = std::max(y1, std::max(s.y1, s.y2));
    }
    for (const PFHop &h : dj.best_hvias) {
        x0 = std::min(x0, h.x); x1 = std::max(x1, h.x);
        y0 = std::min(y0, h.y); y1 = std::max(y1, h.y);
    }
    dj.pbx0 = x0; dj.pbx1 = x1; dj.pby0 = y0; dj.pby1 = y1;
}

static inline bool is_obtuse_or_90_ok(double dx1, double dy1, double dx2, double dy2) noexcept {
    double l1 = std::hypot(dx1, dy1), l2 = std::hypot(dx2, dy2);
    if (l1 < 1e-6 || l2 < 1e-6) return true;
    /* Interior bend >= 90 deg <=> turn angle <= 90 deg <=> dot(u1, u2) >= 0 */
    return (dx1 * dx2 + dy1 * dy2) >= -1e-3 * l1 * l2;
}

static inline bool is_strict_octilinear_seg(const PFSeg &s) noexcept {
    double adx = std::fabs(s.x2 - s.x1), ady = std::fabs(s.y2 - s.y1);
    double L = std::hypot(adx, ady);
    if (L < 1e-5) return true;
    /* Within 0.05 deg (sin(0.05 deg) = 0.000873) AND within 0.25um rounding floor */
    double tol_hv = 0.00085 * L + 0.00025;
    if (ady <= tol_hv || adx <= tol_hv) return true;
    /* Exact 45 deg: |adx - ady| * sqrt(0.5) <= tol_hv */
    return std::fabs(adx - ady) * 0.7071067811865475 <= tol_hv;
}

static double eval_seg_min_clearance(
    const PFStage3Ctx &ctx, int job_idx, const PFSeg &sg, double fail_fast_thresh = -1e9
) noexcept {
    const TurboBoard *tb = ctx.tb;
    const CJob &jb = ctx.jobs[job_idx];
    const int32_t nid = jb.net_id;
    const int32_t lyr = ctx.layers[sg.li];
    const double wa = jb.w;
    const double haw = 0.5 * wa;

    /* 1) Board outline safety margin (0.50mm JLCEDA copper-to-edge rule) */
    double min_edge = std::min({
        sg.x1, sg.x2, tb->board_w - sg.x1, tb->board_w - sg.x2,
        sg.y1, sg.y2, tb->board_h - sg.y1, tb->board_h - sg.y2
    }) - haw;
    if (min_edge < 0.50) return -999.0;

    /* 2) Job-specific layer bounding boxes (lb_rects: [x_lo, x_hi, y_lo, y_hi]) */
    for (int i = 0; i < jb.n_lb; ++i) {
        if (ctx.all_lb_lyrs[jb.lb_off + i] == lyr) {
            const double *r = ctx.all_lb_rects + 4 * (jb.lb_off + i);
            if (sg.x1 < r[0] || sg.x1 > r[1] || sg.y1 < r[2] || sg.y1 > r[3] ||
                sg.x2 < r[0] || sg.x2 > r[1] || sg.y2 < r[2] || sg.y2 > r[3])
                return -999.0;
        }
    }

    double min_g = 999.0;

    /* 3) M3 mounting holes (2.85mm radius keepout) */
    const size_t n_m3 = tb->m3_holes.size() >> 1;
    for (size_t m = 0; m < n_m3; ++m) {
        double hx = tb->m3_holes[2 * m], hy = tb->m3_holes[2 * m + 1];
        double g = std::sqrt(pt_seg_dist2(hx, hy, sg.x1, sg.y1, sg.x2, sg.y2)) - 2.85 - haw;
        if (g < min_g) min_g = g;
        if (min_g < fail_fast_thresh) return min_g;
    }

    /* 4) Job keepout rectangles (all-layer ko_rects & per-layer lko_rects: [rx0, ry0, rx1, ry1]) */
    for (int i = 0; i < jb.n_ko; ++i) {
        const double *r = ctx.all_ko + 4 * (jb.ko_off + i);
        double g = std::sqrt(rect_seg_dist2(0.5 * (r[0] + r[2]), 0.5 * (r[1] + r[3]),
                                            r[2] - r[0], r[3] - r[1], sg.x1, sg.y1, sg.x2, sg.y2)) - haw;
        if (g < min_g) min_g = g;
        if (min_g < fail_fast_thresh) return min_g;
    }
    for (int i = 0; i < jb.n_lko; ++i) {
        if (ctx.all_lko_lyrs[jb.lko_off + i] == lyr) {
            const double *r = ctx.all_lko_rects + 4 * (jb.lko_off + i);
            double g = std::sqrt(rect_seg_dist2(0.5 * (r[0] + r[2]), 0.5 * (r[1] + r[3]),
                                                r[2] - r[0], r[3] - r[1], sg.x1, sg.y1, sg.x2, sg.y2)) - haw;
            if (g < min_g) min_g = g;
            if (min_g < fail_fast_thresh) return min_g;
        }
    }

    /* 5) Static board geometry (vias, pads, lines, fills) with per-net effective_clr */
    double sg_stat = 999.0;
    static_seg_clear(tb, lyr, nid, sg.x1, sg.y1, sg.x2, sg.y2, wa, ctx.clr_gate, &sg_stat);
    if (sg_stat < min_g) min_g = sg_stat;
    if (min_g < fail_fast_thresh) return min_g;

    /* 6) Dynamic batch sibling jobs' segments & hop vias */
    const double pad_bb = haw + 0.90;
    const double ax0 = std::min(sg.x1, sg.x2) - pad_bb, ax1 = std::max(sg.x1, sg.x2) + pad_bb;
    const double ay0 = std::min(sg.y1, sg.y2) - pad_bb, ay1 = std::max(sg.y1, sg.y2) + pad_bb;
    for (int b = 0; b < ctx.n_jobs; ++b) {
        if (b == job_idx || ctx.jobs[b].net_id == nid || !ctx.djobs[b].routed) continue;
        const PFDynJob &db = ctx.djobs[b];
        if (ax1 < db.pbx0 || db.pbx1 < ax0 || ay1 < db.pby0 || db.pby1 < ay0) continue;
        const double wb = ctx.jobs[b].w;
        const double ec = tb->effective_clr(nid, ctx.jobs[b].net_id, ctx.clr_gate);
        const double extra = ec - ctx.clr_gate;
        for (const PFSeg &s2 : db.best_segs) {
            if (s2.li != sg.li) continue;
            double d2 = seg_seg_dist2(sg.x1, sg.y1, sg.x2, sg.y2, s2.x1, s2.y1, s2.x2, s2.y2);
            double g = std::sqrt(d2) - 0.5 * (wa + wb) - extra;
            if (g < min_g) {
                min_g = g;
                if (min_g < fail_fast_thresh) return min_g;
            }
        }
        if (!db.best_hvias.empty()) {
            const double vec = tb->effective_clr(nid, ctx.jobs[b].net_id, ctx.v_clr_gate);
            const double vextra = vec - ctx.clr_gate;
            for (const PFHop &hv : db.best_hvias) {
                double d2 = pt_seg_dist2(hv.x, hv.y, sg.x1, sg.y1, sg.x2, sg.y2);
                double g = std::sqrt(d2) - 0.5 * (wa + ctx.v_dia) - vextra;
                if (g < min_g) {
                    min_g = g;
                    if (min_g < fail_fast_thresh) return min_g;
                }
            }
        }
    }
    return min_g;
}

static void pf_merge_collinear_segs(std::vector<PFSeg> &segs) {
    std::vector<PFSeg> out;
    out.reserve(segs.size());
    for (const PFSeg &s : segs) {
        double len = std::hypot(s.x2 - s.x1, s.y2 - s.y1);
        if (len < 1e-4) continue;
        if (!out.empty()) {
            PFSeg &p = out.back();
            if (p.li == s.li && std::hypot(p.x2 - s.x1, p.y2 - s.y1) < 1e-3) {
                double dx1 = p.x2 - p.x1, dy1 = p.y2 - p.y1;
                double dx2 = s.x2 - s.x1, dy2 = s.y2 - s.y1;
                double l1 = std::hypot(dx1, dy1);
                double dot = (dx1 * dx2 + dy1 * dy2) / (l1 * len);
                double cross = std::fabs(dx1 * dy2 - dy1 * dx2) / (l1 * len);
                if (dot > 0.9999 && cross < 1e-3) {
                    p.x2 = s.x2; p.y2 = s.y2;
                    continue;
                }
            }
        }
        out.push_back(s);
    }
    segs.swap(out);
}

static int pf_pull_tight_run(
    const PFStage3Ctx &ctx, int job_idx, int32_t li,
    std::vector<std::pair<double, double>> &pts, bool reverse_sweep
) {
    if (pts.size() < 3) return 0;
    if (reverse_sweep) std::reverse(pts.begin(), pts.end());

    const int m = static_cast<int>(pts.size()) - 1;
    std::vector<std::pair<double, double>> res;
    res.reserve(pts.size());
    res.push_back(pts[0]);

    auto segs_self_cross = [&](const std::vector<std::pair<double, double>> &chain,
                               int b_idx, const PFSeg *cands, int nc) -> bool {
        /* Reject if candidate shortcut properly crosses already-emitted or remaining non-adjacent segments */
        int n_em = static_cast<int>(chain.size());
        for (int k = 0; k < nc; ++k) {
            for (int e = 0; e + 2 < n_em; ++e) {
                if (segs_intersect(cands[k].x1, cands[k].y1, cands[k].x2, cands[k].y2,
                                   chain[e].first, chain[e].second, chain[e + 1].first, chain[e + 1].second))
                    return true;
            }
            for (int r = b_idx + 1; r < m; ++r) {
                if (segs_intersect(cands[k].x1, cands[k].y1, cands[k].x2, cands[k].y2,
                                   pts[r].first, pts[r].second, pts[r + 1].first, pts[r + 1].second))
                    return true;
            }
        }
        return false;
    };

    int cuts = 0;
    int a = 0;
    while (a < m) {
        const double ax = res.back().first, ay = res.back().second;
        const bool has_prev = (res.size() >= 2);
        const double pdx = has_prev ? (ax - res[res.size() - 2].first) : 0.0;
        const double pdy = has_prev ? (ay - res[res.size() - 2].second) : 0.0;

        bool jumped = false;
        /* Precompute prefix path lengths from a to m for fast gain checks */
        double cur_len_ab = 0.0;
        std::vector<double> cum_len(static_cast<size_t>(m - a + 1), 0.0);
        for (int k = a; k < m; ++k) {
            cur_len_ab += std::hypot(pts[k + 1].first - pts[k].first, pts[k + 1].second - pts[k].second);
            cum_len[static_cast<size_t>(k + 1 - a)] = cur_len_ab;
        }

        for (int b = m; b >= a + 2; --b) {
            const double bx = pts[b].first, by = pts[b].second;
            const double dx = bx - ax, dy = by - ay;
            const double adx = std::fabs(dx), ady = std::fabs(dy);
            const double old_len = cum_len[static_cast<size_t>(b - a)];
            const int old_segs = b - a;
            const bool has_next = (b < m);
            const double ndx = has_next ? (pts[b + 1].first - bx) : 0.0;
            const double ndy = has_next ? (pts[b + 1].second - by) : 0.0;

            struct Cand { PFSeg s[2]; int n; double len; double score; };
            Cand best_c{};
            bool found = false;
            best_c.score = -1e18;

            auto try_cand = [&](const PFSeg *cs, int nc, double clen, bool is_90_fallback) {
                /* Must genuinely simplify (fewer segments, shorter length, or smooth out 90 deg into 45 deg) */
                if (nc >= old_segs && clen >= old_len - 0.015) return;
                if (is_90_fallback && !(nc < old_segs && (old_segs >= 3 || old_len - clen > 0.12))) return;
                if (has_prev && !is_obtuse_or_90_ok(pdx, pdy, cs[0].x2 - cs[0].x1, cs[0].y2 - cs[0].y1)) return;
                if (has_next && !is_obtuse_or_90_ok(cs[nc - 1].x2 - cs[nc - 1].x1, cs[nc - 1].y2 - cs[nc - 1].y1, ndx, ndy)) return;
                if (nc == 2 && !is_obtuse_or_90_ok(cs[0].x2 - cs[0].x1, cs[0].y2 - cs[0].y1,
                                                   cs[1].x2 - cs[1].x1, cs[1].y2 - cs[1].y1)) return;
                if (segs_self_cross(res, b, cs, nc)) return;

                double mg = 999.0;
                for (int k = 0; k < nc; ++k) {
                    double g = eval_seg_min_clearance(ctx, job_idx, cs[k], ctx.clr_gate);
                    if (g < ctx.clr_gate) return;
                    if (g < mg) mg = g;
                }
                /* Prefer: fewer segs > shorter length > tangent continuity (merges bend) > wider clearance */
                int tangent_bonus = 0;
                if (has_prev) {
                    double l1 = std::hypot(pdx, pdy), l2 = std::hypot(cs[0].x2 - cs[0].x1, cs[0].y2 - cs[0].y1);
                    if (l1 > 1e-5 && l2 > 1e-5 && (pdx * (cs[0].x2 - cs[0].x1) + pdy * (cs[0].y2 - cs[0].y1)) / (l1 * l2) > 0.999)
                        ++tangent_bonus;
                }
                if (has_next) {
                    double l1 = std::hypot(cs[nc - 1].x2 - cs[nc - 1].x1, cs[nc - 1].y2 - cs[nc - 1].y1), l2 = std::hypot(ndx, ndy);
                    if (l1 > 1e-5 && l2 > 1e-5 && ((cs[nc - 1].x2 - cs[nc - 1].x1) * ndx + (cs[nc - 1].y2 - cs[nc - 1].y1) * ndy) / (l1 * l2) > 0.999)
                        ++tangent_bonus;
                }
                double sc = -4.0 * nc - 2.0 * clen + 1.2 * tangent_bonus + 0.35 * std::min(mg, 0.70)
                            - (is_90_fallback ? 3.5 : 0.0);
                if (!found || sc > best_c.score) {
                    found = true;
                    best_c.n = nc; best_c.len = clen; best_c.score = sc;
                    for (int k = 0; k < nc; ++k) best_c.s[k] = cs[k];
                }
            };

            /* 1) Exact 1-segment octilinear LOS (H, V, or exact 45-deg) */
            if (adx < 1e-4 || ady < 1e-4 || std::fabs(adx - ady) < 1e-3) {
                PFSeg c1[1] = {{li, ax, ay, bx, by}};
                try_cand(c1, 1, std::hypot(dx, dy), false);
            } else {
                /* 2) Exact 2-segment Golden Octilinear Doglegs (45° + H/V, and H/V + 45°) */
                double d = std::min(adx, ady);
                double sx = (dx >= 0.0) ? 1.0 : -1.0;
                double sy = (dy >= 0.0) ? 1.0 : -1.0;
                double dlen = d * 1.4142135623730951 + std::fabs(adx - ady);

                double q1x = round4(ax + sx * d), q1y = round4(ay + sy * d);
                if (std::hypot(q1x - ax, q1y - ay) > 1e-3 && std::hypot(bx - q1x, by - q1y) > 1e-3) {
                    PFSeg c2a[2] = {{li, ax, ay, q1x, q1y}, {li, q1x, q1y, bx, by}};
                    try_cand(c2a, 2, dlen, false);
                }
                double q2x = round4(bx - sx * d), q2y = round4(by - sy * d);
                if (std::hypot(q2x - ax, q2y - ay) > 1e-3 && std::hypot(bx - q2x, by - q2y) > 1e-3) {
                    PFSeg c2b[2] = {{li, ax, ay, q2x, q2y}, {li, q2x, q2y, bx, by}};
                    try_cand(c2b, 2, dlen, false);
                }
                /* 3) Fallback 90° L-shape ONLY if both 45° doglegs are blocked (Pass 3B miters it!) */
                if (!found && old_segs >= 3) {
                    double llen = adx + ady;
                    PFSeg c2c[2] = {{li, ax, ay, bx, ay}, {li, bx, ay, bx, by}};
                    try_cand(c2c, 2, llen, true);
                    PFSeg c2d[2] = {{li, ax, ay, ax, by}, {li, ax, by, bx, by}};
                    try_cand(c2d, 2, llen, true);
                }
            }

            if (found) {
                if (best_c.n == 2) res.push_back({best_c.s[0].x2, best_c.s[0].y2});
                res.push_back({bx, by});
                cuts += (old_segs - best_c.n);
                a = b;
                jumped = true;
                break;
            }
        }
        if (!jumped) {
            res.push_back(pts[a + 1]);
            ++a;
        }
    }

    if (reverse_sweep) std::reverse(res.begin(), res.end());
    pts.swap(res);
    return cuts;
}

static void pf_pull_tight_octilinear(const PFStage3Ctx &ctx, int &out_before, int &out_after) {
    out_before = 0;
    for (int j = 0; j < ctx.n_jobs; ++j) out_before += static_cast<int>(ctx.djobs[j].best_segs.size());

    for (int pass = 0; pass < 3; ++pass) {
        const bool rev = (pass == 1);
        int pass_changes = 0;
        for (int j = 0; j < ctx.n_jobs; ++j) {
            PFDynJob &dj = ctx.djobs[j];
            if (!dj.routed || dj.best_segs.size() < 2) continue;
            pf_merge_collinear_segs(dj.best_segs);
            const int ns = static_cast<int>(dj.best_segs.size());
            if (ns < 2) continue;

            std::vector<PFSeg> new_segs;
            new_segs.reserve(dj.best_segs.size());
            int idx = 0;
            bool modified = false;
            while (idx < ns) {
                int end = idx + 1;
                while (end < ns &&
                       dj.best_segs[end].li == dj.best_segs[end - 1].li &&
                       std::hypot(dj.best_segs[end].x1 - dj.best_segs[end - 1].x2,
                                  dj.best_segs[end].y1 - dj.best_segs[end - 1].y2) < 1e-3) {
                    ++end;
                }
                int run_n = end - idx;
                int32_t li = dj.best_segs[idx].li;
                if (run_n >= 2) {
                    std::vector<std::pair<double, double>> pts;
                    pts.reserve(static_cast<size_t>(run_n + 1));
                    pts.push_back({dj.best_segs[idx].x1, dj.best_segs[idx].y1});
                    for (int k = idx; k < end; ++k) pts.push_back({dj.best_segs[k].x2, dj.best_segs[k].y2});
                    int old_n = static_cast<int>(pts.size());
                    int c = pf_pull_tight_run(ctx, j, li, pts, rev);
                    if (c > 0 || static_cast<int>(pts.size()) != old_n) {
                        modified = true;
                        pass_changes += std::max(1, c);
                    }
                    for (size_t k = 0; k + 1 < pts.size(); ++k) {
                        new_segs.push_back({li, pts[k].first, pts[k].second, pts[k + 1].first, pts[k + 1].second});
                    }
                } else {
                    new_segs.push_back(dj.best_segs[idx]);
                }
                idx = end;
            }
            if (modified) {
                pf_merge_collinear_segs(new_segs);
                dj.best_segs.swap(new_segs);
                refresh_job_bbox(dj);
            }
        }
        if (pass_changes == 0 && pass >= 1) break;
    }

    out_after = 0;
    for (int j = 0; j < ctx.n_jobs; ++j) out_after += static_cast<int>(ctx.djobs[j].best_segs.size());
}

static int pf_miter_90_to_45(const PFStage3Ctx &ctx) {
    static constexpr double CHAMS[7] = {0.48, 0.36, 0.26, 0.18, 0.12, 0.08, 0.055};
    static constexpr double DCHAMS[6] = {0.32, 0.24, 0.17, 0.12, 0.08, 0.05};
    int miter_cnt = 0;
    for (int j = 0; j < ctx.n_jobs; ++j) {
        PFDynJob &dj = ctx.djobs[j];
        if (!dj.routed || dj.best_segs.size() < 2) continue;
        std::vector<PFSeg> out;
        out.reserve(dj.best_segs.size() + 8);
        bool modified = false;

        for (size_t i = 0; i < dj.best_segs.size(); ++i) {
            PFSeg cur = dj.best_segs[i];
            if (!out.empty()) {
                PFSeg &prev = out.back();
                if (prev.li == cur.li && std::hypot(prev.x2 - cur.x1, prev.y2 - cur.y1) < 1e-4) {
                    double dx1 = prev.x2 - prev.x1, dy1 = prev.y2 - prev.y1;
                    double dx2 = cur.x2 - cur.x1, dy2 = cur.y2 - cur.y1;
                    double adx1 = std::fabs(dx1), ady1 = std::fabs(dy1);
                    double adx2 = std::fabs(dx2), ady2 = std::fabs(dy2);
                    double l1 = std::hypot(dx1, dy1), l2 = std::hypot(dx2, dy2);
                    bool prev_h = (ady1 < 1e-4 && adx1 > 0.10);
                    bool prev_v = (adx1 < 1e-4 && ady1 > 0.10);
                    bool cur_h  = (ady2 < 1e-4 && adx2 > 0.10);
                    bool cur_v  = (adx2 < 1e-4 && ady2 > 0.10);
                    bool prev_d = (!prev_h && !prev_v && std::fabs(adx1 - ady1) <= 0.002 * l1 + 0.001 && adx1 > 0.08);
                    bool cur_d  = (!cur_h  && !cur_v  && std::fabs(adx2 - ady2) <= 0.002 * l2 + 0.001 && adx2 > 0.08);

                    if ((prev_h && cur_v) || (prev_v && cur_h)) {
                        double c_max = round4(std::min({0.42 * l1, 0.42 * l2, 0.52}));
                        if (c_max >= 0.055) {
                            double ux1 = prev_h ? (dx1 > 0.0 ? 1.0 : -1.0) : 0.0;
                            double uy1 = prev_v ? (dy1 > 0.0 ? 1.0 : -1.0) : 0.0;
                            double ux2 = cur_h  ? (dx2 > 0.0 ? 1.0 : -1.0) : 0.0;
                            double uy2 = cur_v  ? (dy2 > 0.0 ? 1.0 : -1.0) : 0.0;
                            double cx = prev.x2, cy = prev.y2;

                            double c_try[8];
                            int nt = 0;
                            c_try[nt++] = c_max;
                            for (double ch : CHAMS) {
                                if (ch < c_max - 0.012) c_try[nt++] = ch;
                            }
                            for (int ti = 0; ti < nt; ++ti) {
                                double c = round4(c_try[ti]);
                                if (c < 0.055) continue;
                                double p1x = round4(cx - ux1 * c), p1y = round4(cy - uy1 * c);
                                double p2x = round4(cx + ux2 * c), p2y = round4(cy + uy2 * c);
                                PFSeg mseg{cur.li, p1x, p1y, p2x, p2y};
                                if (is_strict_octilinear_seg(mseg) &&
                                    eval_seg_min_clearance(ctx, j, mseg, ctx.clr_gate) >= ctx.clr_gate) {
                                    prev.x2 = p1x; prev.y2 = p1y;
                                    cur.x1  = p2x; cur.y1  = p2y;
                                    out.push_back(mseg);
                                    ++miter_cnt;
                                    modified = true;
                                    break;
                                }
                            }
                        }
                    } else if (prev_d && cur_d && std::fabs(dx1 * dx2 + dy1 * dy2) <= 0.04 * l1 * l2) {
                        /* Flatten +45 deg <-> -45 deg 90-deg sharp diagonal peak (/\) into H or V plateau (/-\) */
                        double k_max = round4(std::min({0.38 * adx1, 0.38 * adx2, 0.36}));
                        if (k_max >= 0.045) {
                            double s1x = (dx1 > 0.0 ? 1.0 : -1.0), s1y = (dy1 > 0.0 ? 1.0 : -1.0);
                            double s2x = (dx2 > 0.0 ? 1.0 : -1.0), s2y = (dy2 > 0.0 ? 1.0 : -1.0);
                            double cx = prev.x2, cy = prev.y2;

                            double k_try[7];
                            int nt = 0;
                            k_try[nt++] = k_max;
                            for (double kd : DCHAMS) {
                                if (kd < k_max - 0.012) k_try[nt++] = kd;
                            }
                            for (int ti = 0; ti < nt; ++ti) {
                                double k = round4(k_try[ti]);
                                if (k < 0.045) continue;
                                double p1x = round4(cx - s1x * k), p1y = round4(cy - s1y * k);
                                double p2x = round4(cx + s2x * k), p2y = round4(cy + s2y * k);
                                PFSeg mseg{cur.li, p1x, p1y, p2x, p2y};
                                if (std::hypot(p2x - p1x, p2y - p1y) >= 0.06 &&
                                    is_strict_octilinear_seg(mseg) &&
                                    is_obtuse_or_90_ok(p1x - prev.x1, p1y - prev.y1, p2x - p1x, p2y - p1y) &&
                                    is_obtuse_or_90_ok(p2x - p1x, p2y - p1y, cur.x2 - p2x, cur.y2 - p2y) &&
                                    eval_seg_min_clearance(ctx, j, mseg, ctx.clr_gate) >= ctx.clr_gate) {
                                    prev.x2 = p1x; prev.y2 = p1y;
                                    cur.x1  = p2x; cur.y1  = p2y;
                                    out.push_back(mseg);
                                    ++miter_cnt;
                                    modified = true;
                                    break;
                                }
                            }
                        }
                    }
                }
            }
            out.push_back(cur);
        }
        if (modified) {
            pf_merge_collinear_segs(out);
            dj.best_segs.swap(out);
            refresh_job_bbox(dj);
        }
    }
    return miter_cnt;
}

static int pf_prune_micro_bumps(const PFStage3Ctx &ctx) {
    /* Flatten 2- or 3-segment short zig-zag / trapezoidal detours into 1 direct octilinear line when clear! */
    int flattened = 0;
    for (int pass = 0; pass < 2; ++pass) {
        int pass_fix = 0;
        for (int j = 0; j < ctx.n_jobs; ++j) {
            PFDynJob &dj = ctx.djobs[j];
            if (!dj.routed || dj.best_segs.size() < 2) continue;
            std::vector<PFSeg> &segs = dj.best_segs;
            std::vector<PFSeg> out;
            out.reserve(segs.size());
            bool modified = false;
            const size_t ns = segs.size();
            auto cand_self_cross = [&](const PFSeg &c, size_t skip_end_idx) -> bool {
                for (size_t e = 0; e + 1 < out.size(); ++e) {
                    if (out[e].li == c.li && segs_intersect(c.x1, c.y1, c.x2, c.y2, out[e].x1, out[e].y1, out[e].x2, out[e].y2))
                        return true;
                }
                for (size_t r = skip_end_idx + 1; r < ns; ++r) {
                    if (segs[r].li == c.li && segs_intersect(c.x1, c.y1, c.x2, c.y2, segs[r].x1, segs[r].y1, segs[r].x2, segs[r].y2))
                        return true;
                }
                return false;
            };
            size_t i = 0;
            while (i < ns) {
                bool did = false;
                /* Try bridging segs[i..i+2] (3 segs -> 1 direct octilinear line) */
                if (i + 2 < ns && segs[i].li == segs[i + 1].li && segs[i + 1].li == segs[i + 2].li &&
                    std::hypot(segs[i].x2 - segs[i + 1].x1, segs[i].y2 - segs[i + 1].y1) < 1e-4 &&
                    std::hypot(segs[i + 1].x2 - segs[i + 2].x1, segs[i + 1].y2 - segs[i + 2].y1) < 1e-4) {
                    double lmid = std::hypot(segs[i + 1].x2 - segs[i + 1].x1, segs[i + 1].y2 - segs[i + 1].y1);
                    if (lmid <= 0.45) {
                        PFSeg cand{segs[i].li, segs[i].x1, segs[i].y1, segs[i + 2].x2, segs[i + 2].y2};
                        if (is_strict_octilinear_seg(cand) &&
                            std::hypot(cand.x2 - cand.x1, cand.y2 - cand.y1) > 1e-4 &&
                            !cand_self_cross(cand, i + 3)) {
                            bool ok = true;
                            if (!out.empty() && out.back().li == cand.li &&
                                std::hypot(out.back().x2 - cand.x1, out.back().y2 - cand.y1) < 1e-4) {
                                ok = is_obtuse_or_90_ok(out.back().x2 - out.back().x1, out.back().y2 - out.back().y1,
                                                        cand.x2 - cand.x1, cand.y2 - cand.y1);
                            }
                            if (ok && i + 3 < ns && segs[i + 3].li == cand.li &&
                                std::hypot(cand.x2 - segs[i + 3].x1, cand.y2 - segs[i + 3].y1) < 1e-4) {
                                ok = is_obtuse_or_90_ok(cand.x2 - cand.x1, cand.y2 - cand.y1,
                                                        segs[i + 3].x2 - segs[i + 3].x1, segs[i + 3].y2 - segs[i + 3].y1);
                            }
                            if (ok && eval_seg_min_clearance(ctx, j, cand, ctx.clr_gate) >= ctx.clr_gate) {
                                out.push_back(cand);
                                i += 3;
                                ++pass_fix;
                                modified = true;
                                did = true;
                            }
                        }
                    }
                }
                /* Try bridging segs[i..i+1] (2 segs -> 1 direct octilinear line when collinear/diagonal aligns cleanly) */
                if (!did && i + 1 < ns && segs[i].li == segs[i + 1].li &&
                    std::hypot(segs[i].x2 - segs[i + 1].x1, segs[i].y2 - segs[i + 1].y1) < 1e-4) {
                    double lmin = std::min(
                        std::hypot(segs[i].x2 - segs[i].x1, segs[i].y2 - segs[i].y1),
                        std::hypot(segs[i + 1].x2 - segs[i + 1].x1, segs[i + 1].y2 - segs[i + 1].y1)
                    );
                    if (lmin <= 0.35) {
                        PFSeg cand{segs[i].li, segs[i].x1, segs[i].y1, segs[i + 1].x2, segs[i + 1].y2};
                        if (is_strict_octilinear_seg(cand) &&
                            std::hypot(cand.x2 - cand.x1, cand.y2 - cand.y1) > 1e-4 &&
                            !cand_self_cross(cand, i + 2)) {
                            bool ok = true;
                            if (!out.empty() && out.back().li == cand.li &&
                                std::hypot(out.back().x2 - cand.x1, out.back().y2 - cand.y1) < 1e-4) {
                                ok = is_obtuse_or_90_ok(out.back().x2 - out.back().x1, out.back().y2 - out.back().y1,
                                                        cand.x2 - cand.x1, cand.y2 - cand.y1);
                            }
                            if (ok && i + 2 < ns && segs[i + 2].li == cand.li &&
                                std::hypot(cand.x2 - segs[i + 2].x1, cand.y2 - segs[i + 2].y1) < 1e-4) {
                                ok = is_obtuse_or_90_ok(cand.x2 - cand.x1, cand.y2 - cand.y1,
                                                        segs[i + 2].x2 - segs[i + 2].x1, segs[i + 2].y2 - segs[i + 2].y1);
                            }
                            if (ok && eval_seg_min_clearance(ctx, j, cand, ctx.clr_gate) >= ctx.clr_gate) {
                                out.push_back(cand);
                                i += 2;
                                ++pass_fix;
                                modified = true;
                                did = true;
                            }
                        }
                    }
                }
                if (!did) {
                    out.push_back(segs[i]);
                    ++i;
                }
            }
            if (modified) {
                pf_merge_collinear_segs(out);
                dj.best_segs.swap(out);
                refresh_job_bbox(dj);
            }
        }
        flattened += pass_fix;
        if (pass_fix == 0) break;
    }
    return flattened;
}

static int pf_push_shove_center(const PFStage3Ctx &ctx) {
    /* Multi-Scale Aesthetic Parallel Bus Spreader:
     * Smoothly spreads interior H/V rails up to 0.55mm symmetric spacing while sliding
     * adjacent V/H or exact-45° rails along their exact octilinear lines! */
    static constexpr double DELTAS[10] = {
        -0.28, -0.16, -0.09, -0.045, -0.020, 0.020, 0.045, 0.09, 0.16, 0.28
    };
    int shifts = 0;
    for (int pass = 0; pass < 4; ++pass) {
        int pass_shifts = 0;
        const bool rev_jobs = ((pass & 1) != 0);
        for (int jj = 0; jj < ctx.n_jobs; ++jj) {
            const int j = rev_jobs ? (ctx.n_jobs - 1 - jj) : jj;
            PFDynJob &dj = ctx.djobs[j];
            if (!dj.routed) continue;
            auto &segs = dj.best_segs;
            const int ns = static_cast<int>(segs.size());
            if (ns < 3) continue;
            bool job_mod = false;

            for (int i = 1; i < ns - 1; ++i) {
                PFSeg &prev = segs[i - 1], &cur = segs[i], &next = segs[i + 1];
                if (prev.li != cur.li || next.li != cur.li) continue;
                if (std::fabs(prev.x2 - cur.x1) > 1e-4 || std::fabs(prev.y2 - cur.y1) > 1e-4) continue;
                if (std::fabs(cur.x2 - next.x1) > 1e-4 || std::fabs(cur.y2 - next.y1) > 1e-4) continue;

                bool is_h = (std::fabs(cur.y1 - cur.y2) < 1e-4 && std::fabs(cur.x2 - cur.x1) > 0.16);
                bool is_v = (std::fabs(cur.x1 - cur.x2) < 1e-4 && std::fabs(cur.y2 - cur.y1) > 0.16);
                if (!is_h && !is_v) continue;

                double base_g = std::min({
                    eval_seg_min_clearance(ctx, j, prev),
                    eval_seg_min_clearance(ctx, j, cur),
                    eval_seg_min_clearance(ctx, j, next),
                });
                if (base_g > 0.55) continue; /* Already >= 0.55mm luxury corridor spacing! */

                const double old_len = std::hypot(prev.x2 - prev.x1, prev.y2 - prev.y1)
                                     + std::hypot(cur.x2  - cur.x1,  cur.y2  - cur.y1)
                                     + std::hypot(next.x2 - next.x1, next.y2 - next.y1);
                double best_g = base_g;
                PFSeg best_p = prev, best_c = cur, best_n = next;

                for (double d : DELTAS) {
                    PFSeg tp = prev, tc = cur, tn = next;
                    if (is_h) {
                        double pdx = prev.x2 - prev.x1, pdy = prev.y2 - prev.y1;
                        double ndx = next.x2 - next.x1, ndy = next.y2 - next.y1;
                        double shift_x1 = 0.0, shift_x2 = 0.0;
                        if (std::fabs(pdx) < 1e-4) shift_x1 = 0.0;
                        else if (std::fabs(std::fabs(pdx) - std::fabs(pdy)) < 1.5e-3 && std::fabs(pdy) > 1e-4)
                            shift_x1 = (pdx / pdy) * d;
                        else continue;
                        if (std::fabs(ndx) < 1e-4) shift_x2 = 0.0;
                        else if (std::fabs(std::fabs(ndx) - std::fabs(ndy)) < 1.5e-3 && std::fabs(ndy) > 1e-4)
                            shift_x2 = (ndx / ndy) * d;
                        else continue;
                        tp.x2 = round4(prev.x2 + shift_x1);
                        tp.y2 = round4(prev.y2 + d);
                        tc.x1 = tp.x2; tc.y1 = tp.y2;
                        tc.x2 = round4(cur.x2 + shift_x2);
                        tc.y2 = tp.y2;
                        tn.x1 = tc.x2; tn.y1 = tc.y2;
                        if ((tc.x2 - tc.x1) * (cur.x2 - cur.x1) <= 0.006) continue;
                        if (std::fabs(tc.x2 - tc.x1) < 0.08) continue;
                        if ((tp.y2 - tp.y1) * pdy <= 0.002 || (tn.y2 - tn.y1) * ndy <= 0.002) continue;
                        if (std::hypot(tp.x2 - tp.x1, tp.y2 - tp.y1) < 0.06 ||
                            std::hypot(tn.x2 - tn.x1, tn.y2 - tn.y1) < 0.06) continue;
                    } else {
                        double pdx = prev.x2 - prev.x1, pdy = prev.y2 - prev.y1;
                        double ndx = next.x2 - next.x1, ndy = next.y2 - next.y1;
                        double shift_y1 = 0.0, shift_y2 = 0.0;
                        if (std::fabs(pdy) < 1e-4) shift_y1 = 0.0;
                        else if (std::fabs(std::fabs(pdx) - std::fabs(pdy)) < 1.5e-3 && std::fabs(pdx) > 1e-4)
                            shift_y1 = (pdy / pdx) * d;
                        else continue;
                        if (std::fabs(ndy) < 1e-4) shift_y2 = 0.0;
                        else if (std::fabs(std::fabs(ndx) - std::fabs(ndy)) < 1.5e-3 && std::fabs(ndx) > 1e-4)
                            shift_y2 = (ndy / ndx) * d;
                        else continue;
                        tp.x2 = round4(prev.x2 + d);
                        tp.y2 = round4(prev.y2 + shift_y1);
                        tc.x1 = tp.x2; tc.y1 = tp.y2;
                        tc.x2 = tp.x2;
                        tc.y2 = round4(cur.y2 + shift_y2);
                        tn.x1 = tc.x2; tn.y1 = tc.y2;
                        if ((tc.y2 - tc.y1) * (cur.y2 - cur.y1) <= 0.006) continue;
                        if (std::fabs(tc.y2 - tc.y1) < 0.08) continue;
                        if ((tp.x2 - tp.x1) * pdx <= 0.002 || (tn.x2 - tn.x1) * ndx <= 0.002) continue;
                        if (std::hypot(tp.x2 - tp.x1, tp.y2 - tp.y1) < 0.06 ||
                            std::hypot(tn.x2 - tn.x1, tn.y2 - tn.y1) < 0.06) continue;
                    }
                    double new_len = std::hypot(tp.x2 - tp.x1, tp.y2 - tp.y1)
                                   + std::hypot(tc.x2 - tc.x1, tc.y2 - tc.y1)
                                   + std::hypot(tn.x2 - tn.x1, tn.y2 - tn.y1);
                    if (new_len > old_len + 0.35) continue;

                    double req_beat = std::max(ctx.clr_gate, best_g + 0.004);
                    double gp = eval_seg_min_clearance(ctx, j, tp, req_beat);
                    if (gp < req_beat) continue;
                    double gc = eval_seg_min_clearance(ctx, j, tc, req_beat);
                    if (gc < req_beat) continue;
                    double gn = eval_seg_min_clearance(ctx, j, tn, req_beat);
                    if (gn < req_beat) continue;
                    double g = std::min({gp, gc, gn});
                    if (g > best_g + 0.004) {
                        best_g = g; best_p = tp; best_c = tc; best_n = tn;
                    }
                }
                if (best_g > base_g + 0.004) {
                    prev = best_p; cur = best_c; next = best_n;
                    job_mod = true;
                    ++pass_shifts;
                }
            }
            if (job_mod) refresh_job_bbox(dj);
        }
        shifts += pass_shifts;
        if (pass_shifts == 0) break;
    }
    return shifts;
}

static int pf_enforce_octilinear_ends(const PFStage3Ctx &ctx) {
    /* Tier-1 Correct-by-Construction: eliminates arbitrary-angle off-grid pad-snap stubs
     * either by exact vertex-sliding onto neighbor H/V/45° axis or by exact 2-seg octilinear dogleg! */
    int fixed = 0;
    for (int j = 0; j < ctx.n_jobs; ++j) {
        PFDynJob &dj = ctx.djobs[j];
        if (!dj.routed || dj.best_segs.empty()) continue;
        bool job_mod = false;

        /* Pass A: Slide shared vertex between a non-octilinear segment and an adjacent H/V segment */
        for (int pass = 0; pass < 2; ++pass) {
            auto &segs = dj.best_segs;
            const int ns = static_cast<int>(segs.size());
            for (int i = 0; i < ns; ++i) {
                if (is_strict_octilinear_seg(segs[i])) continue;
                /* Try sliding the end connecting to i+1 (if same layer & contiguous) */
                if (i + 1 < ns && segs[i + 1].li == segs[i].li &&
                    std::hypot(segs[i].x2 - segs[i + 1].x1, segs[i].y2 - segs[i + 1].y1) < 1e-4 &&
                    is_strict_octilinear_seg(segs[i + 1])) {
                    PFSeg &a = segs[i], &b = segs[i + 1];
                    double px = a.x1, py = a.y1, qx = b.x2, qy = b.y2;
                    double bdx = b.x2 - b.x1, bdy = b.y2 - b.y1;
                    std::vector<std::pair<double, double>> cpts;
                    if (std::fabs(bdy) < 1e-4) {
                        /* b is Horizontal at y = b.y1: slide vertex X along y = b.y1 */
                        double dy0 = std::fabs(b.y1 - py);
                        cpts.push_back({round4(px), b.y1});
                        if (dy0 > 0.005) {
                            cpts.push_back({round4(px + dy0), b.y1});
                            cpts.push_back({round4(px - dy0), b.y1});
                        }
                    } else if (std::fabs(bdx) < 1e-4) {
                        /* b is Vertical at x = b.x1: slide vertex Y along x = b.x1 */
                        double dx0 = std::fabs(b.x1 - px);
                        cpts.push_back({b.x1, round4(py)});
                        if (dx0 > 0.005) {
                            cpts.push_back({b.x1, round4(py + dx0)});
                            cpts.push_back({b.x1, round4(py - dx0)});
                        }
                    }
                    double best_sc = -1e18;
                    PFSeg ba = a, bb = b;
                    for (const auto &[vx, vy] : cpts) {
                        if (std::hypot(vx - px, vy - py) < 0.004 || std::hypot(qx - vx, qy - vy) < 0.004) continue;
                        PFSeg ta{a.li, px, py, vx, vy}, tb2{b.li, vx, vy, qx, qy};
                        if (!is_strict_octilinear_seg(ta) || !is_strict_octilinear_seg(tb2)) continue;
                        if (!is_obtuse_or_90_ok(vx - px, vy - py, qx - vx, qy - vy)) continue;
                        if (i > 0 && segs[i - 1].li == a.li &&
                            std::hypot(segs[i - 1].x2 - px, segs[i - 1].y2 - py) < 1e-4 &&
                            !is_obtuse_or_90_ok(segs[i - 1].x2 - segs[i - 1].x1, segs[i - 1].y2 - segs[i - 1].y1, vx - px, vy - py))
                            continue;
                        if (i + 2 < ns && segs[i + 2].li == b.li &&
                            std::hypot(qx - segs[i + 2].x1, qy - segs[i + 2].y1) < 1e-4 &&
                            !is_obtuse_or_90_ok(qx - vx, qy - vy, segs[i + 2].x2 - segs[i + 2].x1, segs[i + 2].y2 - segs[i + 2].y1))
                            continue;
                        double ga = eval_seg_min_clearance(ctx, j, ta, ctx.clr_gate);
                        if (ga < ctx.clr_gate) continue;
                        double gb = eval_seg_min_clearance(ctx, j, tb2, ctx.clr_gate);
                        if (gb < ctx.clr_gate) continue;
                        double len = std::hypot(vx - px, vy - py) + std::hypot(qx - vx, qy - vy);
                        double sc = -len + 0.1 * std::min(ga, gb);
                        if (sc > best_sc) { best_sc = sc; ba = ta; bb = tb2; }
                    }
                    if (best_sc > -1e17) {
                        a = ba; b = bb; ++fixed; job_mod = true; continue;
                    }
                }
                /* Symmetrically try sliding start vertex connecting from i-1 */
                if (i > 0 && segs[i - 1].li == segs[i].li &&
                    std::hypot(segs[i - 1].x2 - segs[i].x1, segs[i - 1].y2 - segs[i].y1) < 1e-4 &&
                    is_strict_octilinear_seg(segs[i - 1])) {
                    PFSeg &p = segs[i - 1], &a = segs[i];
                    double px = p.x1, py = p.y1, qx = a.x2, qy = a.y2;
                    double pdx = p.x2 - p.x1, pdy = p.y2 - p.y1;
                    std::vector<std::pair<double, double>> cpts;
                    if (std::fabs(pdy) < 1e-4) {
                        double dy0 = std::fabs(qy - p.y2);
                        cpts.push_back({round4(qx), p.y2});
                        if (dy0 > 0.005) {
                            cpts.push_back({round4(qx + dy0), p.y2});
                            cpts.push_back({round4(qx - dy0), p.y2});
                        }
                    } else if (std::fabs(pdx) < 1e-4) {
                        double dx0 = std::fabs(qx - p.x2);
                        cpts.push_back({p.x2, round4(qy)});
                        if (dx0 > 0.005) {
                            cpts.push_back({p.x2, round4(qy + dx0)});
                            cpts.push_back({p.x2, round4(qy - dx0)});
                        }
                    }
                    double best_sc = -1e18;
                    PFSeg bp = p, ba = a;
                    for (const auto &[vx, vy] : cpts) {
                        if (std::hypot(vx - px, vy - py) < 0.004 || std::hypot(qx - vx, qy - vy) < 0.004) continue;
                        PFSeg tp{p.li, px, py, vx, vy}, ta{a.li, vx, vy, qx, qy};
                        if (!is_strict_octilinear_seg(tp) || !is_strict_octilinear_seg(ta)) continue;
                        if (!is_obtuse_or_90_ok(vx - px, vy - py, qx - vx, qy - vy)) continue;
                        if (i - 1 > 0 && segs[i - 2].li == p.li &&
                            std::hypot(segs[i - 2].x2 - px, segs[i - 2].y2 - py) < 1e-4 &&
                            !is_obtuse_or_90_ok(segs[i - 2].x2 - segs[i - 2].x1, segs[i - 2].y2 - segs[i - 2].y1, vx - px, vy - py))
                            continue;
                        if (i + 1 < ns && segs[i + 1].li == a.li &&
                            std::hypot(qx - segs[i + 1].x1, qy - segs[i + 1].y1) < 1e-4 &&
                            !is_obtuse_or_90_ok(qx - vx, qy - vy, segs[i + 1].x2 - segs[i + 1].x1, segs[i + 1].y2 - segs[i + 1].y1))
                            continue;
                        double gp = eval_seg_min_clearance(ctx, j, tp, ctx.clr_gate);
                        if (gp < ctx.clr_gate) continue;
                        double ga = eval_seg_min_clearance(ctx, j, ta, ctx.clr_gate);
                        if (ga < ctx.clr_gate) continue;
                        double len = std::hypot(vx - px, vy - py) + std::hypot(qx - vx, qy - vy);
                        double sc = -len + 0.1 * std::min(gp, ga);
                        if (sc > best_sc) { best_sc = sc; bp = tp; ba = ta; }
                    }
                    if (best_sc > -1e17) {
                        p = bp; a = ba; ++fixed; job_mod = true;
                    }
                }
            }
        }

        /* Pass B: Split any remaining non-octilinear segment into an exact 2-seg octilinear dogleg */
        std::vector<PFSeg> out;
        out.reserve(dj.best_segs.size() + 4);
        const int ns2 = static_cast<int>(dj.best_segs.size());
        for (int i = 0; i < ns2; ++i) {
            const PFSeg &sg = dj.best_segs[i];
            if (is_strict_octilinear_seg(sg)) {
                out.push_back(sg);
                continue;
            }
            double x1 = round4(sg.x1), y1 = round4(sg.y1), x2 = round4(sg.x2), y2 = round4(sg.y2);
            double dx = x2 - x1, dy = y2 - y1, adx = std::fabs(dx), ady = std::fabs(dy);
            double sx = (dx >= 0.0) ? 1.0 : -1.0, sy = (dy >= 0.0) ? 1.0 : -1.0;

            std::pair<double, double> mids[4];
            if (adx > ady) {
                mids[0] = {round4(x1 + sx * ady), y2};
                mids[1] = {round4(x2 - sx * ady), y1};
                mids[2] = {x2, y1};
                mids[3] = {x1, y2};
            } else {
                mids[0] = {x2, round4(y1 + sy * adx)};
                mids[1] = {x1, round4(y2 - sy * adx)};
                mids[2] = {x1, y2};
                mids[3] = {x2, y1};
            }
            bool has_prev = (!out.empty() && out.back().li == sg.li &&
                             std::hypot(out.back().x2 - sg.x1, out.back().y2 - sg.y1) < 1e-4);
            bool has_next = (i + 1 < ns2 && dj.best_segs[i + 1].li == sg.li &&
                             std::hypot(sg.x2 - dj.best_segs[i + 1].x1, sg.y2 - dj.best_segs[i + 1].y1) < 1e-4);

            bool replaced = false;
            double old_g = eval_seg_min_clearance(ctx, j, sg);
            double gate = std::min(ctx.clr_gate, std::max(0.201, old_g - 0.001));
            for (int m = 0; m < 4; ++m) {
                double mx = mids[m].first, my = mids[m].second;
                if (std::hypot(mx - x1, my - y1) < 0.002 || std::hypot(x2 - mx, y2 - my) < 0.002) continue;
                PFSeg s0{sg.li, x1, y1, mx, my}, s1{sg.li, mx, my, x2, y2};
                if (!is_strict_octilinear_seg(s0) || !is_strict_octilinear_seg(s1)) continue;
                if (!is_obtuse_or_90_ok(mx - x1, my - y1, x2 - mx, y2 - my)) continue;
                if (has_prev && !is_obtuse_or_90_ok(out.back().x2 - out.back().x1, out.back().y2 - out.back().y1, mx - x1, my - y1))
                    continue;
                if (has_next && !is_obtuse_or_90_ok(x2 - mx, y2 - my, dj.best_segs[i + 1].x2 - dj.best_segs[i + 1].x1, dj.best_segs[i + 1].y2 - dj.best_segs[i + 1].y1))
                    continue;
                if (eval_seg_min_clearance(ctx, j, s0, gate) >= gate &&
                    eval_seg_min_clearance(ctx, j, s1, gate) >= gate) {
                    out.push_back(s0);
                    out.push_back(s1);
                    replaced = true;
                    ++fixed;
                    job_mod = true;
                    break;
                }
            }
            if (!replaced) out.push_back(sg);
        }
        if (job_mod) {
            pf_merge_collinear_segs(out);
            dj.best_segs.swap(out);
            refresh_job_bbox(dj);
        }
    }
    return fixed;
}

struct alignas(64) SeedTask {
    const TurboBoard *tb;
    int nl; const int32_t *layers;
    int nx, ny; size_t n2d, n3d, max_jn3d;
    double xmin, ymin, step, clr, clr_check, v_clr, v_clr_check, via_cost, v_hole, v_dia, w_ref;
    bool use_pen;
    int n_jobs; const CJob *jobs; const PFStaticJob *sjobs;
    const double *all_goals_xy; const uint16_t *g_pen_q;
    const std::vector<DiskOff> *disk_t_via, *disk_v_via;
    int max_iters, verbose;
    double p_init, p_mult, p_max, h_inc;
    uint32_t seed;
    std::atomic<int> *solved_flag;
    int best_pairs = (1 << 30);
    int iters_done = 0;
    std::vector<PFConf> best_cpts;
    std::vector<int> best_conf_jobs;
    std::vector<PFDynJob> djobs;
};

static void seed_worker_fn(SeedTask *st) {
    const int n_jobs = st->n_jobs, nl = st->nl, nx = st->nx, ny = st->ny;
    const size_t n2d = st->n2d, n3d = st->n3d;
    const double inv_step = 1.0 / st->step;
    const CJob *jobs = st->jobs;
    const PFStaticJob *sjobs = st->sjobs;
    st->djobs.resize(static_cast<size_t>(n_jobs));
    PFDynJob *djobs = st->djobs.data();

    /* Compact L2/L3-friendly working buffers (3.2x smaller than v1!) */
    std::vector<uint8_t>  occ_t(n3d, 0u), occ_v(n2d, 0u);
    std::vector<uint16_t> hist_t(n3d, 0u), hist_v(n2d, 0u);
    std::vector<uint32_t> ep3(n3d, 0u), ep2(n2d, 0u);
    std::vector<uint32_t> dist_q(st->max_jn3d, 0u);
    std::vector<uint8_t>  par_d(st->max_jn3d, 255u);
    std::vector<uint16_t> ep_arr(st->max_jn3d, 0u);
    uint16_t cur_ep = 0;
    uint32_t cur_ep3 = 0, cur_ep2 = 0;
    RadixHeap32 rh;
    std::vector<int32_t> raw_buf;
    std::vector<PFConf> cpts;
    std::vector<int> order(static_cast<size_t>(n_jobs));
    PFHop sn_hv[64];
    uint32_t rng = st->seed;
    const uint32_t vc_q = static_cast<uint32_t>(std::llround(st->via_cost * FP_SCALE));
    const double static_clr_gate = std::max(0.2008, st->clr_check);

    auto save_best = [&]() {
        for (int i = 0; i < n_jobs; ++i) {
            djobs[i].best_segs = djobs[i].segs;
            djobs[i].best_hvias = djobs[i].hvias;
        }
        st->best_cpts = cpts;
        st->best_conf_jobs.clear();
        for (int i = 0; i < n_jobs; ++i)
            if (djobs[i].conflicts > 0 || !djobs[i].routed) st->best_conf_jobs.push_back(i);
    };
    auto restore_best = [&]() {
        for (int i = 0; i < n_jobs; ++i) {
            djobs[i].segs = djobs[i].best_segs;
            djobs[i].hvias = djobs[i].best_hvias;
            djobs[i].routed = (!djobs[i].segs.empty() || !djobs[i].hvias.empty());
            djobs[i].pbx0 = 1e9; djobs[i].pby0 = 1e9; djobs[i].pbx1 = -1e9; djobs[i].pby1 = -1e9;
            for (const PFSeg &sg : djobs[i].segs) {
                djobs[i].pbx0 = std::min({djobs[i].pbx0, sg.x1, sg.x2});
                djobs[i].pbx1 = std::max({djobs[i].pbx1, sg.x1, sg.x2});
                djobs[i].pby0 = std::min({djobs[i].pby0, sg.y1, sg.y2});
                djobs[i].pby1 = std::max({djobs[i].pby1, sg.y1, sg.y2});
            }
        }
    };

    auto reroute_job = [&](int j, double pf_val, double pvf_val, double wh_val, bool hard_fl) {
        int32_t nid = jobs[j].net_id;
        int nsn = 0;
        for (int k = 0; k < n_jobs; ++k) {
            if (djobs[k].routed && jobs[k].net_id == nid) {
                pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), -1);
                if (k != j)
                    for (const PFHop &hv : djobs[k].hvias) if (nsn < 64) sn_hv[nsn++] = hv;
            }
        }
        uint32_t pf_q  = static_cast<uint32_t>(std::llround(pf_val * FP_SCALE));
        uint32_t pvf_q = static_cast<uint32_t>(std::llround(pvf_val * FP_SCALE));
        int rc = pf_route_dispatch(
            jobs[j], sjobs[j], djobs[j], nl, st->layers, nx, ny, n2d,
            st->xmin, st->ymin, st->step, vc_q, st->use_pen, st->v_hole,
            pf_q, pvf_q, wh_val, hard_fl, st->all_goals_xy, st->g_pen_q,
            occ_t.data(), hist_t.data(), occ_v.data(), hist_v.data(),
            nsn, sn_hv, dist_q.data(), par_d.data(), ep_arr.data(), cur_ep, rh, raw_buf
        );
        if (rc == 0)
            pf_build_footprint_dda(djobs[j], sjobs[j], nl, nx, ny, n2d, st->xmin, st->ymin, inv_step,
                                   *st->disk_t_via, *st->disk_v_via, ep3.data(), cur_ep3, ep2.data(), cur_ep2);
        for (int k = 0; k < n_jobs; ++k)
            if (djobs[k].routed && jobs[k].net_id == nid) pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), +1);
    };

    for (int i = 0; i < n_jobs; ++i) order[i] = i;
    if (rng > 0) {
        for (int i = n_jobs - 1; i > 0; --i) {
            int k = static_cast<int>(xorshift32(rng) % static_cast<uint32_t>(i + 1));
            std::swap(order[i], order[k]);
        }
    }

    double p_fac = st->p_init;
    const uint32_t h_step_u16  = std::max(1u, static_cast<uint32_t>(std::llround(st->h_inc * 100.0)));
    const uint32_t hv_step_u16 = std::max(10u, static_cast<uint32_t>(std::llround(10.0 * st->h_inc * 100.0)));

    for (int idx = 0; idx < n_jobs; ++idx) {
        if (st->solved_flag->load(std::memory_order_relaxed)) break;
        reroute_job(order[idx], p_fac, 12.0 * p_fac, 1.18, false);
    }

    int cj = 0;
    int cur_pairs = pf_eval_conflicts_exact(st->tb, st->layers, n_jobs, jobs, djobs,
                                            st->clr_check, st->v_clr_check, static_clr_gate, st->v_dia, st->v_hole, cpts, cj);
    int best_pairs = cur_pairs;
    save_best();
    int stall = 0, it_done = 0;
    if (cur_pairs == 0) st->solved_flag->store(1, std::memory_order_relaxed);

    for (int it = 1; it <= st->max_iters && cur_pairs > 0 && !st->solved_flag->load(std::memory_order_relaxed); ++it) {
        it_done = it;
        uint32_t he3 = ++cur_ep3; if (he3 == 0) { std::fill(ep3.begin(), ep3.end(), 0u); he3 = ++cur_ep3; }
        uint32_t he2 = ++cur_ep2; if (he2 == 0) { std::fill(ep2.begin(), ep2.end(), 0u); he2 = ++cur_ep2; }
        for (int j = 0; j < n_jobs; ++j) {
            if (djobs[j].conflicts <= 0) continue;
            for (int32_t c : djobs[j].t_cells) {
                if (occ_t[c] >= 2u && ep3[c] != he3) {
                    ep3[c] = he3;
                    uint32_t nv = hist_t[c] + h_step_u16 * static_cast<uint32_t>(occ_t[c] - 1u);
                    hist_t[c] = nv > 65000u ? 65000u : static_cast<uint16_t>(nv);
                }
            }
            for (int32_t c : djobs[j].v_cells) {
                if (occ_v[c] >= 2u && ep2[c] != he2) {
                    ep2[c] = he2;
                    uint32_t nv = hist_v[c] + hv_step_u16 * static_cast<uint32_t>(occ_v[c] - 1u);
                    hist_v[c] = nv > 65000u ? 65000u : static_cast<uint16_t>(nv);
                }
            }
        }
        for (const PFConf &cp : cpts) {
            double r = cp.is_via ? 0.36 : 0.24, r2 = r * r;
            int i0 = clampi(static_cast<int>((cp.x - r - st->xmin) * inv_step), 0, nx - 1);
            int i1 = clampi(static_cast<int>((cp.x + r - st->xmin) * inv_step), 0, nx - 1);
            int j0 = clampi(static_cast<int>((cp.y - r - st->ymin) * inv_step), 0, ny - 1);
            int j1 = clampi(static_cast<int>((cp.y + r - st->ymin) * inv_step), 0, ny - 1);
            if (cp.is_via) {
                uint32_t add = (hv_step_u16 * 3u) >> 1;
                for (int ix = i0; ix <= i1; ++ix) {
                    double dx = st->xmin + ix * st->step - cp.x; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
                    for (int iy = j0; iy <= j1; ++iy) {
                        double dy = st->ymin + iy * st->step - cp.y;
                        if (dx * dx + dy * dy <= r2) {
                            uint32_t nv = hist_v[col + iy] + add;
                            hist_v[col + iy] = nv > 65000u ? 65000u : static_cast<uint16_t>(nv);
                        }
                    }
                }
            } else {
                uint32_t add = h_step_u16 * 2u;
                size_t lb = static_cast<size_t>(cp.li) * n2d;
                for (int ix = i0; ix <= i1; ++ix) {
                    double dx = st->xmin + ix * st->step - cp.x; size_t col = lb + static_cast<size_t>(ix) * static_cast<size_t>(ny);
                    for (int iy = j0; iy <= j1; ++iy) {
                        double dy = st->ymin + iy * st->step - cp.y;
                        if (dx * dx + dy * dy <= r2) {
                            uint32_t nv = hist_t[col + iy] + add;
                            hist_t[col + iy] = nv > 65000u ? 65000u : static_cast<uint16_t>(nv);
                        }
                    }
                }
            }
        }

        p_fac = std::min(p_fac * st->p_mult + 0.05, st->p_max);
        double wh = (cur_pairs <= 4 && it >= 10) ? 1.06 : 1.15;

        int n_act = 0;
        bool full_pass = (stall >= 8 && (it % 10 == 0));
        bool rip_nbhd  = (!full_pass && stall >= 2 && !cpts.empty());
        for (int j = 0; j < n_jobs; ++j) {
            bool act = (full_pass || djobs[j].conflicts > 0 || !djobs[j].routed);
            if (!act && rip_nbhd) {
                for (const PFConf &cp : cpts) {
                    if (djobs[j].pbx1 + 1.25 >= cp.x && djobs[j].pbx0 - 1.25 <= cp.x &&
                        djobs[j].pby1 + 1.25 >= cp.y && djobs[j].pby0 - 1.25 <= cp.y) {
                        act = true; break;
                    }
                }
            }
            if (act) order[n_act++] = j;
        }
        for (int i = n_act - 1; i > 0; --i) {
            int k = static_cast<int>(xorshift32(rng) % static_cast<uint32_t>(i + 1));
            std::swap(order[i], order[k]);
        }
        if ((it & 1) == 0) {
            for (int i = 1; i < n_act; ++i) {
                int key = order[i], kc = djobs[key].conflicts, p = i - 1;
                while (p >= 0 && djobs[order[p]].conflicts < kc) { order[p + 1] = order[p]; --p; }
                order[p + 1] = key;
            }
        }
        for (int idx = 0; idx < n_act; ++idx) {
            if (st->solved_flag->load(std::memory_order_relaxed)) break;
            reroute_job(order[idx], p_fac, 12.0 * p_fac, wh, false);
        }
        if (st->solved_flag->load(std::memory_order_relaxed)) break;

        cur_pairs = pf_eval_conflicts_exact(st->tb, st->layers, n_jobs, jobs, djobs,
                                            st->clr_check, st->v_clr_check, static_clr_gate, st->v_dia, st->v_hole, cpts, cj);
        if (cur_pairs < best_pairs) {
            best_pairs = cur_pairs; stall = 0;
            save_best();
            if (best_pairs == 0) st->solved_flag->store(1, std::memory_order_relaxed);
        } else {
            ++stall;
        }
    }

    /* Simultaneous Neighborhood Cluster Hard-Obstacle Rip-Up & Multi-Order Polish if <= 16 conflicts remain */
    if (best_pairs > 0 && best_pairs <= 16 && !st->solved_flag->load(std::memory_order_relaxed)) {
        restore_best();
        std::fill(occ_t.begin(), occ_t.end(), 0u);
        std::fill(occ_v.begin(), occ_v.end(), 0u);
        for (int j = 0; j < n_jobs; ++j) {
            pf_build_footprint_dda(djobs[j], sjobs[j], nl, nx, ny, n2d, st->xmin, st->ymin, inv_step,
                                   *st->disk_t_via, *st->disk_v_via, ep3.data(), cur_ep3, ep2.data(), cur_ep2);
            pf_apply_stamp(djobs[j], occ_t.data(), occ_v.data(), +1);
        }
        cur_pairs = pf_eval_conflicts_exact(st->tb, st->layers, n_jobs, jobs, djobs,
                                            st->clr_check, st->v_clr_check, static_clr_gate, st->v_dia, st->v_hole, cpts, cj);

        // Build local deadlock cluster: direct colliding jobs + nearby bystanders around cpts
        std::vector<int> cluster;
        std::vector<uint8_t> in_clu(static_cast<size_t>(n_jobs), 0u);
        for (int j = 0; j < n_jobs; ++j) {
            if (djobs[j].conflicts > 0 || !djobs[j].routed) { in_clu[j] = 1u; cluster.push_back(j); }
        }
        for (int j = 0; j < n_jobs && cluster.size() < 28u; ++j) {
            if (in_clu[j]) continue;
            for (const PFConf &cp : cpts) {
                if (djobs[j].pbx1 + 1.15 >= cp.x && djobs[j].pbx0 - 1.15 <= cp.x &&
                    djobs[j].pby1 + 1.15 >= cp.y && djobs[j].pby0 - 1.15 <= cp.y) {
                    in_clu[j] = 1u; cluster.push_back(j); break;
                }
            }
        }

        const int nc = static_cast<int>(cluster.size());
        if (nc > 0) {
            struct Snap { std::vector<PFSeg> s; std::vector<PFHop> hv; bool routed; double x0, x1, y0, y1; };
            std::vector<Snap> snap(static_cast<size_t>(nc));
            for (int ci = 0; ci < nc; ++ci) {
                const PFDynJob &dj = djobs[cluster[ci]];
                snap[ci] = {dj.segs, dj.hvias, dj.routed, dj.pbx0, dj.pbx1, dj.pby0, dj.pby1};
            }
            std::vector<int> clu_ord(cluster.begin(), cluster.end());
            for (int attempt = 0; attempt < 8 && best_pairs > 0 && !st->solved_flag->load(std::memory_order_relaxed); ++attempt) {
                // Unstamp ALL cluster jobs simultaneously so mutually blocking pairs can freely swap lanes!
                for (int k : cluster) {
                    if (djobs[k].routed) {
                        pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), -1);
                        djobs[k].routed = false;
                    }
                }
                if (attempt == 0) {
                    // Tightest-pin / highest-conflict first
                    std::sort(clu_ord.begin(), clu_ord.end(), [&](int a, int b) {
                        double la = std::hypot(st->all_goals_xy[2 * jobs[a].goal_off] - jobs[a].start_x,
                                               st->all_goals_xy[2 * jobs[a].goal_off + 1] - jobs[a].start_y);
                        double lb = std::hypot(st->all_goals_xy[2 * jobs[b].goal_off] - jobs[b].start_x,
                                               st->all_goals_xy[2 * jobs[b].goal_off + 1] - jobs[b].start_y);
                        return la < lb;
                    });
                } else {
                    for (int i = nc - 1; i > 0; --i) {
                        int k = static_cast<int>(xorshift32(rng) % static_cast<uint32_t>(i + 1));
                        std::swap(clu_ord[i], clu_ord[k]);
                    }
                }
                bool all_ok = true;
                for (int k : clu_ord) {
                    int32_t nid = jobs[k].net_id; int nsn = 0;
                    for (int o = 0; o < n_jobs; ++o) {
                        if (djobs[o].routed && jobs[o].net_id == nid) {
                            pf_apply_stamp(djobs[o], occ_t.data(), occ_v.data(), -1);
                            if (o != k) for (const PFHop &hv : djobs[o].hvias) if (nsn < 64) sn_hv[nsn++] = hv;
                        }
                    }
                    int rc = pf_route_dispatch(
                        jobs[k], sjobs[k], djobs[k], nl, st->layers, nx, ny, n2d,
                        st->xmin, st->ymin, st->step, vc_q, st->use_pen, st->v_hole,
                        50u * FP_SCALE, 600u * FP_SCALE, 1.04, true, st->all_goals_xy, st->g_pen_q,
                        occ_t.data(), hist_t.data(), occ_v.data(), hist_v.data(),
                        nsn, sn_hv, dist_q.data(), par_d.data(), ep_arr.data(), cur_ep, rh, raw_buf
                    );
                    if (rc != 0) {
                        for (int o = 0; o < n_jobs; ++o)
                            if (djobs[o].routed && jobs[o].net_id == nid) pf_apply_stamp(djobs[o], occ_t.data(), occ_v.data(), +1);
                        all_ok = false; break;
                    }
                    pf_build_footprint_dda(djobs[k], sjobs[k], nl, nx, ny, n2d, st->xmin, st->ymin, inv_step,
                                           *st->disk_t_via, *st->disk_v_via, ep3.data(), cur_ep3, ep2.data(), cur_ep2);
                    for (int o = 0; o < n_jobs; ++o)
                        if (djobs[o].routed && jobs[o].net_id == nid) pf_apply_stamp(djobs[o], occ_t.data(), occ_v.data(), +1);
                }
                bool accepted = false;
                if (all_ok) {
                    cur_pairs = pf_eval_conflicts_exact(st->tb, st->layers, n_jobs, jobs, djobs,
                                                        st->clr_check, st->v_clr_check, static_clr_gate, st->v_dia, st->v_hole, cpts, cj);
                    if (cur_pairs < best_pairs) {
                        best_pairs = cur_pairs; save_best(); accepted = true;
                        for (int ci = 0; ci < nc; ++ci) {
                            const PFDynJob &dj = djobs[cluster[ci]];
                            snap[ci] = {dj.segs, dj.hvias, dj.routed, dj.pbx0, dj.pbx1, dj.pby0, dj.pby1};
                        }
                        if (best_pairs == 0) st->solved_flag->store(1, std::memory_order_relaxed);
                    }
                }
                if (!accepted) {
                    // Cleanly roll back any partial cluster stamps and restore snapshot identically
                    for (int k : cluster) {
                        if (djobs[k].routed) {
                            pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), -1);
                            djobs[k].routed = false;
                        }
                    }
                    for (int ci = 0; ci < nc; ++ci) {
                        int k = cluster[ci];
                        djobs[k].segs = snap[ci].s; djobs[k].hvias = snap[ci].hv;
                        djobs[k].routed = snap[ci].routed;
                        djobs[k].pbx0 = snap[ci].x0; djobs[k].pbx1 = snap[ci].x1;
                        djobs[k].pby0 = snap[ci].y0; djobs[k].pby1 = snap[ci].y1;
                        if (djobs[k].routed) {
                            pf_build_footprint_dda(djobs[k], sjobs[k], nl, nx, ny, n2d, st->xmin, st->ymin, inv_step,
                                                   *st->disk_t_via, *st->disk_v_via, ep3.data(), cur_ep3, ep2.data(), cur_ep2);
                            pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), +1);
                        }
                    }
                }
            }
        }
    }

    /* Law 3: Post-Convergence Zero-History (hist=0) Un-Knot, Shorten & Redundant-Via Removal!
     * Eliminates PathFinder ghost-history U-loops (e.g. 5x detours) and unnecessary layer hops natively in C++! */
    if (best_pairs == 0) {
        restore_best();
        std::fill(occ_t.begin(), occ_t.end(), 0u);
        std::fill(occ_v.begin(), occ_v.end(), 0u);
        std::fill(hist_t.begin(), hist_t.end(), 0u);
        std::fill(hist_v.begin(), hist_v.end(), 0u);
        for (int j = 0; j < n_jobs; ++j) {
            pf_build_footprint_dda(djobs[j], sjobs[j], nl, nx, ny, n2d, st->xmin, st->ymin, inv_step,
                                   *st->disk_t_via, *st->disk_v_via, ep3.data(), cur_ep3, ep2.data(), cur_ep2);
            pf_apply_stamp(djobs[j], occ_t.data(), occ_v.data(), +1);
        }
        auto job_len = [&](int j) -> double {
            double s = 0.0;
            for (const PFSeg &sg : djobs[j].segs) s += std::hypot(sg.x2 - sg.x1, sg.y2 - sg.y1);
            return s;
        };
        auto job_obj = [&](int j) -> double {
            return job_len(j) + 3.2 * static_cast<double>(djobs[j].hvias.size())
                              + 0.18 * static_cast<double>(djobs[j].segs.size());
        };
        auto job_conflict_free = [&](int j) -> bool {
            const PFDynJob &sa = djobs[j];
            const int32_t nid = jobs[j].net_id;
            const double wa = jobs[j].w;
            for (const PFSeg &sg : sa.segs) {
                if (!static_seg_clear(st->tb, st->layers[sg.li], nid, sg.x1, sg.y1, sg.x2, sg.y2, wa, static_clr_gate))
                    return false;
            }
            for (const PFHop &hv : sa.hvias) {
                if (!single_via_clear_avx512(st->tb, hv.x, hv.y, st->v_dia, st->v_hole, nid, static_clr_gate, 0.315))
                    return false;
            }
            for (size_t i = 0; i < sa.hvias.size(); ++i)
                for (size_t k = i + 1; k < sa.hvias.size(); ++k) {
                    double dx = sa.hvias[i].x - sa.hvias[k].x, dy = sa.hvias[i].y - sa.hvias[k].y;
                    if (dx * dx + dy * dy < 0.65 * 0.65) return false;
                }
            const double margin = st->clr_check + std::max(wa, st->v_dia) + 0.5;
            for (int b = 0; b < n_jobs; ++b) {
                if (b == j || !djobs[b].routed) continue;
                const PFDynJob &sb = djobs[b];
                if (jobs[b].net_id == nid) {
                    const double mw2 = (st->v_hole + 0.335) * (st->v_hole + 0.335);
                    for (const PFHop &h1 : sa.hvias)
                        for (const PFHop &h2 : sb.hvias)
                            if ((h1.x - h2.x) * (h1.x - h2.x) + (h1.y - h2.y) * (h1.y - h2.y) < mw2) return false;
                    continue;
                }
                if (sa.pbx1 + margin < sb.pbx0 || sb.pbx1 + margin < sa.pbx0 ||
                    sa.pby1 + margin < sb.pby0 || sb.pby1 + margin < sa.pby0) continue;
                const double wb = jobs[b].w;
                const double trq = 0.5 * (wa + wb) + st->clr_check, trq2 = trq * trq;
                for (const PFSeg &s1 : sa.segs)
                    for (const PFSeg &s2 : sb.segs)
                        if (s1.li == s2.li && seg_seg_dist2(s1.x1, s1.y1, s1.x2, s1.y2, s2.x1, s2.y1, s2.x2, s2.y2) < trq2)
                            return false;
                if (!sa.hvias.empty() && !sb.hvias.empty()) {
                    const double vr = std::max(st->v_dia + st->v_clr_check, st->v_hole + 0.335), vr2 = vr * vr;
                    for (const PFHop &h1 : sa.hvias)
                        for (const PFHop &h2 : sb.hvias)
                            if ((h1.x - h2.x) * (h1.x - h2.x) + (h1.y - h2.y) * (h1.y - h2.y) < vr2) return false;
                }
                if (!sa.hvias.empty()) {
                    const double vrq = 0.5 * (st->v_dia + wb) + st->v_clr_check, vrq2 = vrq * vrq;
                    for (const PFHop &hv : sa.hvias)
                        for (const PFSeg &s2 : sb.segs)
                            if (pt_seg_dist2(hv.x, hv.y, s2.x1, s2.y1, s2.x2, s2.y2) < vrq2) return false;
                }
                if (!sb.hvias.empty()) {
                    const double vrq = 0.5 * (st->v_dia + wa) + st->v_clr_check, vrq2 = vrq * vrq;
                    for (const PFHop &hv : sb.hvias)
                        for (const PFSeg &s1 : sa.segs)
                            if (pt_seg_dist2(hv.x, hv.y, s1.x1, s1.y1, s1.x2, s1.y2) < vrq2) return false;
                }
            }
            return true;
        };

        const uint32_t vc_polish_q = static_cast<uint32_t>(std::llround(st->via_cost * 1.65 * FP_SCALE));
        std::vector<std::pair<double, int>> rank;
        rank.reserve(static_cast<size_t>(n_jobs));
        for (int pass = 0; pass < 2; ++pass) {
            rank.clear();
            for (int j = 0; j < n_jobs; ++j) {
                double gx = st->all_goals_xy[2 * jobs[j].goal_off];
                double gy = st->all_goals_xy[2 * jobs[j].goal_off + 1];
                double eu = std::max(0.5, std::hypot(gx - jobs[j].start_x, gy - jobs[j].start_y));
                double det = job_len(j) / eu + 0.45 * static_cast<double>(djobs[j].hvias.size());
                if (det > 1.12 || !djobs[j].hvias.empty()) rank.push_back({det, j});
            }
            std::sort(rank.begin(), rank.end(), [](const auto &a, const auto &b) { return a.first > b.first; });
            bool any_imp = false;
            for (const auto &[_, j] : rank) {
                const double old_obj = job_obj(j);
                auto old_s = djobs[j].segs;
                auto old_v = djobs[j].hvias;
                double obx0 = djobs[j].pbx0, obx1 = djobs[j].pbx1, oby0 = djobs[j].pby0, oby1 = djobs[j].pby1;
                int32_t nid = jobs[j].net_id;
                int nsn = 0;
                for (int k = 0; k < n_jobs; ++k) {
                    if (djobs[k].routed && jobs[k].net_id == nid) {
                        pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), -1);
                        if (k != j) for (const PFHop &hv : djobs[k].hvias) if (nsn < 64) sn_hv[nsn++] = hv;
                    }
                }
                int rc = pf_route_dispatch(
                    jobs[j], sjobs[j], djobs[j], nl, st->layers, nx, ny, n2d,
                    st->xmin, st->ymin, st->step, vc_polish_q, st->use_pen, st->v_hole,
                    50u * FP_SCALE, 600u * FP_SCALE, 1.03, true, st->all_goals_xy, st->g_pen_q,
                    occ_t.data(), hist_t.data(), occ_v.data(), hist_v.data(),
                    nsn, sn_hv, dist_q.data(), par_d.data(), ep_arr.data(), cur_ep, rh, raw_buf
                );
                bool accept = (rc == 0 && job_obj(j) < old_obj - 0.08 && job_conflict_free(j));
                if (!accept) {
                    djobs[j].segs = std::move(old_s);
                    djobs[j].hvias = std::move(old_v);
                    djobs[j].pbx0 = obx0; djobs[j].pbx1 = obx1; djobs[j].pby0 = oby0; djobs[j].pby1 = oby1;
                    djobs[j].routed = (!djobs[j].segs.empty() || !djobs[j].hvias.empty());
                } else {
                    pf_build_footprint_dda(djobs[j], sjobs[j], nl, nx, ny, n2d, st->xmin, st->ymin, inv_step,
                                           *st->disk_t_via, *st->disk_v_via, ep3.data(), cur_ep3, ep2.data(), cur_ep2);
                    any_imp = true;
                }
                for (int k = 0; k < n_jobs; ++k)
                    if (djobs[k].routed && jobs[k].net_id == nid) pf_apply_stamp(djobs[k], occ_t.data(), occ_v.data(), +1);
            }
            if (!any_imp) break;
        }
        save_best();
    }

    st->best_pairs = best_pairs;
    st->iters_done = it_done;
    for (int j = 0; j < n_jobs; ++j) {
        djobs[j].segs.clear(); djobs[j].segs.shrink_to_fit();
        djobs[j].hvias.clear(); djobs[j].hvias.shrink_to_fit();
        djobs[j].t_cells.clear(); djobs[j].t_cells.shrink_to_fit();
        djobs[j].v_cells.clear(); djobs[j].v_cells.shrink_to_fit();
    }
}

API int32_t tb_pf_solve_parallel(
    TurboBoard *tb,
    int32_t nl, const int32_t *layers,
    double xmin, double xmax, double ymin, double ymax, double step,
    double clr, double clr_check, double via_cost, double via_halo,
    double v_hole, double v_dia, double w_ref,
    int32_t n_jobs, const CJob *jobs,
    const double *all_goals_xy, const double *all_ko,
    const int32_t *all_lb_lyrs, const double *all_lb_rects,
    const int32_t *all_lko_lyrs, const double *all_lko_rects,
    int32_t max_iters, int32_t n_seeds, const uint32_t *seeds,
    int32_t n_threads, int32_t verbose,
    double p_init, double p_mult, double p_max, double h_inc,
    int32_t max_out_segs, int32_t *out_seg_job, int32_t *out_seg_li, double *out_seg_xy, int32_t *out_n_segs,
    int32_t max_out_hv, int32_t *out_hv_job, double *out_hv_xy, int32_t *out_n_hv,
    int32_t *out_win_seed, int32_t *out_iters
) {
    if (nl <= 0 || nl > MAX_NL || n_jobs <= 0 || n_seeds <= 0) return -1;
    tb_ensure_grids(tb);
    const int nx = static_cast<int>(std::llround((xmax - xmin) / step)) + 1;
    const int ny = static_cast<int>(std::llround((ymax - ymin) / step)) + 1;
    if (nx <= 0 || ny <= 0 || nx >= 4096 || ny >= 4096) return -1;
    const size_t n2d = static_cast<size_t>(nx) * static_cast<size_t>(ny);
    const size_t n3d = static_cast<size_t>(nl) * n2d;
    const double v_clr = std::max(clr, 0.215);
    const double v_clr_check = std::max(clr_check, 0.208);

    std::vector<uint16_t> g_pen_q(n2d, 0u);
    const bool use_pen = (via_halo > 0.0);
    if (use_pen) {
        double base_r = 0.5 * w_ref + clr;
        for (const CVia &v : tb->vias) {
            double rt = 0.5 * v.dia + base_r, rh = rt + via_halo;
            if (v.x + rh < xmin || v.x - rh > xmax || v.y + rh < ymin || v.y - rh > ymax) continue;
            int i0 = clampi(static_cast<int>((v.x - rh - xmin) / step) - 1, 0, nx - 1);
            int i1 = clampi(static_cast<int>((v.x + rh - xmin) / step) + 1, 0, nx - 1);
            int j0 = clampi(static_cast<int>((v.y - rh - ymin) / step) - 1, 0, ny - 1);
            int j1 = clampi(static_cast<int>((v.y + rh - ymin) / step) + 1, 0, ny - 1);
            double r2 = rt * rt, rh2 = rh * rh;
            for (int ix = i0; ix <= i1; ++ix) {
                double dx = xmin + ix * step - v.x; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
                for (int iy = j0; iy <= j1; ++iy) {
                    double dy = ymin + iy * step - v.y, d2 = dx * dx + dy * dy;
                    if (d2 > r2 && d2 <= rh2) {
                        double f = (rh - std::sqrt(d2)) / via_halo;
                        if (f > 0.0) {
                            uint32_t cur = g_pen_q[col + iy] + static_cast<uint32_t>(std::llround(0.25 * f * FP_SCALE));
                            g_pen_q[col + iy] = cur > 65535u ? 65535u : static_cast<uint16_t>(cur);
                        }
                    }
                }
            }
        }
    }

    std::vector<PFStaticJob> sjobs(static_cast<size_t>(n_jobs));
    size_t max_jn3d = 0;
    for (int j = 0; j < n_jobs; ++j) {
        const CJob &jb = jobs[j];
        PFStaticJob &sj = sjobs[j];
        sj.ix0 = clampi(static_cast<int>(std::llround((jb.xmin - xmin) / step)), 0, nx - 1);
        sj.ix1 = clampi(static_cast<int>(std::llround((jb.xmax - xmin) / step)), 0, nx - 1);
        sj.iy0 = clampi(static_cast<int>(std::llround((jb.ymin - ymin) / step)), 0, ny - 1);
        sj.iy1 = clampi(static_cast<int>(std::llround((jb.ymax - ymin) / step)), 0, ny - 1);
        sj.jnx = sj.ix1 - sj.ix0 + 1; sj.jny = sj.iy1 - sj.iy0 + 1;
        sj.jn2d = static_cast<size_t>(sj.jnx) * static_cast<size_t>(sj.jny);
        sj.jn3d = static_cast<size_t>(nl) * sj.jn2d;
        if (sj.jn3d > max_jn3d) max_jn3d = sj.jn3d;
        sj.blk_bits.assign((sj.jn3d + 7) >> 3, 0u);
        sj.vblk_bits.assign((sj.jn2d + 7) >> 3, 0u);
        sj.goal_bits.assign((sj.jn2d + 7) >> 3, 0u);
        sj.gxs.resize(static_cast<size_t>(jb.n_goals));
        sj.gys.resize(static_cast<size_t>(jb.n_goals));
        sj.sx = clampi(static_cast<int>(std::llround((jb.start_x - xmin) / step)), sj.ix0, sj.ix1);
        sj.sy = clampi(static_cast<int>(std::llround((jb.start_y - ymin) / step)), sj.iy0, sj.iy1);
        for (int g = 0; g < jb.n_goals; ++g) {
            int gx = clampi(static_cast<int>(std::llround((all_goals_xy[2 * (jb.goal_off + g)] - xmin) / step)), sj.ix0, sj.ix1);
            int gy = clampi(static_cast<int>(std::llround((all_goals_xy[2 * (jb.goal_off + g) + 1] - ymin) / step)), sj.iy0, sj.iy1);
            sj.gxs[g] = gx; sj.gys[g] = gy;
            bit_set(sj.goal_bits.data(), static_cast<size_t>(gx - sj.ix0) * static_cast<size_t>(sj.jny) + static_cast<size_t>(gy - sj.iy0));
        }
        double mlc = 1e9;
        for (int li = 0; li < nl; ++li) if ((jb.allowed_mask & (1u << li)) && jb.lcosts[li] < mlc) mlc = jb.lcosts[li];
        sj.min_lc = mlc;
        double er = 0.5 * (jb.w - w_ref);
        sj.dilate = (er > 0.012) ? static_cast<int>(std::ceil(er / step)) : 0;
    }

    /* Stage 1: Parallel static mask pre-rasterization (6 physical cores!) */
    const int n_phys = clampi(n_threads > 0 ? n_threads : PHYS_CORES_DEFAULT, 1, MAX_THREADS);
    int n_rth = std::min(n_phys, n_jobs);
    RasterTask rtasks[MAX_THREADS];
    std::vector<std::thread> rthreads;
    rthreads.reserve(static_cast<size_t>(n_rth));
    int chunk = (n_jobs + n_rth - 1) / n_rth, launched = 0;
    for (int t = 0; t < n_rth; ++t) {
        int s = t * chunk, e = std::min(s + chunk, n_jobs);
        if (s >= n_jobs) break;
        rtasks[launched] = {tb, nl, layers, nx, ny, xmin, ymin, step, clr, v_clr, v_dia, v_hole, w_ref,
                            jobs, all_goals_xy, all_ko, all_lb_lyrs, all_lb_rects, all_lko_lyrs, all_lko_rects,
                            sjobs.data(), s, e};
        if (n_rth == 1) raster_worker_fn(&rtasks[0]);
        else rthreads.emplace_back(raster_worker_fn, &rtasks[launched]);
        ++launched;
    }
    for (auto &th : rthreads) th.join();

    auto disk_t_via = make_disk_mask(0.5 * v_dia + 0.5 * w_ref + clr + 0.012, step);
    auto disk_v_via = make_disk_mask(std::max(v_dia + v_clr, v_hole + 0.33) + 0.012, step);

    /* Stage 2: Parallel Multi-Seed Race */
    std::atomic<int> solved_flag{0};
    std::vector<SeedTask> stasks(static_cast<size_t>(n_seeds));
    for (int s = 0; s < n_seeds; ++s) {
        stasks[s].tb = tb; stasks[s].nl = nl; stasks[s].layers = layers;
        stasks[s].nx = nx; stasks[s].ny = ny; stasks[s].n2d = n2d; stasks[s].n3d = n3d; stasks[s].max_jn3d = max_jn3d;
        stasks[s].xmin = xmin; stasks[s].ymin = ymin; stasks[s].step = step;
        stasks[s].clr = clr; stasks[s].clr_check = clr_check; stasks[s].v_clr = v_clr; stasks[s].v_clr_check = v_clr_check;
        stasks[s].via_cost = via_cost; stasks[s].v_hole = v_hole; stasks[s].v_dia = v_dia; stasks[s].w_ref = w_ref;
        stasks[s].use_pen = use_pen; stasks[s].n_jobs = n_jobs; stasks[s].jobs = jobs; stasks[s].sjobs = sjobs.data();
        stasks[s].all_goals_xy = all_goals_xy; stasks[s].g_pen_q = g_pen_q.data();
        stasks[s].disk_t_via = &disk_t_via; stasks[s].disk_v_via = &disk_v_via;
        stasks[s].max_iters = max_iters; stasks[s].verbose = verbose;
        stasks[s].p_init = p_init; stasks[s].p_mult = p_mult; stasks[s].p_max = p_max; stasks[s].h_inc = h_inc;
        stasks[s].seed = seeds[s]; stasks[s].solved_flag = &solved_flag;
    }

    for (int base = 0; base < n_seeds && !solved_flag.load(std::memory_order_relaxed); base += n_phys) {
        int batch = std::min(n_seeds - base, n_phys);
        if (batch == 1) {
            seed_worker_fn(&stasks[base]);
        } else {
            std::vector<std::thread> sthreads;
            sthreads.reserve(static_cast<size_t>(batch));
            for (int k = 0; k < batch; ++k)
                sthreads.emplace_back(seed_worker_fn, &stasks[base + k]);
            for (auto &th : sthreads) th.join();
        }
    }

    int win = -1, best_p = (1 << 30);
    for (int s = 0; s < n_seeds; ++s) {
        if (!stasks[s].djobs.empty() && stasks[s].best_pairs < best_p) {
            best_p = stasks[s].best_pairs;
            win = s;
        }
    }

    /* Stage 3: Native C++20 Museum-Grade Aesthetic Sculptor (OctiSnap -> Pull-Tight -> 45° Miter -> Multi-Scale Bus Spreader) */
    int oct_fixes = 0, pt_before = 0, pt_after = 0, miter_cnt = 0, bus_shifts = 0;
    if (win >= 0 && best_p == 0) {
        PFStage3Ctx s3{
            tb, layers, n_jobs, jobs, stasks[win].djobs.data(),
            all_ko, all_lko_lyrs, all_lko_rects, all_lb_lyrs, all_lb_rects,
            std::max(clr_check, 0.206), std::max(v_clr_check, 0.208), v_dia
        };
        oct_fixes  += pf_enforce_octilinear_ends(s3);
        pf_pull_tight_octilinear(s3, pt_before, pt_after);
        oct_fixes  += pf_prune_micro_bumps(s3);
        miter_cnt   = pf_miter_90_to_45(s3);
        bus_shifts  = pf_push_shove_center(s3);
        oct_fixes  += pf_prune_micro_bumps(s3);
        oct_fixes  += pf_enforce_octilinear_ends(s3);
        for (int j = 0; j < n_jobs; ++j) pf_merge_collinear_segs(stasks[win].djobs[j].best_segs);
    }

    int out_s = 0, out_v = 0;
    if (win >= 0) {
        const auto &wd = stasks[win].djobs;
        for (int j = 0; j < n_jobs; ++j) {
            for (const PFSeg &sg : wd[j].best_segs) {
                if (out_s >= max_out_segs) { best_p = -3; break; }
                out_seg_job[out_s] = j;
                out_seg_li[out_s]  = sg.li;
                out_seg_xy[4 * out_s + 0] = sg.x1;
                out_seg_xy[4 * out_s + 1] = sg.y1;
                out_seg_xy[4 * out_s + 2] = sg.x2;
                out_seg_xy[4 * out_s + 3] = sg.y2;
                ++out_s;
            }
            for (const PFHop &hv : wd[j].best_hvias) {
                if (out_v >= max_out_hv) { best_p = -4; break; }
                out_hv_job[out_v] = j;
                out_hv_xy[2 * out_v + 0] = hv.x;
                out_hv_xy[2 * out_v + 1] = hv.y;
                ++out_v;
            }
        }
        if (out_win_seed) *out_win_seed = static_cast<int32_t>(seeds[win]);
        if (out_iters)    *out_iters    = stasks[win].iters_done;
        if (verbose) {
            std::printf("  [Turbo-v3 Aesthetic %dP/%dS] best=%d conflicts (win_seed=%u, it=%d, +%d hv, +%d segs, OctSnap=%d PT=%d->%d Miter=+%d BusShift=%d)\n",
                        n_phys, n_seeds, best_p, seeds[win], stasks[win].iters_done, out_v, out_s,
                        oct_fixes, pt_before, pt_after, miter_cnt, bus_shifts);
            if (best_p > 0) {
                const auto &cpts_w = stasks[win].best_cpts;
                const auto &cjobs_w = stasks[win].best_conf_jobs;
                for (size_t k = 0; k < cpts_w.size() && k < 8u; ++k) {
                    const PFConf &cp = cpts_w[k];
                    std::printf("    [PF-CONF-PT] %s L=%d (%.2f, %.2f)\n",
                                cp.is_via ? "VIA" : "SEG", layers[cp.li], cp.x, cp.y);
                }
                for (size_t k = 0; k < cjobs_w.size() && k < 10u; ++k) {
                    int ji = cjobs_w[k];
                    std::printf("    [PF-CONF-JOB] j=%d net_id=%d routed=%d p1=(%.2f,%.2f)->g0=(%.2f,%.2f) sl=%d gl=%d\n",
                                ji, jobs[ji].net_id, wd[ji].routed ? 1 : 0, jobs[ji].start_x, jobs[ji].start_y,
                                all_goals_xy[2 * jobs[ji].goal_off], all_goals_xy[2 * jobs[ji].goal_off + 1],
                                jobs[ji].start_layer, jobs[ji].goal_layer);
                }
            }
            std::fflush(stdout);
        }
    }
    *out_n_segs = out_s;
    *out_n_hv   = out_v;
    return best_p;
}

/* ============================================================================
 * 5. Multi-Threaded Spatial-Grid Incremental Check, Full Audit & 0.10mm 4-Plane Pour Audit
 * ============================================================================ */
static inline void push_viol(CAuditViol *buf, int &cnt, int cap,
                             int32_t kind, int32_t layer, int32_t ia, int32_t ib, double gap) noexcept {
    if (cnt < cap) buf[cnt++] = {kind, layer, ia, ib, gap};
}

API int32_t tb_check_incremental(
    TurboBoard *tb, int32_t v_from, int32_t l_from,
    double clr_min, double wall_min,
    int32_t max_viols, CAuditViol *out_viols
) {
    tb_ensure_grids(tb);
    int n_v = 0;
    const double sr = clr_min + 1.1;
    const int n_vias = static_cast<int>(tb->vias.size());
    const int n_lines = static_cast<int>(tb->lines.size());

    for (int i = v_from; i < n_vias; ++i) {
        const CVia &va = tb->vias[i];
        double vx = va.x, vy = va.y, vd = va.dia, vh = va.hole; int32_t vn = va.net_id;
        uint32_t ep = tb->next_q_ep();
        {
            const CSRGrid &g = tb->g_vias; const ViaBucketSoA &bv = tb->b_vias;
            int x0 = clampi(static_cast<int>((vx - sr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + sr) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((vy - sr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + sr) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = bv.orig[k];
                        if (j == i || tb->q_ep_via[j] == ep) continue; tb->q_ep_via[j] = ep;
                        double dx = vx - bv.x[k], dy = vy - bv.y[k], d2 = dx * dx + dy * dy;
                        double rw = 0.5 * (vh + bv.hole[k]) + wall_min;
                        if (d2 < rw * rw) push_viol(out_viols, n_v, max_viols, 1, 0, i, j, std::sqrt(d2) - 0.5 * (vh + bv.hole[k]));
                        if (vn != bv.net_id[k]) {
                            double ec = tb->effective_clr(vn, bv.net_id[k], clr_min);
                            double rp = 0.5 * (vd + bv.dia[k]) + ec;
                            if (d2 < rp * rp) push_viol(out_viols, n_v, max_viols, 2, 0, i, j, std::sqrt(d2) - 0.5 * (vd + bv.dia[k]));
                        }
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_pads; const PadBucketSoA &bp = tb->b_pads;
            double pr = 0.5 * vd + clr_min + 0.15;
            int x0 = clampi(static_cast<int>((vx - pr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + pr) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((vy - pr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + pr) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = bp.orig[k];
                        if (tb->q_ep_pad[j] == ep) continue; tb->q_ep_pad[j] = ep;
                        if (bp.net_id[k] != vn) {
                            double ec = tb->effective_clr(vn, bp.net_id[k], clr_min);
                            double rq = 0.5 * vd + ec;
                            double d2 = rect_pt_dist2(bp.x[k], bp.y[k], 2.0 * bp.hw[k], 2.0 * bp.hh[k], vx, vy);
                            if (d2 < rq * rq) push_viol(out_viols, n_v, max_viols, 3, bp.layer[k], i, j, std::sqrt(d2) - 0.5 * vd);
                        }
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_lines; const LineBucketSoA &bl = tb->b_lines;
            int x0 = clampi(static_cast<int>((vx - sr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + sr) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((vy - sr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + sr) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = bl.orig[k];
                        if (tb->q_ep_line[j] == ep) continue; tb->q_ep_line[j] = ep;
                        if (bl.net_id[k] != vn) {
                            double ec = tb->effective_clr(vn, bl.net_id[k], clr_min);
                            double rq = 0.5 * (vd + bl.w[k]) + ec;
                            double d2 = pt_seg_dist2(vx, vy, bl.x1[k], bl.y1[k], bl.x2[k], bl.y2[k]);
                            if (d2 < rq * rq) push_viol(out_viols, n_v, max_viols, 4, bl.layer[k], i, j, std::sqrt(d2) - 0.5 * (vd + bl.w[k]));
                        }
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_fills;
            double pr = 0.5 * vd + clr_min + 0.15;
            int x0 = clampi(static_cast<int>((vx - pr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + pr) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((vy - pr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + pr) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = g.idx[k];
                        if (tb->q_ep_fill[j] == ep) continue; tb->q_ep_fill[j] = ep;
                        const CFill &fl = tb->fills[j];
                        if (fl.net_id != vn && is_copper_layer(fl.layer)) {
                            double ec = tb->effective_clr(vn, fl.net_id, clr_min), rq = 0.5 * vd + ec;
                            double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1);
                            double d2 = rect_pt_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, vx, vy);
                            if (d2 < rq * rq) push_viol(out_viols, n_v, max_viols, 5, fl.layer, i, j, std::sqrt(d2) - 0.5 * vd);
                        }
                    }
                }
        }
    }

    for (int i = l_from; i < n_lines; ++i) {
        const CLine &la = tb->lines[i];
        int lyr = la.layer, anet = la.net_id;
        double aw = la.w, haw = 0.5 * aw;
        double ax0 = std::min(la.x1, la.x2) - haw, ax1 = std::max(la.x1, la.x2) + haw;
        double ay0 = std::min(la.y1, la.y2) - haw, ay1 = std::max(la.y1, la.y2) + haw;
        uint32_t ep = tb->next_q_ep();
        {
            const CSRGrid &g = tb->g_pads; const PadBucketSoA &bp = tb->b_pads;
            double m = clr_min + 0.15;
            int x0 = clampi(static_cast<int>((ax0 - m) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + m) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((ay0 - m) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + m) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = bp.orig[k];
                        if (tb->q_ep_pad[j] == ep) continue; tb->q_ep_pad[j] = ep;
                        if (bp.net_id[k] != anet && (bp.layer[k] == 12 || bp.layer[k] == lyr)) {
                            double ec = tb->effective_clr(anet, bp.net_id[k], clr_min), pr = haw + ec;
                            if (ax1 + ec < bp.x[k] - bp.hw[k] || bp.x[k] + bp.hw[k] + ec < ax0 ||
                                ay1 + ec < bp.y[k] - bp.hh[k] || bp.y[k] + bp.hh[k] + ec < ay0) continue;
                            double d2 = rect_seg_dist2(bp.x[k], bp.y[k], 2.0 * bp.hw[k], 2.0 * bp.hh[k], la.x1, la.y1, la.x2, la.y2);
                            if (d2 < pr * pr) push_viol(out_viols, n_v, max_viols, 7, lyr, i, j, std::sqrt(d2) - haw);
                        }
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_vias; const ViaBucketSoA &bv = tb->b_vias;
            double vr = clr_min + 0.65;
            int x0 = clampi(static_cast<int>((ax0 - vr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + vr) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((ay0 - vr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + vr) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = bv.orig[k];
                        if (tb->q_ep_via[j] == ep) continue; tb->q_ep_via[j] = ep;
                        if (bv.net_id[k] != anet) {
                            double ec = tb->effective_clr(anet, bv.net_id[k], clr_min), rq = 0.5 * (aw + bv.dia[k]) + ec;
                            double d2 = pt_seg_dist2(bv.x[k], bv.y[k], la.x1, la.y1, la.x2, la.y2);
                            if (d2 < rq * rq) push_viol(out_viols, n_v, max_viols, 4, lyr, j, i, std::sqrt(d2) - 0.5 * (aw + bv.dia[k]));
                        }
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_lines; const LineBucketSoA &bl = tb->b_lines;
            double ms = clr_min + 0.55;
            int x0 = clampi(static_cast<int>((ax0 - ms) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + ms) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((ay0 - ms) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + ms) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = bl.orig[k];
                        if (j == i || (j >= l_from && j < i) || tb->q_ep_line[j] == ep) continue; tb->q_ep_line[j] = ep;
                        if (bl.layer[k] != lyr || bl.net_id[k] == anet) continue;
                        double ec = tb->effective_clr(anet, bl.net_id[k], clr_min), rq = 0.5 * (aw + bl.w[k]) + ec;
                        double d2 = seg_seg_dist2(la.x1, la.y1, la.x2, la.y2, bl.x1[k], bl.y1[k], bl.x2[k], bl.y2[k]);
                        if (d2 < rq * rq) push_viol(out_viols, n_v, max_viols, 6, lyr, i, j, std::sqrt(d2) - 0.5 * (aw + bl.w[k]));
                    }
                }
        }
        {
            const CSRGrid &g = tb->g_fills;
            double m = clr_min + 0.15;
            int x0 = clampi(static_cast<int>((ax0 - m) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + m) * g.inv_cell), 0, g.gx - 1);
            int y0 = clampi(static_cast<int>((ay0 - m) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + m) * g.inv_cell), 0, g.gy - 1);
            for (int gx = x0; gx <= x1; ++gx)
                for (int gy = y0; gy <= y1; ++gy) {
                    int c = gx * g.gy + gy;
                    for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                        int j = g.idx[k];
                        if (tb->q_ep_fill[j] == ep) continue; tb->q_ep_fill[j] = ep;
                        const CFill &fl = tb->fills[j];
                        if (fl.layer == lyr && fl.net_id != anet && is_copper_layer(fl.layer)) {
                            double ec = tb->effective_clr(anet, fl.net_id, clr_min), pr = haw + ec;
                            double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1);
                            double d2 = rect_seg_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, la.x1, la.y1, la.x2, la.y2);
                            if (d2 < pr * pr) push_viol(out_viols, n_v, max_viols, 8, lyr, i, j, std::sqrt(d2) - haw);
                        }
                    }
                }
        }
    }
    return n_v;
}

static inline int uf_find(int32_t *par, int u) noexcept {
    while (par[u] != u) { par[u] = par[par[u]]; u = par[u]; }
    return u;
}
static inline void uf_uni(int32_t *par, int u, int v) noexcept {
    int ru = uf_find(par, u), rv = uf_find(par, v);
    if (ru != rv) par[ru] = rv;
}

struct alignas(64) AuditLayerTask {
    const TurboBoard *tb;
    int target_layer;
    double clr_min;
    int check_fills_vs_all;
    double min_wall;
    std::vector<CAuditViol> viols;
    int cap_viols;
};

static void audit_layer_worker(AuditLayerTask *at) {
    const TurboBoard *tb = at->tb;
    const double clr_min = at->clr_min;
    at->min_wall = 999.0;
    at->viols.clear();

    std::vector<uint32_t> ep_p(tb->pads.size() + 1, 0u), ep_v(tb->vias.size() + 1, 0u);
    std::vector<uint32_t> ep_l(tb->lines.size() + 1, 0u), ep_f(tb->fills.size() + 1, 0u);
    uint32_t cur_ep = 0;

    auto add_v = [&](int32_t k, int32_t lyr, int32_t a, int32_t b, double g) {
        if (static_cast<int>(at->viols.size()) < at->cap_viols) at->viols.push_back({k, lyr, a, b, g});
    };

    if (at->target_layer == 0) {
        const double sr = clr_min + 1.1;
        const int nv = static_cast<int>(tb->vias.size());
        for (int i = 0; i < nv; ++i) {
            const CVia &va = tb->vias[i];
            double vx = va.x, vy = va.y, vd = va.dia, vh = va.hole; int32_t vn = va.net_id;
            uint32_t ep = ++cur_ep;
            {
                const CSRGrid &g = tb->g_vias; const ViaBucketSoA &bv = tb->b_vias;
                int x0 = clampi(static_cast<int>((vx - 1.3) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + 1.3) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((vy - 1.3) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + 1.3) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = bv.orig[k];
                            if (j <= i || ep_v[j] == ep) continue; ep_v[j] = ep;
                            double dx = vx - bv.x[k], dy = vy - bv.y[k];
                            if (std::fabs(dx) > 1.25 || std::fabs(dy) > 1.25) continue;
                            double d = std::sqrt(dx * dx + dy * dy);
                            double wg = d - 0.5 * (vh + bv.hole[k]);
                            if (wg < at->min_wall) at->min_wall = wg;
                            if (vn != bv.net_id[k]) {
                                double ec = tb->effective_clr(vn, bv.net_id[k], clr_min);
                                double gp = d - 0.5 * (vd + bv.dia[k]);
                                if (gp < ec) add_v(2, 0, i, j, gp);
                            }
                        }
                    }
            }
            {
                const CSRGrid &g = tb->g_pads; const PadBucketSoA &bp = tb->b_pads;
                double pr = 0.5 * vd + clr_min + 0.15;
                int x0 = clampi(static_cast<int>((vx - pr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + pr) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((vy - pr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + pr) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = bp.orig[k];
                            if (ep_p[j] == ep) continue; ep_p[j] = ep;
                            if (bp.net_id[k] != vn) {
                                double ec = tb->effective_clr(vn, bp.net_id[k], clr_min), rq = 0.5 * vd + ec;
                                double d2 = rect_pt_dist2(bp.x[k], bp.y[k], 2.0 * bp.hw[k], 2.0 * bp.hh[k], vx, vy);
                                if (d2 < rq * rq) add_v(3, bp.layer[k], i, j, std::sqrt(d2) - 0.5 * vd);
                            }
                        }
                    }
            }
            {
                const CSRGrid &g = tb->g_lines; const LineBucketSoA &bl = tb->b_lines;
                int x0 = clampi(static_cast<int>((vx - sr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + sr) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((vy - sr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + sr) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = bl.orig[k];
                            if (ep_l[j] == ep) continue; ep_l[j] = ep;
                            if (bl.net_id[k] != vn) {
                                double ec = tb->effective_clr(vn, bl.net_id[k], clr_min), rq = 0.5 * (vd + bl.w[k]) + ec;
                                double d2 = pt_seg_dist2(vx, vy, bl.x1[k], bl.y1[k], bl.x2[k], bl.y2[k]);
                                if (d2 < rq * rq) add_v(4, bl.layer[k], i, j, std::sqrt(d2) - 0.5 * (vd + bl.w[k]));
                            }
                        }
                    }
            }
            {
                const CSRGrid &g = tb->g_fills;
                double pr = 0.5 * vd + clr_min + 0.15;
                int x0 = clampi(static_cast<int>((vx - pr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((vx + pr) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((vy - pr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((vy + pr) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = g.idx[k];
                            if (ep_f[j] == ep) continue; ep_f[j] = ep;
                            const CFill &fl = tb->fills[j];
                            if (fl.net_id != vn && is_copper_layer(fl.layer)) {
                                double ec = tb->effective_clr(vn, fl.net_id, clr_min), rq = 0.5 * vd + ec;
                                double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1);
                                double d2 = rect_pt_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, vx, vy);
                                if (d2 < rq * rq) add_v(5, fl.layer, i, j, std::sqrt(d2) - 0.5 * vd);
                            }
                        }
                    }
            }
        }
        if (at->check_fills_vs_all) {
            const int nf = static_cast<int>(tb->fills.size());
            for (int i = 0; i < nf; ++i) {
                const CFill &fl = tb->fills[i];
                if (!is_copper_layer(fl.layer)) continue;
                uint32_t ep = ++cur_ep;
                const CSRGrid &g = tb->g_pads; const PadBucketSoA &bp = tb->b_pads;
                double m = clr_min + 0.15;
                int x0 = clampi(static_cast<int>((fl.x0 - m) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((fl.x1 + m) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((fl.y0 - m) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((fl.y1 + m) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = bp.orig[k];
                            if (ep_p[j] == ep) continue; ep_p[j] = ep;
                            if (bp.net_id[k] != fl.net_id && (bp.layer[k] == 12 || bp.layer[k] == fl.layer)) {
                                double ec = tb->effective_clr(fl.net_id, bp.net_id[k], clr_min);
                                double d2 = rect_rect_dist2(fl.x0, fl.y0, fl.x1, fl.y1,
                                                            bp.x[k] - bp.hw[k], bp.y[k] - bp.hh[k], bp.x[k] + bp.hw[k], bp.y[k] + bp.hh[k]);
                                if (d2 < ec * ec) add_v(9, fl.layer, i, j, std::sqrt(d2));
                            }
                        }
                    }
            }
        }
    } else {
        const int lyr = at->target_layer;
        const double sr = clr_min + 0.55;
        const int nl = static_cast<int>(tb->lines.size());
        for (int i = 0; i < nl; ++i) {
            const CLine &la = tb->lines[i];
            if (la.layer != lyr) continue;
            int32_t anet = la.net_id; double aw = la.w, haw = 0.5 * aw;
            double ax0 = std::min(la.x1, la.x2) - haw, ax1 = std::max(la.x1, la.x2) + haw;
            double ay0 = std::min(la.y1, la.y2) - haw, ay1 = std::max(la.y1, la.y2) + haw;
            uint32_t ep = ++cur_ep;
            {
                const CSRGrid &g = tb->g_lines; const LineBucketSoA &bl = tb->b_lines;
                int x0 = clampi(static_cast<int>((ax0 - sr) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + sr) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((ay0 - sr) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + sr) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = bl.orig[k];
                            if (j <= i || ep_l[j] == ep) continue; ep_l[j] = ep;
                            if (bl.layer[k] != lyr || bl.net_id[k] == anet) continue;
                            double ec = tb->effective_clr(anet, bl.net_id[k], clr_min), rq = 0.5 * (aw + bl.w[k]) + ec;
                            double d2 = seg_seg_dist2(la.x1, la.y1, la.x2, la.y2, bl.x1[k], bl.y1[k], bl.x2[k], bl.y2[k]);
                            if (d2 < rq * rq) add_v(6, lyr, i, j, std::sqrt(d2) - 0.5 * (aw + bl.w[k]));
                        }
                    }
            }
            {
                const CSRGrid &g = tb->g_pads; const PadBucketSoA &bp = tb->b_pads;
                double m = clr_min + 0.15;
                int x0 = clampi(static_cast<int>((ax0 - m) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + m) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((ay0 - m) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + m) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = bp.orig[k];
                            if (ep_p[j] == ep) continue; ep_p[j] = ep;
                            if (bp.net_id[k] != anet && (bp.layer[k] == 12 || bp.layer[k] == lyr)) {
                                double ec = tb->effective_clr(anet, bp.net_id[k], clr_min), pr = haw + ec;
                                if (ax1 + ec < bp.x[k] - bp.hw[k] || bp.x[k] + bp.hw[k] + ec < ax0 ||
                                    ay1 + ec < bp.y[k] - bp.hh[k] || bp.y[k] + bp.hh[k] + ec < ay0) continue;
                                double d2 = rect_seg_dist2(bp.x[k], bp.y[k], 2.0 * bp.hw[k], 2.0 * bp.hh[k], la.x1, la.y1, la.x2, la.y2);
                                if (d2 < pr * pr) add_v(7, lyr, i, j, std::sqrt(d2) - haw);
                            }
                        }
                    }
            }
            {
                const CSRGrid &g = tb->g_fills;
                double m = clr_min + 0.15;
                int x0 = clampi(static_cast<int>((ax0 - m) * g.inv_cell), 0, g.gx - 1), x1 = clampi(static_cast<int>((ax1 + m) * g.inv_cell), 0, g.gx - 1);
                int y0 = clampi(static_cast<int>((ay0 - m) * g.inv_cell), 0, g.gy - 1), y1 = clampi(static_cast<int>((ay1 + m) * g.inv_cell), 0, g.gy - 1);
                for (int gx = x0; gx <= x1; ++gx)
                    for (int gy = y0; gy <= y1; ++gy) {
                        int c = gx * g.gy + gy;
                        for (int k = g.off[c]; k < g.off[c + 1]; ++k) {
                            int j = g.idx[k];
                            if (ep_f[j] == ep) continue; ep_f[j] = ep;
                            const CFill &fl = tb->fills[j];
                            if (fl.layer == lyr && fl.net_id != anet && is_copper_layer(fl.layer)) {
                                double ec = tb->effective_clr(anet, fl.net_id, clr_min), pr = haw + ec;
                                double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1);
                                double d2 = rect_seg_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, la.x1, la.y1, la.x2, la.y2);
                                if (d2 < pr * pr) add_v(8, lyr, i, j, std::sqrt(d2) - haw);
                            }
                        }
                    }
            }
        }
    }
}

static void run_plane_floodfill(
    const TurboBoard *tb, int32_t layer, int32_t net_id, bool is_vbat_u,
    double step_f, double pour_clr,
    std::vector<uint8_t> &out_blk, std::vector<uint8_t> &out_vis, int &out_nx, int &out_ny
) {
    const int nx = static_cast<int>(std::llround(tb->board_w / step_f)) + 1;
    const int ny = static_cast<int>(std::llround(tb->board_h / step_f)) + 1;
    const size_t n2 = static_cast<size_t>(nx) * static_cast<size_t>(ny);
    out_blk.assign(n2, 0u);
    out_vis.assign(n2, 0u);
    for (int ix = 0; ix < nx; ++ix) {
        double x = ix * step_f; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
        for (int iy = 0; iy < ny; ++iy) {
            bool ok = is_vbat_u ? in_vbat_l3_plane_c(tb->board_w, tb->board_h, x, iy * step_f) : in_full_gnd_plane_c(tb->board_w, tb->board_h, x, iy * step_f);
            if (!ok) out_blk[col + iy] = 1;
        }
    }
    for (size_t m = 0; m < tb->m3_holes.size() >> 1; ++m) {
        double hx = tb->m3_holes[2 * m], hy = tb->m3_holes[2 * m + 1];
        int i0 = clampi(static_cast<int>((hx - 3.3) / step_f), 0, nx - 1), i1 = clampi(static_cast<int>((hx + 3.3) / step_f), 0, nx - 1);
        int j0 = clampi(static_cast<int>((hy - 3.3) / step_f), 0, ny - 1), j1 = clampi(static_cast<int>((hy + 3.3) / step_f), 0, ny - 1);
        for (int ix = i0; ix <= i1; ++ix) {
            double dx = ix * step_f - hx; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy) {
                double dy = iy * step_f - hy;
                if (dx * dx + dy * dy <= 3.15 * 3.15) out_blk[col + iy] = 1;
            }
        }
    }
    for (const CVia &v : tb->vias) {
        if (v.net_id == net_id) continue;
        double rt = 0.5 * v.dia + pour_clr, rt2 = rt * rt;
        int i0 = clampi(static_cast<int>((v.x - rt) / step_f), 0, nx - 1), i1 = clampi(static_cast<int>((v.x + rt) / step_f), 0, nx - 1);
        int j0 = clampi(static_cast<int>((v.y - rt) / step_f), 0, ny - 1), j1 = clampi(static_cast<int>((v.y + rt) / step_f), 0, ny - 1);
        for (int ix = i0; ix <= i1; ++ix) {
            double dx = ix * step_f - v.x; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy) {
                double dy = iy * step_f - v.y;
                if (dx * dx + dy * dy <= rt2) out_blk[col + iy] = 1;
            }
        }
    }
    for (const CPad &p : tb->pads) {
        if (p.net_id == net_id) continue;
        if (p.layer != 12 && p.layer != layer) continue;
        double rt = std::max(pour_clr, 0.25), rt2 = rt * rt;
        int i0 = clampi(static_cast<int>((p.x - 0.5 * p.w - rt) / step_f), 0, nx - 1);
        int i1 = clampi(static_cast<int>((p.x + 0.5 * p.w + rt) / step_f), 0, nx - 1);
        int j0 = clampi(static_cast<int>((p.y - 0.5 * p.h - rt) / step_f), 0, ny - 1);
        int j1 = clampi(static_cast<int>((p.y + 0.5 * p.h + rt) / step_f), 0, ny - 1);
        for (int ix = i0; ix <= i1; ++ix) {
            double x = ix * step_f; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy)
                if (rect_pt_dist2(p.x, p.y, p.w, p.h, x, iy * step_f) <= rt2) out_blk[col + iy] = 1;
        }
    }
    for (const CFill &fl : tb->fills) {
        if (fl.layer != layer || fl.net_id == net_id) continue;
        double rt = pour_clr, rt2 = rt * rt;
        int i0 = clampi(static_cast<int>((fl.x0 - rt) / step_f), 0, nx - 1), i1 = clampi(static_cast<int>((fl.x1 + rt) / step_f), 0, nx - 1);
        int j0 = clampi(static_cast<int>((fl.y0 - rt) / step_f), 0, ny - 1), j1 = clampi(static_cast<int>((fl.y1 + rt) / step_f), 0, ny - 1);
        double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1), rw = fl.x1 - fl.x0, rh = fl.y1 - fl.y0;
        for (int ix = i0; ix <= i1; ++ix) {
            double x = ix * step_f; size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy)
                if (rect_pt_dist2(cx, cy, rw, rh, x, iy * step_f) <= rt2) out_blk[col + iy] = 1;
        }
    }
    for (const CLine &ln : tb->lines) {
        if (ln.layer != layer || ln.net_id == net_id) continue;
        double rt = 0.5 * ln.w + pour_clr, rt2 = rt * rt;
        double mnx = std::min(ln.x1, ln.x2), mxx = std::max(ln.x1, ln.x2);
        int i0 = clampi(static_cast<int>((mnx - rt) / step_f), 0, nx - 1), i1 = clampi(static_cast<int>((mxx + rt) / step_f), 0, nx - 1);
        for (int ix = i0; ix <= i1; ++ix) {
            double x = ix * step_f, yl, yh;
            seg_col_y_bounds(x, ln.x1, ln.y1, ln.x2, ln.y2, rt, yl, yh);
            int j0 = clampi(static_cast<int>(yl / step_f) - 1, 0, ny - 1), j1 = clampi(static_cast<int>(yh / step_f) + 1, 0, ny - 1);
            size_t col = static_cast<size_t>(ix) * static_cast<size_t>(ny);
            for (int iy = j0; iy <= j1; ++iy)
                if (pt_seg_dist2(x, iy * step_f, ln.x1, ln.y1, ln.x2, ln.y2) <= rt2) out_blk[col + iy] = 1;
        }
    }

    auto bfs = [&](const std::vector<uint8_t> &b, std::vector<uint8_t> &v, int sx, int sy) {
        std::vector<int32_t> q; q.reserve(n2 >> 1);
        int sidx = sx * ny + sy;
        if (b[sidx]) {
            /* Find nearest unblocked seed within 3mm */
            int best = -1, bd2 = 1 << 30;
            int rad = static_cast<int>(std::ceil(3.0 / step_f));
            for (int dx = -rad; dx <= rad; ++dx)
                for (int dy = -rad; dy <= rad; ++dy) {
                    int x1 = sx + dx, y1 = sy + dy;
                    if (static_cast<unsigned>(x1) < static_cast<unsigned>(nx) &&
                        static_cast<unsigned>(y1) < static_cast<unsigned>(ny) && !b[x1 * ny + y1]) {
                        int d2 = dx * dx + dy * dy;
                        if (d2 < bd2) { bd2 = d2; best = x1 * ny + y1; }
                    }
                }
            if (best < 0) return;
            sidx = best;
        }
        v[sidx] = 1; q.push_back(sidx);
        static constexpr int D4X[4] = {1, -1, 0, 0}, D4Y[4] = {0, 0, 1, -1};
        for (size_t qh = 0; qh < q.size(); ++qh) {
            int cur = q[qh], cx = cur / ny, cy = cur % ny;
            for (int d = 0; d < 4; ++d) {
                int nx1 = cx + D4X[d], ny1 = cy + D4Y[d];
                if (static_cast<unsigned>(nx1) < static_cast<unsigned>(nx) &&
                    static_cast<unsigned>(ny1) < static_cast<unsigned>(ny)) {
                    int ni = nx1 * ny + ny1;
                    if (!v[ni] && !b[ni]) { v[ni] = 1; q.push_back(ni); }
                }
            }
        }
    };

    int sx = clampi(static_cast<int>(std::llround(0.5 * tb->board_w / step_f)), 0, nx - 1);
    int sy = clampi(static_cast<int>(std::llround((is_vbat_u ? std::min(25.0, 0.5 * tb->board_h) : 0.5 * tb->board_h) / step_f)), 0, ny - 1);
    bfs(out_blk, out_vis, sx, sy);
    out_nx = nx; out_ny = ny;
}

static inline bool grid_pt_conn(const uint8_t *vis, int nx, int ny, double x, double y, double step_f, int rad = 1) noexcept {
    int ix0 = static_cast<int>(std::llround(x / step_f)), iy0 = static_cast<int>(std::llround(y / step_f));
    for (int dx = -rad; dx <= rad; ++dx)
        for (int dy = -rad; dy <= rad; ++dy) {
            int ix = ix0 + dx, iy = iy0 + dy;
            if (static_cast<unsigned>(ix) < static_cast<unsigned>(nx) &&
                static_cast<unsigned>(iy) < static_cast<unsigned>(ny) &&
                vis[static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy)]) return true;
        }
    return false;
}

/* 4-Thread High-Resolution 0.10mm Copper Pour Integrity & Morphological Neck-Down Pre-Audit */
struct PourTask {
    const TurboBoard *tb;
    int32_t layer, net_id;
    bool is_vbat_u;
    double step_mm, pour_clr, min_neck_mm;
    CPourAudit out;
};

static void pour_worker_fn(PourTask *pt) {
    std::vector<uint8_t> blk, vis;
    int nx = 0, ny = 0;
    run_plane_floodfill(pt->tb, pt->layer, pt->net_id, pt->is_vbat_u, pt->step_mm, pt->pour_clr, blk, vis, nx, ny);

    size_t area_cells = 0;
    for (uint8_t v : vis) area_cells += v;
    int rad = std::max(1, static_cast<int>(std::ceil(0.25 / pt->step_mm)));

    int tot_v = 0, disc_v = 0;
    for (const CVia &v : pt->tb->vias) {
        if (v.net_id != pt->net_id) continue;
        ++tot_v;
        if (!grid_pt_conn(vis.data(), nx, ny, v.x, v.y, pt->step_mm, rad)) ++disc_v;
    }

    /* Morphological erosion by half min_neck_mm to catch fragile copper slivers! */
    int er_r = std::max(1, static_cast<int>(std::llround(0.5 * pt->min_neck_mm / pt->step_mm)));
    size_t n2 = static_cast<size_t>(nx) * static_cast<size_t>(ny);
    std::vector<uint8_t> eroded_blk = blk;
    for (int ix = 0; ix < nx; ++ix) {
        for (int iy = 0; iy < ny; ++iy) {
            if (!blk[static_cast<size_t>(ix) * static_cast<size_t>(ny) + static_cast<size_t>(iy)]) continue;
            int x0 = std::max(0, ix - er_r), x1 = std::min(nx - 1, ix + er_r);
            int y0 = std::max(0, iy - er_r), y1 = std::min(ny - 1, iy + er_r);
            for (int ax = x0; ax <= x1; ++ax) {
                size_t col = static_cast<size_t>(ax) * static_cast<size_t>(ny);
                for (int ay = y0; ay <= y1; ++ay) eroded_blk[col + static_cast<size_t>(ay)] = 1;
            }
        }
    }
    std::vector<uint8_t> vis_e(n2, 0u);
    std::vector<int32_t> q; q.reserve(n2 >> 1);
    int sx = clampi(static_cast<int>(std::llround(0.5 * pt->tb->board_w / pt->step_mm)), 0, nx - 1);
    int sy = clampi(static_cast<int>(std::llround((pt->is_vbat_u ? std::min(25.0, 0.5 * pt->tb->board_h) : 0.5 * pt->tb->board_h) / pt->step_mm)), 0, ny - 1);
    int sidx = sx * ny + sy;
    if (eroded_blk[sidx]) {
        int best = -1, bd2 = 1 << 30;
        int r0 = static_cast<int>(std::ceil(4.0 / pt->step_mm));
        for (int dx = -r0; dx <= r0; ++dx)
            for (int dy = -r0; dy <= r0; ++dy) {
                int x1 = sx + dx, y1 = sy + dy;
                if (static_cast<unsigned>(x1) < static_cast<unsigned>(nx) &&
                    static_cast<unsigned>(y1) < static_cast<unsigned>(ny) && !eroded_blk[x1 * ny + y1]) {
                    int d2 = dx * dx + dy * dy;
                    if (d2 < bd2) { bd2 = d2; best = x1 * ny + y1; }
                }
            }
        sidx = best;
    }
    if (sidx >= 0) {
        vis_e[sidx] = 1; q.push_back(sidx);
        static constexpr int D4X[4] = {1, -1, 0, 0}, D4Y[4] = {0, 0, 1, -1};
        for (size_t qh = 0; qh < q.size(); ++qh) {
            int cur = q[qh], cx = cur / ny, cy = cur % ny;
            for (int d = 0; d < 4; ++d) {
                int nx1 = cx + D4X[d], ny1 = cy + D4Y[d];
                if (static_cast<unsigned>(nx1) < static_cast<unsigned>(nx) &&
                    static_cast<unsigned>(ny1) < static_cast<unsigned>(ny)) {
                    int ni = nx1 * ny + ny1;
                    if (!vis_e[ni] && !eroded_blk[ni]) { vis_e[ni] = 1; q.push_back(ni); }
                }
            }
        }
    }
    int neck_disc = 0;
    int rad_e = rad + er_r + 1;
    for (const CVia &v : pt->tb->vias) {
        if (v.net_id != pt->net_id) continue;
        if (!grid_pt_conn(vis_e.data(), nx, ny, v.x, v.y, pt->step_mm, rad_e)) ++neck_disc;
    }

    pt->out = {pt->layer, pt->net_id, tot_v, disc_v, neck_disc, static_cast<double>(area_cells) * pt->step_mm * pt->step_mm};
}

API int32_t tb_audit_pours(
    TurboBoard *tb, int32_t gnd_net_id, int32_t vbat_net_id,
    double step_mm, double pour_clr, double min_neck_mm,
    CPourAudit *out_4_pours
) {
    tb_ensure_grids(tb);
    PourTask tasks[4] = {
        {tb, 15, gnd_net_id,  false, step_mm, pour_clr, min_neck_mm, {}},
        {tb, 16, vbat_net_id, true,  step_mm, pour_clr, min_neck_mm, {}},
        {tb, 18, gnd_net_id,  false, step_mm, pour_clr, min_neck_mm, {}},
        {tb,  2, gnd_net_id,  false, step_mm, pour_clr, min_neck_mm, {}},
    };
    std::thread th[4];
    for (int i = 0; i < 4; ++i) th[i] = std::thread(pour_worker_fn, &tasks[i]);
    for (int i = 0; i < 4; ++i) {
        th[i].join();
        out_4_pours[i] = tasks[i].out;
    }
    return 0;
}

static int count_net_islands_impl(
    const TurboBoard *tb, int32_t net_id,
    int n_sub_pads, const int32_t *sub_pads,
    bool use_gnd_plane, bool use_vbat_plane, const uint8_t *l3_vis, int l3_nx, int l3_ny,
    double tol, double ll_tol
) {
    if (n_sub_pads <= 1) return 1;
    std::vector<int32_t> vi, li, fi;
    for (int i = 0; i < static_cast<int>(tb->vias.size()); ++i)  if (tb->vias[i].net_id == net_id) vi.push_back(i);
    for (int i = 0; i < static_cast<int>(tb->lines.size()); ++i) if (tb->lines[i].net_id == net_id) li.push_back(i);
    for (int i = 0; i < static_cast<int>(tb->fills.size()); ++i) if (tb->fills[i].net_id == net_id && is_copper_layer(tb->fills[i].layer)) fi.push_back(i);

    const int NP = n_sub_pads, nv = static_cast<int>(vi.size()), nl = static_cast<int>(li.size()), nf = static_cast<int>(fi.size());
    const int N = NP + nv + nl + nf + 1, PLANE = NP + nv + nl + nf;
    std::vector<int32_t> par(static_cast<size_t>(N));
    for (int i = 0; i < N; ++i) par[i] = i;

    const double tol2 = tol * tol;
    for (int i = 0; i < NP; ++i) {
        const CPad &p = tb->pads[static_cast<size_t>(sub_pads[i])];
        if (use_gnd_plane && p.layer == 12) uf_uni(par.data(), i, PLANE);
        else if (use_vbat_plane && p.layer == 12) {
            bool ok = l3_vis ? grid_pt_conn(l3_vis, l3_nx, l3_ny, p.x, p.y, 0.25, 1) : in_vbat_l3_plane_c(tb->board_w, tb->board_h, p.x, p.y);
            if (ok) uf_uni(par.data(), i, PLANE);
        }
        for (int j = 0; j < nv; ++j) {
            const CVia &v = tb->vias[static_cast<size_t>(vi[j])];
            double r = 0.5 * v.dia + tol;
            if (rect_pt_dist2(p.x, p.y, p.w, p.h, v.x, v.y) <= r * r) uf_uni(par.data(), i, NP + j);
        }
        for (int k = 0; k < nl; ++k) {
            const CLine &ln = tb->lines[static_cast<size_t>(li[k])];
            if (p.layer == ln.layer || p.layer == 12 || ln.layer == 12) {
                double r = 0.5 * ln.w + tol;
                if (rect_seg_dist2(p.x, p.y, p.w, p.h, ln.x1, ln.y1, ln.x2, ln.y2) <= r * r)
                    uf_uni(par.data(), i, NP + nv + k);
            }
        }
        for (int m = 0; m < nf; ++m) {
            const CFill &fl = tb->fills[static_cast<size_t>(fi[m])];
            if (p.layer == fl.layer || p.layer == 12 || fl.layer == 12) {
                if (rect_rect_dist2(p.x - 0.5 * p.w, p.y - 0.5 * p.h, p.x + 0.5 * p.w, p.y + 0.5 * p.h,
                                    fl.x0, fl.y0, fl.x1, fl.y1) <= tol2)
                    uf_uni(par.data(), i, NP + nv + nl + m);
            }
        }
    }
    for (int j = 0; j < nv; ++j) {
        const CVia &v = tb->vias[static_cast<size_t>(vi[j])];
        if (use_gnd_plane) uf_uni(par.data(), NP + j, PLANE);
        else if (use_vbat_plane) {
            bool ok = l3_vis ? grid_pt_conn(l3_vis, l3_nx, l3_ny, v.x, v.y, 0.25, 1) : in_vbat_l3_plane_c(tb->board_w, tb->board_h, v.x, v.y);
            if (ok) uf_uni(par.data(), NP + j, PLANE);
        }
        for (int k = 0; k < nl; ++k) {
            const CLine &ln = tb->lines[static_cast<size_t>(li[k])];
            double r = 0.5 * (v.dia + ln.w) + tol;
            if (pt_seg_dist2(v.x, v.y, ln.x1, ln.y1, ln.x2, ln.y2) <= r * r) uf_uni(par.data(), NP + j, NP + nv + k);
        }
        for (int m = 0; m < nf; ++m) {
            const CFill &fl = tb->fills[static_cast<size_t>(fi[m])];
            double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1), r = 0.5 * v.dia + tol;
            if (rect_pt_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, v.x, v.y) <= r * r)
                uf_uni(par.data(), NP + j, NP + nv + nl + m);
        }
    }
    for (int k = 0; k < nl; ++k) {
        const CLine &l1 = tb->lines[static_cast<size_t>(li[k])];
        double ax0 = std::min(l1.x1, l1.x2) - 0.5 * l1.w, ax1 = std::max(l1.x1, l1.x2) + 0.5 * l1.w;
        double ay0 = std::min(l1.y1, l1.y2) - 0.5 * l1.w, ay1 = std::max(l1.y1, l1.y2) + 0.5 * l1.w;
        for (int k2 = k + 1; k2 < nl; ++k2) {
            const CLine &l2 = tb->lines[static_cast<size_t>(li[k2])];
            if (l1.layer != l2.layer) continue;
            double m = 0.5 * l2.w + ll_tol;
            if (ax1 + m < std::min(l2.x1, l2.x2) || std::max(l2.x1, l2.x2) + m < ax0) continue;
            if (ay1 + m < std::min(l2.y1, l2.y2) || std::max(l2.y1, l2.y2) + m < ay0) continue;
            double r = 0.5 * (l1.w + l2.w) + ll_tol;
            if (seg_seg_dist2(l1.x1, l1.y1, l1.x2, l1.y2, l2.x1, l2.y1, l2.x2, l2.y2) <= r * r)
                uf_uni(par.data(), NP + nv + k, NP + nv + k2);
        }
        for (int m = 0; m < nf; ++m) {
            const CFill &fl = tb->fills[static_cast<size_t>(fi[m])];
            if (l1.layer != fl.layer) continue;
            double cx = 0.5 * (fl.x0 + fl.x1), cy = 0.5 * (fl.y0 + fl.y1), r = 0.5 * l1.w + tol;
            if (rect_seg_dist2(cx, cy, fl.x1 - fl.x0, fl.y1 - fl.y0, l1.x1, l1.y1, l1.x2, l1.y2) <= r * r)
                uf_uni(par.data(), NP + nv + k, NP + nv + nl + m);
        }
    }
    for (int m = 0; m < nf; ++m) {
        const CFill &f1 = tb->fills[static_cast<size_t>(fi[m])];
        for (int m2 = m + 1; m2 < nf; ++m2) {
            const CFill &f2 = tb->fills[static_cast<size_t>(fi[m2])];
            if (f1.layer == f2.layer && rect_rect_dist2(f1.x0, f1.y0, f1.x1, f1.y1, f2.x0, f2.y0, f2.x1, f2.y1) <= tol2)
                uf_uni(par.data(), NP + nv + nl + m, NP + nv + nl + m2);
        }
    }

    int islands = 0;
    for (int i = 0; i < NP; ++i) {
        int r = uf_find(par.data(), i);
        bool seen = false;
        for (int k = 0; k < i; ++k) if (uf_find(par.data(), k) == r) { seen = true; break; }
        if (!seen) ++islands;
    }
    return islands;
}

API int32_t tb_check_net_islands(
    TurboBoard *tb, int32_t net_id, int32_t n_sub_pads, const int32_t *sub_pad_indices,
    int32_t use_gnd_plane, int32_t use_vbat_plane, double tol, double ll_tol
) {
    return count_net_islands_impl(tb, net_id, n_sub_pads, sub_pad_indices,
                                  use_gnd_plane != 0, use_vbat_plane != 0, nullptr, 0, 0, tol, ll_tol);
}

API int32_t tb_audit_board(
    TurboBoard *tb,
    double clr_min, double wall_min, int32_t check_fills_vs_all,
    int32_t check_l3_vbat, int32_t vbat_net_id, int32_t gnd_net_id,
    int32_t check_conn_all, double conn_tol, double conn_ll_tol,
    int32_t max_viols, CAuditViol *out_viols, int32_t *out_n_viols, double *out_min_wall,
    int32_t max_disc, int32_t *out_disc_vias, int32_t *out_n_disc,
    int32_t max_unconn, int32_t *out_unconn_nets, int32_t *out_unconn_islands, int32_t *out_n_unconn
) {
    (void)wall_min;
    tb_ensure_grids(tb);

    static constexpr int TASKS[5] = {0, 1, 2, 16, 17};
    AuditLayerTask tasks[5];
    std::thread threads[5];
    int per_cap = max_viols > 0 ? max_viols : 1024;
    for (int t = 0; t < 5; ++t) {
        tasks[t].tb = tb; tasks[t].target_layer = TASKS[t];
        tasks[t].clr_min = clr_min; tasks[t].check_fills_vs_all = check_fills_vs_all;
        tasks[t].min_wall = 999.0; tasks[t].cap_viols = per_cap;
        threads[t] = std::thread(audit_layer_worker, &tasks[t]);
    }

    /* Main thread runs L3 VBAT flood-fill + 161-net Union-Find concurrently on core #6! */
    std::vector<uint8_t> l3_blk, l3_vis;
    int l3_nx = 0, l3_ny = 0, n_disc = 0;
    if (check_l3_vbat && vbat_net_id > 0) {
        run_plane_floodfill(tb, 16, vbat_net_id, true, 0.25, 0.22, l3_blk, l3_vis, l3_nx, l3_ny);
        for (int i = 0; i < static_cast<int>(tb->vias.size()); ++i) {
            if (tb->vias[i].net_id == vbat_net_id && !grid_pt_conn(l3_vis.data(), l3_nx, l3_ny, tb->vias[i].x, tb->vias[i].y, 0.25, 1)) {
                if (n_disc < max_disc) out_disc_vias[n_disc] = i;
                ++n_disc;
            }
        }
    }
    if (out_n_disc) *out_n_disc = n_disc;

    int n_unc = 0;
    if (check_conn_all) {
        int32_t max_nid = 0;
        for (const CPad &p : tb->pads) if (p.net_id > max_nid) max_nid = p.net_id;
        std::vector<int32_t> ncnt(static_cast<size_t>(max_nid) + 1, 0);
        for (const CPad &p : tb->pads) if (p.net_id > 0) ncnt[static_cast<size_t>(p.net_id)]++;
        std::vector<int32_t> noff(static_cast<size_t>(max_nid) + 2, 0);
        int tot = 0;
        for (int n = 0; n <= max_nid; ++n) { noff[n] = tot; tot += ncnt[n]; }
        noff[max_nid + 1] = tot;
        std::vector<int32_t> npads(static_cast<size_t>(tot) + 1);
        std::fill(ncnt.begin(), ncnt.end(), 0);
        for (int i = 0; i < static_cast<int>(tb->pads.size()); ++i) {
            int32_t nid = tb->pads[i].net_id;
            if (nid > 0) npads[static_cast<size_t>(noff[nid] + ncnt[nid]++)] = i;
        }
        const uint8_t *vis_p = l3_vis.empty() ? nullptr : l3_vis.data();
        for (int nid = 1; nid <= max_nid; ++nid) {
            int cnt = noff[nid + 1] - noff[nid];
            if (cnt <= 1) continue;
            int isl = count_net_islands_impl(tb, nid, cnt, &npads[static_cast<size_t>(noff[nid])],
                                             (nid == gnd_net_id), (nid == vbat_net_id),
                                             vis_p, l3_nx, l3_ny, conn_tol, conn_ll_tol);
            if (isl > 1) {
                if (n_unc < max_unconn) { out_unconn_nets[n_unc] = nid; out_unconn_islands[n_unc] = isl; }
                ++n_unc;
            }
        }
    }
    if (out_n_unconn) *out_n_unconn = n_unc;

    int total_v = 0; double min_w = 999.0;
    for (int t = 0; t < 5; ++t) {
        threads[t].join();
        if (tasks[t].min_wall < min_w) min_w = tasks[t].min_wall;
        for (const CAuditViol &v : tasks[t].viols)
            if (total_v < max_viols) out_viols[total_v++] = v;
    }
    if (out_n_viols)  *out_n_viols = total_v;
    if (out_min_wall) *out_min_wall = min_w;
    return 0;
}

/* ============================================================================
 * 6. Clearance-Safe Adaptive 45-deg Corner Chamfer
 * ============================================================================ */
API int32_t tb_safe_chamfer(
    TurboBoard *tb, int32_t layer, int32_t net_id, double w, double chamfer, double clr_min,
    int32_t n_pts, const double *in_xy, int32_t max_out, double *out_xy
) {
    tb_ensure_grids(tb);
    if (n_pts <= 0 || max_out <= 0) return 0;
    if (n_pts <= 2 || chamfer <= 0.0) {
        int m = std::min(n_pts, max_out);
        std::memcpy(out_xy, in_xy, static_cast<size_t>(2 * m) * sizeof(double));
        return m;
    }
    int o = 0;
    out_xy[0] = in_xy[0]; out_xy[1] = in_xy[1]; o = 1;
    for (int i = 1; i < n_pts - 1; ++i) {
        double px = in_xy[2 * (i - 1)], py = in_xy[2 * (i - 1) + 1];
        double cx = in_xy[2 * i],       cy = in_xy[2 * i + 1];
        double nx = in_xy[2 * (i + 1)], ny = in_xy[2 * (i + 1) + 1];
        double v1x = px - cx, v1y = py - cy, l1 = std::sqrt(v1x * v1x + v1y * v1y);
        double v2x = nx - cx, v2y = ny - cy, l2 = std::sqrt(v2x * v2x + v2y * v2y);
        if (l1 < 1e-4 || l2 < 1e-4) continue;
        double dot = (v1x * v2x + v1y * v2y) / (l1 * l2);
        if (dot < 0.65 && o + 2 <= max_out) {
            double c = std::min({chamfer, 0.44 * l1, 0.44 * l2});
            double ax = std::round((cx + v1x / l1 * c) * 10000.0) / 10000.0;
            double ay = std::round((cy + v1y / l1 * c) * 10000.0) / 10000.0;
            double bx = std::round((cx + v2x / l2 * c) * 10000.0) / 10000.0;
            double by = std::round((cy + v2y / l2 * c) * 10000.0) / 10000.0;
            if (static_seg_clear(tb, layer, net_id, ax, ay, bx, by, w, clr_min)) {
                out_xy[2 * o] = ax; out_xy[2 * o + 1] = ay; ++o;
                out_xy[2 * o] = bx; out_xy[2 * o + 1] = by; ++o;
                continue;
            }
        }
        if (o < max_out) { out_xy[2 * o] = cx; out_xy[2 * o + 1] = cy; ++o; }
    }
    if (o < max_out) { out_xy[2 * o] = in_xy[2 * (n_pts - 1)]; out_xy[2 * o + 1] = in_xy[2 * (n_pts - 1) + 1]; ++o; }
    return o;
}
