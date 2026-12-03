// fastops.hpp - Lyrelight's faster versions of demucs.cpp's building blocks.
//
// demucs.cpp (MIT, Sevag H) builds its convolution matrices one number at a time, in an order that jumps across
// memory, and its transposed convolutions multiply a matrix that is three quarters zeros (1 GB for the last
// decoder). These do the same sums, reading and writing memory in order:
//
//   - a convolution is a matrix product, weights (Cout x Cin*KH*KW) times columns built from whole runs of
//     channels, written straight into the output's own layout; the weights are used as they are stored;
//   - a transposed convolution multiplies the input by the weights, then adds up the pieces that land on each
//     output point (no zero-filled matrix);
//   - norms, GLU, GELU, scaling and axis swaps go through memory in order.
//
// Work is shared out as small independent tasks - a tile of a matrix product, a run of a tensor - that a pool of
// threads takes as each one comes free. Eigen's own threaded product splits a product evenly and makes its threads
// wait for each other, which leaves fast cores idle behind slow ones and stalls when two products share the pool;
// here every matrix product inside a task runs on that task's thread alone.
//
// Every function gives the shapes the original gives, including its quirks (the output length of a dilated
// convolution, which the callers crop, and an unbiased variance in the norms).
#ifndef EG_FASTOPS_HPP
#define EG_FASTOPS_HPP

#include "egprof.hpp"
#include "tensor.hpp"
#include <Eigen/Dense>
#include <unsupported/Eigen/CXX11/Tensor>
#include <unsupported/Eigen/SpecialFunctions>

#include <algorithm>
#include <array>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <cstring>
#include <deque>
#include <functional>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <vector>

namespace egfast
{
using Index = Eigen::Index;
using Eigen::ArrayXf;
using Eigen::Map;
using Eigen::MatrixXf;

// --- the pool --------------------------------------------------------------------------------------------------

inline thread_local bool in_worker = false;

class Pool
{
  public:
    // n threads; each runs `setup` first (the caller flushes tiny numbers to zero there)
    Pool(int n, std::function<void()> setup)
    {
        for (int i = 0; i < n; ++i)
            threads.emplace_back([this, setup]() {
                in_worker = true;
                if (setup)
                    setup();
                for (;;)
                {
                    std::function<void()> job;
                    {
                        std::unique_lock<std::mutex> g(lock);
                        bell.wait(g, [this] { return stop || !jobs.empty(); });
                        if (jobs.empty())
                            return;
                        job = std::move(jobs.front());
                        jobs.pop_front();
                    }
                    job();
                }
            });
    }
    ~Pool()
    {
        {
            std::lock_guard<std::mutex> g(lock);
            stop = true;
        }
        bell.notify_all();
        for (auto &t : threads)
            t.join();
    }
    void add(std::function<void()> job)
    {
        {
            std::lock_guard<std::mutex> g(lock);
            jobs.push_back(std::move(job));
        }
        bell.notify_one();
    }
    int size() const { return (int)threads.size(); }

  private:
    std::vector<std::thread> threads;
    std::mutex lock;
    std::condition_variable bell;
    std::deque<std::function<void()>> jobs;
    bool stop = false;
};

inline Pool *&the_pool()
{
    static Pool *p = nullptr;
    return p;
}
inline void use_pool(Pool *p) { the_pool() = p; }

// how many threads a share-out here can count on: the pool's and the caller's (1 inside a task)
inline Index workers()
{
    Pool *p = the_pool();
    return (p == nullptr || in_worker) ? 1 : p->size() + 1;
}

// f(i) for each i in [0, n): the caller and the pool's threads take the next i as each comes free.
template <class F> inline void pool_for(Index n, const F &f)
{
    if (n <= 0)
        return;
    Pool *p = the_pool();
    if (p == nullptr || in_worker || n == 1)
    {
        for (Index i = 0; i < n; ++i)
            f(i);
        return;
    }
    struct State
    {
        std::atomic<Index> next{0}, done{0};
        Index n = 0;
        const F *f = nullptr;
        std::mutex lock;
        std::condition_variable bell;
        void run()
        {
            for (Index i; (i = next++) < n;)
            {
                (*f)(i);
                if (++done == n)
                {
                    std::lock_guard<std::mutex> g(lock);
                    bell.notify_all();
                }
            }
        }
    };
    // a helper that starts late, after the work is done, finds nothing left and only touches the shared state
    auto s = std::make_shared<State>();
    s->n = n;
    s->f = &f;
    const Index helpers = std::min<Index>(n - 1, p->size());
    for (Index h = 0; h < helpers; ++h)
        p->add([s]() { s->run(); });
    s->run();
    std::unique_lock<std::mutex> g(s->lock);
    s->bell.wait(g, [&] { return s->done.load() == n; });
}

inline Index task_count(Index n, Index grain)
{
    return std::max<Index>(1, std::min<Index>(workers(), (n + grain - 1) / std::max<Index>(1, grain)));
}

// f(task, begin, end) for `tasks` even shares of [0, n)
template <class F> inline void parallel_tasks(Index n, Index tasks, const F &f)
{
    if (n <= 0)
        return;
    pool_for(tasks, [&](Index i) { f(i, n * i / tasks, n * (i + 1) / tasks); });
}

// f(begin, end) over shares of [0, n), each at least `grain` long, a few shares for each thread
template <class F> inline void parallel_for(Index n, Index grain, const F &f)
{
    const Index tasks = std::max<Index>(1, std::min<Index>(3 * workers(), (n + grain - 1) / std::max<Index>(1, grain)));
    parallel_tasks(n, tasks, [&f](Index, Index a, Index b) { f(a, b); });
}

// tiles (rb x cb) for an M x N result: about three for each thread, no side below `least` unless the result is
inline void tiles(Index M, Index N, Index &rb, Index &cb, Index least = 32)
{
    const Index want = 3 * workers();
    rb = M;
    cb = N;
    while (((M + rb - 1) / rb) * ((N + cb - 1) / cb) < want)
    {
        if (cb >= rb && cb >= 2 * least)
            cb = (cb + 1) / 2;
        else if (rb >= 2 * least)
            rb = (rb + 1) / 2;
        else if (cb >= 2 * least)
            cb = (cb + 1) / 2;
        else
            break;
    }
}

// a thread's own scratch space (at least n floats)
inline float *scratch(Index n)
{
    thread_local std::vector<float> s;
    if ((Index)s.size() < n)
        s.resize((size_t)n);
    return s.data();
}
inline float *scratch2(Index n)
{
    thread_local std::vector<float> s;
    if ((Index)s.size() < n)
        s.resize((size_t)n);
    return s.data();
}

template <class A> inline void gelu_array(A &&v) { v = 0.5f * v * (1.0f + (v * 0.70710678118654752f).erf()); }

// --- matrix products -------------------------------------------------------------------------------------------

// dst (M x N) = A (M x K) * W^T, W (N x K) as a linear layer stores it; then + bias(n), GELU, * scale(n) if given
template <class DA, class DW>
inline void linear(MatrixXf &dst, const DA &A, const DW &W, const float *bias, bool gelu, const float *scale)
{
    EGT("linear");
    const Index M = A.rows(), N = W.rows();
    dst.resize(M, N);
    Index rb, cb;
    tiles(M, N, rb, cb, 64);
    const Index nr = (M + rb - 1) / rb, nc = (N + cb - 1) / cb;
    pool_for(nr * nc, [&](Index t) {
        const Index r0 = (t % nr) * rb, c0 = (t / nr) * cb, rn = std::min(rb, M - r0), cn = std::min(cb, N - c0);
        auto blk = dst.block(r0, c0, rn, cn);
        blk.noalias() = A.middleRows(r0, rn) * W.middleRows(c0, cn).transpose();
        if (bias)
            blk.array().rowwise() += Map<const Eigen::RowVectorXf>(bias + c0, cn).array();
        if (gelu)
            gelu_array(blk.array());
        if (scale)
            blk.array().rowwise() *= Map<const Eigen::RowVectorXf>(scale + c0, cn).array();
    });
}

// Multi-head attention, softmax(Q K^T / sqrt(d)) V for each head's columns, a block of query rows at a time so
// the scores of a whole head never have to be held: Q (T x C), K and V (S x C) -> out (T x C).
inline void attention(const MatrixXf &Q, const MatrixXf &K, const MatrixXf &V, int heads, MatrixXf &out)
{
    EGT("attention");
    const Index T = Q.rows(), S = K.rows(), C = Q.cols(), d = C / heads, RB = 96;
    const Index blocks = (T + RB - 1) / RB;
    const float root = std::sqrt((float)d);
    out.resize(T, C);
    pool_for(heads * blocks, [&](Index task) {
        const Index h = task % heads, r0 = (task / heads) * RB, n = std::min(RB, T - r0);
        Map<MatrixXf> scores(scratch(n * S), n, S);
        scores.noalias() = Q.block(r0, h * d, n, d) * K.middleCols(h * d, d).transpose();
        scores /= root;
        Eigen::ArrayXf top = scores.rowwise().maxCoeff().array();
        Eigen::ArrayXf sum = Eigen::ArrayXf::Zero(n);
        for (Index c = 0; c < S; ++c)
        {
            auto col = scores.col(c).array();
            col = (col - top).exp();
            sum += col;
        }
        const Eigen::ArrayXf inv = sum.inverse();
        for (Index c = 0; c < S; ++c)
            scores.col(c).array() *= inv;
        out.block(r0, h * d, n, d).noalias() = scores * V.middleCols(h * d, d);
    });
}

// --- element-wise ----------------------------------------------------------------------------------------------

inline void gelu_inplace(float *p, Index n)
{
    EGT("gelu");
    parallel_for(n, 1 << 14, [p](Index a, Index b) { gelu_array(Map<ArrayXf>(p + a, b - a)); });
}

// y(:, c, :) = x(:, c, :) * scale(c) for x (B, C, T)
inline Eigen::Tensor3dXf layer_scale(const Eigen::Tensor3dXf &x, const Eigen::Tensor1dXf &scale)
{
    EGT("layer_scale");
    const Index B = x.dimension(0), C = x.dimension(1), T = x.dimension(2);
    Eigen::Tensor3dXf y(B, C, T);
    const float *xp = x.data();
    float *yp = y.data();
    Map<const Eigen::RowVectorXf> s(scale.data(), C);
    parallel_for(T, std::max<Index>(1, (1 << 14) / std::max<Index>(1, B * C)), [&](Index a, Index b) {
        for (Index t = a; t < b; ++t)
            Map<MatrixXf>(yp + B * C * t, B, C).noalias() =
                (Map<const MatrixXf>(xp + B * C * t, B, C).array().rowwise() * s.array()).matrix();
    });
    return y;
}

// GLU along `dim`: the first half times the logistic of the second half.
inline Eigen::Tensor3dXf glu(const Eigen::Tensor3dXf &x, int dim)
{
    EGT("glu");
    const Index d[3] = {x.dimension(0), x.dimension(1), x.dimension(2)};
    const Index L = d[dim], h = L / 2;
    Index inner = 1, outer = 1;
    for (int i = 0; i < dim; ++i)
        inner *= d[i];
    for (int i = dim + 1; i < 3; ++i)
        outer *= d[i];
    Index od[3] = {d[0], d[1], d[2]};
    od[dim] = h;
    Eigen::Tensor3dXf y(od[0], od[1], od[2]);
    const float *xp = x.data();
    float *yp = y.data();
    const Index run = inner * h; // for each outer index: `run` floats of the first half, then of the second
    const Index total = run * outer;
    parallel_for(total, 1 << 14, [&](Index a, Index b) {
        while (a < b)
        {
            const Index o = a / run, j = a % run, n = std::min(b - a, run - j);
            Map<const ArrayXf> first(xp + inner * L * o + j, n), second(xp + inner * (L * o + h) + j, n);
            Map<ArrayXf>(yp + a, n) = first * (1.0f + (-second).exp()).inverse();
            a += n;
        }
    });
    return y;
}

// --- norms -----------------------------------------------------------------------------------------------------

// GroupNorm over (C/groups channels, T) for each b of x (B, C, T), with demucs.cpp's unbiased variance;
// then weight and bias per channel, then GELU if asked.
inline Eigen::Tensor3dXf group_norm(const Eigen::Tensor3dXf &x, const float *weight, const float *bias, int groups,
                                    float eps, bool gelu)
{
    EGT("group_norm");
    const Index B = x.dimension(0), C = x.dimension(1), T = x.dimension(2), G = groups, gs = C / G;
    const float *xp = x.data();
    const Index tasks = task_count(T, std::max<Index>(1, (1 << 15) / std::max<Index>(1, B * C)));
    std::vector<double> sums((size_t)(tasks * 2 * G * B), 0.0);
    parallel_tasks(T, tasks, [&](Index task, Index a, Index b) {
        double *s = sums.data() + task * 2 * G * B, *q = s + G * B;
        for (Index t = a; t < b; ++t)
            for (Index c = 0; c < C; ++c)
            {
                const float *v = xp + B * (c + C * t);
                double *sg = s + (c / gs) * B, *qg = q + (c / gs) * B;
                for (Index i = 0; i < B; ++i)
                {
                    const double f = v[i];
                    sg[i] += f;
                    qg[i] += f * f;
                }
            }
    });
    const double n = (double)(gs * T);
    std::vector<float> mean((size_t)(G * B)), inv((size_t)(G * B));
    for (Index k = 0; k < G * B; ++k)
    {
        double s = 0, q = 0;
        for (Index task = 0; task < tasks; ++task)
        {
            s += sums[(size_t)(task * 2 * G * B + k)];
            q += sums[(size_t)(task * 2 * G * B + G * B + k)];
        }
        const double m = s / n;
        const double var = std::max(0.0, (q - s * m) / (n - 1));
        mean[(size_t)k] = (float)m;
        inv[(size_t)k] = (float)(1.0 / std::sqrt(var + eps));
    }
    Eigen::Tensor3dXf y(B, C, T);
    float *yp = y.data();
    parallel_for(T, std::max<Index>(1, (1 << 14) / std::max<Index>(1, B * C)), [&](Index a, Index b) {
        for (Index t = a; t < b; ++t)
        {
            for (Index c = 0; c < C; ++c)
            {
                const Index g = c / gs;
                Map<const ArrayXf> v(xp + B * (c + C * t), B), m(mean.data() + g * B, B), s(inv.data() + g * B, B);
                Map<ArrayXf> out(yp + B * (c + C * t), B);
                out = (v - m) * s * weight[c] + bias[c];
            }
            if (gelu)
                gelu_array(Map<ArrayXf>(yp + B * C * t, B * C));
        }
    });
    return y;
}

// LayerNorm over the last axis of x (I, J, W), per (i, j), with demucs.cpp's unbiased variance.
inline Eigen::Tensor3dXf layer_norm(const Eigen::Tensor3dXf &x, const float *weight, const float *bias, float eps)
{
    EGT("layer_norm");
    const Index R = x.dimension(0) * x.dimension(1), W = x.dimension(2);
    Eigen::Tensor3dXf y(x.dimension(0), x.dimension(1), W);
    Map<const MatrixXf> X(x.data(), R, W);
    Map<MatrixXf> Y(y.data(), R, W);
    parallel_for(R, 64, [&](Index a, Index b) {
        const Index n = b - a;
        Eigen::ArrayXf mean = X.middleRows(a, n).rowwise().mean().array();
        Eigen::ArrayXf var = Eigen::ArrayXf::Zero(n);
        for (Index w = 0; w < W; ++w)
            var += (X.col(w).segment(a, n).array() - mean).square();
        const Eigen::ArrayXf inv = (var / float(W - 1) + eps).rsqrt();
        for (Index w = 0; w < W; ++w)
            Y.col(w).segment(a, n).array() = (X.col(w).segment(a, n).array() - mean) * inv * weight[w] + bias[w];
    });
    return y;
}

// --- axis swaps ------------------------------------------------------------------------------------------------

// Eigen's x.shuffle(perm) for a 3-D tensor - out(i0, i1, i2) = x(j) with j[perm[k]] = i_k - in tiles.
inline Eigen::Tensor3dXf shuffle3(const Eigen::Tensor3dXf &x, const std::array<int, 3> &perm)
{
    EGT("shuffle");
    const Index id[3] = {x.dimension(0), x.dimension(1), x.dimension(2)};
    const Index is[3] = {1, id[0], id[0] * id[1]};
    const Index od[3] = {id[perm[0]], id[perm[1]], id[perm[2]]};
    const Index os[3] = {1, od[0], od[0] * od[1]};
    const Index st[3] = {is[perm[0]], is[perm[1]], is[perm[2]]}; // the input's step along each output axis
    Eigen::Tensor3dXf y(od[0], od[1], od[2]);
    const float *xp = x.data();
    float *yp = y.data();
    if (perm[0] == 0) // runs along the first axis are whole in both
    {
        parallel_for(od[1] * od[2], std::max<Index>(1, (1 << 14) / std::max<Index>(1, od[0])), [&](Index a, Index e) {
            for (Index q = a; q < e; ++q)
                std::memcpy(yp + od[0] * q, xp + st[1] * (q % od[1]) + st[2] * (q / od[1]), sizeof(float) * od[0]);
        });
        return y;
    }
    const int b = perm[1] == 0 ? 1 : 2, c = 3 - b; // output axis b runs along the input's first axis
    const Index TILE = 32, nb = (od[b] + TILE - 1) / TILE;
    parallel_for(od[c] * nb, std::max<Index>(1, (1 << 14) / std::max<Index>(1, TILE * od[0])), [&](Index a, Index e) {
        for (Index q = a; q < e; ++q)
        {
            const Index ic = q % od[c], b0 = (q / od[c]) * TILE, b1 = std::min(od[b], b0 + TILE);
            for (Index a0 = 0; a0 < od[0]; a0 += TILE)
            {
                const Index a1 = std::min(od[0], a0 + TILE);
                for (Index ib = b0; ib < b1; ++ib)
                {
                    float *o = yp + os[b] * ib + os[c] * ic;
                    const float *i = xp + ib + st[c] * ic;
                    for (Index i0 = a0; i0 < a1; ++i0)
                        o[i0] = i[st[0] * i0];
                }
            }
        }
    });
    return y;
}

// (B, C, T) -> (C, T, B)
inline void bct_to_ctb(const float *x, float *out, Index B, Index C, Index T)
{
    EGT("conv1d layout");
    parallel_for(T, std::max<Index>(1, (1 << 14) / std::max<Index>(1, B * C)), [=](Index a, Index b) {
        for (Index t = a; t < b; ++t)
            Map<MatrixXf, 0, Eigen::OuterStride<>>(out + C * t, C, B, Eigen::OuterStride<>(C * T)) =
                Map<const MatrixXf>(x + B * C * t, B, C).transpose();
    });
}

// (C, T, B) -> (B, C, T)
inline void ctb_to_bct(const float *x, float *out, Index B, Index C, Index T)
{
    EGT("conv1d layout");
    parallel_for(T, std::max<Index>(1, (1 << 14) / std::max<Index>(1, B * C)), [=](Index a, Index b) {
        for (Index t = a; t < b; ++t)
            Map<MatrixXf>(out + B * C * t, B, C) =
                Map<const MatrixXf, 0, Eigen::OuterStride<>>(x + C * t, C, B, Eigen::OuterStride<>(C * T))
                    .transpose();
    });
}

// --- convolutions ----------------------------------------------------------------------------------------------

inline Index ceil_out(Index in, int pad, int span, int stride) // demucs.cpp's ceil((in + 2 pad - span) / stride) + 1
{
    return (Index)std::ceil((float)(in + 2 * pad - span) / (float)stride) + 1;
}

// y (Cout, Ho, Wo) = conv(x (Cin, H, W), w (Cout, Cin, KH, KW)) + bias; points at rows Hv.. or columns Wv.. are 0
// (where demucs.cpp's output is longer than what it computes).
inline void conv2d_raw(const float *xp, Index Cin, Index H, Index W, const float *w, const float *bias, Index Cout,
                       int KH, int KW, int sh, int sw, int ph, int pw, int dh, int dw, float *yp, Index Ho, Index Wo,
                       Index Hv, Index Wv, bool gelu)
{
    const Index K = Cin * KH * KW, N = Ho * Wo;
    Map<const MatrixXf> Wm(w, Cout, K); // stored (Cout, Cin, KH, KW): column cin + Cin (kh + KH kw)
    Map<MatrixXf> Y(yp, Cout, N);       // column oh + Ho ow
    const bool plain =
        KH == 1 && KW == 1 && sh == 1 && sw == 1 && ph == 0 && pw == 0 && Ho == H && Wo == W && Hv == Ho && Wv == Wo;
    EGT(plain ? "conv 1x1" : (Cout < 24 ? "conv kxk (thin)" : "conv kxk"));
    Index rb, cb;
    tiles(Cout, N, rb, cb, 32);
    if (!plain)
        cb = std::min(cb, std::max<Index>(16, (Index)(1 << 20) / K));
    const Index nr = (Cout + rb - 1) / rb, nc = (N + cb - 1) / cb;
    pool_for(nr * nc, [&](Index t) {
        const Index r0 = (t % nr) * rb, p0 = (t / nr) * cb, rn = std::min(rb, Cout - r0), n = std::min(cb, N - p0);
        auto blk = Y.block(r0, p0, rn, n);
        if (plain)
            blk.noalias() = Wm.middleRows(r0, rn) * Map<const MatrixXf>(xp + Cin * p0, Cin, n);
        else
        {
            Map<MatrixXf> col(scratch(K * n), K, n);
            for (Index j = 0; j < n; ++j)
            {
                const Index p = p0 + j, oh = p % Ho, ow = p / Ho;
                float *dst = col.data() + K * j;
                for (int kw = 0; kw < KW; ++kw)
                {
                    const Index iw = ow * sw + kw * dw - pw;
                    for (int kh = 0; kh < KH; ++kh, dst += Cin)
                    {
                        const Index ih = oh * sh + kh * dh - ph;
                        if (oh < Hv && ow < Wv && ih >= 0 && ih < H && iw >= 0 && iw < W)
                            std::memcpy(dst, xp + Cin * (ih + H * iw), sizeof(float) * Cin);
                        else
                            std::memset(dst, 0, sizeof(float) * Cin);
                    }
                }
            }
            blk.noalias() = Wm.middleRows(r0, rn) * col;
        }
        blk.array().colwise() += Map<const ArrayXf>(bias + r0, rn);
        if (gelu)
            gelu_array(blk.array());
        if (Hv < Ho || Wv < Wo)
            for (Index j = 0; j < n; ++j)
                if ((p0 + j) % Ho >= Hv || (p0 + j) / Ho >= Wv)
                    blk.col(j).setZero();
    });
}

inline Eigen::Tensor3dXf conv2d(const Eigen::Tensor3dXf &x, const Eigen::Tensor4dXf &w, const Eigen::Tensor1dXf &b,
                                int sh, int sw, int ph, int pw, int dh, int dw, bool gelu)
{
    const Index Cout = w.dimension(0), Cin = w.dimension(1), KH = w.dimension(2), KW = w.dimension(3);
    const Index H = x.dimension(1), W = x.dimension(2);
    const Index Ho = ceil_out(H, ph, (int)KH, sh), Wo = ceil_out(W, pw, (int)KW, sw);
    const Index Hv = std::min(Ho, ceil_out(H, ph, (int)(dh * (KH - 1) + 1), sh));
    Eigen::Tensor3dXf y(Cout, Ho, Wo);
    conv2d_raw(x.data(), Cin, H, W, w.data(), b.data(), Cout, (int)KH, (int)KW, sh, sw, ph, pw, dh, dw, y.data(),
               Ho, Wo, Hv, Wo, gelu);
    return y;
}

// x (B, Cin, T), w (Cout, Cin, K) -> (B, Cout, To): demucs.cpp's conv1d (a conv2d over (Cin, T, B)).
inline Eigen::Tensor3dXf conv1d(const Eigen::Tensor3dXf &x, const Eigen::Tensor3dXf &w, const Eigen::Tensor1dXf &b,
                                int stride, int pad, int dilation, bool gelu)
{
    const Index B = x.dimension(0), Cin = x.dimension(1), T = x.dimension(2);
    const Index Cout = w.dimension(0), K = w.dimension(2);
    const Index To = ceil_out(T, pad, (int)K, stride);
    const Index Tv = std::min(To, ceil_out(T, pad, (int)(dilation * (K - 1) + 1), stride));
    Eigen::Tensor3dXf y(B, Cout, To);
    if (B == 1) // (1, C, T) is laid out as (C, T, 1)
    {
        conv2d_raw(x.data(), Cin, T, 1, w.data(), b.data(), Cout, (int)K, 1, stride, 1, pad, 0, dilation, 1, y.data(),
                   To, 1, Tv, 1, gelu);
        return y;
    }
    std::vector<float> xt((size_t)(Cin * T * B)), yt((size_t)(Cout * To * B));
    bct_to_ctb(x.data(), xt.data(), B, Cin, T);
    conv2d_raw(xt.data(), Cin, T, B, w.data(), b.data(), Cout, (int)K, 1, stride, 1, pad, 0, dilation, 1, yt.data(),
               To, B, Tv, B, gelu);
    ctb_to_bct(yt.data(), y.data(), B, Cout, To);
    return y;
}

// y (Cout, Ho, W) = transposed conv(x (Cin, H, W), w (Cin, Cout, KH, 1)) + bias, no padding, along the first axis
// only (as every caller): output column w comes from input column w alone.
inline void conv2d_tr_raw(const float *xp, Index Cin, Index H, Index W, const float *w, const float *bias,
                          Index Cout, int KH, int sh, int dh, float *yp, Index Ho, bool gelu)
{
    EGT("conv transposed");
    const Index R = Cout * KH;
    Map<const MatrixXf> Wt(w, Cin, R); // stored (Cin, Cout, KH): column cout + Cout kh
    Map<const ArrayXf> b(bias, Cout);
    const Index want = 3 * workers();
    const Index per_col = std::max<Index>(1, std::min<Index>(Ho / 32 + 1, (want + W - 1) / W)); // pieces of a column
    const Index ob = (Ho + per_col - 1) / per_col;
    pool_for(W * per_col, [&](Index t) {
        const Index ow = t / per_col, o0 = (t % per_col) * ob, o1 = std::min(Ho, o0 + ob);
        if (o0 >= o1)
            return;
        // the input rows that reach output rows [o0, o1)
        const Index lo = std::max<Index>(0, (o0 - (Index)(KH - 1) * dh + sh - 1 >= 0) ? (o0 - (Index)(KH - 1) * dh + sh - 1) / sh : 0);
        const Index hi = std::min<Index>(H - 1, (o1 - 1) / sh);
        const Index nh = hi - lo + 1;
        if (nh <= 0)
        {
            for (Index oh = o0; oh < o1; ++oh)
                Map<ArrayXf>(yp + Cout * (oh + Ho * ow), Cout) = b;
            return;
        }
        Map<MatrixXf> Z(scratch2(R * nh), R, nh);
        Z.noalias() = Wt.transpose() * Map<const MatrixXf>(xp + Cin * (lo + H * ow), Cin, nh);
        for (Index oh = o0; oh < o1; ++oh)
        {
            Map<ArrayXf> out(yp + Cout * (oh + Ho * ow), Cout);
            out = b;
            for (int kh = 0; kh < KH; ++kh)
            {
                const Index th = oh - (Index)kh * dh;
                if (th < 0 || th % sh)
                    continue;
                const Index ih = th / sh;
                if (ih < lo || ih > hi)
                    continue;
                out += Map<const ArrayXf>(Z.data() + R * (ih - lo) + Cout * kh, Cout);
            }
            if (gelu)
                gelu_array(out);
        }
    });
}

inline Eigen::Tensor3dXf conv2d_tr(const Eigen::Tensor3dXf &x, const Eigen::Tensor4dXf &w,
                                   const Eigen::Tensor1dXf &b, int sh, int sw, int dh, int dw, bool gelu)
{
    const Index Cin = w.dimension(0), Cout = w.dimension(1), KH = w.dimension(2), KW = w.dimension(3);
    if (KW != 1 || sw != 1)
        throw std::runtime_error("conv2d_tr: only kernels of width 1 with stride 1 across");
    (void)dw;
    const Index H = x.dimension(1), W = x.dimension(2);
    const Index Ho = (H - 1) * sh + (KH - 1) * dh + 1;
    Eigen::Tensor3dXf y(Cout, Ho, W);
    conv2d_tr_raw(x.data(), Cin, H, W, w.data(), b.data(), Cout, (int)KH, sh, dh, y.data(), Ho, gelu);
    return y;
}

// x (B, Cin, T), w (Cin, Cout, K) -> (B, Cout, To)
inline Eigen::Tensor3dXf conv1d_tr(const Eigen::Tensor3dXf &x, const Eigen::Tensor3dXf &w,
                                   const Eigen::Tensor1dXf &b, int stride, int dilation, bool gelu)
{
    const Index B = x.dimension(0), Cin = x.dimension(1), T = x.dimension(2);
    const Index Cout = w.dimension(1), K = w.dimension(2);
    const Index To = (T - 1) * stride + (K - 1) * dilation + 1;
    Eigen::Tensor3dXf y(B, Cout, To);
    if (B == 1)
    {
        conv2d_tr_raw(x.data(), Cin, T, 1, w.data(), b.data(), Cout, (int)K, stride, dilation, y.data(), To, gelu);
        return y;
    }
    std::vector<float> xt((size_t)(Cin * T * B)), yt((size_t)(Cout * To * B));
    bct_to_ctb(x.data(), xt.data(), B, Cin, T);
    conv2d_tr_raw(xt.data(), Cin, T, B, w.data(), b.data(), Cout, (int)K, stride, dilation, yt.data(), To, gelu);
    ctb_to_bct(yt.data(), y.data(), B, Cout, To);
    return y;
}

// --- the DConv residual branch, in the (C, F, T) layout ---------------------------------------------------------

// mean and 1/sqrt(var + eps) of each row f of x laid out (C, F, T), over its (C, T); unbiased, as demucs.cpp
inline void row_stats(const float *x, Index C, Index F, Index T, float eps, std::vector<float> &mean,
                      std::vector<float> &inv)
{
    EGT("dconv stats");
    const Index tasks = task_count(T, std::max<Index>(1, (1 << 15) / std::max<Index>(1, C * F)));
    std::vector<double> sums((size_t)(tasks * 2 * F), 0.0);
    parallel_tasks(T, tasks, [&](Index task, Index a, Index b) {
        double *s = sums.data() + task * 2 * F, *q = s + F;
        for (Index t = a; t < b; ++t)
        {
            Map<const MatrixXf> X(x + C * F * t, C, F);
            const Eigen::RowVectorXf cs = X.colwise().sum(), cq = X.colwise().squaredNorm();
            for (Index f = 0; f < F; ++f)
            {
                s[f] += cs[f];
                q[f] += cq[f];
            }
        }
    });
    const double n = (double)(C * T);
    mean.resize((size_t)F);
    inv.resize((size_t)F);
    for (Index f = 0; f < F; ++f)
    {
        double s = 0, q = 0;
        for (Index task = 0; task < tasks; ++task)
        {
            s += sums[(size_t)(task * 2 * F + f)];
            q += sums[(size_t)(task * 2 * F + F + f)];
        }
        const double m = s / n;
        mean[(size_t)f] = (float)m;
        inv[(size_t)f] = (float)(1.0 / std::sqrt(std::max(0.0, (q - s * m) / (n - 1)) + eps));
    }
}

struct DConvLayer
{
    const Eigen::Tensor3dXf *conv_w; // (hidden, C, 3)
    const Eigen::Tensor1dXf *conv_b;
    const Eigen::Tensor1dXf *norm1_w, *norm1_b; // hidden
    const Eigen::Tensor3dXf *proj_w;            // (2C, hidden, 1)
    const Eigen::Tensor1dXf *proj_b;
    const Eigen::Tensor1dXf *norm2_w, *norm2_b; // 2C
    const Eigen::Tensor1dXf *scale;             // C
};

// demucs.cpp's DConv: two residual layers, each conv k3 (dilation 1, then 2), GroupNorm + GELU, conv 1x1,
// GroupNorm, GLU, LayerScale; on y laid out (C, F, T) - F rows of frequency, or 1 for the time branch, whose
// (1, C, T) is the same in memory - changed in place. The second layer is cut (or zero-padded) to `mid_crop` steps
// right after its first conv, as demucs.cpp does.
inline void dconv(Eigen::Tensor3dXf &y, Index C, Index F, const DConvLayer *layers, Index mid_crop)
{
    EGT("dconv");
    const float eps = 1e-5f;
    const Index d0 = y.dimension(0), d1 = y.dimension(1);
    for (int i = 0; i < 2; ++i)
    {
        const DConvLayer &L = layers[i];
        const int d = i + 1;
        const Index Tc = y.dimension(2);
        const Index hidden = L.conv_w->dimension(0);
        const Index To = ceil_out(Tc, d, 3, 1); // demucs.cpp's output length (it leaves out the dilation)
        const Index Tv = std::min(To, ceil_out(Tc, d, 2 * d + 1, 1));
        const Index Tn = i == 0 ? To : mid_crop;
        if (Tn > To)
            throw std::runtime_error("dconv: crop past the end");
        // conv k3 along time, GroupNorm + GELU
        std::unique_ptr<float[]> h(new float[(size_t)(hidden * F * Tn)]);
        conv2d_raw(y.data(), C, F, Tc, L.conv_w->data(), L.conv_b->data(), hidden, 1, 3, 1, 1, 0, d, 1, d, h.get(), F,
                   Tn, F, std::min(Tv, Tn), false);
        std::vector<float> mean, inv;
        row_stats(h.get(), hidden, F, Tn, eps, mean, inv);
        {
            EGT("dconv norm1");
            const float *w1 = L.norm1_w->data(), *b1 = L.norm1_b->data();
            float *hp = h.get();
            parallel_for(Tn, std::max<Index>(1, (1 << 14) / std::max<Index>(1, hidden * F)), [&](Index a, Index b) {
                for (Index t = a; t < b; ++t)
                    for (Index f = 0; f < F; ++f)
                    {
                        Map<ArrayXf> v(hp + hidden * (f + F * t), hidden);
                        v = (v - mean[(size_t)f]) * inv[(size_t)f] * Map<const ArrayXf>(w1, hidden) +
                            Map<const ArrayXf>(b1, hidden);
                        gelu_array(v);
                    }
            });
        }
        // conv 1x1 to 2C
        std::unique_ptr<float[]> h2(new float[(size_t)(2 * C * F * Tn)]);
        conv2d_raw(h.get(), hidden, F, Tn, L.proj_w->data(), L.proj_b->data(), 2 * C, 1, 1, 1, 1, 0, 0, 1, 1, h2.get(),
                   F, Tn, F, Tn, false);
        h.reset();
        // GroupNorm, GLU, LayerScale and the residual, in one pass
        row_stats(h2.get(), 2 * C, F, Tn, eps, mean, inv);
        Eigen::Tensor3dXf out;
        float *op = y.data();
        if (Tn != Tc)
        {
            out = Eigen::Tensor3dXf(d0, d1, Tn);
            op = out.data();
        }
        {
            EGT("dconv norm2 glu");
            const float *w2 = L.norm2_w->data(), *b2 = L.norm2_b->data(), *sc = L.scale->data();
            const float *rp = y.data(), *hp = h2.get();
            parallel_for(Tn, std::max<Index>(1, (1 << 14) / std::max<Index>(1, 2 * C * F)), [&](Index a, Index b) {
                for (Index t = a; t < b; ++t)
                    for (Index f = 0; f < F; ++f)
                    {
                        const float *p = hp + 2 * C * (f + F * t);
                        const float m = mean[(size_t)f], s = inv[(size_t)f];
                        const ArrayXf a1 =
                            (Map<const ArrayXf>(p, C) - m) * s * Map<const ArrayXf>(w2, C) + Map<const ArrayXf>(b2, C);
                        const ArrayXf g1 = (Map<const ArrayXf>(p + C, C) - m) * s * Map<const ArrayXf>(w2 + C, C) +
                                           Map<const ArrayXf>(b2 + C, C);
                        Map<ArrayXf> o(op + C * (f + F * t), C);
                        if (t < Tc)
                            o = a1 * (1.0f + (-g1).exp()).inverse() * Map<const ArrayXf>(sc, C) +
                                Map<const ArrayXf>(rp + C * (f + F * t), C);
                        else
                            o = a1 * (1.0f + (-g1).exp()).inverse() * Map<const ArrayXf>(sc, C);
                    }
            });
        }
        if (Tn != Tc)
            y = std::move(out);
    }
}

} // namespace egfast

#endif
