/* The rack of Lyrelight's sound engine: what the enhancements are made of. Included by egaudio.c.
 *
 * Everything is stereo, in 64 bits, worked on in pieces of 64 frames. Settings glide to what's asked for, and each one fades in and
 * out. Memory is only taken and given back by the thread that sets things, never by the one that renders.
 */
#include <xmmintrin.h>

#define FXP 64
#define FXN 64
#define FXMAX 64
#define FXMEM 40
#define FX_WHERE 56            /* settings every one has: where it works (both, middle, sides, left, right, middle and sides as a pair) */
#define FX_DELTA 57            /* and how much of only what it changes is heard */
#define EQN 13

enum { FX_EQ, FX_DYN, FX_SUB, FX_PBASS, FX_EXC, FX_SHAPE, FX_CRUSH, FX_COMP, FX_MB, FX_GATE, FX_LIMIT, FX_TRANS, FX_AGC, FX_WIDE, FX_HAAS, FX_PSEUDO,
       FX_SPK, FX_ORBIT, FX_CENTER, FX_XTC, FX_VERB, FX_SPRING, FX_REVERSE, FX_DELAY, FX_TAPS, FX_CHORUS, FX_PHASER, FX_TREM, FX_ROTARY, FX_SHIFT,
       FX_FILTER, FX_RESON, FX_NOISE, FX_WOW, FX_CLICK, FX_HUM, FX_DENOISE, FX_PITCH, FX_SPECTRAL, FX_CONV, FX_ALIGN, FX_HARM, FX_STUTTER, FX_CLOUD,
       FX_PCOMP, FX_PLIMIT, FX_LPEQ, FX_TYPES };

typedef struct { double *b; int n, w; } Line;   /* a delay, its length a power of two */
typedef struct Fx Fx;
struct Fx {
    int id, type, rate, lat, moving, fresh, broken, nmem;
    double to[FXP], p[FXP];
    double on, on_to;
    void *st, *mem[FXMEM];
    unsigned rng;
    double quiet;              /* 0: nothing plays, so noises are silent, too */
    double *ir;                /* of the convolver: what was given to it */
    int ir_n, ir_rate;
    /* for the engineer's view, since it was last read: the most it took away or added (dB, up to four bands), the highest peaks
       in and out; and the level its detector sees now (dB) */
    double gr[4], pk_in, pk_out, lvl;
    volatile LONG taken;
    LONG seen;
    Line dl[2];                /* what came in, as late as what goes out: for where it works and for only what it changes */
    Fx *was;                   /* the one it takes over from, side by side, while `xf` goes from 0 to 1 */
    double xf;
};
static inline void fx_gr(Fx *f, int k, double db) { if (fabs(db) > fabs(f->gr[k])) f->gr[k] = db; }

static void *fx_mem(Fx *f, size_t n) {
    void *p = f->nmem < FXMEM ? calloc(1, n) : NULL;
    if (p) f->mem[f->nmem++] = p;
    else f->broken = 1;
    return p;
}
static double fx_rnd(Fx *f) {   /* -1..1 */
    f->rng ^= f->rng << 13; f->rng ^= f->rng >> 17; f->rng ^= f->rng << 5;
    return (double)f->rng / 2147483648.0 - 1.0;
}
static inline double dbl(double db) { return pow(10, db / 20); }
static inline double todb(double x) { return 20 * log10(x + 1e-12); }
static inline double tc(double ms, double rate) { return ms <= 0 ? 1 : 1 - exp(-1000.0 / (ms * rate)); }
static inline double clampd(double x, double a, double b) { return x < a ? a : x > b ? b : x; }
static inline double bq(const Biquad *b, double *z, double x) {
    double y = b->b0 * x + z[0];
    z[0] = b->b1 * x - b->a1 * y + z[1];
    z[1] = b->b2 * x - b->a2 * y;
    return y;
}
static Biquad bq2(int type, double f, double g, double q, double rate) {   /* 6 band, 7 notch, 8 all; the others as before */
    if (type < 6) {
        if (type == 3 && f >= rate * .49) { Biquad r = {1, 0, 0, 0, 0}; return r; }
        return biquad(type, f < 1 ? 1 : f, g, q, rate);
    }
    Biquad r = {1, 0, 0, 0, 0};
    f = clampd(f, 1, rate * .49);
    double w = 2 * PI * f / rate, c = cos(w), al = sin(w) / (2 * q), a0 = 1 + al;
    if (type == 6) { r.b0 = al; r.b1 = 0; r.b2 = -al; }
    else if (type == 7) { r.b0 = 1; r.b1 = -2 * c; r.b2 = 1; }
    else { r.b0 = 1 - al; r.b1 = -2 * c; r.b2 = 1 + al; }
    r.a1 = -2 * c; r.a2 = 1 - al;
    r.b0 /= a0; r.b1 /= a0; r.b2 /= a0; r.a1 /= a0; r.a2 /= a0;
    return r;
}
static inline double op(double *z, double k, double x) { return *z += k * (x - *z); }   /* one pole low */
static double opk(double f, double rate) { return f >= rate * .45 ? 1 : 1 - exp(-2 * PI * f / rate); }

static void line_init(Fx *f, Line *d, double seconds) {
    int n = 64;
    while (n < seconds * f->rate + 8) n <<= 1;
    d->b = fx_mem(f, sizeof(double) * n);
    d->n = d->b ? n : 0;
    d->w = 0;
}
static inline void line_put(Line *d, double x) { d->b[d->w] = x; d->w = (d->w + 1) & (d->n - 1); }
static inline double line_get(const Line *d, double t) {   /* t frames ago, 1 or more */
    if (t < 1) t = 1;
    if (t > d->n - 4) t = d->n - 4;
    int k = (int)t;
    double x = t - k;
    double a = d->b[(d->w - k) & (d->n - 1)], c = d->b[(d->w - k - 1) & (d->n - 1)];
    return a + (c - a) * x;
}

/* ------------------------------------------------------------------ frequencies */
typedef struct { int n; double *co, *si; int *rev; } Fft;
static void fft_init(Fx *f, Fft *t, int n) {
    t->co = fx_mem(f, sizeof(double) * n / 2); t->si = fx_mem(f, sizeof(double) * n / 2); t->rev = fx_mem(f, sizeof(int) * n);
    t->n = n;
    if (!t->co || !t->si || !t->rev) return;
    for (int i = 0; i < n / 2; i++) { t->co[i] = cos(2 * PI * i / n); t->si[i] = sin(2 * PI * i / n); }
    for (int i = 0, j = 0; i < n; i++) {
        t->rev[i] = j;
        int bit = n >> 1;
        for (; bit && j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
    }
}
static void fft_run(const Fft *t, double *re, double *im, int inv) {
    int n = t->n;
    for (int i = 0; i < n; i++) { int j = t->rev[i]; if (i < j) { double x = re[i]; re[i] = re[j]; re[j] = x; x = im[i]; im[i] = im[j]; im[j] = x; } }
    for (int len = 2; len <= n; len <<= 1) {
        int h = len / 2, step = n / len;
        for (int i = 0; i < n; i += len)
            for (int k = 0; k < h; k++) {
                double wr = t->co[k * step], wi = inv ? t->si[k * step] : -t->si[k * step];
                int p = i + k, q = p + h;
                double xr = re[q] * wr - im[q] * wi, xi = re[q] * wi + im[q] * wr;
                re[q] = re[p] - xr; im[q] = im[p] - xi;
                re[p] += xr; im[p] += xi;
            }
    }
}
/* overlapping windows, left and right in one go: left as the real part, right as the imaginary one */
typedef struct {
    Fft t;
    int n, hop, at;
    double *win, *in, *out, *re, *im, *lr, *li, *rr, *ri;
} Stft;
static void stft_init(Fx *f, Stft *s) {
    s->n = f->rate > 100000 ? 16384 : f->rate > 50000 ? 8192 : 4096;
    s->hop = s->n / 4;
    fft_init(f, &s->t, s->n);
    s->win = fx_mem(f, sizeof(double) * s->n); s->in = fx_mem(f, sizeof(double) * 2 * s->n); s->out = fx_mem(f, sizeof(double) * 2 * s->n);
    s->re = fx_mem(f, sizeof(double) * s->n); s->im = fx_mem(f, sizeof(double) * s->n);
    double *q = fx_mem(f, sizeof(double) * 4 * (s->n / 2 + 1));
    if (!q) return;
    s->lr = q; s->li = q + s->n / 2 + 1; s->rr = s->li + s->n / 2 + 1; s->ri = s->rr + s->n / 2 + 1;
    for (int i = 0; s->win && i < s->n; i++) s->win[i] = sqrt(.5 - .5 * cos(2 * PI * i / s->n));
    f->lat = s->n;
}
static void stft_run(Fx *f, Stft *s, double *b, int n, void (*work)(Fx *, Stft *)) {
    int N = s->n, M = N - 1;
    for (int i = 0; i < n; i++) {
        int a = s->at & M;
        double l = b[i * 2], r = b[i * 2 + 1];
        b[i * 2] = s->out[a * 2]; b[i * 2 + 1] = s->out[a * 2 + 1];
        s->out[a * 2] = s->out[a * 2 + 1] = 0;
        s->in[a * 2] = l; s->in[a * 2 + 1] = r;
        s->at++;
        if (s->at % s->hop == 0) {
            for (int k = 0; k < N; k++) { int q = (s->at + k) & M; s->re[k] = s->in[q * 2] * s->win[k]; s->im[k] = s->in[q * 2 + 1] * s->win[k]; }
            fft_run(&s->t, s->re, s->im, 0);
            for (int k = 0; k <= N / 2; k++) {
                int j = (N - k) & M;
                s->lr[k] = (s->re[k] + s->re[j]) * .5; s->li[k] = (s->im[k] - s->im[j]) * .5;
                s->rr[k] = (s->im[k] + s->im[j]) * .5; s->ri[k] = (s->re[j] - s->re[k]) * .5;
            }
            work(f, s);
            for (int k = 0; k <= N / 2; k++) {
                int j = (N - k) & M;
                s->re[k] = s->lr[k] - s->ri[k]; s->im[k] = s->li[k] + s->rr[k];
                if (j != k) { s->re[j] = s->lr[k] + s->ri[k]; s->im[j] = s->rr[k] - s->li[k]; }
            }
            fft_run(&s->t, s->re, s->im, 1);
            double g = .5 / N;
            for (int k = 0; k < N; k++) { int q = (s->at + k) & M; s->out[q * 2] += s->re[k] * s->win[k] * g; s->out[q * 2 + 1] += s->im[k] * s->win[k] * g; }
        }
    }
}

/* k times as many samples (1 to 16), for what bends the wave: what it makes beyond hearing doesn't fold back. One filter both ways, a
   Kaiser window (80 dB) on the ideal one, k * OVM + 1 taps long: up and down together are late by OVM frames exactly, so what isn't
   bent can be made as late and nothing smears. `choice`: 0 as it comes (four times, none above 100 kHz), 1 none, 2, 4, 8 or 16 times. */
#define OVM 24
#define OVK 16
#define OVL (OVK * OVM + 1)
typedef struct { int k, L, ui[2], di[2]; double co[OVL + OVK], up[2][2 * (OVM + 1)], dn[2][2 * OVL]; } Over;
static double kaiser_i0(double x) {
    double sum = 1, t = 1;
    for (int i = 1; i < 60; i++) { t *= x / (2.0 * i); sum += t * t; if (t * t < 1e-17 * sum) break; }
    return sum;
}
static void over_init(Over *o, int rate, int choice) {
    static const int K[6] = {4, 1, 2, 4, 8, 16};
    o->k = choice <= 0 || choice > 5 ? (rate > 100000 ? 1 : 4) : K[choice];
    o->L = o->k * OVM + 1;
    if (o->k == 1) return;
    double fc = .5 / o->k, c = (o->L - 1) / 2.0, beta = 7.857, sum = 0, i0 = kaiser_i0(beta);
    for (int i = 0; i < OVL + OVK; i++) o->co[i] = 0;
    for (int i = 0; i < o->L; i++) {
        double x = i - c, r = x / c, w = kaiser_i0(beta * sqrt(fmax(0, 1 - r * r))) / i0;
        o->co[i] = (fabs(x) < 1e-9 ? 2 * fc : sin(2 * PI * fc * x) / (PI * x)) * w;
        sum += o->co[i];
    }
    for (int i = 0; i < o->L; i++) o->co[i] /= sum;
}
static inline void over_up(Over *o, int c, double x, double *out) {
    if (o->k == 1) { out[0] = x; return; }
    int N = OVM + 1, k = o->k;
    o->ui[c] = o->ui[c] ? o->ui[c] - 1 : N - 1;
    o->up[c][o->ui[c]] = o->up[c][o->ui[c] + N] = x;
    const double *h = o->up[c] + o->ui[c];          /* h[t]: t frames ago */
    for (int ph = 0; ph < k; ph++) {
        double s = 0;
        for (int t = 0; t < N; t++) s += h[t] * o->co[ph + k * t];
        out[ph] = s * k;
    }
}
static inline double over_down(Over *o, int c, const double *in) {
    if (o->k == 1) return in[0];
    int L = o->L;
    double s = 0;
    for (int ph = 0; ph < o->k; ph++) {
        o->di[c] = o->di[c] ? o->di[c] - 1 : L - 1;
        o->dn[c][o->di[c]] = o->dn[c][o->di[c] + L] = in[ph];
        if (ph == 0) {                              /* only as far as the first of the new ones, so it's late by whole frames */
            const double *u = o->dn[c] + o->di[c];
            for (int i = 0; i < L; i++) s += o->co[i] * u[i];
        }
    }
    return s;
}
static int over_lat(const Over *o) { return o->k == 1 ? 0 : OVM; }

#define ST(T) T *s = f->st
#define EACH for (int i = 0; i < n; i++)
#define P f->p

/* ================================================================== the processors */
/* ---- equalizer: 0 where (both, middle, sides, left, right) 1 gain, then kind, Hz, dB, Q for up to thirteen */
typedef struct { Biquad c[EQN]; double z[EQN][2][2]; int n; double g; } SEq;
static void eq_set(Fx *f) {
    ST(SEq);
    s->n = 0;
    for (int i = 0; i < EQN; i++) {
        double *q = P + 2 + i * 4;
        if (q[0] >= 0 && q[3] > 0 && (q[2] != 0 || q[0] == 3 || q[0] == 4 || q[0] >= 6)) s->n = i + 1;
        s->c[i] = q[0] < 0 || q[3] <= 0 ? (Biquad){1, 0, 0, 0, 0} : bq2((int)q[0], q[1], q[2], q[3], f->rate);
    }
    s->g = dbl(P[1]);
}
static void eqx_run(Fx *f, double *b, int n) {
    ST(SEq);
    int m = (int)P[0];
    EACH {
        double v[2] = {b[i * 2], b[i * 2 + 1]};
        if (m == 1 || m == 2) { double l = v[0], r = v[1]; v[0] = (l + r) * .5; v[1] = (l - r) * .5; }
        int c0 = m == 2 || m == 4 ? 1 : 0, c1 = m == 1 || m == 3 ? 1 : 2;
        for (int c = c0; c < c1; c++) { for (int k = 0; k < s->n; k++) v[c] = bq(&s->c[k], s->z[k][c], v[c]); v[c] *= s->g; }
        if (m == 1 || m == 2) { double M = v[0], S = v[1]; v[0] = M + S; v[1] = M - S; }
        b[i * 2] = v[0]; b[i * 2 + 1] = v[1];
    }
}
/* ---- a band that moves with the sound: 0 Hz 1 Q 2 kind 3 threshold 4 strength 5 range 6 attack 7 release */
typedef struct { Biquad det, c; double zd[2], z[2][2], env, g; int k; } SDyn;
static void dyn_set(Fx *f) { ST(SDyn); s->det = P[2] == 1 ? bq2(3, P[0], 0, .7, f->rate) : P[2] == 2 ? bq2(4, P[0], 0, .7, f->rate) : bq2(6, P[0], 0, P[1], f->rate); }
static void dyn_run(Fx *f, double *b, int n) {
    ST(SDyn);
    double at = tc(P[6], f->rate), re = tc(P[7], f->rate);
    EACH {
        double m = (b[i * 2] + b[i * 2 + 1]) * .5, e = fabs(bq(&s->det, s->zd, m));
        s->env += (e > s->env ? at : re) * (e - s->env);
        if ((s->k++ & 15) == 0) {
            double d = todb(s->env) - P[3], g;
            if (P[5] < 0) g = d > 0 ? -fmin(-P[5], d * P[4]) : 0;
            else { g = d < 0 ? fmin(P[5], -d * P[4]) : 0; double fl = todb(s->env); if (fl < -60) g *= clampd((fl + 75) / 15, 0, 1); }
            s->g += (g - s->g) * .3;
            fx_gr(f, 0, s->g);
            f->lvl = todb(s->env);
            s->c = bq2((int)P[2], P[0], s->g, P[2] == 0 ? P[1] : .7, f->rate);
        }
        b[i * 2] = bq(&s->c, s->z[0], b[i * 2]); b[i * 2 + 1] = bq(&s->c, s->z[1], b[i * 2 + 1]);
    }
}
/* ---- an octave below: 0 Hz 1 amount 2 drive */
typedef struct { Biquad lp, lo; double z[2][2], zo[2][2], last, sign; } SSub;
static void sub_set(Fx *f) { ST(SSub); s->lp = bq2(3, P[0], 0, .7, f->rate); s->lo = bq2(3, P[0] * .8, 0, .7, f->rate); if (s->sign == 0) s->sign = 1; }
static void sub_run(Fx *f, double *b, int n) {
    ST(SSub);
    EACH {
        double x = bq(&s->lp, s->z[1], bq(&s->lp, s->z[0], (b[i * 2] + b[i * 2 + 1]) * .5));
        if (s->last <= 0 && x > 0) s->sign = -s->sign;
        s->last = x;
        double y = bq(&s->lo, s->zo[1], bq(&s->lo, s->zo[0], x * s->sign)) * 1.8;
        y = tanh(y * (1 + P[2])) / (1 + P[2] * .5) * P[1];
        b[i * 2] += y; b[i * 2 + 1] += y;
    }
}
/* ---- bass that small speakers can play: 0 Hz 1 amount 2 how much of the real one stays 3 even */
typedef struct { Biquad lp, hp, top; double z[2][2], zh[2][2][2], zt[2], zp[2], env; } SPb;
static void pb_set(Fx *f) { ST(SPb); s->lp = bq2(3, P[0], 0, .7, f->rate); s->hp = bq2(4, P[0], 0, .7, f->rate); s->top = bq2(3, P[0] * 4.5, 0, .7, f->rate); }
static void pb_run(Fx *f, double *b, int n) {
    ST(SPb);
    double re = tc(60, f->rate), at = tc(3, f->rate);
    EACH {
        double x = bq(&s->lp, s->z[1], bq(&s->lp, s->z[0], (b[i * 2] + b[i * 2 + 1]) * .5)), a = fabs(x);
        s->env += (a > s->env ? at : re) * (a - s->env);
        double u = clampd(x / (s->env + 1e-4), -1.5, 1.5), y = s->env * (P[3] * (2 * u * u - 1) + (1 - P[3]) * (4 * u * u * u - 3 * u) + .4 * (8 * u * u * u * u - 8 * u * u + 1));
        y = bq(&s->top, s->zt, bq(&s->hp, s->zp, y)) * P[1];
        for (int c = 0; c < 2; c++) {
            double d = b[i * 2 + c];
            if (P[2] < 1) { double h = bq(&s->hp, s->zh[c][0], d); d = d * P[2] + h * (1 - P[2]); }
            b[i * 2 + c] = d + y;
        }
    }
}
/* ---- new treble out of the old: 0 Hz 1 drive 2 amount 3 even 4 oversampling */
typedef struct { Biquad hp, hp2; double z[2][2], z2[2][2]; Over o; Line dry[2]; } SExc;
static void exc_set(Fx *f) {
    ST(SExc);
    if (!s->o.k) { over_init(&s->o, f->rate, (int)P[4]); line_init(f, &s->dry[0], .004); line_init(f, &s->dry[1], .004); f->lat = over_lat(&s->o); }
    s->hp = bq2(4, P[0], 0, .7, f->rate); s->hp2 = bq2(4, P[0] * 1.15, 0, .7, f->rate);
}
static void exc_run(Fx *f, double *b, int n) {
    ST(SExc);
    int lat = over_lat(&s->o);
    EACH for (int c = 0; c < 2; c++) {
        double u[OVK], d = b[i * 2 + c], x = bq(&s->hp, s->z[c], d) * P[1];
        line_put(&s->dry[c], d);
        over_up(&s->o, c, x, u);
        for (int k = 0; k < s->o.k; k++) u[k] = (1 - P[3]) * tanh(u[k]) + P[3] * (u[k] > 0 ? u[k] / (1 + u[k]) : u[k] * .4) ;
        b[i * 2 + c] = (lat ? line_get(&s->dry[c], lat + 1) : d) + bq(&s->hp2, s->z2[c], over_down(&s->o, c, u)) * P[2];
    }
}
/* ---- bends the wave: 0 kind 1 drive 2 bias 3 low pass 4 mix 5 gain 6 only above Hz 7 oversampling */
typedef struct { Over o; Biquad lp; double z[2][2], dc[2], lx[2], hz[2], hz2[2]; Line dry[2]; } SShape;
static void shape_set(Fx *f) {
    ST(SShape);
    if (!s->o.k) { over_init(&s->o, f->rate, (int)P[7]); line_init(f, &s->dry[0], .004); line_init(f, &s->dry[1], .004); f->lat = over_lat(&s->o); }
    s->lp = bq2(3, P[3] > 0 ? P[3] : f->rate, 0, .7, f->rate);
}
static inline double bend(int k, double x) {
    switch (k) {
    case 0: return tanh(x);
    case 1: return x >= 0 ? 1 - exp(-x) : -(1 - exp(x * 1.6)) / 1.6;
    case 2: return x / pow(1 + pow(fabs(x), 2.4), 1 / 2.4);
    case 3: return clampd(x, -1, 1);
    case 4: return sin(x * 1.5707963);
    case 5: return fabs(x) / (1 + .3 * fabs(x));
    case 6: { double y = tanh(3 * x); return y > 0 ? y : y * .6; }
    case 7: return fabs(x) < 1 ? 1.5 * x - .5 * x * x * x : x > 0 ? 1 : -1;
    case 8: { double a = fabs(x) - .04; return a <= 0 ? x * .1 : (x > 0 ? 1 : -1) * tanh(a); }
    case 9: return atan(x * 1.5707963) * .63661977;
    default: return x / (1 + fabs(x));
    }
}
static void shape_run(Fx *f, double *b, int n) {
    ST(SShape);
    int kind = (int)P[0], lat = over_lat(&s->o);
    double d = dbl(P[1]), g = dbl(P[5]), hk = P[6] > 0 ? opk(P[6], f->rate) : 0, R = 1 - 2 * PI * 8 / f->rate, off = bend(kind, P[2]);
    EACH for (int c = 0; c < 2; c++) {
        double x = b[i * 2 + c], low = hk > 0 ? op(&s->hz[c], hk, x) : 0, u[OVK];
        line_put(&s->dry[c], x);
        over_up(&s->o, c, (x - low) * d, u);
        for (int k = 0; k < s->o.k; k++) u[k] = bend(kind, u[k] + P[2]) - off;
        double y = bq(&s->lp, s->z[c], over_down(&s->o, c, u)), o = y - s->lx[c] + R * s->dc[c];
        s->lx[c] = y; s->dc[c] = o;
        double dry = lat ? line_get(&s->dry[c], lat + 1) : x, dlow = hk > 0 && lat ? op(&s->hz2[c], hk, dry) : low;   /* what isn't bent, as late */
        b[i * 2 + c] = dry * (1 - P[4]) + (o * g + dlow) * P[4];
    }
}
/* ---- fewer bits, fewer samples: 0 bits 1 Hz 2 mix 3 curve */
typedef struct { double ph, hold[2]; } SCrush;
static void crush_run(Fx *f, double *b, int n) {
    ST(SCrush);
    double q = pow(2, P[0] - 1), step = clampd(P[1] / f->rate, .001, 1), mu = P[3] * 255;
    EACH {
        s->ph += step;
        int take = s->ph >= 1;
        if (take) s->ph -= 1;
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c];
            if (take) {
                double v = clampd(x, -1.2, 1.2);
                if (mu > 1) { v = (v < 0 ? -1 : 1) * log(1 + mu * fabs(v)) / log(1 + mu); v = floor(v * q + .5) / q; v = (v < 0 ? -1 : 1) * (pow(1 + mu, fabs(v)) - 1) / mu; }
                else v = floor(v * q + .5) / q;
                s->hold[c] = v;
            }
            b[i * 2 + c] = x + (s->hold[c] - x) * P[2];
        }
    }
}
/* ---- compressor: 0 threshold 1 ratio 2 knee 3 attack 4 release 5 gain 6 mix 7 look ahead ms 8 rms 9 blind below Hz 10 up dB */
typedef struct { Line d[2]; double env, rms, g, z[2][2]; Biquad hp; } SComp;
static void comp_set(Fx *f) {
    ST(SComp);
    if (!s->d[0].n) { line_init(f, &s->d[0], .022); line_init(f, &s->d[1], .022); }
    s->hp = bq2(4, P[9] > 5 ? P[9] : 5, 0, .7, f->rate);
    double look = P[7] * f->rate / 1000;
    f->lat = look >= 1 ? (int)lround(look - 1) : 0;
}
static double curve(double x, double thr, double ratio, double knee) {   /* how much less, in dB */
    double d = x - thr;
    if (2 * d < -knee) return 0;
    if (knee > 0 && 2 * fabs(d) <= knee) { double t = d + knee / 2; return (1 / ratio - 1) * t * t / (2 * knee); }
    return (1 / ratio - 1) * d;
}
static void comp_run(Fx *f, double *b, int n) {
    ST(SComp);
    double at = tc(P[3], f->rate), re = tc(P[4], f->rate), rk = tc(8, f->rate), mk = dbl(P[5]), look = P[7] * f->rate / 1000;
    EACH {
        double l = b[i * 2], r = b[i * 2 + 1], a = bq(&s->hp, s->z[0], l), c = bq(&s->hp, s->z[1], r), x = fmax(fabs(a), fabs(c));
        if (P[8] > 0) { s->rms += rk * ((a * a + c * c) * .5 - s->rms); x = sqrt(s->rms) * 1.2; }
        double lv = todb(x), g = curve(lv, P[0], P[1], P[2]);
        if (P[10] > 0 && lv < P[0]) g += fmin(P[10], (P[0] - lv) * (1 - 1 / P[1])) * clampd((lv + 70) / 15, 0, 1);
        s->g += (g < s->g ? at : re) * (g - s->g);
        fx_gr(f, 0, s->g);
        f->lvl = lv;
        double k = dbl(s->g) * mk;
        if (look >= 1) { line_put(&s->d[0], l); line_put(&s->d[1], r); l = line_get(&s->d[0], look); r = line_get(&s->d[1], look); }
        b[i * 2] = l * (1 - P[6] + k * P[6]); b[i * 2 + 1] = r * (1 - P[6] + k * P[6]);
    }
}
/* ---- in four bands: 0-2 Hz 3-6 threshold 7 ratio 8 attack 9 release 10-13 gain 14 up dB 15 mix */
typedef struct { Biquad lp[3], hp[3]; double z[2][12][2][2], g[4]; } SMb;
static void mb_set(Fx *f) { ST(SMb); for (int i = 0; i < 3; i++) { s->lp[i] = bq2(3, P[i], 0, .70710678, f->rate); s->hp[i] = bq2(4, P[i], 0, .70710678, f->rate); } }
static inline double lr4(const Biquad *c, double z[2][2], double x) { return bq(c, z[1], bq(c, z[0], x)); }
static void mb_run(Fx *f, double *b, int n) {
    ST(SMb);
    double gain[4];
    for (int k = 0; k < 4; k++) gain[k] = dbl(P[10 + k]);
    EACH {
        double v[2][4], lv[4] = {0, 0, 0, 0};
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c], (*z)[2][2] = s->z[c], lo = lr4(&s->lp[1], z[0], x), hi = lr4(&s->hp[1], z[1], x);
            lo = lr4(&s->lp[2], z[2], lo) + lr4(&s->hp[2], z[3], lo);   /* the same turn as the other half gets */
            hi = lr4(&s->lp[0], z[4], hi) + lr4(&s->hp[0], z[5], hi);
            v[c][0] = lr4(&s->lp[0], z[6], lo); v[c][1] = lr4(&s->hp[0], z[7], lo);
            v[c][2] = lr4(&s->lp[2], z[8], hi); v[c][3] = lr4(&s->hp[2], z[9], hi);
            for (int k = 0; k < 4; k++) if (fabs(v[c][k]) > lv[k]) lv[k] = fabs(v[c][k]);
        }
        double o[2] = {0, 0};
        for (int k = 0; k < 4; k++) {
            double sp = k == 0 ? 2.2 : k == 1 ? 1.4 : k == 2 ? 1 : .7, d = todb(lv[k]), g = curve(d, P[3 + k], P[7], 6);
            if (P[14] > 0 && d < P[3 + k]) g += fmin(P[14], (P[3 + k] - d) * (1 - 1 / P[7])) * clampd((d + 72) / 15, 0, 1);
            s->g[k] += tc((g < s->g[k] ? P[8] : P[9]) * sp, f->rate) * (g - s->g[k]);
            fx_gr(f, k, s->g[k]);
            double m = dbl(s->g[k]) * gain[k];
            o[0] += v[0][k] * (1 - P[15] + m * P[15]); o[1] += v[1][k] * (1 - P[15] + m * P[15]);
        }
        b[i * 2] = o[0]; b[i * 2 + 1] = o[1];
    }
}
/* ---- gate: 0 threshold 1 ratio 2 attack 3 hold 4 release 5 range */
typedef struct { double env, g; int hold; } SGate;
static void gate_run(Fx *f, double *b, int n) {
    ST(SGate);
    double at = tc(P[2], f->rate), re = tc(P[4], f->rate), fall = tc(25, f->rate);
    EACH {
        double x = fmax(fabs(b[i * 2]), fabs(b[i * 2 + 1]));
        s->env += (x > s->env ? 1 : fall) * (x - s->env);
        double d = P[0] - todb(s->env), g = d > 0 ? -fmin(-P[5], d * (P[1] - 1)) : 0;
        if (g >= s->g) s->hold = (int)(P[3] * f->rate / 1000);
        else if (s->hold > 0) { s->hold--; g = s->g; }
        s->g += (g > s->g ? at : re) * (g - s->g);
        fx_gr(f, 0, s->g);
        f->lvl = todb(s->env);
        double k = dbl(s->g);
        b[i * 2] *= k; b[i * 2 + 1] *= k;
    }
}
/* ---- limiter: 0 drive 1 ceiling 2 release 3 softness */
typedef struct { Line d[2]; double g; double *q; int n, w; } SLim;
static void lim_set(Fx *f) { ST(SLim); if (!s->q) { s->n = f->rate / 400; line_init(f, &s->d[0], .004); line_init(f, &s->d[1], .004); s->q = fx_mem(f, sizeof(double) * s->n); s->g = 1; for (int i = 0; s->q && i < s->n; i++) s->q[i] = 1; f->lat = s->n; } }
static void lim_run(Fx *f, double *b, int n) {
    ST(SLim);
    double dr = dbl(P[0]), ce = dbl(P[1]), re = tc(P[2], f->rate), at = tc(.5, f->rate);
    EACH {
        double l = b[i * 2] * dr, r = b[i * 2 + 1] * dr;
        if (P[3] > 0) { double t = ce * 1.4; l += (t * tanh(l / t) - l) * P[3]; r += (t * tanh(r / t) - r) * P[3]; }
        double x = fmax(fabs(l), fabs(r)), need = x > ce ? ce / x : 1, lo = 1;
        s->q[s->w] = need; s->w = s->w + 1 == s->n ? 0 : s->w + 1;
        if (need < 1 || s->g < .9999) for (int k = 0; k < s->n; k++) if (s->q[k] < lo) lo = s->q[k];
        s->g += (lo < s->g ? at * 3 : re) * (lo - s->g);
        fx_gr(f, 0, todb(s->g));
        line_put(&s->d[0], l); line_put(&s->d[1], r);
        l = line_get(&s->d[0], s->n) * s->g; r = line_get(&s->d[1], s->n) * s->g;
        b[i * 2] = clampd(l, -ce, ce); b[i * 2 + 1] = clampd(r, -ce, ce);
    }
}
/* ---- beginnings and ends of notes: 0 attack 1 sustain 2 from Hz 3 to Hz */
typedef struct { double ef, es, rf, rs, g, lz[2], hz[2]; } STr;
static void tr_run(Fx *f, double *b, int n) {
    ST(STr);
    double k1 = tc(.8, f->rate), k2 = tc(18, f->rate), k3 = tc(45, f->rate), k4 = tc(420, f->rate), sm = tc(1.2, f->rate), lo = P[2] > 10 ? opk(P[2], f->rate) : 0, hi = P[3] > 10 && P[3] < f->rate * .4 ? opk(P[3], f->rate) : 0;
    EACH {
        double v[2], rest[2];
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c], y = x;
            if (lo > 0) y -= op(&s->lz[c], lo, y);
            if (hi > 0) y = op(&s->hz[c], hi, y);
            v[c] = y; rest[c] = x - y;
        }
        double x = fmax(fabs(v[0]), fabs(v[1]));
        s->ef += (x > s->ef ? k1 : k3) * (x - s->ef); s->es += (x > s->es ? k2 : k3) * (x - s->es);
        s->rf += (x > s->rf ? k1 : k3) * (x - s->rf); s->rs += (x > s->rs ? k1 : k4) * (x - s->rs);
        double a = clampd(20 * log10((s->ef + 1e-6) / (s->es + 1e-6)), 0, 12) / 6, u = clampd(20 * log10((s->rs + 1e-6) / (s->rf + 1e-6)), 0, 18) / 12, g = clampd(P[0] * a + P[1] * u, -24, 18);
        s->g += sm * (g - s->g);
        fx_gr(f, 0, s->g);
        double k = dbl(s->g);
        b[i * 2] = rest[0] + v[0] * k; b[i * 2 + 1] = rest[1] + v[1] * k;
    }
}
/* ---- an even level: 0 target 1 seconds 2 most up 3 most down */
typedef struct { double ms, g, hz[2]; } SAgc;
static void agc_run(Fx *f, double *b, int n) {
    ST(SAgc);
    double hk = opk(90, f->rate), mk = tc(700, f->rate), gk = tc(P[1] * 1000, f->rate);
    EACH {
        double l = b[i * 2], r = b[i * 2 + 1], a = l - op(&s->hz[0], hk, l), c = r - op(&s->hz[1], hk, r);
        s->ms += mk * ((a * a + c * c) * .5 - s->ms);
        double lv = 10 * log10(s->ms + 1e-12);
        if (lv > -58) { double g = clampd(P[0] - lv, -P[3], P[2]); s->g += (g < s->g ? gk * 2.5 : gk) * (g - s->g); }
        fx_gr(f, 0, s->g);
        f->lvl = lv;
        double k = dbl(s->g);
        b[i * 2] = l * k; b[i * 2 + 1] = r * k;
    }
}
/* ---- width: 0 low 1 middle 2 high 3 Hz 4 Hz 5 middle dB 6 sides dB 7 turn degrees */
typedef struct { double a, c; } SWide;
static void wide_run(Fx *f, double *b, int n) {
    ST(SWide);
    double k1 = opk(P[3], f->rate), k2 = opk(P[4], f->rate), mg = dbl(P[5]), sg = dbl(P[6]), co = cos(P[7] * PI / 180), si = sin(P[7] * PI / 180);
    EACH {
        double l = b[i * 2], r = b[i * 2 + 1];
        if (P[7] != 0) { double t = l * co - r * si; r = l * si + r * co; l = t; }
        double m = (l + r) * .5, d = (l - r) * .5, lo = op(&s->a, k1, d), hi = d - op(&s->c, k2, d);
        d = (lo * P[0] + (d - lo - hi) * P[1] + hi * P[2]) * sg;
        m *= mg;
        b[i * 2] = m + d; b[i * 2 + 1] = m - d;
    }
}
/* ---- a late copy in the sides: 0 ms 1 amount 2 from Hz 3 to Hz 4 the other side */
typedef struct { Line d; double a, c; } SHaas;
static void haas_set(Fx *f) { ST(SHaas); if (!s->d.n) line_init(f, &s->d, .1); }
static void haas_run(Fx *f, double *b, int n) {
    ST(SHaas);
    double k1 = opk(P[2], f->rate), k2 = opk(P[3], f->rate), t = P[0] * f->rate / 1000, g = P[4] > 0 ? -P[1] : P[1];
    EACH {
        double m = (b[i * 2] + b[i * 2 + 1]) * .5, y = m - op(&s->a, k1, m);
        line_put(&s->d, op(&s->c, k2, y));
        y = line_get(&s->d, t) * g;
        b[i * 2] += y; b[i * 2 + 1] -= y;
    }
}
/* ---- stereo out of mono: 0 amount 1 spread 2 from Hz */
typedef struct { Biquad c[8]; double z[8][2], hz; } SPs;
static void ps_set(Fx *f) { ST(SPs); for (int i = 0; i < 8; i++) s->c[i] = bq2(8, 170 * pow(1.62, i) * (1 + .12 * P[1]), 0, .55 + .25 * P[1], f->rate); }
static void ps_run(Fx *f, double *b, int n) {
    ST(SPs);
    double hk = opk(P[2], f->rate);
    EACH {
        double m = (b[i * 2] + b[i * 2 + 1]) * .5, y = m - op(&s->hz, hk, m);
        for (int k = 0; k < 8; k++) y = bq(&s->c[k], s->z[k], y);
        y *= P[0];
        b[i * 2] += y; b[i * 2 + 1] -= y;
    }
}
/* what the head does to a sound from the side: Brown and Duda's sphere */
typedef struct { double b0, b1, a1, x, y; } Head;
static void head_set(Head *h, double inc, double rate, double amount) {
    double al = 1.05 + .95 * cos(inc / 150 * PI), w = 2 * 343 / .0875;
    al = 1 + (al - 1) * amount;
    double t = 1 / (2 * rate), d = 1 + w * t;
    h->b0 = (al + w * t) / d; h->b1 = (-al + w * t) / d; h->a1 = (w * t - 1) / d;
}
static inline double head(Head *h, double x) { double y = h->b0 * x + h->b1 * h->x - h->a1 * h->y; h->x = x; h->y = y; return y; }
/* ---- loudspeakers, for headphones: 0 angle 1 mix 2 room 3 size 4 brightness dB 5 head */
typedef struct { Line d[2]; Head h[4]; double rz[12], g; Biquad sh; double zs[2][2]; } SSpk;
static void spk_set(Fx *f) {
    ST(SSpk);
    if (!s->d[0].n) { line_init(f, &s->d[0], .12); line_init(f, &s->d[1], .12); }
    for (int e = 0; e < 2; e++) { head_set(&s->h[e], 90 - P[0], f->rate, P[5]); head_set(&s->h[2 + e], 90 + P[0], f->rate, P[5]); }
    s->sh = bq2(2, 3500, P[4], .7, f->rate);
}
static void spk_run(Fx *f, double *b, int n) {
    ST(SSpk);
    double th = P[0] * PI / 180, itd = .0875 / 343 * (th + sin(th)) * f->rate, rk = opk(3800, f->rate);
    static const double RT[6] = {11.3, 17.9, 23.1, 31.7, 41.9, 53.3}, RG[6] = {.52, .44, .37, .30, .24, .19};
    EACH {
        double l = b[i * 2], r = b[i * 2 + 1];
        line_put(&s->d[0], l); line_put(&s->d[1], r);
        double el = head(&s->h[0], l) + head(&s->h[2], line_get(&s->d[1], 1 + itd)), er = head(&s->h[1], r) + head(&s->h[3], line_get(&s->d[0], 1 + itd));
        if (P[2] > 0)
            for (int k = 0; k < 6; k++) {
                double t = RT[k] * P[3] * f->rate / 1000, a = line_get(&s->d[k & 1], t), c = line_get(&s->d[(k + 1) & 1], t * 1.07);
                el += op(&s->rz[k * 2], rk, a) * RG[k] * P[2]; er += op(&s->rz[k * 2 + 1], rk, c) * RG[k] * P[2];
            }
        el = bq(&s->sh, s->zs[0], el) * .62; er = bq(&s->sh, s->zs[1], er) * .62;
        b[i * 2] = l + (el - l) * P[1]; b[i * 2 + 1] = r + (er - r) * P[1];
    }
}
/* ---- around the head: 0 Hz 1 how much of it 2 way (circle, to and fro, at random, eight) 3 behind is duller 4 below this Hz stays */
typedef struct { double ph, az, go; Line d[2]; Head h[4]; double bz[2], lz[4]; int k, left; } SOrb;
static void orb_set(Fx *f) { ST(SOrb); if (!s->d[0].n) { line_init(f, &s->d[0], .01); line_init(f, &s->d[1], .01); } }
static void orb_run(Fx *f, double *b, int n) {
    ST(SOrb);
    double bk = opk(P[4] > 5 ? P[4] : 5, f->rate);
    EACH {
        if ((s->k++ & 15) == 0) {
            s->ph += 16 * P[0] / f->rate;
            if (s->ph >= 1) s->ph -= 1;
            double w = 2 * PI * s->ph, az;
            switch ((int)P[2]) {
            case 1: az = 80 * sin(w); break;
            case 2: if (--s->left <= 0) { s->left = (int)(f->rate / 16 / (P[0] * 3 + .05)); s->go = fx_rnd(f) * 170; } s->az += (s->go - s->az) * 16 * 2.2 / f->rate; az = s->az; break;
            case 3: az = 75 * sin(w) + 60 * sin(2 * w); break;
            default: az = s->ph * 360 - 180;
            }
            s->az = az;
            for (int src = 0; src < 2; src++) {
                double a = az + (src ? 28 : -28);
                while (a > 180) a -= 360;
                while (a < -180) a += 360;
                double il = fabs(a + 90), ir = fabs(a - 90);
                if (il > 180) il = 360 - il;
                if (ir > 180) ir = 360 - ir;
                head_set(&s->h[src * 2], il, f->rate, 1); head_set(&s->h[src * 2 + 1], ir, f->rate, 1);
            }
        }
        double in[2], low[2], o[2] = {0, 0};
        for (int c = 0; c < 2; c++) { double x = b[i * 2 + c]; low[c] = op(&s->bz[c], bk, x); in[c] = x - low[c]; line_put(&s->d[c], in[c]); }
        for (int src = 0; src < 2; src++) {
            double a = (s->az + (src ? 28 : -28)) * PI / 180, sn = sin(a), itd = .0875 / 343 * (asin(sn) + sn) * f->rate, back = cos(a) < 0 ? -cos(a) : 0;
            double xl = line_get(&s->d[src], 1 + (itd > 0 ? itd : 0)), xr = line_get(&s->d[src], 1 + (itd < 0 ? -itd : 0));
            double el = head(&s->h[src * 2], xl), er = head(&s->h[src * 2 + 1], xr), k = 1 - P[3] * back * .78;
            o[0] += op(&s->lz[src * 2], k, el); o[1] += op(&s->lz[src * 2 + 1], k, er);
        }
        for (int c = 0; c < 2; c++) { double x = in[c] + low[c]; b[i * 2 + c] = x + (o[c] * .72 + low[c] - x) * P[1]; }
    }
}
/* ---- what's in the middle: 0 middle dB 1 rest dB 2 from Hz 3 to Hz 4 how sharply */
typedef struct { Stft t; double *m; } SCen;
static void cen_set(Fx *f) { ST(SCen); if (!s->m) { stft_init(f, &s->t); s->m = fx_mem(f, sizeof(double) * (s->t.n / 2 + 1)); } }
static void cen_work(Fx *f, Stft *t) {
    ST(SCen);
    double gc = P[0] <= -59 ? 0 : dbl(P[0]), gs = P[1] <= -59 ? 0 : dbl(P[1]), df = (double)f->rate / t->n;
    int k0 = (int)(P[2] / df), k1 = (int)(P[3] / df);
    for (int k = 0; k <= t->n / 2; k++) {
        if (k < k0 || k > k1) continue;
        double lr = t->lr[k], li = t->li[k], rr = t->rr[k], ri = t->ri[k], e = lr * lr + li * li + rr * rr + ri * ri, x = e > 1e-18 ? 2 * (lr * rr + li * ri) / e : 0;
        x = x > 0 ? pow(x, P[4]) : 0;
        s->m[k] += .6 * (x - s->m[k]);
        double cr = (lr + rr) * .5 * s->m[k], ci = (li + ri) * .5 * s->m[k];
        t->lr[k] = (lr - cr) * gs + cr * gc; t->li[k] = (li - ci) * gs + ci * gc;
        t->rr[k] = (rr - cr) * gs + cr * gc; t->ri[k] = (ri - ci) * gs + ci * gc;
    }
}
static void cen_run(Fx *f, double *b, int n) { ST(SCen); stft_run(f, &s->t, b, n, cen_work); }
/* ---- each ear only its own loudspeaker: 0 delay in microseconds 1 attenuation dB 2 from Hz 3 to Hz */
typedef struct { Line d[2]; double hz[2], lz[2], y[2]; } SXtc;
static void xtc_set(Fx *f) { ST(SXtc); if (!s->d[0].n) { line_init(f, &s->d[0], .002); line_init(f, &s->d[1], .002); } }
static void xtc_run(Fx *f, double *b, int n) {
    ST(SXtc);
    double t = P[0] * 1e-6 * f->rate, g = dbl(-fabs(P[1])), hk = opk(P[2], f->rate), lk = opk(P[3], f->rate);
    EACH {
        double o[2];
        for (int c = 0; c < 2; c++) { double x = line_get(&s->d[1 - c], t); x -= op(&s->hz[c], hk, x); o[c] = b[i * 2 + c] - g * op(&s->lz[c], lk, x); }
        line_put(&s->d[0], o[0]); line_put(&s->d[1], o[1]);
        b[i * 2] = o[0] * .85; b[i * 2 + 1] = o[1] * .85;
    }
}
/* ---- a room: 0 size 1 seconds 2 damping Hz 3 ms before 4 movement 5 from Hz 6 width 7 wet 8 dry 9 early 10 diffusion 11 shimmer 12 cut after ms 13 to Hz 14 duck */
typedef struct {
    Line l[8], ap[2][4], pre[2], sh; double dz[8], hz[2], tz[2], lf[8], env, genv, gph, duck; int hold;
} SVerb;
static const double VL[8] = {29.7, 37.1, 41.1, 43.7, 53.3, 59.9, 67.7, 73.1}, VA[4] = {4.77, 3.59, 12.73, 9.31};
static void verb_set(Fx *f) {
    ST(SVerb);
    if (s->l[0].n) return;
    for (int k = 0; k < 8; k++) { line_init(f, &s->l[k], VL[k] * .001 * 3.6 + .01); s->lf[k] = k / 8.0; }
    for (int c = 0; c < 2; c++) { for (int k = 0; k < 4; k++) line_init(f, &s->ap[c][k], .03); line_init(f, &s->pre[c], .6); }
    line_init(f, &s->sh, .3);
    s->duck = 1;
}
static void verb_run(Fx *f, double *b, int n) {
    ST(SVerb);
    double R = f->rate, hk = opk(P[5] > 5 ? P[5] : 5, R), tk = opk(P[13] > 100 ? P[13] : 20000, R), dk = opk(P[2], R), len[8], fb[8], ek = tc(8, R), ef = tc(180, R);
    for (int k = 0; k < 8; k++) { len[k] = VL[k] * .001 * P[0] * R; fb[k] = pow(10, -3 * VL[k] * .001 * P[0] / (P[1] > .05 ? P[1] : .05)); }
    static const double ET[6] = {7.1, 12.9, 19.3, 26.9, 33.1, 42.7}, EG[6] = {.7, .55, .5, .4, .33, .25};
    EACH {
        double in[2] = {b[i * 2], b[i * 2 + 1]}, x[2], o[8], w[2], early[2] = {0, 0};
        double a = fmax(fabs(in[0]), fabs(in[1]));
        s->env += (a > s->env ? ek : ef) * (a - s->env);
        for (int c = 0; c < 2; c++) {
            double v = in[c] - op(&s->hz[c], hk, in[c]);
            line_put(&s->pre[c], op(&s->tz[c], tk, v));
            v = line_get(&s->pre[c], 1 + P[3] * R / 1000);
            if (P[9] > 0) for (int k = 0; k < 6; k++) early[c] += line_get(&s->pre[(c + k) & 1], 1 + (P[3] + ET[k] * P[0]) * R / 1000) * EG[k];
            for (int k = 0; k < 4; k++) {   /* smears it, so the echoes aren't heard one by one */
                double t = VA[k] * (c ? 1.07 : 1) * .001 * R * (.6 + .4 * P[0]), d = line_get(&s->ap[c][k], t), g = .7 * P[10], y = d - g * v;
                line_put(&s->ap[c][k], v + g * y);
                v = y;
            }
            x[c] = v;
        }
        if (P[11] > 0) {   /* what has come out goes in again, an octave up */
            double G = .09 * R;
            s->gph += 1 / G;
            if (s->gph >= 1) s->gph -= 1;
            double q = s->gph + .5;
            if (q >= 1) q -= 1;
            double y = line_get(&s->sh, 2 + (1 - s->gph) * G) * sin(PI * s->gph) + line_get(&s->sh, 2 + (1 - q) * G) * sin(PI * q);
            x[0] += y * P[11] * .5; x[1] += y * P[11] * .5;
        }
        double sum = 0;
        for (int k = 0; k < 8; k++) {
            double m = 0;
            if (P[4] > 0) { s->lf[k] += (.21 + .07 * k) / R; if (s->lf[k] >= 1) s->lf[k] -= 1; m = P[4] * R * .0006 * (s->lf[k] < .5 ? 4 * s->lf[k] - 1 : 3 - 4 * s->lf[k]); }
            o[k] = op(&s->dz[k], dk, line_get(&s->l[k], len[k] + m)) * fb[k];
            sum += o[k];
        }
        sum *= .25;
        for (int k = 0; k < 8; k++) line_put(&s->l[k], x[k & 1] * .5 + o[k] - sum);
        w[0] = (o[0] - o[2] + o[4] - o[6]) * .5 + early[0] * P[9]; w[1] = (o[1] - o[3] + o[5] - o[7]) * .5 + early[1] * P[9];
        if (P[11] > 0) line_put(&s->sh, (w[0] + w[1]) * .5);
        double m = (w[0] + w[1]) * .5, d = (w[0] - w[1]) * .5 * P[6], g = P[7];
        if (P[12] > 0) {
            if (a > .02 && a > s->env * .5) s->hold = (int)(P[12] * R / 1000);
            else if (s->hold > 0) s->hold--;
            s->genv += (s->hold > 0 ? tc(2, R) : tc(12, R)) * ((s->hold > 0 ? 1 : 0) - s->genv);
            g *= s->genv;
        }
        if (P[14] > 0) { double t = 1 - P[14] * clampd(s->env * 2.5, 0, 1); s->duck += tc(60, R) * (t - s->duck); g *= s->duck; }
        b[i * 2] = in[0] * P[8] + (m + d) * g; b[i * 2 + 1] = in[1] * P[8] + (m - d) * g;
    }
}
/* ---- springs: 0 seconds 1 tension ms 2 wet 3 tone Hz */
#define SPN 60
typedef struct { Line l[2]; double z[2][SPN], zx[2][SPN], t[2], h[2]; } SSpr;
static void spr_set(Fx *f) { ST(SSpr); if (!s->l[0].n) { line_init(f, &s->l[0], .12); line_init(f, &s->l[1], .12); } }
static void spr_run(Fx *f, double *b, int n) {
    ST(SSpr);
    double k = opk(P[3], f->rate), hk = opk(160, f->rate), g = pow(10, -3 * P[1] * .001 / P[0]);
    EACH for (int c = 0; c < 2; c++) {
        double x = b[i * 2 + c] - op(&s->h[c], hk, b[i * 2 + c]), y = x * .5 + line_get(&s->l[c], P[1] * (c ? 1.13 : 1) * f->rate / 1000) * -g;
        for (int q = 0; q < SPN; q++) { double o = -.62 * y + s->zx[c][q] + .62 * s->z[c][q]; s->zx[c][q] = y; s->z[c][q] = o; y = o; }
        y = op(&s->t[c], k, y);
        line_put(&s->l[c], y);
        b[i * 2 + c] += y * P[2];
    }
}
/* ---- backwards: 0 ms 1 wet 2 back into it */
typedef struct { double *q[2]; int n, at; double fb[2]; } SRev;
static void rev_set(Fx *f) { ST(SRev); if (!s->q[0]) { s->n = f->rate * 2; for (int c = 0; c < 2; c++) s->q[c] = fx_mem(f, sizeof(double) * s->n * 2); } }
static void rev_run(Fx *f, double *b, int n) {
    ST(SRev);
    int len = (int)clampd(P[0] * f->rate / 1000, 256, s->n);
    EACH {
        int a = s->at % len, half = (s->at / len) & 1;
        double w = sin(PI * (a + .5) / len);
        w *= w;
        for (int c = 0; c < 2; c++) {
            double y = s->q[c][(1 - half) * s->n + len - 1 - a], x = b[i * 2 + c];
            s->q[c][half * s->n + a] = x + y * P[2];
            b[i * 2 + c] = x + y * w * P[1];
        }
        if (++s->at >= 2 * len) s->at = 0;
    }
}
/* ---- echo: 0 ms left 1 ms right 2 again 3 across 4 from Hz 5 to Hz 6 wet 7 wow ms 8 warmth 9 duck 10 dry */
typedef struct { Line l[2]; double hz[2], lz[2], ph, env, duck; } SDel;
static void del_set(Fx *f) { ST(SDel); if (!s->l[0].n) { line_init(f, &s->l[0], 2.6); line_init(f, &s->l[1], 2.6); s->duck = 1; } }
static void del_run(Fx *f, double *b, int n) {
    ST(SDel);
    double R = f->rate, hk = opk(P[4], R), lk = opk(P[5], R), a = tc(10, R), re = tc(250, R);
    EACH {
        s->ph += .7 / R;
        if (s->ph >= 1) s->ph -= 1;
        double m = P[7] > 0 ? P[7] * R / 1000 * (sin(2 * PI * s->ph) + .35 * sin(2 * PI * s->ph * 3 + 1) + 1.4) : 0, o[2], x = fmax(fabs(b[i * 2]), fabs(b[i * 2 + 1]));
        s->env += (x > s->env ? a : re) * (x - s->env);
        for (int c = 0; c < 2; c++) {
            double y = line_get(&s->l[c], P[c] * R / 1000 + m);
            y -= op(&s->hz[c], hk, y);
            y = op(&s->lz[c], lk, y);
            if (P[8] > 0) y += (tanh(y * 1.6) / 1.4 - y) * P[8];
            o[c] = y;
        }
        double g = P[6];
        if (P[9] > 0) { s->duck += tc(80, R) * (1 - P[9] * clampd(s->env * 2.5, 0, 1) - s->duck); g *= s->duck; }
        double in = (b[i * 2] + b[i * 2 + 1]) * .5 * P[3];
        line_put(&s->l[0], b[i * 2] * (1 - P[3]) + in + (o[0] * (1 - P[3]) + o[1] * P[3]) * P[2]);
        line_put(&s->l[1], b[i * 2 + 1] * (1 - P[3]) + (o[1] * (1 - P[3]) + o[0] * P[3]) * (P[3] > .5 ? 1 : P[2]));
        b[i * 2] = b[i * 2] * P[10] + o[0] * g; b[i * 2 + 1] = b[i * 2 + 1] * P[10] + o[1] * g;
    }
}
/* ---- one after the other: 0 how many 1 ms apart 2 fall 3 spread 4 to Hz 5 wet */
typedef struct { Line l[2]; double z[2]; } STap;
static void tap_set(Fx *f) { ST(STap); if (!s->l[0].n) { line_init(f, &s->l[0], 2.6); line_init(f, &s->l[1], 2.6); } }
static void tap_run(Fx *f, double *b, int n) {
    ST(STap);
    int m = (int)clampd(P[0], 1, 16);
    double lk = opk(P[4], f->rate);
    EACH {
        line_put(&s->l[0], b[i * 2]); line_put(&s->l[1], b[i * 2 + 1]);
        double o[2] = {0, 0}, g = 1;
        for (int k = 1; k <= m; k++) {
            g *= P[2];
            double t = (k * P[1] + (k * k % 5 - 2) * P[1] * .06) * f->rate / 1000, p = P[3] * (k & 1 ? .5 : -.5), a = line_get(&s->l[0], t), c = line_get(&s->l[1], t);
            o[0] += (a * (.5 + p) + c * (.5 - p)) * g; o[1] += (c * (.5 + p) + a * (.5 - p)) * g;
        }
        b[i * 2] += op(&s->z[0], lk, o[0]) * P[5]; b[i * 2 + 1] += op(&s->z[1], lk, o[1]) * P[5];
    }
}
/* ---- chorus, flanger, vibrato: 0 voices 1 Hz 2 depth ms 3 delay ms 4 again 5 width 6 wet 7 dry 8 below this Hz stays */
typedef struct { Line l[2]; double ph, z[2], fb[2]; } SCho;
static void cho_set(Fx *f) { ST(SCho); if (!s->l[0].n) { line_init(f, &s->l[0], .12); line_init(f, &s->l[1], .12); } }
static void cho_run(Fx *f, double *b, int n) {
    ST(SCho);
    int v = (int)clampd(P[0], 1, 8);
    double R = f->rate, hk = P[8] > 5 ? opk(P[8], R) : 0, g = 1 / sqrt((double)v);
    EACH {
        s->ph += P[1] / R;
        if (s->ph >= 1) s->ph -= 1;
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c], low = hk > 0 ? op(&s->z[c], hk, x) : 0, o = 0;
            line_put(&s->l[c], x - low + s->fb[c] * P[4]);
            for (int k = 0; k < v; k++) {
                double ph = s->ph * (1 + .13 * k) + (double)k / v + c * .25 * P[5], t = P[3] * (1 + .17 * k) + P[2] * (.5 + .5 * sin(2 * PI * ph));
                o += line_get(&s->l[c], t * R / 1000 + 2);
            }
            s->fb[c] = clampd(o * g, -4, 4);
            b[i * 2 + c] = low + (x - low) * P[7] + o * g * P[6];
        }
    }
}
/* ---- phaser: 0 stages 1 Hz 2 octaves 3 middle Hz 4 again 5 stereo 6 wet */
typedef struct { double ph, z[2][12], fb[2], a[2]; int k; } SPha;
static void pha_run(Fx *f, double *b, int n) {
    ST(SPha);
    int m = (int)clampd(P[0], 2, 12);
    EACH {
        if ((s->k++ & 7) == 0) {
            s->ph += 8 * P[1] / f->rate;
            if (s->ph >= 1) s->ph -= 1;
            for (int c = 0; c < 2; c++) { double fr = clampd(P[3] * pow(2, P[2] * sin(2 * PI * (s->ph + c * .25 * P[5]))), 20, f->rate * .45), t = tan(PI * fr / f->rate); s->a[c] = (t - 1) / (t + 1); }
        }
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c], y = x + s->fb[c] * P[4];
            for (int k = 0; k < m; k++) { double o = s->a[c] * y + s->z[c][k]; s->z[c][k] = y - s->a[c] * o; y = o; }
            s->fb[c] = clampd(y, -4, 4);
            b[i * 2 + c] = x * (1 - P[6] * .5) + y * P[6] * .5;
        }
    }
}
/* ---- tremolo: 0 Hz 1 depth 2 shape 3 left and right apart 4 split at Hz 5 smooth ms */
typedef struct { double ph, g[2], z[2], rnd, rn2; } STrm;
static double wave(int k, double p, double a, double c) {
    p -= floor(p);
    switch (k) {
    case 1: return p < .5 ? 4 * p - 1 : 3 - 4 * p;
    case 2: return p < .5 ? 1 : -1;
    case 3: return 1 - 2 * exp(-p * 3.6);    /* down at once, slowly back */
    case 4: return a + (c - a) * p;
    default: return sin(2 * PI * p);
    }
}
static void trm_run(Fx *f, double *b, int n) {
    ST(STrm);
    int k = (int)P[2];
    double sm = tc(P[5] > .2 ? P[5] : .2, f->rate), xk = P[4] > 10 ? opk(P[4], f->rate) : 0;
    EACH {
        s->ph += P[0] / f->rate;
        if (s->ph >= 1) { s->ph -= 1; s->rnd = s->rn2; s->rn2 = fx_rnd(f); }
        for (int c = 0; c < 2; c++) {
            double w = wave(k, s->ph + (c ? P[3] : 0), s->rnd, s->rn2), g = 1 - P[1] * (.5 - .5 * w), x = b[i * 2 + c];
            s->g[c] += sm * (g - s->g[c]);
            if (xk > 0) { double lo = op(&s->z[c], xk, x); b[i * 2 + c] = lo * (2 - P[1] - s->g[c]) + (x - lo) * s->g[c]; }
            else b[i * 2 + c] = x * s->g[c];
        }
    }
}
/* ---- a loudspeaker that turns: 0 speed 1 depth 2 horn against drum 3 drive 4 mix */
typedef struct { Line l[2]; double a, d, sa, sd, z, hz; } SRot;
static void rot_set(Fx *f) { ST(SRot); if (!s->l[0].n) { line_init(f, &s->l[0], .02); line_init(f, &s->l[1], .02); } }
static void rot_run(Fx *f, double *b, int n) {
    ST(SRot);
    double R = f->rate, xk = opk(800, R), ha = .75 + P[0] * 6.0, hd = .68 + P[0] * 5.1;
    EACH {
        s->sa += (ha - s->sa) / (R * 1.0); s->sd += (hd - s->sd) / (R * 3.5);
        s->a += s->sa / R; s->d += s->sd / R;
        if (s->a >= 1) s->a -= 1;
        if (s->d >= 1) s->d -= 1;
        double x = (b[i * 2] + b[i * 2 + 1]) * .5;
        if (P[3] > 0) x = tanh(x * (1 + 3 * P[3])) / (1 + 1.6 * P[3]);
        double lo = op(&s->z, xk, x);
        line_put(&s->l[0], x - lo); line_put(&s->l[1], lo);
        for (int c = 0; c < 2; c++) {
            double wa = 2 * PI * (s->a + c * .27), wd = -2 * PI * (s->d + c * .25);
            double h = line_get(&s->l[0], (1.2 + .42 * P[1] * sin(wa)) * R / 1000) * (1 - .45 * P[1] * (.5 - .5 * cos(wa))), d = line_get(&s->l[1], (1.4 + .22 * P[1] * sin(wd)) * R / 1000) * (1 - .28 * P[1] * (.5 - .5 * cos(wd)));
            double y = h * (1 + P[2]) + d * (1 - P[2]);
            b[i * 2 + c] += (y * 1.1 - b[i * 2 + c]) * P[4];
        }
    }
}
/* ---- every frequency moved by so many Hz: 0 Hz 1 kind (ring, up, left up and right down) 2 wet 3 slow Hz 4 by how much */
typedef struct { double ph, lf, x[2][8][4]; } SShi;
static const double HA[4] = {.6923878, .9360654322959, .9882295226860, .9987488452737}, HB[4] = {.4021921162426, .8561710882420, .9722909545651, .9952884791278};
static inline double hil(double q[4], double a, double x) {   /* an all-pass over two samples */
    double y = a * a * (x + q[3]) - q[1];
    q[1] = q[0]; q[0] = x; q[3] = q[2]; q[2] = y;
    return y;
}
static void shi_run(Fx *f, double *b, int n) {
    ST(SShi);
    EACH {
        s->lf += P[3] / f->rate;
        if (s->lf >= 1) s->lf -= 1;
        s->ph += (P[0] + P[4] * sin(2 * PI * s->lf)) / f->rate;
        s->ph -= floor(s->ph);
        double co = cos(2 * PI * s->ph), si = sin(2 * PI * s->ph);
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c], y;
            if ((int)P[1] == 0) y = x * si;
            else {
                double u = x, v = x;
                for (int k = 0; k < 4; k++) { u = hil(s->x[c][k], HA[k], u); v = hil(s->x[c][4 + k], HB[k], v); }
                (void)u;
                y = s->x[c][3][3] * co + ((int)P[1] == 2 && c ? -1 : 1) * v * si;   /* the first chain, one sample late */
            }
            b[i * 2 + c] = x + (y - x) * P[2];
        }
    }
}
/* ---- a filter that moves: 0 kind 1 Hz 2 Q 3 slow Hz 4 octaves 5 octaves with the level 6 attack 7 release 8 mix 9 steep */
typedef struct { double ph, env, ic[2][2][2], g, k; int c; } SFil;
static void fil_run(Fx *f, double *b, int n) {
    ST(SFil);
    double at = tc(P[6], f->rate), re = tc(P[7], f->rate);
    EACH {
        double x = fmax(fabs(b[i * 2]), fabs(b[i * 2 + 1]));
        s->env += (x > s->env ? at : re) * (x - s->env);
        if ((s->c++ & 7) == 0) {
            s->ph += 8 * P[3] / f->rate;
            if (s->ph >= 1) s->ph -= 1;
            double fr = P[1] * pow(2, P[4] * sin(2 * PI * s->ph) + P[5] * clampd(s->env * 1.6, 0, 1));
            s->g = tan(PI * clampd(fr, 15, f->rate * .45) / f->rate); s->k = 1 / (P[2] > .3 ? P[2] : .3);
        }
        for (int c = 0; c < 2; c++) {
            double in = b[i * 2 + c], y = in;
            for (int q = 0; q < (P[9] > 0 ? 2 : 1); q++) {
                double *z = s->ic[c][q], a1 = 1 / (1 + s->g * (s->g + s->k)), v1 = a1 * (z[0] + s->g * (y - z[1])), v2 = z[1] + s->g * v1;
                z[0] = 2 * v1 - z[0]; z[1] = 2 * v2 - z[1];
                y = (int)P[0] == 1 ? y - s->k * v1 - v2 : (int)P[0] == 2 ? v1 * s->k : (int)P[0] == 3 ? y - s->k * v1 : v2;
            }
            b[i * 2 + c] = in + (y - in) * P[8];
        }
    }
}
/* ---- strings that sound along: 0 Hz 1 chord 2 how long 3 tone Hz 4 wet */
typedef struct { Line l[6]; double z[6], hz[2]; } SRes;
static void res_set(Fx *f) { ST(SRes); for (int k = 0; k < 6 && !s->l[k].n; k++) line_init(f, &s->l[k], .06); }
static void res_run(Fx *f, double *b, int n) {
    ST(SRes);
    static const int CH[6][6] = {{0, 0, 12, 12, 24, 24}, {0, 7, 12, 19, 24, 31}, {0, 4, 7, 12, 16, 19}, {0, 3, 7, 12, 15, 19}, {0, 5, 7, 12, 17, 19}, {0, 12, 24, 36, 0, 12}};
    const int *ch = CH[(int)clampd(P[1], 0, 5)];
    double lk = opk(P[3], f->rate), hk = opk(120, f->rate);
    EACH {
        double in[2], o[2] = {0, 0};
        for (int c = 0; c < 2; c++) in[c] = b[i * 2 + c] - op(&s->hz[c], hk, b[i * 2 + c]);
        for (int k = 0; k < 6; k++) {
            double t = f->rate / (P[0] * pow(2, (ch[k] + (k & 1 ? .04 : -.04)) / 12.0)), y = op(&s->z[k], lk, line_get(&s->l[k], t));
            line_put(&s->l[k], in[k & 1] * (1 - P[2]) * 2 + y * P[2]);
            o[k & 1] += y;
        }
        b[i * 2] += (o[0] * .75 + o[1] * .25) * P[4]; b[i * 2 + 1] += (o[1] * .75 + o[0] * .25) * P[4];
    }
}
/* ---- noises: 0 kind 1 dB 2 tone Hz 3 with the music 4 width */
typedef struct { double p[2][7], br[2], z[2], z2[2], env, ph, ph2, cl[2], lev, gust, pop, hz[2]; Biquad bp; double bz[2][2]; } SNoi;
static void noi_run(Fx *f, double *b, int n) {
    ST(SNoi);
    int kind = (int)P[0];
    double R = f->rate, g = dbl(P[1]), lk = opk(P[2], R), at = tc(30, R), re = tc(600, R);
    EACH {
        double x = fmax(fabs(b[i * 2]), fabs(b[i * 2 + 1])), o[2];
        s->env += (x > s->env ? at : re) * (x - s->env);
        double w[2] = {fx_rnd(f), fx_rnd(f)};
        w[1] = w[0] * (1 - P[4]) + w[1] * P[4];
        s->ph += .55 / R; s->ph -= floor(s->ph);
        s->ph2 += (kind == 5 ? 60.0 : 50.0) / R; s->ph2 -= floor(s->ph2);
        if (kind == 8 || kind == 10) s->gust += ((.5 + .5 * sin(2 * PI * s->ph * (kind == 10 ? .24 : .4))) - s->gust) / R;
        for (int c = 0; c < 2; c++) {
            double v = w[c], y = 0, *q = s->p[c];
            q[0] = .99886 * q[0] + v * .0555179; q[1] = .99332 * q[1] + v * .0750759; q[2] = .969 * q[2] + v * .153852; q[3] = .8665 * q[3] + v * .3104856; q[4] = .55 * q[4] + v * .5329522; q[5] = -.7616 * q[5] - v * .016898;
            double pink = (q[0] + q[1] + q[2] + q[3] + q[4] + q[5] + q[6] + v * .5362) * .11;
            q[6] = v * .115926;
            s->br[c] = clampd(s->br[c] * .9985 + v * .03, -1.5, 1.5);
            switch (kind) {
            case 1: y = pink; break;
            case 2: y = s->br[c] * .9; break;
            case 3:   /* a record: dust, crackle, a rumble once around */
                if (fx_rnd(f) > 1 - 2 * 9.0 / R) s->cl[c] = fx_rnd(f) * (fx_rnd(f) > .8 ? 1.0 : .35);
                y = s->cl[c] * 1.4 + pink * .10 + s->br[c] * .12 * (1 + .5 * sin(2 * PI * s->ph));
                s->cl[c] *= -.55;
                break;
            case 4: case 5: { double a = 2 * PI * s->ph2; y = .6 * sin(a) + .3 * sin(2 * a + .4) + .16 * sin(3 * a) + .08 * sin(5 * a); break; }
            case 6: y = op(&s->z2[c], opk(9000, R), v) - op(&s->hz[c], opk(1500, R), v); break;
            case 7:   /* rain: hiss, and drops */
                if (fx_rnd(f) > 1 - 2 * 60.0 / R) s->cl[c] = .3 + .5 * fabs(fx_rnd(f));
                s->cl[c] *= 1 - 220 / R;
                y = pink * .55 + s->cl[c] * v * .7;
                break;
            case 8: y = op(&s->z2[c], opk(250 + 900 * s->gust, R), v) * (1.4 + 2.2 * s->gust); break;
            case 9:   /* a fire */
                if (fx_rnd(f) > 1 - 2 * 14.0 / R) s->cl[c] = .4 + fabs(fx_rnd(f));
                s->cl[c] *= 1 - 600 / R;
                y = s->br[c] * .45 + s->cl[c] * v * .9;
                break;
            case 10: y = pink * (.25 + .95 * s->gust * s->gust) + s->br[c] * .25; break;
            case 11: y = s->br[c] * .8 + pink * .25 + .02 * sin(2 * PI * s->ph2 * 2); break;
            default: y = v * .5;
            }
            o[c] = op(&s->z[c], lk, y);
        }
        double m = g * f->quiet * (1 - P[3] + P[3] * clampd(s->env * 3, 0, 1));
        b[i * 2] += o[0] * m; b[i * 2 + 1] += o[1] * m;
    }
}
/* ---- not quite the same speed: 0 wow ms 1 Hz 2 flutter ms 3 Hz 4 at random 5 once around */
typedef struct { Line l[2]; double a, c, d, r, rt; } SWow;
static void wow_set(Fx *f) { ST(SWow); if (!s->l[0].n) { line_init(f, &s->l[0], .12); line_init(f, &s->l[1], .12); } }
static void wow_run(Fx *f, double *b, int n) {
    ST(SWow);
    double R = f->rate;
    EACH {
        s->a += P[1] / R; s->c += P[3] / R; s->d += .5556 / R;
        s->a -= floor(s->a); s->c -= floor(s->c); s->d -= floor(s->d);
        if (fx_rnd(f) > 1 - 6 / R) s->rt = fx_rnd(f);
        s->r += (s->rt - s->r) * 3 / R;
        double t = (P[0] * (1 + sin(2 * PI * s->a)) + P[2] * (1 + sin(2 * PI * s->c)) + P[4] * (1 + s->r) + P[5] * (1 + sin(2 * PI * s->d))) * R / 1000 + 2;
        for (int c = 0; c < 2; c++) { line_put(&s->l[c], b[i * 2 + c]); b[i * 2 + c] = line_get(&s->l[c], t); }
    }
}
/* ---- clicks taken out: 0 how eager 1 longest ms */
#define CKL 256
typedef struct { double q[2][CKL], d1[2], d2[2], env[2]; int w, left[2], len[2]; } SClk;
static void clk_set(Fx *f) { f->lat = 128; }
static void clk_run(Fx *f, double *b, int n) {
    ST(SClk);
    double k = tc(6, f->rate), thr = 26 - 21 * P[0];
    int most = (int)clampd(P[1] * f->rate / 1000, 4, 100);
    EACH {
        for (int c = 0; c < 2; c++) {
            double x = b[i * 2 + c], d = x - 2 * s->d1[c] + s->d2[c], a = fabs(d), before = s->d1[c];
            s->d2[c] = s->d1[c]; s->d1[c] = x;
            s->q[c][s->w] = x;
            int wild = a > s->env[c] * thr + 2e-3;
            if (s->left[c] <= 0 && wild) { s->left[c] = 4; s->len[c] = 1; }
            else if (s->left[c] > 0) {
                s->len[c]++;
                if (a > s->env[c] * thr * .5 + 1e-3 && s->len[c] < most) s->left[c] = 4;
                if (--s->left[c] == 0) {   /* much quicker than what's around it: joined over, with the slopes of both sides */
                    int L = s->len[c] + 2, o = (s->w - L) & (CKL - 1);
                    double p0 = s->q[c][o], m0 = (p0 - s->q[c][(o - 2) & (CKL - 1)]) * .5 * L, m1 = (x - before) * L, p1 = x;
                    for (int j = 1; j < L; j++) {
                        double t = (double)j / L, t2 = t * t, t3 = t2 * t;
                        s->q[c][(o + j) & (CKL - 1)] = (2 * t3 - 3 * t2 + 1) * p0 + (t3 - 2 * t2 + t) * m0 + (3 * t2 - 2 * t3) * p1 + (t3 - t2) * m1;
                    }
                }
            } else s->env[c] += (a > s->env[c] ? k * 3 : k) * (a - s->env[c]);
            b[i * 2 + c] = s->q[c][(s->w - 128) & (CKL - 1)];
        }
        s->w = (s->w + 1) & (CKL - 1);
    }
}
/* ---- hum taken out: 0 Hz 1 how many 2 Q 3 mix */
typedef struct { Biquad c[16]; double z[16][2][2]; } SHum;
static void hum_set(Fx *f) { ST(SHum); for (int i = 0; i < 16; i++) s->c[i] = bq2(7, P[0] * (i + 1), 0, P[2] * (1 + i * .4), f->rate); }
static void hum_run(Fx *f, double *b, int n) {
    ST(SHum);
    int m = (int)clampd(P[1], 1, 16);
    EACH for (int c = 0; c < 2; c++) { double x = b[i * 2 + c], y = x; for (int k = 0; k < m; k++) y = bq(&s->c[k], s->z[k][c], y); b[i * 2 + c] = x + (y - x) * P[3]; }
}
/* ---- hiss taken out: 0 dB 1 threshold 2 from Hz 3 smooth */
typedef struct { Stft t; double *fl, *g, *pw; int seen; } SDen;
static void den_set(Fx *f) { ST(SDen); if (!s->fl) { stft_init(f, &s->t); int m = s->t.n / 2 + 1; s->fl = fx_mem(f, sizeof(double) * m); s->g = fx_mem(f, sizeof(double) * m); s->pw = fx_mem(f, sizeof(double) * m); for (int k = 0; s->g && k < m; k++) s->g[k] = 1; } }
static void den_work(Fx *f, Stft *t) {
    ST(SDen);
    double df = (double)f->rate / t->n, low = dbl(-P[0]), th = pow(10, P[1] / 10), sec = (double)t->hop / f->rate, up = pow(10, (s->seen * (double)t->hop < f->rate * 2.0 ? .25 : .06) * sec);
    int k0 = (int)(P[2] / df);
    s->seen++;
    for (int k = 0; k <= t->n / 2; k++) {
        double e = t->lr[k] * t->lr[k] + t->li[k] * t->li[k] + t->rr[k] * t->rr[k] + t->ri[k] * t->ri[k];
        s->pw[k] += .30 * (e - s->pw[k]);
        if (s->seen < 3) s->fl[k] = s->pw[k];
        else if (s->pw[k] < s->fl[k]) s->fl[k] += .25 * (s->pw[k] - s->fl[k]);
        else s->fl[k] *= up;
    }
    for (int k = k0; k <= t->n / 2; k++) {
        double lo = 1e30, sum = 0;   /* a held tone isn't noise: noise is all around it, too */
        int m = 0;
        for (int j = k - 14; j <= k + 14; j++) if (j >= 0 && j <= t->n / 2 && s->fl[j] < lo) lo = s->fl[j];
        for (int j = k - 14; j <= k + 14; j++) if (j >= 0 && j <= t->n / 2) { sum += fmin(s->fl[j], lo * 6); m++; }
        double r = s->pw[k] / (sum / m * th * 4 + 1e-20), g = r > 1 ? 1 - .6 / (r * r) : .4 * r;
        g = clampd(g, low, 1);
        double sm = g > s->g[k] ? .8 : 1 - clampd(P[3], 0, .95);
        s->g[k] += sm * (g - s->g[k]);
        t->lr[k] *= s->g[k]; t->li[k] *= s->g[k]; t->rr[k] *= s->g[k]; t->ri[k] *= s->g[k];
    }
}
static void den_run(Fx *f, double *b, int n) { ST(SDen); stft_run(f, &s->t, b, n, den_work); }
/* ---- higher and lower: 0 semitones left 1 right 2 piece ms 3 wet 4 dry 5 late ms. Reads at another speed than it's written; where it
   has to jump back, it jumps to the place that looks most alike, so no seam is heard */
typedef struct { Line l[2]; double d[2], e[2]; int x[2], xn[2]; } SPit;
static void pit_set(Fx *f) { ST(SPit); if (!s->l[0].n) { line_init(f, &s->l[0], .75); line_init(f, &s->l[1], .75); for (int c = 0; c < 2; c++) { s->d[c] = P[2] * .5 * f->rate / 1000; } } }
static double pit_jump(Fx *f, int c, int both, double at, double G, int back) {
    ST(SPit);
    int st = f->rate > 100000 ? 8 : f->rate > 30000 ? 4 : 2, W = (int)(f->rate * .010) / st, a = (int)at;
    const Line *u = &s->l[c], *v = &s->l[1 - c];
    double best = -1e9, go = G;
    for (int g = (int)(G * .55); g <= (int)(G * 1.25); g += st) {
        int t = back ? a + g : a - g;
        if (t < 2 || t + W * st > u->n - 8) continue;
        double xy = 0, yy = 1e-9;
        for (int k = 0; k < W; k++) {
            int p = (u->w - a - k * st) & (u->n - 1), q = (u->w - t - k * st) & (u->n - 1);
            double x = u->b[p], y = u->b[q];
            if (both) { x += v->b[p]; y += v->b[q]; }
            xy += x * y; yy += y * y;
        }
        double m = xy / sqrt(yy);
        if (m > best) { best = m; go = g; }
    }
    return back ? at + go : at - go;
}
static void pit_run(Fx *f, double *b, int n) {
    ST(SPit);
    double R = f->rate, G = P[2] * R / 1000, late = P[5] * R / 1000;
    int X = (int)(R * .012), same = fabs(P[0] - P[1]) < 1e-9;
    EACH {
        line_put(&s->l[0], b[i * 2]);
        line_put(&s->l[1], b[i * 2 + 1]);
        for (int c = 0; c < 2; c++) {
            double v = 1 - pow(2, P[c] / 12), lo = 3 + late, hi = late + G * 2;
            if (same && c) { s->d[1] = s->d[0]; s->e[1] = s->e[0]; s->x[1] = s->x[0]; s->xn[1] = s->xn[0]; }
            else {
                s->d[c] += v;
                if (s->x[c] > 0) { s->e[c] += v; if (--s->x[c] == 0) s->d[c] = s->e[c]; }
                else if (v < 0 && s->d[c] + v * X * 1.2 < lo) { s->e[c] = pit_jump(f, c, same, s->d[c], G, 1); s->x[c] = s->xn[c] = X; }
                else if (v > 0 && s->d[c] + v * X * 1.2 > hi) { s->e[c] = pit_jump(f, c, same, s->d[c], G, 0); s->x[c] = s->xn[c] = X; }
            }
            double y = line_get(&s->l[c], s->d[c] + (fabs(v) < 1e-12 ? late : 0));
            if (s->x[c] > 0) { double k = .5 + .5 * cos(PI * s->x[c] / (s->xn[c] + 1)); y = y * (1 - k) + line_get(&s->l[c], s->e[c]) * k; }
            b[i * 2 + c] = b[i * 2 + c] * P[4] + y * P[3];
        }
    }
}
/* ---- frequencies by themselves: 0 kind (blur, robot, whisper, contrast, hold, only the strongest) 1 amount 2 mix */
typedef struct { Stft t; double *a, *c; Line d[2]; } SSpc;
static void spc_set(Fx *f) { ST(SSpc); if (!s->a) { stft_init(f, &s->t); int m = s->t.n / 2 + 1; s->a = fx_mem(f, sizeof(double) * m); s->c = fx_mem(f, sizeof(double) * m); line_init(f, &s->d[0], (double)s->t.n / f->rate); line_init(f, &s->d[1], (double)s->t.n / f->rate); } }
static void spc_work(Fx *f, Stft *t) {
    ST(SSpc);
    int N = t->n / 2, kind = (int)P[0];
    double am = P[1], top = 0, mean = 0;
    for (int k = 0; k <= N; k++) { double e = sqrt(t->lr[k] * t->lr[k] + t->li[k] * t->li[k]) + sqrt(t->rr[k] * t->rr[k] + t->ri[k] * t->ri[k]); s->c[k] = e; if (e > top) top = e; mean += e; }
    mean /= N + 1;
    for (int k = 0; k <= N; k++) {
        double e = s->c[k], g = 1;
        switch (kind) {
        case 0: s->a[k] += (e > s->a[k] ? 1 - am * .6 : (1 - am) * .12 + .002) * (e - s->a[k]); g = e > 1e-9 ? s->a[k] / e : 0; g = clampd(g, 0, 30); break;
        case 1: {   /* every piece begins with the same phase: one pitch */
            double ml = sqrt(t->lr[k] * t->lr[k] + t->li[k] * t->li[k]), mr = sqrt(t->rr[k] * t->rr[k] + t->ri[k] * t->ri[k]), sg = k & 1 ? -1 : 1;
            t->lr[k] += (ml * sg - t->lr[k]) * am; t->li[k] *= 1 - am; t->rr[k] += (mr * sg - t->rr[k]) * am; t->ri[k] *= 1 - am;
            break; }
        case 2: {
            double w = fx_rnd(f) * PI * am, co = cos(w), si = sin(w), a = t->lr[k], c = t->rr[k];
            t->lr[k] = a * co - t->li[k] * si; t->li[k] = a * si + t->li[k] * co; t->rr[k] = c * co - t->ri[k] * si; t->ri[k] = c * si + t->ri[k] * co;
            break; }
        case 3: {
            double around = 0;
            int m = 0;
            for (int j = k - 6; j <= k + 6; j++) if (j >= 0 && j <= N) { around += s->c[j]; m++; }
            around /= m;
            g = around > 1e-9 ? pow(clampd(e / around, .05, 4), am) : 1;
            break; }
        case 4: if (e > s->a[k]) s->a[k] = e; else s->a[k] *= 1 - .02 * (1.02 - am); g = e > 1e-9 ? clampd(s->a[k] / e, 1, 40) : 0; break;
        default: g = e > top * (.004 + .16 * am * am) && e > mean * .5 ? 1 : 1 - clampd(am * 1.2, 0, 1);
        }
        if (kind != 1 && kind != 2) { t->lr[k] *= g; t->li[k] *= g; t->rr[k] *= g; t->ri[k] *= g; }
    }
}
static void spc_run(Fx *f, double *b, int n) {
    ST(SSpc);
    double dry[FXN * 2];
    EACH { for (int c = 0; c < 2; c++) { line_put(&s->d[c], b[i * 2 + c]); dry[i * 2 + c] = line_get(&s->d[c], s->t.n + 1); } }
    stft_run(f, &s->t, b, n, spc_work);
    for (int i = 0; i < n * 2; i++) b[i] = dry[i] + (b[i] - dry[i]) * P[2];
}
/* ---- a room or device from a recording of it: 0 wet 1 dry 2 late ms */
typedef struct { Fft t; int n, parts, at, pi; double *hr, *hi, *xr, *xi, *in, *out, *re, *im, *ar, *ai; Line d[2]; } SConv;
static void conv_make(Fx *f, SConv *s, const double *ir, int ir_n) {   /* ir: left and right by turns */
    int B = f->rate > 100000 ? 4096 : f->rate > 50000 ? 2048 : 1024;
    s->parts = (ir_n + B - 1) / B;
    if (s->parts > 170) s->parts = 170;
    fft_init(f, &s->t, 2 * B);
    size_t m = (size_t)s->parts * 2 * B;
    s->hr = fx_mem(f, sizeof(double) * m * 2); s->hi = fx_mem(f, sizeof(double) * m * 2);   /* left, then right */
    s->xr = fx_mem(f, sizeof(double) * m); s->xi = fx_mem(f, sizeof(double) * m);
    s->in = fx_mem(f, sizeof(double) * 4 * B); s->out = fx_mem(f, sizeof(double) * 4 * B); s->re = fx_mem(f, sizeof(double) * 2 * B); s->im = fx_mem(f, sizeof(double) * 2 * B);
    s->ar = fx_mem(f, sizeof(double) * 2 * B); s->ai = fx_mem(f, sizeof(double) * 2 * B);
    line_init(f, &s->d[0], .3); line_init(f, &s->d[1], .3);
    if (f->broken) return;
    for (int c = 0; c < 2; c++)
        for (int p = 0; p < s->parts; p++) {
            double *re = s->hr + m * c + (size_t)p * 2 * B, *im = s->hi + m * c + (size_t)p * 2 * B;
            for (int i = 0; i < B; i++) { int k = p * B + i; re[i] = k < ir_n ? ir[k * 2 + c] : 0; }
            fft_run(&s->t, re, im, 0);
        }
    s->n = B;
    f->lat = B;
}
static void conv_set(Fx *f) { ST(SConv); if (!s->n && f->ir && f->ir_n >= 1) conv_make(f, s, f->ir, f->ir_n); }
static void conv_go(Fx *f, SConv *s, double *b, int n, double wet, double dry, double late) {
    if (!s->n) return;
    int B = s->n, M = 2 * B;
    size_t m = (size_t)s->parts * M;
    EACH {
        double wl = s->out[s->at * 2], wr = s->out[s->at * 2 + 1];
        for (int c = 0; c < 2; c++) { line_put(&s->d[c], b[i * 2 + c]); s->in[(B + s->at) * 2 + c] = line_get(&s->d[c], 1 + late * f->rate / 1000); }
        double dl = line_get(&s->d[0], B + 1), dr = line_get(&s->d[1], B + 1);
        b[i * 2] = dl * dry + wl * wet; b[i * 2 + 1] = dr * dry + wr * wet;
        if (++s->at == B) {
            s->at = 0;
            double *xr = s->xr + (size_t)s->pi * M, *xi = s->xi + (size_t)s->pi * M;
            for (int k = 0; k < M; k++) { xr[k] = s->in[k * 2]; xi[k] = s->in[k * 2 + 1]; }
            memcpy(s->in, s->in + B * 2, sizeof(double) * B * 2);
            fft_run(&s->t, xr, xi, 0);
            for (int c = 0; c < 2; c++) {   /* left and right are apart in one transform: what's in it is taken apart line by line */
                memset(s->ar, 0, sizeof(double) * M); memset(s->ai, 0, sizeof(double) * M);
                for (int p = 0; p < s->parts; p++) {
                    int q = s->pi - p;
                    if (q < 0) q += s->parts;
                    double *ur = s->xr + (size_t)q * M, *ui = s->xi + (size_t)q * M, *hr = s->hr + m * c + (size_t)p * M, *hi = s->hi + m * c + (size_t)p * M;
                    for (int k = 0; k <= B; k++) {
                        int j = (M - k) & (M - 1);
                        double a = c ? (ui[k] + ui[j]) * .5 : (ur[k] + ur[j]) * .5, d = c ? (ur[j] - ur[k]) * .5 : (ui[k] - ui[j]) * .5;
                        s->ar[k] += a * hr[k] - d * hi[k]; s->ai[k] += a * hi[k] + d * hr[k];
                    }
                }
                for (int k = 1; k < B; k++) { s->ar[M - k] = s->ar[k]; s->ai[M - k] = -s->ai[k]; }
                fft_run(&s->t, s->ar, s->ai, 1);
                for (int k = 0; k < B; k++) s->out[k * 2 + c] = s->ar[B + k] / M;
            }
            s->pi = s->pi + 1 == s->parts ? 0 : s->pi + 1;
        }
    }
}
static void conv_run(Fx *f, double *b, int n) { ST(SConv); conv_go(f, s, b, n, P[0], P[1], P[2]); }
/* ---- each channel: 0 ms left 1 ms right 2 dB left 3 dB right 4 turned over left 5 right 6 exchanged */
typedef struct { Line l[2]; } SAli;
static void ali_set(Fx *f) { ST(SAli); if (!s->l[0].n) { line_init(f, &s->l[0], .12); line_init(f, &s->l[1], .12); } }
static void ali_run(Fx *f, double *b, int n) {
    ST(SAli);
    double g0 = dbl(P[2]) * (P[4] > .5 ? -1 : 1), g1 = dbl(P[3]) * (P[5] > .5 ? -1 : 1), t0 = 1 + P[0] * f->rate / 1000, t1 = 1 + P[1] * f->rate / 1000;
    EACH {
        line_put(&s->l[0], b[i * 2]); line_put(&s->l[1], b[i * 2 + 1]);
        double l = line_get(&s->l[0], t0) * g0, r = line_get(&s->l[1], t1) * g1;
        if (P[6] > .5) { double t = l; l = r; r = t; }
        b[i * 2] = l; b[i * 2 + 1] = r;
    }
}
/* ---- overtones, one by one: 0-3 second to fifth 4 from Hz 5 to Hz 6 oversampling */
typedef struct { Over o; double env[2], a[2], c[2], lx[2], dc[2]; Line dry[2]; } SHar;
static void har_set(Fx *f) { ST(SHar); if (!s->o.k) { over_init(&s->o, f->rate, (int)P[6]); line_init(f, &s->dry[0], .004); line_init(f, &s->dry[1], .004); f->lat = over_lat(&s->o); } }
static void har_run(Fx *f, double *b, int n) {
    ST(SHar);
    double k1 = opk(P[4], f->rate), k2 = opk(P[5], f->rate), at = tc(2, f->rate), re = tc(80, f->rate), R = 1 - 2 * PI * 12 / f->rate;
    int lat = over_lat(&s->o);
    EACH for (int c = 0; c < 2; c++) {
        double x = b[i * 2 + c], y = x - op(&s->a[c], k1, x), u[OVK];
        line_put(&s->dry[c], x);
        y = op(&s->c[c], k2, y);
        double a = fabs(y);
        s->env[c] += (a > s->env[c] ? at : re) * (a - s->env[c]);
        double e = s->env[c] + 1e-5;
        over_up(&s->o, c, y / e, u);
        for (int k = 0; k < s->o.k; k++) {
            double v = clampd(u[k], -1.3, 1.3), v2 = v * v;
            u[k] = P[0] * (2 * v2 - 1) + P[1] * (4 * v2 - 3) * v + P[2] * (8 * v2 * v2 - 8 * v2 + 1) + P[3] * (16 * v2 * v2 - 20 * v2 + 5) * v;
        }
        double h = over_down(&s->o, c, u) * e, o = h - s->lx[c] + R * s->dc[c];
        s->lx[c] = h; s->dc[c] = o;
        b[i * 2 + c] = (lat ? line_get(&s->dry[c], lat + 1) : x) + o;
    }
}
/* ---- pieces that come again: 0 ms 1 how often again 2 how likely 3 mix */
typedef struct { double *q[2]; int n, w, left, at, len, reps; double g; } SStu;
static void stu_set(Fx *f) { ST(SStu); if (!s->q[0]) { s->n = f->rate * 2; for (int c = 0; c < 2; c++) s->q[c] = fx_mem(f, sizeof(double) * s->n); } }
static void stu_run(Fx *f, double *b, int n) {
    ST(SStu);
    EACH {
        if (s->reps <= 0 && --s->left <= 0) {
            s->len = (int)clampd(P[0] * f->rate / 1000, 64, s->n - 8);
            s->left = s->len * 4;
            if (fx_rnd(f) * .5 + .5 < P[2]) { s->reps = (int)clampd(P[1], 1, 16); s->at = 0; }
        }
        double x[2] = {b[i * 2], b[i * 2 + 1]};
        s->g += tc(2, f->rate) * ((s->reps > 0 ? 1 : 0) - s->g);
        for (int c = 0; c < 2; c++) {
            if (s->reps <= 0) s->q[c][s->w] = x[c];
            double e = s->len ? clampd(fmin(s->at, s->len - s->at) / (f->rate * .002), 0, 1) : 0, y = s->len ? s->q[c][((s->w - s->len + s->at) % s->n + s->n) % s->n] * e : 0;
            b[i * 2 + c] = x[c] + (y - x[c]) * s->g * P[3];
        }
        if (s->reps > 0) { if (++s->at >= s->len) { s->at = 0; s->reps--; } }
        else s->w = s->w + 1 == s->n ? 0 : s->w + 1;
    }
}
/* ---- a cloud of small pieces: 0 ms 1 how many a second 2 how far back s 3 semitones 4 wet */
#define GRN 24
typedef struct { Line l[2]; double pos[GRN], st[GRN], pan[GRN]; int at[GRN], len[GRN]; double due; } SClo;
static void clo_set(Fx *f) { ST(SClo); if (!s->l[0].n) { line_init(f, &s->l[0], 3.2); line_init(f, &s->l[1], 3.2); } }
static void clo_run(Fx *f, double *b, int n) {
    ST(SClo);
    double R = f->rate;
    EACH {
        line_put(&s->l[0], b[i * 2]); line_put(&s->l[1], b[i * 2 + 1]);
        s->due -= P[1] / R;
        if (s->due <= 0) {
            s->due += 1;
            for (int k = 0; k < GRN; k++)
                if (!s->len[k]) {
                    s->len[k] = (int)(P[0] * R / 1000); s->at[k] = 0;
                    s->st[k] = pow(2, (fx_rnd(f) > 0 ? P[3] : 0) / 12);
                    s->pos[k] = (fx_rnd(f) * .5 + .5) * P[2] * R + s->len[k] * (s->st[k] > 1 ? s->st[k] - 1 : 0) + 8; s->pan[k] = fx_rnd(f) * .5 + .5;
                    break;
                }
        }
        double o[2] = {0, 0};
        for (int k = 0; k < GRN; k++)
            if (s->len[k]) {
                double w = sin(PI * s->at[k] / s->len[k]), t = s->pos[k] - s->at[k] * (s->st[k] - 1), y = (line_get(&s->l[0], t) + line_get(&s->l[1], t)) * .5 * w * w;
                o[0] += y * (1 - s->pan[k]); o[1] += y * s->pan[k];
                if (++s->at[k] >= s->len[k]) s->len[k] = 0;
            }
        b[i * 2] += o[0] * P[4]; b[i * 2 + 1] += o[1] * P[4];
    }
}

/* ---- compressor for engineers: 0 threshold dB 1 ratio 2 knee dB 3 attack ms 4 release ms 5 make-up dB 6 mix 7 look ahead ms
   8 detector (0 peaks, 1 RMS) 9 RMS ms 10 side chain from Hz (0: all) 11 left and right together 12 most it takes away dB (0: no limit)
   After Giannoulis, Massberg and Reiss, "Digital dynamic range compressor design" (2012): the curve on the level in dB, then their
   smooth decoupled peak detector on what it takes away. So attack and release are what they say: 63 % of the way in that many ms. */
typedef struct { Line d[2]; Biquad hp; double z[2][2], ms[2], y1[2], yl[2]; } SPComp;
static void pcomp_set(Fx *f) {
    ST(SPComp);
    if (!s->d[0].n) { line_init(f, &s->d[0], .025); line_init(f, &s->d[1], .025); }
    s->hp = bq2(4, P[10] > 5 ? P[10] : 5, 0, .70710678, f->rate);
    f->lat = (int)lround(clampd(P[7], 0, 20) * f->rate / 1000);
}
static void pcomp_run(Fx *f, double *b, int n) {
    ST(SPComp);
    double aa = P[3] > 0 ? exp(-1000.0 / (P[3] * f->rate)) : 0, ar = P[4] > 0 ? exp(-1000.0 / (P[4] * f->rate)) : 0;
    double kr = P[9] > 0 ? 1 - exp(-1000.0 / (P[9] * f->rate)) : 1, mk = dbl(P[5]), mix = clampd(P[6], 0, 1), link = clampd(P[11], 0, 1);
    double ratio = P[1] < 1 ? 1 : P[1], knee = P[2] < 0 ? 0 : P[2], most = P[12];
    int look = f->lat, hp = P[10] > 5, rms = P[8] > .5;
    EACH {
        double x[2] = {b[i * 2], b[i * 2 + 1]}, lv[2], g[2], red = 0;
        for (int c = 0; c < 2; c++) {
            double v = hp ? bq(&s->hp, s->z[c], x[c]) : x[c];
            if (rms) { s->ms[c] += kr * (v * v - s->ms[c]); lv[c] = s->ms[c]; }
            else lv[c] = v * v;
        }
        double top = fmax(lv[0], lv[1]);
        for (int c = 0; c < 2; c++) {
            double p = link * top + (1 - link) * lv[c], xd = p > 1e-30 ? 10 * log10(p) : -300, xl = -curve(xd, P[0], ratio, knee);
            s->y1[c] = fmax(xl, ar * s->y1[c] + (1 - ar) * xl);
            s->yl[c] = aa * s->yl[c] + (1 - aa) * s->y1[c];
            double t = most > 0 && s->yl[c] > most ? most : s->yl[c];
            if (t > red) red = t;
            g[c] = dbl(-t) * mk;
        }
        fx_gr(f, 0, -red);
        f->lvl = top > 1e-30 ? 10 * log10(top) : -300;
        if (look > 0) for (int c = 0; c < 2; c++) { line_put(&s->d[c], x[c]); x[c] = line_get(&s->d[c], look + 1); }
        b[i * 2] = x[0] * (1 - mix + mix * g[0]); b[i * 2 + 1] = x[1] * (1 - mix + mix * g[1]);
    }
}
/* ---- limiter for engineers: 0 drive dB 1 ceiling dB 2 release ms 3 look ahead ms 4 between the samples (0 no, 1 four, 2 eight,
   3 sixteen times as many) 5 left and right together. Nothing goes over the ceiling: the gain each sample needs is held as long as it
   looks ahead, and that is averaged over as long, so the gain is down in time for every peak and never jumps. Between the samples it
   looks at a version with more of them (Over); those peaks are late by OVM / 2 frames, and so is the sound. */
#define PLW 4097
typedef struct { Line d[2]; Over o; int W, D, hh[2], ht[2]; LONG64 hq[2][PLW], at; double hv[2][PLW], box[2][PLW], sum[2], g[2]; } SPLim;
static void plim_set(Fx *f) {
    ST(SPLim);
    if (s->W) return;
    s->W = (int)clampd(lround(P[3] * f->rate / 1000), 1, PLW - 2);
    int tp = (int)P[4];
    if (tp > 0) { over_init(&s->o, f->rate, tp >= 3 ? 5 : tp == 2 ? 4 : 3); s->D = OVM / 2; }
    else s->o.k = 0;
    line_init(f, &s->d[0], (double)(s->W + s->D + 16) / f->rate); line_init(f, &s->d[1], (double)(s->W + s->D + 16) / f->rate);
    s->g[0] = s->g[1] = 1;
    for (int c = 0; c < 2; c++) for (int i = 0; i < PLW; i++) s->box[c][i] = 1;
    s->sum[0] = s->sum[1] = s->W;
    f->lat = s->D + s->W - 1;
}
static void plim_run(Fx *f, double *b, int n) {
    ST(SPLim);
    double dr = dbl(P[0]), ce = dbl(P[1]), kr = tc(P[2], f->rate), link = clampd(P[5], 0, 1);
    int W = s->W, H = W + 1;
    EACH {
        double x[2] = {b[i * 2] * dr, b[i * 2 + 1] * dr}, need[2], top = 0;
        for (int c = 0; c < 2; c++) {
            line_put(&s->d[c], x[c]);
            double pk = fabs(s->D ? line_get(&s->d[c], s->D + 1) : x[c]);
            if (s->o.k > 1) { double u[OVK]; over_up(&s->o, c, x[c], u); for (int k = 0; k < s->o.k; k++) if (fabs(u[k]) > pk) pk = fabs(u[k]); }
            need[c] = pk > ce ? ce / pk : 1;
            if (pk > top) top = pk;
        }
        double both = fmin(need[0], need[1]), g[2];
        for (int c = 0; c < 2; c++) {
            double v = link * both + (1 - link) * need[c];
            /* the least over the last H, kept in a queue that only ever holds what can still be the least */
            LONG64 *q = s->hq[c];
            while (s->ht[c] != s->hh[c]) { int lt = s->ht[c] ? s->ht[c] - 1 : PLW - 1; if (s->hv[c][lt] >= v) s->ht[c] = lt; else break; }
            s->hv[c][s->ht[c]] = v; q[s->ht[c]] = s->at; s->ht[c] = s->ht[c] + 1 == PLW ? 0 : s->ht[c] + 1;
            while (s->at - q[s->hh[c]] >= H) s->hh[c] = s->hh[c] + 1 == PLW ? 0 : s->hh[c] + 1;
            double h = s->hv[c][s->hh[c]];
            /* ...averaged over the last W */
            int bi = (int)(s->at % W);
            s->sum[c] += h - s->box[c][bi];
            s->box[c][bi] = h;
            if (bi == W - 1) { double t = 0; for (int k = 0; k < W; k++) t += s->box[c][k]; s->sum[c] = t; }
            double a = s->sum[c] / W;
            if (a > 1) a = 1;
            s->g[c] = a < s->g[c] ? a : s->g[c] + (a - s->g[c]) * kr;
            if (s->g[c] > 1 - 1e-9) s->g[c] = 1;
            g[c] = s->g[c];
        }
        s->at++;
        fx_gr(f, 0, todb(fmin(g[0], g[1])));
        f->lvl = todb(top);
        for (int c = 0; c < 2; c++) {
            double y = line_get(&s->d[c], s->D + W) * g[c];
            b[i * 2 + c] = clampd(y, -ce, ce);
        }
    }
}
/* ---- equalizer in linear phase: 0 length (0 short, 1 middle, 2 long) 1 gain dB, then for up to ten bands: kind (as the equalizer's),
   Hz, dB, Q, sections (low and high cuts: 1 to 4, for 12 to 48 dB an octave, Butterworth when more than one). The same curve as the
   equalizer's, but every frequency is equally late: a filter made from the curve, symmetric about its middle, run by the convolver.
   It's made once; a change makes a new one, which takes over side by side. */
#define LPB 10
typedef struct { SConv c; int made; } SLpeq;
static int lpeq_biquads(const double *p, int rate, Biquad *out) {   /* the equalizer's sections for these bands */
    int n = 0;
    for (int i = 0; i < LPB; i++) {
        const double *q = p + 2 + i * 5;
        int kind = (int)q[0];
        if (q[0] < 0 || q[3] <= 0) continue;
        int sec = (kind == 3 || kind == 4) ? (int)clampd(q[4], 1, 4) : 1;
        for (int k = 1; k <= sec; k++) {
            double Q = sec == 1 ? q[3] : 1 / (2 * cos((2 * k - 1) * PI / (4 * sec)));
            out[n++] = bq2(kind, q[1], q[2], Q, rate);
        }
    }
    return n;
}
static double bq_mag(const Biquad *b, double w) {
    double c1 = cos(w), s1 = sin(w), c2 = cos(2 * w), s2 = sin(2 * w);
    double nr = b->b0 + b->b1 * c1 + b->b2 * c2, ni = -(b->b1 * s1 + b->b2 * s2), dr = 1 + b->a1 * c1 + b->a2 * c2, di = -(b->a1 * s1 + b->a2 * s2);
    return sqrt((nr * nr + ni * ni) / (dr * dr + di * di));
}
static void lpeq_set(Fx *f) {
    ST(SLpeq);
    if (s->made) return;
    s->made = 1;
    int R = f->rate, scale = R > 150000 ? 4 : R > 75000 ? 2 : 1;
    int N = (P[0] >= 1.5 ? 65536 : P[0] >= .5 ? 16384 : 4096) * scale, G = 4 * N;
    Biquad bs[LPB * 4];
    int nb = lpeq_biquads(P, R, bs);
    double g0 = dbl(P[1]);
    Fft t;
    t.n = G;
    t.co = malloc(sizeof(double) * G / 2); t.si = malloc(sizeof(double) * G / 2); t.rev = malloc(sizeof(int) * G);
    double *re = malloc(sizeof(double) * G), *im = malloc(sizeof(double) * G), *ir = malloc(sizeof(double) * 2 * N);
    if (t.co && t.si && t.rev && re && im && ir) {
        for (int i = 0; i < G / 2; i++) { t.co[i] = cos(2 * PI * i / G); t.si[i] = sin(2 * PI * i / G); }
        for (int i = 0, j = 0; i < G; i++) { t.rev[i] = j; int bit = G >> 1; for (; bit && j & bit; bit >>= 1) j ^= bit; j ^= bit; }
        for (int k = 0; k <= G / 2; k++) {
            double w = 2 * PI * k / G, m = g0;
            for (int q = 0; q < nb; q++) m *= bq_mag(&bs[q], w);
            re[k] = m; im[k] = 0;
            if (k && k < G / 2) { re[G - k] = m; im[G - k] = 0; }
        }
        fft_run(&t, re, im, 1);
        /* the curve as a filter with no delay, then made late by half its length and windowed (Kaiser, 10) */
        double beta = 10, i0 = kaiser_i0(beta), c = N / 2.0;
        for (int j = 0; j < N; j++) {
            int k = j - N / 2;
            double r = (j - c) / c, w = j == 0 ? 0 : kaiser_i0(beta * sqrt(fmax(0, 1 - r * r))) / i0, v = re[(k + G) % G] / G * w;
            ir[j * 2] = ir[j * 2 + 1] = v;
        }
        conv_make(f, &s->c, ir, N);
        f->lat = s->c.n + N / 2;
    } else f->broken = 1;
    free(t.co); free(t.si); free(t.rev); free(re); free(im); free(ir);
}
static void lpeq_run(Fx *f, double *b, int n) { ST(SLpeq); conv_go(f, &s->c, b, n, 1, 0, 0); }

/* ================================================================== the list */
/* `whole`: settings that don't glide; `rebuild`: settings whose change makes a new one, which takes over side by side */
typedef struct { size_t size; void (*set)(Fx *); void (*run)(Fx *, double *, int); unsigned long long whole, rebuild; } FxType;
#define B_(i) (1ull << (i))
#define ALL_(a, b) (((1ull << ((b) + 1)) - 1) & ~((1ull << (a)) - 1))
static const FxType FXT[FX_TYPES] = {
    [FX_EQ] = {sizeof(SEq), eq_set, eqx_run, B_(0) | B_(2) | B_(6) | B_(10) | B_(14) | B_(18) | B_(22) | B_(26) | B_(30) | B_(34) | B_(38) | B_(42) | B_(46) | B_(50)},
    [FX_DYN] = {sizeof(SDyn), dyn_set, dyn_run, B_(2)}, [FX_SUB] = {sizeof(SSub), sub_set, sub_run, 0}, [FX_PBASS] = {sizeof(SPb), pb_set, pb_run, 0},
    [FX_EXC] = {sizeof(SExc), exc_set, exc_run, B_(4), B_(4)}, [FX_SHAPE] = {sizeof(SShape), shape_set, shape_run, B_(0) | B_(7), B_(7)}, [FX_CRUSH] = {sizeof(SCrush), NULL, crush_run, 0},
    [FX_COMP] = {sizeof(SComp), comp_set, comp_run, B_(8)}, [FX_MB] = {sizeof(SMb), mb_set, mb_run, 0}, [FX_GATE] = {sizeof(SGate), NULL, gate_run, 0},
    [FX_LIMIT] = {sizeof(SLim), lim_set, lim_run, 0}, [FX_TRANS] = {sizeof(STr), NULL, tr_run, 0}, [FX_AGC] = {sizeof(SAgc), NULL, agc_run, 0},
    [FX_WIDE] = {sizeof(SWide), NULL, wide_run, 0}, [FX_HAAS] = {sizeof(SHaas), haas_set, haas_run, B_(4)}, [FX_PSEUDO] = {sizeof(SPs), ps_set, ps_run, 0},
    [FX_SPK] = {sizeof(SSpk), spk_set, spk_run, 0}, [FX_ORBIT] = {sizeof(SOrb), orb_set, orb_run, B_(2)}, [FX_CENTER] = {sizeof(SCen), cen_set, cen_run, 0},
    [FX_XTC] = {sizeof(SXtc), xtc_set, xtc_run, 0}, [FX_VERB] = {sizeof(SVerb), verb_set, verb_run, 0}, [FX_SPRING] = {sizeof(SSpr), spr_set, spr_run, 0},
    [FX_REVERSE] = {sizeof(SRev), rev_set, rev_run, B_(0)}, [FX_DELAY] = {sizeof(SDel), del_set, del_run, 0}, [FX_TAPS] = {sizeof(STap), tap_set, tap_run, B_(0)},
    [FX_CHORUS] = {sizeof(SCho), cho_set, cho_run, B_(0)}, [FX_PHASER] = {sizeof(SPha), NULL, pha_run, B_(0)}, [FX_TREM] = {sizeof(STrm), NULL, trm_run, B_(2)},
    [FX_ROTARY] = {sizeof(SRot), rot_set, rot_run, 0}, [FX_SHIFT] = {sizeof(SShi), NULL, shi_run, B_(1)}, [FX_FILTER] = {sizeof(SFil), NULL, fil_run, B_(0) | B_(9)},
    [FX_RESON] = {sizeof(SRes), res_set, res_run, B_(1)}, [FX_NOISE] = {sizeof(SNoi), NULL, noi_run, B_(0)}, [FX_WOW] = {sizeof(SWow), wow_set, wow_run, 0},
    [FX_CLICK] = {sizeof(SClk), clk_set, clk_run, 0}, [FX_HUM] = {sizeof(SHum), hum_set, hum_run, B_(1)}, [FX_DENOISE] = {sizeof(SDen), den_set, den_run, 0},
    [FX_PITCH] = {sizeof(SPit), pit_set, pit_run, 0}, [FX_SPECTRAL] = {sizeof(SSpc), spc_set, spc_run, B_(0)}, [FX_CONV] = {sizeof(SConv), conv_set, conv_run, 0},
    [FX_ALIGN] = {sizeof(SAli), ali_set, ali_run, B_(4) | B_(5) | B_(6)}, [FX_HARM] = {sizeof(SHar), har_set, har_run, B_(6), B_(6)}, [FX_STUTTER] = {sizeof(SStu), stu_set, stu_run, B_(0) | B_(1)},
    [FX_CLOUD] = {sizeof(SClo), clo_set, clo_run, 0},
    [FX_PCOMP] = {sizeof(SPComp), pcomp_set, pcomp_run, B_(7) | B_(8), B_(7) | B_(8)},
    [FX_PLIMIT] = {sizeof(SPLim), plim_set, plim_run, B_(3) | B_(4), B_(3) | B_(4)},
    [FX_LPEQ] = {sizeof(SLpeq), lpeq_set, lpeq_run, ALL_(0, 51), ALL_(0, 51)},
};

static void fx_free(Fx *f) {
    if (!f) return;
    fx_free(f->was);
    for (int i = 0; i < f->nmem; i++) free(f->mem[i]);
    free(f->ir);
    free(f);
}

static void fx_take(double *to, const double *p) {   /* whatever may have been given */
    for (int i = 0; i < FXP; i++) to[i] = p[i] >= -1e6 && p[i] <= 1e6 ? p[i] : 0;
}

static Fx *fx_new(int id, int type, const double *p, int rate, const Fx *like) {
    if (type < 0 || type >= FX_TYPES || rate < 2000) return NULL;
    Fx *f = calloc(1, sizeof *f);
    if (!f) return NULL;
    f->id = id; f->type = type; f->rate = rate;
    f->rng = 2463534242u + (unsigned)id * 7919u;
    f->quiet = 1;
    fx_take(f->to, p);
    fx_take(f->p, p);
    if (like && like->ir) {
        f->ir = malloc(sizeof(double) * 2 * like->ir_n);
        if (f->ir) { memcpy(f->ir, like->ir, sizeof(double) * 2 * like->ir_n); f->ir_n = like->ir_n; f->ir_rate = like->ir_rate; }
    }
    f->st = fx_mem(f, FXT[type].size);
    if (f->st && FXT[type].set) FXT[type].set(f);
    double late = (double)(f->lat + 64) / rate + .03;     /* room for a look ahead that glides */
    line_init(f, &f->dl[0], late); line_init(f, &f->dl[1], late);
    return f;
}

typedef struct Rack {
    Fx *f[FXMAX];
    int n;
    Fx *dead[FXMAX * 2];       /* faded out; freed by the thread that sets things */
    int ndead;
    int match;
    double in_ms, out_ms, gain, load;
    int lat;
} Rack;

static void rack_tidy(Rack *r) { for (int i = 0; i < r->ndead; i++) fx_free(r->dead[i]); r->ndead = 0; }

/* Called with the lock held, by the thread that sets things. */
static Fx *rack_find(Rack *r, int id, int type) { for (int i = 0; i < r->n; i++) if (r->f[i]->id == id && r->f[i]->type == type && !r->f[i]->broken) return r->f[i]; return NULL; }

/* What each of the wanted ones needs: 0 it's there in its order and goes on; 1 a new one (it's new, or in another place now); 2 a new
   one that takes over from the one there side by side, as a setting changed that can't glide (where it works, oversampling...). */
static void rack_need(Rack *r, int n, const int *ids, const int *types, const double *ps, int *need) {
    for (int i = 0, last = -1; i < n; i++) {
        Fx *f = rack_find(r, ids[i], types[i]);
        int at = -1;
        for (int k = 0; f && k < r->n; k++) if (r->f[k] == f) at = k;
        need[i] = at < 0 || at < last;
        if (need[i]) continue;
        last = at;
        unsigned long long rb = FXT[f->type].rebuild | B_(FX_WHERE);
        for (int j = 0; j < FXP; j++) {
            double v = ps[i * FXP + j];
            if (!(v >= -1e6 && v <= 1e6)) v = 0;
            if (rb >> j & 1 && v != f->to[j]) need[i] = 2;
        }
    }
}

/* `made`: the new ones, NULL where one is there and goes on; `need` as rack_need said. */
static void rack_place(Rack *r, int n, const int *ids, const int *types, const double *ps, Fx **made, const int *need) {
    Fx *now[FXMAX];
    int k = 0;
    for (int i = 0; i < n && k < FXMAX / 2; i++) {
        Fx *f = rack_find(r, ids[i], types[i]);
        if (f && made[i] && need[i] == 2) {      /* taken over: both hear the same and the new one is crossfaded in */
            Fx *g = made[i];
            made[i] = NULL;
            if (f->was && f->was->was && r->ndead < FXMAX * 2) { r->dead[r->ndead++] = f->was->was; f->was->was = NULL; }
            g->was = f; g->xf = 0; g->on = f->on; g->on_to = 1;
            f->id = -1;
            now[k++] = g;
            continue;
        }
        if (f && made[i]) { f->id = -1; f->on_to = 0; f = NULL; }   /* it's in another place now: a new one fades in there */
        if (f) {
            fx_take(f->to, ps + i * FXP);
            f->moving = 1; f->on_to = 1;
        } else if (made[i]) { f = made[i]; made[i] = NULL; f->on = 0; f->on_to = 1; }
        if (f) now[k++] = f;
    }
    for (int i = 0; i < r->n; i++) {   /* what isn't wanted any more fades out where it was */
        int stays = 0;
        for (int j = 0; j < k; j++) if (now[j] == r->f[i] || now[j]->was == r->f[i]) stays = 1;
        if (stays) continue;
        r->f[i]->on_to = 0;
        if (k < FXMAX) {
            int at = i < k ? i : k;
            memmove(now + at + 1, now + at, sizeof(Fx *) * (k - at));
            now[at] = r->f[i];
            k++;
        } else if (r->ndead < FXMAX * 2) r->dead[r->ndead++] = r->f[i];
    }
    memcpy(r->f, now, sizeof(Fx *) * k);
    r->n = k;
}

static int rack_on(const Rack *r) { return r->n > 0 || fabs(r->gain - 1) > 1e-4; }

static void fx_glide(Fx *f) {
    const FxType *t = &FXT[f->type];
    if (!f->moving) return;
    int more = 0;
    for (int i = 0; i < FXP; i++) {
        double d = f->to[i] - f->p[i];
        if (d == 0) continue;
        if ((t->whole | B_(FX_WHERE)) >> i & 1 || fabs(d) < 1e-5 * (1 + fabs(f->to[i]))) f->p[i] = f->to[i];
        else { f->p[i] += d * .14; more = 1; }
    }
    f->moving = more;
    if (t->set) t->set(f);
}

/* One on a piece of sound `b`, which came in as `dry`: where it's told to work, and only what it changes if asked. What it doesn't
   work on is made as late as what it does, so nothing is out of step. */
static void fx_one(Fx *f, double *b, int m, const double *dry) {
    double dd[FXN * 2], w[FXN * 2];
    fx_glide(f);
    if (f->taken != f->seen) { f->seen = f->taken; f->gr[0] = f->gr[1] = f->gr[2] = f->gr[3] = 0; f->pk_in = f->pk_out = 0; }
    int lat = f->lat, where = (int)f->p[FX_WHERE];
    const double *late = dry;
    if (f->dl[0].n) {
        for (int i = 0; i < m; i++) for (int c = 0; c < 2; c++) { line_put(&f->dl[c], dry[i * 2 + c]); dd[i * 2 + c] = lat > 0 ? line_get(&f->dl[c], lat + 1) : dry[i * 2 + c]; }
        late = dd;
    }
    for (int i = 0; i < m * 2; i++) if (fabs(dry[i]) > f->pk_in) f->pk_in = fabs(dry[i]);
    if (where <= 0 || where > 5) FXT[f->type].run(f, b, m);
    else {
        for (int i = 0; i < m; i++) {
            double L = b[i * 2], R = b[i * 2 + 1], M = (L + R) * .5, S = (L - R) * .5;
            w[i * 2] = where == 1 || where == 5 ? M : where == 2 ? S : where == 3 ? L : R;
            w[i * 2 + 1] = where == 1 ? M : where == 2 || where == 5 ? S : where == 3 ? L : R;
        }
        FXT[f->type].run(f, w, m);
        for (int i = 0; i < m; i++) {
            double dL = late[i * 2], dR = late[i * 2 + 1], dM = (dL + dR) * .5, dS = (dL - dR) * .5, y = (w[i * 2] + w[i * 2 + 1]) * .5;
            switch (where) {
            case 1: b[i * 2] = y + dS; b[i * 2 + 1] = y - dS; break;
            case 2: b[i * 2] = dM + y; b[i * 2 + 1] = dM - y; break;
            case 3: b[i * 2] = y; b[i * 2 + 1] = dR; break;
            case 4: b[i * 2] = dL; b[i * 2 + 1] = y; break;
            default: b[i * 2] = w[i * 2] + w[i * 2 + 1]; b[i * 2 + 1] = w[i * 2] - w[i * 2 + 1];
            }
        }
    }
    double d = f->p[FX_DELTA];
    if (d > 0) for (int i = 0; i < m * 2; i++) b[i] -= d * late[i];
    for (int i = 0; i < m * 2; i++) if (fabs(b[i]) > f->pk_out) f->pk_out = fabs(b[i]);
}

/* ...with the one it takes over from beside it, if there is one (and that one's, as it may still have one) */
static void fx_tree(Rack *r, Fx *f, double *b, int m, const double *dry) {
    if (f->broken) { memcpy(b, dry, sizeof(double) * 2 * m); return; }
    fx_one(f, b, m, dry);
    double sum = 0;
    for (int i = 0; i < m * 2; i++) sum += b[i];
    if (!(fabs(sum) < 1e6)) {   /* not a number, or far too much: it's left out from now on */
        f->broken = 1;
        memcpy(b, dry, sizeof(double) * 2 * m);
    }
    if (f->was) {
        double o[FXN * 2], step = 1.0 / (f->rate * .045);
        memcpy(o, dry, sizeof(double) * 2 * m);
        fx_tree(r, f->was, o, m, dry);
        for (int i = 0; i < m; i++) {
            f->xf = f->xf + step > 1 ? 1 : f->xf + step;
            double g = f->xf * f->xf * (3 - 2 * f->xf);
            b[i * 2] = o[i * 2] + (b[i * 2] - o[i * 2]) * g;
            b[i * 2 + 1] = o[i * 2 + 1] + (b[i * 2 + 1] - o[i * 2 + 1]) * g;
        }
        if (f->xf >= 1 && r->ndead < FXMAX * 2) { r->dead[r->ndead++] = f->was; f->was = NULL; }
    }
}

static void rack_run(Rack *r, double *buf, int n, int rate, int playing) {
    double dry[FXN * 2], step = 1.0 / (rate * .045);
    for (int at = 0; at < n; at += FXN) {
        int m = n - at < FXN ? n - at : FXN;
        double *b = buf + at * 2, in = 0, out = 0;
        if (r->match) for (int i = 0; i < m * 2; i++) in += b[i] * b[i];
        int lat = 0;
        for (int k = 0; k < r->n; k++) {
            Fx *f = r->f[k];
            f->quiet += ((playing ? 1 : 0) - f->quiet) * .03;
            if (f->on <= 0 && f->on_to <= 0) {
                if (r->ndead < FXMAX * 2) { r->dead[r->ndead++] = f; memmove(r->f + k, r->f + k + 1, sizeof(Fx *) * (r->n - k - 1)); r->n--; k--; }
                continue;
            }
            if (f->broken) { f->on = f->on_to; continue; }
            memcpy(dry, b, sizeof(double) * 2 * m);
            fx_tree(r, f, b, m, dry);
            if (f->broken) continue;
            if (f->on != 1 || f->on_to != 1)
                for (int i = 0; i < m; i++) {
                    f->on += f->on_to > f->on ? step : -step;
                    f->on = f->on < 0 ? 0 : f->on > 1 ? 1 : f->on;
                    if (f->on_to == 1 && f->on > 1 - step) f->on = 1;
                    double g = f->on * f->on * (3 - 2 * f->on);
                    b[i * 2] = dry[i * 2] + (b[i * 2] - dry[i * 2]) * g;
                    b[i * 2 + 1] = dry[i * 2 + 1] + (b[i * 2 + 1] - dry[i * 2 + 1]) * g;
                }
            lat += f->lat;
        }
        r->lat = lat;
        double want = 1;
        if (r->match && r->n) {
            for (int i = 0; i < m * 2; i++) out += b[i] * b[i];
            double kk = 1 - exp(-(double)m / (rate * 1.6));
            r->in_ms += kk * (in / (m * 2) - r->in_ms); r->out_ms += kk * (out / (m * 2) - r->out_ms);
            if (r->in_ms > 1e-8 && r->out_ms > 1e-10) want = clampd(sqrt(r->in_ms / r->out_ms), .2, 4);
            else want = r->gain;
        }
        double g0 = r->gain, g1 = g0 + (want - g0) * (1 - exp(-(double)m / (rate * .25)));
        if (fabs(want - g1) < 1e-5) g1 = want;
        if (g0 != 1 || g1 != 1)
            for (int i = 0; i < m; i++) { double g = g0 + (g1 - g0) * i / m; b[i * 2] *= g; b[i * 2 + 1] *= g; }
        r->gain = g1;
    }
}
#undef P
#undef ST
#undef EACH
#undef B_
#undef ALL_
