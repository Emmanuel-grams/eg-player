/* Remaster's look at a song: what's wrong with how it sounds, measured once and kept, so the Remaster enhancement mends only that.
   Included by egaudio.c after fft(). Fed stereo float frames (any rate from 32 to 192 kHz; Lyrelight gives 44.1 kHz), it keeps a
   few numbers per frame of 4096 samples (half overlapping), so a song of hours costs little. Only measures: what counts as wrong,
   and what's done about it, is decided in Python (egplayer/music/remaster.py), where every cut-off can be changed.

   Clicks: the second difference of each channel against its own level of the last 10 ms; an impulse stands far out, and is a click
   only if the 1.5 ms after it are quiet again (a drum's attack goes on) and back at the level before it (a square wave's edge
   isn't). Clipped samples don't count. Hum: Goertzel filters on whole
   seconds at 50 and 60 Hz and three overtones of each, against their neighbours 4 Hz off; hum is a peak there in most seconds.
   Hiss: the level, flatness and steadiness above 4 kHz in the quiet frames (25 dB and more below the loud ones); a song without
   quiet frames can't tell. Tone: octave bands over the loud frames, against the octaves from 1 to 4 kHz. Harsh "s": bursts of
   5-10 kHz louder than the body of a voice (300 Hz-3 kHz), far above their median of the 2 s around, for 90 ms or more. Rumble: below 16 Hz against
   40-200 Hz. Stereo: correlation, balance, a silent side, offset. Uneven: the loudness range of 3-second blocks, above 100 Hz. */

#define FX_N 4096
#define FX_HOP 2048
#define FX_BANDS 10                /* octaves around 31.5, 63, 125, 250, 500 Hz, 1, 2, 4, 8, 16 kHz */
#define FX_HUM 8                   /* 50, 100, 150, 200; 60, 120, 180, 240 Hz */
#define FX_PER 8                   /* numbers kept a frame */

typedef struct FixOut {
    double seconds;                /* of the song looked at */
    double loud_db, mid_db;        /* the level of the loud frames (90th percentile) and the median one, dB of full scale */
    double peak;                   /* the highest sample */
    double clicks;                 /* a minute */
    double hum_hz, hum_share;      /* 50, 60 or 0; in which share of the seconds with sound it was there */
    int hum_over;                  /* how many of its four tones stood out in most seconds */
    double hiss_db, hiss_flat, hiss_spread; /* above 4 kHz in the quiet frames: level (dB; -200: can't tell), flatness 0..1, spread (dB) */
    double quiet_share;            /* share of the frames that are quiet */
    double rumble_db;              /* below 16 Hz against 40-200 Hz */
    double dc_l, dc_r;             /* offset of each side */
    double bands[FX_BANDS];        /* dB against 1-4 kHz, loud frames */
    double sibilance;              /* bursts a minute */
    double corr, balance_db;       /* left with right: correlation -1..1; how much louder left is */
    int dead;                      /* 1: left is silent, 2: right is */
    double lra;                    /* loudness range, dB */
} FixOut;

typedef struct Fix {
    int rate;
    LONG64 n;                      /* frames fed */
    double *win, *re, *im, *pw;
    float *buf[2];                 /* the last FX_N frames of each side */
    int fill;
    float *fr;                     /* FX_PER numbers per frame: level, above 4 kHz, its flatness, 5-10 kHz, 300 Hz-3 kHz, above 100 Hz,
                                      below 27 Hz, 40-200 Hz */
    float *bandp;                  /* FX_BANDS powers per frame */
    int nf, capf;
    int b_lo[FX_BANDS], b_hi[FX_BANDS], hf_lo, hf_hi, s_lo, s_hi, v_lo, v_hi, k100, r_hi, m_lo, m_hi;
    /* clicks: per side the last two samples, the level, a candidate being watched */
    double x1[2], x2[2], env[2], e0[2], after[2], lp[2], pre[2], sum_after[2], tall[2];
    int watch[2];
    LONG64 last_click, clicks;
    /* hum: Goertzel states for each tone and its neighbours, over whole seconds */
    double gc[FX_HUM * 3], gs1[2][FX_HUM * 3], gs2[2][FX_HUM * 3];
    int gfill;
    double gen;                    /* energy of the second */
    int hum_secs, hum_with[2], hum_tone[FX_HUM];
    /* stereo */
    double sll, srr, slr, suml, sumr, peak;
} Fix;

static int fx_bin(double hz, int rate) {
    int b = (int)floor(hz * FX_N / rate + .5);
    return b < 1 ? 1 : b > FX_N / 2 ? FX_N / 2 : b;
}

API void *eg_fix_new(int rate) {
    if (rate < 32000 || rate > 192000) return NULL;
    Fix *f = calloc(1, sizeof *f);
    if (!f) return NULL;
    f->rate = rate;
    f->win = malloc(sizeof(double) * FX_N);
    f->re = malloc(sizeof(double) * FX_N);
    f->im = malloc(sizeof(double) * FX_N);
    f->pw = malloc(sizeof(double) * (FX_N / 2 + 1));
    f->buf[0] = calloc(FX_N, sizeof(float));
    f->buf[1] = calloc(FX_N, sizeof(float));
    if (!f->win || !f->re || !f->im || !f->pw || !f->buf[0] || !f->buf[1]) {
        free(f->win); free(f->re); free(f->im); free(f->pw); free(f->buf[0]); free(f->buf[1]); free(f);
        return NULL;
    }
    for (int i = 0; i < FX_N; i++) f->win[i] = 0.5 - 0.5 * cos(2 * PI * i / FX_N);
    for (int b = 0; b < FX_BANDS; b++) {
        double c = 31.25 * pow(2, b);
        f->b_lo[b] = fx_bin(c / sqrt(2), rate);
        f->b_hi[b] = fx_bin(c * sqrt(2), rate);
        if (f->b_hi[b] <= f->b_lo[b]) f->b_hi[b] = f->b_lo[b] + 1;
    }
    f->hf_lo = fx_bin(4000, rate); f->hf_hi = fx_bin(16000, rate);
    f->s_lo = fx_bin(5000, rate); f->s_hi = fx_bin(10000, rate);
    f->v_lo = fx_bin(300, rate); f->v_hi = fx_bin(3000, rate);
    f->k100 = fx_bin(100, rate);
    f->r_hi = fx_bin(16, rate) + 1; /* the lowest bin alone (about 11 Hz): any wider, and sub-bass of 30-40 Hz leaks in */
    f->m_lo = fx_bin(40, rate); f->m_hi = fx_bin(200, rate);
    static const double tones[FX_HUM] = {50, 100, 150, 200, 60, 120, 180, 240};
    for (int i = 0; i < FX_HUM; i++)
        for (int j = 0; j < 3; j++)
            f->gc[i * 3 + j] = 2 * cos(2 * PI * (tones[i] + (j - 1) * 4.0) / rate);
    return f;
}

API void eg_fix_free(void *h) {
    Fix *f = h;
    if (!f) return;
    free(f->win); free(f->re); free(f->im); free(f->pw); free(f->buf[0]); free(f->buf[1]); free(f->fr); free(f->bandp); free(f);
}

static void fx_frame(Fix *f) {
    if (f->nf == f->capf) {
        int cap = f->capf ? f->capf * 2 : 4096;
        float *a = realloc(f->fr, sizeof(float) * FX_PER * cap), *b = realloc(f->bandp, sizeof(float) * FX_BANDS * cap);
        if (a) f->fr = a;
        if (b) f->bandp = b;
        if (!a || !b) return;
        f->capf = cap;
    }
    /* the power of both sides, each by itself (a side turned round would cancel in their sum) */
    double w2 = 0;
    for (int i = 0; i < FX_N; i++) w2 += f->win[i] * f->win[i];
    for (int i = 0; i <= FX_N / 2; i++) f->pw[i] = 0;
    for (int c = 0; c < 2; c++) {
        double mean = 0;
        for (int i = 0; i < FX_N; i++) mean += f->buf[c][i];
        mean /= FX_N;
        for (int i = 0; i < FX_N; i++) {
            f->re[i] = (f->buf[c][i] - mean) * f->win[i];
            f->im[i] = 0;
        }
        fft(f->re, f->im, FX_N);
        for (int i = 0; i <= FX_N / 2; i++) f->pw[i] += f->re[i] * f->re[i] + f->im[i] * f->im[i];
    }
    const double k = 1.0 / (FX_N * w2);   /* bin powers to the mean square of what they hold, both sides' mean */
    double total = 0, hf = 0, hflog = 0, s = 0, v = 0, a100 = 0, lo = 0, mid = 0;
    int hfn = 0;
    float *bp = f->bandp + (size_t)f->nf * FX_BANDS;
    for (int b = 0; b < FX_BANDS; b++) bp[b] = 0;
    for (int i = 1; i <= FX_N / 2; i++) {
        double p = f->pw[i] * k;
        total += p;
        if (i >= f->hf_lo && i < f->hf_hi) { hf += p; hflog += log(p + 1e-30); hfn++; }
        if (i >= f->s_lo && i < f->s_hi) s += p;
        if (i >= f->v_lo && i < f->v_hi) v += p;
        if (i >= f->k100) a100 += p;
        if (i < f->r_hi) lo += p;
        if (i >= f->m_lo && i < f->m_hi) mid += p;
        for (int b = 0; b < FX_BANDS; b++)
            if (i >= f->b_lo[b] && i < f->b_hi[b]) bp[b] += (float)p;
    }
    float *o = f->fr + (size_t)f->nf * FX_PER;
    o[0] = (float)(10 * log10(total + 1e-30));
    o[1] = (float)(10 * log10(hf + 1e-30));
    o[2] = hfn && hf > 0 ? (float)(exp(hflog / hfn) / (hf / hfn)) : 0.f;
    o[3] = (float)s; o[4] = (float)v; o[5] = (float)a100; o[6] = (float)lo; o[7] = (float)mid;
    f->nf++;
}

static void fx_second(Fix *f) {
    if (f->gen / f->rate > 1e-8) {   /* above -80 dB */
        f->hum_secs++;
        for (int base = 0; base < 2; base++) {
            int standing = 0;
            double first = 0;
            for (int t = 0; t < 4; t++) {
                int i = base * 4 + t;
                double p[3];
                for (int j = 0; j < 3; j++) {
                    int g = i * 3 + j;
                    p[j] = 0;
                    for (int c = 0; c < 2; c++)
                        p[j] += f->gs1[c][g] * f->gs1[c][g] + f->gs2[c][g] * f->gs2[c][g] - f->gc[g] * f->gs1[c][g] * f->gs2[c][g];
                }
                double r = p[1] / (0.5 * (p[0] + p[2]) + 1e-20);
                if (r > 10) { standing++; f->hum_tone[i]++; }
                if (t == 0) first = r;
            }
            if (standing >= 2 || first > 30) f->hum_with[base]++;
        }
    }
    memset(f->gs1, 0, sizeof f->gs1);
    memset(f->gs2, 0, sizeof f->gs2);
    f->gfill = 0;
    f->gen = 0;
}

API void eg_fix_feed(void *h, const float *x, int frames) {
    Fix *f = h;
    if (!f) return;
    const double a = exp(-1.0 / (0.010 * f->rate));
    const int skip = (int)(0.001 * f->rate), measure = (int)(0.0015 * f->rate);
    const double lp_k = 1 - exp(-1.0 / (0.0005 * f->rate));
    for (int i = 0; i < frames; i++) {
        double l = x[2 * i], r = x[2 * i + 1];
        double s[2] = {l, r};
        for (int c = 0; c < 2; c++) {
            double y = s[c] - 2 * f->x1[c] + f->x2[c];
            double yy = y * y;
            if (f->watch[c]) {   /* a candidate: back to the level before it soon after (a click), or an attack that goes on, or a
                                    step to a new level (the edge of a square wave, as in chiptunes) */
                if (--f->watch[c] < measure) { f->after[c] += yy; f->sum_after[c] += s[c]; }
                if (f->watch[c] == 0 && f->after[c] / measure < 4 * f->e0[c] + 1e-9 &&
                    fabs(f->sum_after[c] / measure - f->pre[c]) < 0.35 * f->tall[c]) {
                    if (f->n - f->last_click > f->rate / 200) f->clicks++;   /* one a 5 ms at most, whichever side */
                    f->last_click = f->n;
                }
            } else if (yy > 64 * (f->env[c] + 1e-10) && fabs(y) > 0.002 && fabs(f->x1[c]) < 0.95 && fabs(s[c]) < 0.95) {
                f->watch[c] = skip + measure;
                f->e0[c] = f->env[c];
                f->after[c] = f->sum_after[c] = 0;
                f->pre[c] = f->lp[c];
                f->tall[c] = fabs(y);
            }
            f->lp[c] += (s[c] - f->lp[c]) * lp_k;
            f->env[c] = a * f->env[c] + (1 - a) * yy;
            f->x2[c] = f->x1[c];
            f->x1[c] = s[c];
        }
        for (int c = 0; c < 2; c++)
            for (int g = 0; g < FX_HUM * 3; g++) {
                double s0 = s[c] + f->gc[g] * f->gs1[c][g] - f->gs2[c][g];
                f->gs2[c][g] = f->gs1[c][g];
                f->gs1[c][g] = s0;
            }
        f->gen += 0.5 * (l * l + r * r);
        if (++f->gfill >= f->rate) fx_second(f);
        f->sll += l * l; f->srr += r * r; f->slr += l * r;
        f->suml += l; f->sumr += r;
        if (fabs(l) > f->peak) f->peak = fabs(l);
        if (fabs(r) > f->peak) f->peak = fabs(r);
        f->buf[0][f->fill] = (float)l;
        f->buf[1][f->fill++] = (float)r;
        if (f->fill == FX_N) {
            fx_frame(f);
            for (int c = 0; c < 2; c++) memmove(f->buf[c], f->buf[c] + FX_HOP, sizeof(float) * (FX_N - FX_HOP));
            f->fill = FX_N - FX_HOP;
        }
        f->n++;
    }
}

static int fx_cmp(const void *a, const void *b) {
    float x = *(const float *)a, y = *(const float *)b;
    return x < y ? -1 : x > y;
}

/* the q-th quantile (0..1) of n values, which are sorted in place */
static double fx_q(float *v, int n, double q) {
    if (n <= 0) return 0;
    qsort(v, n, sizeof(float), fx_cmp);
    int i = (int)floor(q * (n - 1) + .5);
    return v[i < 0 ? 0 : i >= n ? n - 1 : i];
}

API int eg_fix_done(void *h, FixOut *o) {
    Fix *f = h;
    memset(o, 0, sizeof *o);
    o->hiss_db = -200;
    if (!f || f->n < f->rate) return 0;
    o->seconds = (double)f->n / f->rate;
    o->peak = f->peak;
    o->dc_l = f->suml / f->n;
    o->dc_r = f->sumr / f->n;
    if (f->sll > 0 && f->srr > 0) {
        o->corr = f->slr / sqrt(f->sll * f->srr);
        o->balance_db = 10 * log10(f->sll / f->srr);
    }
    if (f->sll < f->srr * 1e-5) o->dead = 1;
    else if (f->srr < f->sll * 1e-5) o->dead = 2;
    if (f->hum_secs >= 5) {
        int base = f->hum_with[1] > f->hum_with[0];
        o->hum_share = (double)f->hum_with[base] / f->hum_secs;
        o->hum_hz = base ? 60 : 50;
        for (int t = 0; t < 4; t++) o->hum_over += f->hum_tone[base * 4 + t] * 2 > f->hum_secs;
    }
    int nf = f->nf;
    if (nf < 8) return 1;
    float *tmp = malloc(sizeof(float) * nf);
    if (!tmp) return 1;
    /* sound: frames above -100 dB */
    int ns = 0;
    for (int i = 0; i < nf; i++) if (f->fr[i * FX_PER] > -100) tmp[ns++] = f->fr[i * FX_PER];
    if (ns < 8) { free(tmp); return 1; }
    o->loud_db = fx_q(tmp, ns, .9);
    o->mid_db = fx_q(tmp, ns, .5);
    double sound_minutes = ns * (double)FX_HOP / f->rate / 60;
    o->clicks = sound_minutes > 0 ? f->clicks / sound_minutes : 0;

    /* tone, rumble: the loud frames */
    double bands[FX_BANDS] = {0}, lo = 0, mid = 0;
    for (int i = 0; i < nf; i++) {
        if (f->fr[i * FX_PER] < o->loud_db - 15 || f->fr[i * FX_PER] <= -100) continue;
        for (int b = 0; b < FX_BANDS; b++) bands[b] += f->bandp[i * FX_BANDS + b];
        lo += f->fr[i * FX_PER + 6];
        mid += f->fr[i * FX_PER + 7];
    }
    double ref = (bands[5] + bands[6] + bands[7]) / 3;
    for (int b = 0; b < FX_BANDS; b++) o->bands[b] = 10 * log10((bands[b] + 1e-30) / (ref + 1e-30));
    o->rumble_db = mid > 1e-14 ? 10 * log10((lo + 1e-30) / mid) : -99;

    /* hiss: the quiet frames, if there are enough of them */
    int nq = 0;
    float *flat = malloc(sizeof(float) * nf);
    for (int i = 0; flat && i < nf; i++) {
        float lv = f->fr[i * FX_PER];
        if (lv > -100 && lv < o->loud_db - 25) {
            tmp[nq] = f->fr[i * FX_PER + 1];
            flat[nq] = f->fr[i * FX_PER + 2];
            nq++;
        }
    }
    o->quiet_share = (double)nq / ns;
    if (flat && nq >= 20) {
        double q25 = fx_q(tmp, nq, .25), q75 = fx_q(tmp, nq, .75);
        o->hiss_db = fx_q(tmp, nq, .5);
        o->hiss_spread = q75 - q25;
        o->hiss_flat = fx_q(flat, nq, .5);
    }
    free(flat);

    /* harsh "s": bursts against the median of the 2 s around */
    const int W = (int)(1.0 * f->rate / FX_HOP);   /* frames each side */
    float *sv = malloc(sizeof(float) * nf), *win = malloc(sizeof(float) * (2 * W + 1));
    if (sv && win) {
        for (int i = 0; i < nf; i++) {
            float *o2 = f->fr + (size_t)i * FX_PER;
            sv[i] = (float)(10 * log10((o2[3] + 1e-30) / (o2[4] + 1e-30)));
        }
        /* a burst: 5-10 kHz louder than the body of the voice, 8 dB over its median, for 90 ms or more (a hi-hat is shorter) */
        int bursts = 0, run = 0;
        for (int i = 0; i <= nf; i++) {
            int on = 0;
            if (i < nf) {
                float *o2 = f->fr + (size_t)i * FX_PER;
                if (o2[0] > o->loud_db - 20 && sv[i] > 0 && 10 * log10(o2[3] + 1e-30) > o->loud_db - 30) {
                    int n = 0;
                    for (int j = i - W; j <= i + W; j++) if (j >= 0 && j < nf) win[n++] = sv[j];
                    on = sv[i] - fx_q(win, n, .5) > 8;
                }
            }
            if (on) run++;
            else {
                if (run * (double)FX_HOP / f->rate >= 0.09) bursts++;
                run = 0;
            }
        }
        o->sibilance = sound_minutes > 0 ? bursts / sound_minutes : 0;
    }
    free(sv);
    free(win);

    /* loudness range: 3-second blocks a second apart, above 100 Hz, gated at -70 and 20 dB under their mean */
    int per = (int)(f->rate / FX_HOP + .5), secs = nf / (per ? per : 1);
    if (secs >= 6) {
        float *e = malloc(sizeof(float) * secs);
        int nb = 0;
        if (e) {
            for (int s = 0; s < secs; s++) {
                double sum = 0;
                for (int j = s * per; j < (s + 1) * per; j++) sum += f->fr[j * FX_PER + 5];
                e[s] = (float)(sum / per);
            }
            double mean = 0;
            for (int s = 0; s + 3 <= secs; s++) {
                double blk = (e[s] + e[s + 1] + e[s + 2]) / 3;
                double db = 10 * log10(blk + 1e-30);
                if (db > -70) { tmp[nb++] = (float)db; mean += blk; }
            }
            if (nb >= 3) {
                double gate = 10 * log10(mean / nb) - 20;
                int ng = 0;
                for (int i = 0; i < nb; i++) if (tmp[i] > gate) tmp[ng++] = tmp[i];
                if (ng >= 3) {
                    double hi = fx_q(tmp, ng, .95), low = fx_q(tmp, ng, .10);
                    o->lra = hi - low;
                }
            }
            free(e);
        }
    }
    free(tmp);
    return 1;
}
