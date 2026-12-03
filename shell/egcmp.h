/* Comparing, for egaudio.c: up to four versions in memory, decoded at the output's rate. The chosen one is heard; at the same place
   the others go along with it, so a switch is a crossfade of a few milliseconds that begins with the next buffer. Loops and seeks are
   exact to the sample, as nothing has to be decoded again. Included twice: first for the data (CMP_DATA), then for the code. */

#ifdef CMP_DATA
#define CMP_SLOTS 4
typedef struct Cmp {
    volatile LONG active;
    int rate;
    float *buf[CMP_SLOTS];                    /* left and right by turns */
    LONG64 len[CMP_SLOTS], off[CMP_SLOTS];    /* frames; where in it a moment of the shared place is */
    double gain[CMP_SLOTS];
    LONG64 at, own[CMP_SLOTS];                /* the shared place, and each one's own */
    int sel, owns;                            /* which is heard; 1: each keeps its own place */
    int f_slot, f_left, f_len, f_kind;        /* the voice that goes: which, how far, power (0) or the same sound (1) */
    LONG64 f_pos;
    int loop_on;
    LONG64 loop_a, loop_b;
    LONG64 rendered, asked_at, switched_at;   /* frames so far; when the last switch was asked for, and when it began */
    int pending, ended;
    UINT32 real;                              /* frames of the last buffer that were music */
} Cmp;
typedef struct CmpState {
    int active, sel, playing, ended, rate, owns, loop_on;
    double pos;                               /* seconds, the chosen one's place, as heard */
    LONG64 frame, asked_at, switched_at, len[CMP_SLOTS], loop_a, loop_b;
} CmpState;
#else

#define CMP_FADE(rate) ((int)((rate) * 0.008))      /* 8 ms */

static LONG64 cmp_place(Cmp *c, int s) { return c->owns ? c->own[s] : c->at; }

static void cmp_frame(Cmp *c, int s, LONG64 p, double *l, double *r) {
    LONG64 i = p + c->off[s];
    if (s < 0 || s >= CMP_SLOTS || !c->buf[s] || i < 0 || i >= c->len[s]) { *l = *r = 0; return; }
    *l = c->buf[s][i * 2] * c->gain[s];
    *r = c->buf[s][i * 2 + 1] * c->gain[s];
}

static LONG64 cmp_end(Cmp *c, int s) { return c->buf[s] ? c->len[s] - c->off[s] : 0; }

/* the voice that's heard now starts to go; kind 1 when the two are the same music (a switch), 0 when they aren't (a seek, a loop) */
static void cmp_fade(Cmp *c, int rate, int kind) {
    c->f_slot = c->sel;
    c->f_pos = cmp_place(c, c->sel);
    c->f_len = c->f_left = CMP_FADE(rate) > 1 ? CMP_FADE(rate) : 1;
    c->f_kind = kind;
}

static void cmp_mix(Engine *e, double *out, UINT32 n) {
    Cmp *c = &e->cmp;
    memset(out, 0, (size_t)n * 16);
    c->real = 0;
    int pausing = e->want_pause, fade = e->out_rate / 100;
    if (c->pending) { c->switched_at = c->rendered; c->pending = 0; }
    for (UINT32 i = 0; i < n; i++) {
        if (pausing && e->pause_gain <= 0) { InterlockedExchange(&e->paused, 1); break; }
        if (!pausing) InterlockedExchange(&e->paused, 0);
        if (c->ended) break;
        double pg = e->pause_gain;
        if (pausing) pg -= 1.0 / fade; else if (pg < 1) pg += 1.0 / fade;
        e->pause_gain = pg < 0 ? 0 : pg > 1 ? 1 : pg;
        int s = c->sel;
        LONG64 p = cmp_place(c, s);
        if (c->loop_on && c->loop_b > c->loop_a && p >= c->loop_b) {      /* round again, without a click */
            cmp_fade(c, e->out_rate, 0);
            p = c->loop_a;
            if (c->owns) c->own[s] = p; else c->at = p;
        }
        double l, r, fl, fr;
        cmp_frame(c, s, p, &l, &r);
        if (c->f_left > 0) {
            double k = (double)(c->f_len - c->f_left + 1) / (c->f_len + 1), a, b;
            if (c->f_kind) { a = k; b = 1 - k; } else { a = sin(k * PI / 2); b = cos(k * PI / 2); }
            cmp_frame(c, c->f_slot, c->f_pos, &fl, &fr);
            l = l * a + fl * b;
            r = r * a + fr * b;
            c->f_pos++;
            c->f_left--;
        }
        out[i * 2] = l * e->pause_gain;
        out[i * 2 + 1] = r * e->pause_gain;
        if (c->owns) c->own[s]++; else c->at++;
        c->real = i + 1;
        if (!c->loop_on) {
            LONG64 end = 0;
            for (int k = 0; k < CMP_SLOTS; k++) if (cmp_end(c, k) > end) end = cmp_end(c, k);
            if (cmp_place(c, s) >= (c->owns ? cmp_end(c, s) : end)) c->ended = 1;
        }
    }
    c->rendered += n;
    e->neutral = 0;
}

/* ---- from outside */
API int eg_cmp_rate(Engine *e, int rate) {
    if (e->kind == OUT_SHARED) { int r = wanted_rate(e); return r ? r : rate; }
    if (OWN_DEVICE(e->kind)) { int r = device_rate(e, rate); return r ? r : rate; }
    return rate;
}

API void eg_cmp_begin(Engine *e, int rate) {
    AcquireSRWLockExclusive(&e->lock);
    Cmp *c = &e->cmp;
    for (int s = 0; s < CMP_SLOTS; s++) { free(c->buf[s]); c->buf[s] = NULL; c->len[s] = c->off[s] = c->own[s] = 0; c->gain[s] = 1; }
    c->rate = rate;
    c->at = 0; c->sel = 0; c->owns = 0; c->f_left = 0; c->loop_on = 0; c->ended = 0; c->pending = 0;
    c->rendered = c->asked_at = c->switched_at = 0;
    e->want_pause = 1;
    e->pause_gain = 0;
    InterlockedExchange(&c->active, 1);
    ReleaseSRWLockExclusive(&e->lock);
    SetEvent(e->wakeup);
}

API void eg_cmp_end(Engine *e) {
    float *dead[CMP_SLOTS];
    AcquireSRWLockExclusive(&e->lock);
    Cmp *c = &e->cmp;
    InterlockedExchange(&c->active, 0);
    for (int s = 0; s < CMP_SLOTS; s++) { dead[s] = c->buf[s]; c->buf[s] = NULL; c->len[s] = 0; }
    e->pause_gain = 1;
    e->want_pause = 0;
    ReleaseSRWLockExclusive(&e->lock);
    for (int s = 0; s < CMP_SLOTS; s++) free(dead[s]);
    SetEvent(e->wakeup);
}

/* a version, copied: n frames at the rate eg_cmp_begin was given */
API int eg_cmp_load(Engine *e, int slot, const float *frames, LONG64 n, double gain) {
    if (slot < 0 || slot >= CMP_SLOTS || n < 0) return 0;
    float *b = n ? malloc(sizeof(float) * 2 * (size_t)n) : NULL;
    if (n && !b) return 0;
    if (n) memcpy(b, frames, sizeof(float) * 2 * (size_t)n);
    AcquireSRWLockExclusive(&e->lock);
    float *old = e->cmp.buf[slot];
    e->cmp.buf[slot] = b;
    e->cmp.len[slot] = n;
    e->cmp.gain[slot] = gain;
    e->cmp.own[slot] = e->cmp.at;
    e->cmp.ended = 0;
    ReleaseSRWLockExclusive(&e->lock);
    free(old);
    return 1;
}

API void eg_cmp_select(Engine *e, int slot) {
    if (slot < 0 || slot >= CMP_SLOTS) return;
    AcquireSRWLockExclusive(&e->lock);
    Cmp *c = &e->cmp;
    if (slot != c->sel) {
        cmp_fade(c, e->out_rate ? e->out_rate : c->rate, 1);
        c->sel = slot;
        c->asked_at = c->rendered;
        c->pending = 1;
        if (c->owns && c->own[slot] >= cmp_end(c, slot)) c->own[slot] = 0;
    }
    ReleaseSRWLockExclusive(&e->lock);
}

API void eg_cmp_seek(Engine *e, LONG64 frame) {
    AcquireSRWLockExclusive(&e->lock);
    Cmp *c = &e->cmp;
    if (frame < 0) frame = 0;
    cmp_fade(c, e->out_rate ? e->out_rate : c->rate, 0);
    if (c->owns) c->own[c->sel] = frame; else c->at = frame;
    c->ended = 0;
    ReleaseSRWLockExclusive(&e->lock);
}

/* what: 0 gain (value linear), 1 offset (frames), 2 each its own place (value 0/1), 3 loop (value 0/1, a, b), 4 play (value 0/1) */
API void eg_cmp_set(Engine *e, int what, int slot, double value, LONG64 a, LONG64 b) {
    AcquireSRWLockExclusive(&e->lock);
    Cmp *c = &e->cmp;
    int s = slot >= 0 && slot < CMP_SLOTS ? slot : 0;
    if (what == 0) c->gain[s] = value;
    else if (what == 1) c->off[s] = (LONG64)value;
    else if (what == 2) {
        int on = value != 0;
        if (on && !c->owns) for (int k = 0; k < CMP_SLOTS; k++) c->own[k] = c->at;
        if (!on && c->owns) c->at = c->own[c->sel];
        c->owns = on;
    } else if (what == 3) { c->loop_on = value != 0; c->loop_a = a; c->loop_b = b; }
    else if (what == 4) {
        if (value != 0 && c->ended) {          /* from the start again */
            if (c->owns) c->own[c->sel] = c->loop_on ? c->loop_a : 0; else c->at = c->loop_on ? c->loop_a : 0;
            c->ended = 0;
        }
        if (value != 0 && cmp_place(c, c->sel) == 0) e->pause_gain = 1;   /* from the very start: as it is, from the first sample */
        InterlockedExchange(&e->want_pause, value == 0);
    }
    ReleaseSRWLockExclusive(&e->lock);
    SetEvent(e->wakeup);
}

API void eg_cmp_state(Engine *e, CmpState *o) {
    memset(o, 0, sizeof *o);
    AcquireSRWLockShared(&e->lock);
    Cmp *c = &e->cmp;
    o->active = c->active; o->sel = c->sel; o->ended = c->ended; o->rate = c->rate; o->owns = c->owns; o->loop_on = c->loop_on;
    o->playing = c->active && !e->want_pause && !c->ended;
    LONG64 p = cmp_place(c, c->sel) - (e->opened ? e->latency + LOOK + e->rack.lat : 0);
    o->frame = p < 0 ? 0 : p;
    o->pos = c->rate ? (double)o->frame / c->rate : 0;
    o->asked_at = c->asked_at; o->switched_at = c->switched_at; o->loop_a = c->loop_a; o->loop_b = c->loop_b;
    for (int s = 0; s < CMP_SLOTS; s++) o->len[s] = c->buf[s] ? c->len[s] : 0;
    ReleaseSRWLockShared(&e->lock);
}

/* the waveform: for each of cols columns from frame a to b, the lowest and highest of left and right */
API int eg_cmp_peaks(Engine *e, int slot, LONG64 a, LONG64 b, int cols, float *out) {
    if (slot < 0 || slot >= CMP_SLOTS || cols < 1 || b <= a) return 0;
    AcquireSRWLockShared(&e->lock);
    Cmp *c = &e->cmp;
    const float *buf = c->buf[slot];
    LONG64 len = c->len[slot], off = c->off[slot];
    for (int k = 0; k < cols; k++) {
        LONG64 f0 = a + (b - a) * k / cols, f1 = a + (b - a) * (k + 1) / cols;
        if (f1 <= f0) f1 = f0 + 1;
        float lo0 = 0, hi0 = 0, lo1 = 0, hi1 = 0;
        int first = 1;
        for (LONG64 f = f0; f < f1; f++) {
            LONG64 i = f + off;
            if (!buf || i < 0 || i >= len) continue;
            float l = buf[i * 2], r = buf[i * 2 + 1];
            if (first) { lo0 = hi0 = l; lo1 = hi1 = r; first = 0; continue; }
            if (l < lo0) lo0 = l; if (l > hi0) hi0 = l;
            if (r < lo1) lo1 = r; if (r > hi1) hi1 = r;
        }
        out[k * 4] = lo0; out[k * 4 + 1] = hi0; out[k * 4 + 2] = lo1; out[k * 4 + 3] = hi1;
    }
    ReleaseSRWLockShared(&e->lock);
    return 1;
}

/* frames as they are, for the closest look */
API int eg_cmp_frames(Engine *e, int slot, LONG64 a, int n, float *out) {
    if (slot < 0 || slot >= CMP_SLOTS || n < 1) return 0;
    AcquireSRWLockShared(&e->lock);
    Cmp *c = &e->cmp;
    for (int k = 0; k < n; k++) {
        LONG64 i = a + k + c->off[slot];
        int in = c->buf[slot] && i >= 0 && i < c->len[slot];
        out[k * 2] = in ? c->buf[slot][i * 2] : 0;
        out[k * 2 + 1] = in ? c->buf[slot][i * 2 + 1] : 0;
    }
    ReleaseSRWLockShared(&e->lock);
    return 1;
}

/* how many frames later b's music is than a's (negative: earlier), within max frames: by cross-correlation of the first n frames */
API LONG64 eg_align(const float *a, LONG64 na, const float *b, LONG64 nb, LONG64 n, LONG64 max) {
    LONG64 use = n;
    if (use > na) use = na;
    if (use > nb) use = nb;
    if (use < 64) return 0;
    LONG64 size = 1;
    while (size < (use + max) * 2) size <<= 1;
    double *ar = calloc((size_t)size, sizeof(double)), *ai = calloc((size_t)size, sizeof(double));
    double *br = calloc((size_t)size, sizeof(double)), *bi = calloc((size_t)size, sizeof(double));
    LONG64 best = 0;
    if (ar && ai && br && bi) {
        for (LONG64 i = 0; i < use; i++) { ar[i] = a[i * 2] + a[i * 2 + 1]; }
        for (LONG64 i = 0; i < use + max && i < nb; i++) { br[i] = b[i * 2] + b[i * 2 + 1]; }
        fft(ar, ai, (int)size);
        fft(br, bi, (int)size);
        for (LONG64 k = 0; k < size; k++) {          /* conj(A) * B */
            double re = ar[k] * br[k] + ai[k] * bi[k], im = ar[k] * bi[k] - ai[k] * br[k];
            ar[k] = re; ai[k] = -im;                   /* conjugated: the forward transform then inverts */
        }
        fft(ar, ai, (int)size);
        double top = -1e300;
        for (LONG64 lag = -max; lag <= max; lag++) {
            LONG64 k = lag >= 0 ? lag : size + lag;
            double v = ar[k];
            if (v > top) { top = v; best = lag; }
        }
    }
    free(ar); free(ai); free(br); free(bi);
    return best;
}
#endif
