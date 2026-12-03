/* What a song is like, worked out from its sound on this PC (2.2 Discovery): tempo and beats, the downbeat, the key, how lively
   it is, and a short list of numbers that says how it sounds, for finding songs that are alike. Included by egaudio.c after fft().

   Fed mono samples at any rate from 8 to 48 kHz (the window gives 22,050 Hz, which FFmpeg makes anyway for the waveform; less would
   lose the hi-hats), it keeps only a few numbers per 6 ms, so a song of hours costs little.

   Tempo: a spectral-flux onset curve (log-compressed bands), its autocorrelation with the multiples of each period added, weighed
   by how likely a tempo is (around 120 a minute). Beats: dynamic programming over that curve (Ellis 2007), then a straight line
   fitted through them for the exact tempo. Key: a chroma of spectral peaks, the bass apart, correlated with key profiles
   (Krumhansl and Kessler). Likeness: the mean and spread of a cepstrum of the bands, brightness, tempo, key, energy. */

#define BT_BANDS 28
#define BT_CEPS 12
#define BT_VEC 40
#define BT_LAG 0.71                /* where in its window an onset frame stands, as found on songs with known beats */

typedef struct BeatOut {
    double bpm, conf;              /* beats a minute; how clear the beat is, 0..1 */
    double period, phase;          /* seconds a beat; the fitted line's beat 0, in seconds */
    double clear;                  /* how sure it is that the beats aren't between the beats, 0..1 */
    int key, minor;                /* 0..11 from C, -1: none found; 1: minor */
    double key_conf;               /* how much better it fits than the next best, 0..1 */
    int down;                      /* the first downbeat: which of the beats found (0..3) */
    int nbeats;
    double loud_db, onset, bright; /* the mean level (dB of full scale), how much happens (onsets), centre of the spectrum (Hz) */
    double energy;                 /* calm 0 .. lively 1 */
    double music_from, music_to;   /* seconds: where there's sound above -45 dB */
    double length;
    float vec[BT_VEC];             /* for likeness */
} BeatOut;

typedef struct Beat {
    int rate, n, hop, n2, hop2;
    float *hist;                   /* the last samples, a ring of HN */
    LONG64 total, next1, next2;    /* samples fed; where the next frame of each kind begins */
    double *win, *win2, *re, *im;
    int nb, blo[BT_BANDS], bhi[BT_BANDS];
    float prev[BT_BANDS], pmag[BT_BANDS];
    int have_prev;
    float *on, *onlow, *lvl;       /* per frame: onsets, onsets of the bass, level (dB) */
    float *kick, *snare, *high;    /* per frame: onsets by how much louder it got (not compressed), below 170 Hz; 170 Hz to 4 kHz;
                                      above 4 kHz */
    int nf, capf;
    float *chroma;                 /* per frame of the second kind: 12 treble, 12 bass */
    int nc, capc;
    double cep[BT_CEPS], cep2[BT_CEPS], cent, ncep;
    double dct[BT_CEPS][BT_BANDS];
} Beat;

#define HN 65536

static double bt_hz(int bin, int n, int rate) { return (double)bin * rate / n; }

API void *eg_beat_new(int rate) {
    if (rate < 8000 || rate > 48000) return NULL;
    Beat *b = calloc(1, sizeof *b);
    if (!b) return NULL;
    b->rate = rate;
    int n = 256;
    while (n < rate * 0.046) n <<= 1;           /* 1024 at 22,050 Hz: 46 ms, a frame each 5.8 ms */
    b->n = n; b->hop = n / 8;
    int n2 = 1024;
    while (n2 < rate * 0.37) n2 <<= 1;          /* for pitch: 8192 at 22,050, 2.7 Hz a bin */
    b->n2 = n2; b->hop2 = n2 / 2;
    b->hist = calloc(HN, sizeof(float));
    b->win = malloc(sizeof(double) * b->n);
    b->win2 = malloc(sizeof(double) * b->n2);
    b->re = malloc(sizeof(double) * b->n2);
    b->im = malloc(sizeof(double) * b->n2);
    if (!b->hist || !b->win || !b->win2 || !b->re || !b->im || b->n2 > HN / 2) { free(b->hist); free(b->win); free(b->win2); free(b->re); free(b->im); free(b); return NULL; }
    for (int i = 0; i < b->n; i++) b->win[i] = 0.5 - 0.5 * cos(2 * PI * i / b->n);
    for (int i = 0; i < b->n2; i++) b->win2[i] = 0.5 - 0.5 * cos(2 * PI * i / b->n2);
    /* bands from 40 Hz to 10 kHz (or what the rate allows), each at least one bin wide */
    double top = rate * 0.45 < 10000 ? rate * 0.45 : 10000, lo = 40;
    int last = (int)(lo * n / rate);
    b->nb = 0;
    for (int i = 0; i < BT_BANDS; i++) {
        double f = lo * pow(top / lo, (double)(i + 1) / BT_BANDS);
        int hi = (int)(f * n / rate);
        if (hi <= last) hi = last + 1;
        if (hi > n / 2) hi = n / 2;
        if (hi <= last) break;
        b->blo[b->nb] = last; b->bhi[b->nb] = hi; b->nb++;
        last = hi;
    }
    for (int k = 0; k < BT_CEPS; k++)
        for (int i = 0; i < b->nb; i++) b->dct[k][i] = cos(PI * (k + 1) * (i + 0.5) / b->nb);
    b->next1 = 0; b->next2 = 0;
    return b;
}

static int bt_grow(float **a, int *cap, int need, int width) {
    if (need <= *cap) return 1;
    int c = *cap ? *cap * 2 : 4096;
    while (c < need) c *= 2;
    float *x = realloc(*a, sizeof(float) * (size_t)c * width);
    if (!x) return 0;
    *a = x; *cap = c;
    return 1;
}

/* one frame of the onset kind */
static void bt_frame1(Beat *b, LONG64 at) {
    int n = b->n;
    double e2 = 0;
    for (int i = 0; i < n; i++) {
        double x = b->hist[(at + i) & (HN - 1)];
        e2 += x * x;
        b->re[i] = x * b->win[i]; b->im[i] = 0;
    }
    fft(b->re, b->im, n);
    float s[BT_BANDS];
    double flux = 0, low = 0, scale = 2.0 / n * 2.0;   /* a full-scale sine reads about 1 */
    double kick = 0, snare = 0, high = 0;
    int nlow = 0;
    double num = 0, den = 0;
    for (int k = 0; k < b->nb; k++) {
        double e = 0;
        for (int j = b->blo[k]; j < b->bhi[k]; j++) {
            double m = (b->re[j] * b->re[j] + b->im[j] * b->im[j]) * scale * scale;
            e += m;
            num += m * bt_hz(j, n, b->rate); den += m;
        }
        double mg = sqrt(e);
        e /= (b->bhi[k] - b->blo[k]);
        s[k] = (float)log1p(1000.0 * sqrt(e));
        double hz = bt_hz(b->bhi[k], n, b->rate);
        if (b->have_prev) {
            double d = s[k] - b->prev[k], dm = mg - b->pmag[k];
            if (d > 0) flux += d;
            if (hz <= 170) { nlow++; if (d > 0) low += d; if (dm > 0) kick += dm; }
            else if (hz <= 4000 && dm > 0) snare += dm;
            else if (hz > 4000 && dm > 0) high += dm;
        }
        b->prev[k] = s[k];
        b->pmag[k] = (float)mg;
    }
    b->have_prev = 1;
    double db = 10 * log10(e2 / n + 1e-12) + 3.01;    /* a full-scale sine: 0 dB */
    if (b->nf + 1 > b->capf) {   /* all three grow alike */
        int c = b->capf ? b->capf * 2 : 4096;
        float *x = realloc(b->on, sizeof(float) * c);
        if (!x) return;
        b->on = x;
        if (!(x = realloc(b->onlow, sizeof(float) * c))) return;
        b->onlow = x;
        if (!(x = realloc(b->lvl, sizeof(float) * c))) return;
        b->lvl = x;
        if (!(x = realloc(b->kick, sizeof(float) * c))) return;
        b->kick = x;
        if (!(x = realloc(b->snare, sizeof(float) * c))) return;
        b->snare = x;
        if (!(x = realloc(b->high, sizeof(float) * c))) return;
        b->high = x;
        b->capf = c;
    }
    low = nlow ? low / nlow : 0;
    b->on[b->nf] = (float)(flux / b->nb); b->onlow[b->nf] = (float)low; b->lvl[b->nf] = (float)db;
    b->kick[b->nf] = (float)kick; b->snare[b->nf] = (float)snare; b->high[b->nf] = (float)high;
    b->nf++;
    if (db > -45 && den > 0) {     /* how it sounds: only where there's sound */
        double m = 0;
        for (int k = 0; k < b->nb; k++) m += s[k];
        m /= b->nb;
        for (int c = 0; c < BT_CEPS; c++) {
            double v = 0;
            for (int k = 0; k < b->nb; k++) v += (s[k] - m) * b->dct[c][k];
            v /= b->nb;
            b->cep[c] += v; b->cep2[c] += v * v;
        }
        b->cent += num / den;
        b->ncep += 1;
    }
}

/* one frame of the pitch kind: the peaks of the spectrum, as pitch classes; the bass (below 200 Hz) apart */
static void bt_frame2(Beat *b, LONG64 at) {
    int n = b->n2;
    for (int i = 0; i < n; i++) { b->re[i] = b->hist[(at + i) & (HN - 1)] * b->win2[i]; b->im[i] = 0; }
    fft(b->re, b->im, n);
    int top = (int)(2000.0 * n / b->rate), bot = (int)(52.0 * n / b->rate);
    if (top > n / 2 - 2) top = n / 2 - 2;
    if (bot < 2) bot = 2;
    double *m = b->re;   /* magnitudes, in place of the real parts */
    double most = 0;
    for (int k = 0; k <= top + 1; k++) { m[k] = sqrt(b->re[k] * b->re[k] + b->im[k] * b->im[k]); if (k >= bot && m[k] > most) most = m[k]; }
    if (!bt_grow(&b->chroma, &b->capc, b->nc + 1, 24)) return;
    float *c = b->chroma + (size_t)b->nc * 24;
    memset(c, 0, sizeof(float) * 24);
    b->nc++;
    if (most <= 1e-6 * n) return;
    /* the peaks; then each that's the third or fifth harmonic of a lower one counts little, or a C would count as much for G */
    double pf[200], pm[200];
    int np = 0;
    for (int k = bot; k <= top && np < 200; k++) {
        if (m[k] < most * 0.02 || m[k] < m[k - 1] || m[k] < m[k + 1]) continue;
        double a = m[k - 1], z = m[k + 1], d = a - 2 * m[k] + z;
        double off = d != 0 ? 0.5 * (a - z) / d : 0;
        pf[np] = (k + off) * b->rate / n; pm[np] = m[k]; np++;
    }
    for (int i = 0; i < np; i++) {
        double f = pf[i], h = 1;
        for (int j = 0; j < i; j++)
            for (int q = 3; q <= 5; q += 2)
                if (fabs(pf[j] * q / f - 1) < 0.02 && pm[j] >= pm[i] * 0.5) h = q == 3 ? 0.2 : 0.4;
        double midi = 69 + 12 * log2(f / 440.0);
        double r = midi - floor(midi + 0.5);
        double w = cos(r * PI);               /* in tune: 1; a quarter tone out: 0.7; between: 0 */
        if (w <= 0) continue;
        int pc = ((int)floor(midi + 0.5) % 12 + 12) % 12;
        double v = sqrt(pm[i] / most) * w * w * h;
        if (f < 200) c[12 + pc] += (float)v;
        else c[pc] += (float)v;
    }
}

static void bt_run(Beat *b) {
    while (b->next1 + b->n <= b->total) { bt_frame1(b, b->next1); b->next1 += b->hop; }
    while (b->next2 + b->n2 <= b->total) { bt_frame2(b, b->next2); b->next2 += b->hop2; }
}

API void eg_beat_feedf(void *h, const float *x, int n) {
    Beat *b = h;
    if (!b) return;
    while (n > 0) {
        int k = n > 2048 ? 2048 : n;
        for (int i = 0; i < k; i++) b->hist[(b->total + i) & (HN - 1)] = x[i];
        b->total += k; x += k; n -= k;
        bt_run(b);
    }
}

API void eg_beat_feed(void *h, const short *x, int n) {
    Beat *b = h;
    if (!b) return;
    while (n > 0) {
        int k = n > 2048 ? 2048 : n;
        for (int i = 0; i < k; i++) b->hist[(b->total + i) & (HN - 1)] = x[i] / 32768.0f;
        b->total += k; x += k; n -= k;
        bt_run(b);
    }
}

API void eg_beat_free(void *h) {
    Beat *b = h;
    if (!b) return;
    free(b->hist); free(b->win); free(b->win2); free(b->re); free(b->im); free(b->on); free(b->onlow); free(b->lvl); free(b->kick); free(b->snare); free(b->high); free(b->chroma);
    free(b);
}

/* ---------------------------------------------------------------- tempo */
static const double KK_MAJ[12] = {6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88};
static const double KK_MIN[12] = {6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17};

static double bt_corr(const double *x, const double *p, int shift) {
    double mx = 0, mp = 0;
    for (int i = 0; i < 12; i++) { mx += x[i]; mp += p[i]; }
    mx /= 12; mp /= 12;
    double sxy = 0, sxx = 0, spp = 0;
    for (int i = 0; i < 12; i++) {
        double a = x[(i + shift) % 12] - mx, q = p[i] - mp;
        sxy += a * q; sxx += a * a; spp += q * q;
    }
    return sxx > 0 && spp > 0 ? sxy / sqrt(sxx * spp) : 0;
}

/* the onset curve with its slow part taken away, and divided by its spread */
static float *bt_curve(const float *on, int nf, double fr) {
    float *o = malloc(sizeof(float) * (size_t)(nf > 0 ? nf : 1));
    if (!o) return NULL;
    int w = (int)(fr * 0.5);   /* half a second each side */
    double sum = 0;
    int lo = 0, hi = -1;
    for (int t = 0; t < nf; t++) {
        while (hi < t + w && hi + 1 < nf) sum += on[++hi];
        while (lo < t - w) sum -= on[lo++];
        double mean = sum / (hi - lo + 1);
        double v = on[t] - mean;
        o[t] = (float)(v > 0 ? v : 0);
    }
    double s = 0, s2 = 0;
    for (int t = 0; t < nf; t++) { s += o[t]; s2 += (double)o[t] * o[t]; }
    double sd = nf > 1 ? sqrt(s2 / nf - (s / nf) * (s / nf)) : 0;
    if (sd > 1e-9) for (int t = 0; t < nf; t++) o[t] = (float)(o[t] / sd);
    return o;
}

/* the onsets picked out of the curve, each counted by the square root of its height, and smoothed a little (notes are played a
   few ms off the grid): the beat's pulse, where a loud kick counts not much more than a snare or a hi-hat. The beat is where
   something is played on each beat, not where the loudest things are played, which syncopated kicks put elsewhere. */
static float *bt_pulse(const float *o, int nf) {
    float *q = calloc(nf > 0 ? nf : 1, sizeof(float)), *p = calloc(nf > 0 ? nf : 1, sizeof(float));
    if (!q || !p) { free(q); free(p); return NULL; }
    for (int t = 3; t < nf - 3; t++) {
        if (o[t] <= 0.3) continue;
        int top = 1;
        for (int j = t - 3; j <= t + 3 && top; j++) if (o[j] > o[t] || (o[j] == o[t] && j < t)) top = 0;
        if (top) q[t] = (float)sqrt(o[t] < 4 ? o[t] : 4);
    }
    static const float g[9] = {0.0286f, 0.1084f, 0.2453f, 0.4111f, 1.0f, 0.4111f, 0.2453f, 0.1084f, 0.0286f};   /* 1.5 frames */
    for (int t = 0; t < nf; t++) {
        if (q[t] == 0) continue;
        for (int j = -4; j <= 4; j++) if (t + j >= 0 && t + j < nf) p[t + j] += q[t] * g[j + 4];
    }
    free(q);
    return p;
}

static double bt_at(const double *ac, int maxlag, double l) {
    if (l < 0 || l >= maxlag) return 0;
    int i = (int)l;
    double f = l - i;
    return ac[i] * (1 - f) + ac[i + 1] * f;
}

/* the beat's period in frames: the autocorrelation at it, at twice it (the bar's half) and at its halves and quarters (where the
   notes between beats fall), weighed by how usual the tempo is. A period a half again as long (a dotted beat, which syncopated
   drums make strong) has its quarters where nothing is played, so it loses. */
static double bt_tempo(const float *o, int nf, double fr, double *conf) {
    int maxlag = (int)(fr * 60 / 50 * 2) + 2;
    if (maxlag > nf / 2) maxlag = nf / 2;
    if (maxlag < 8) { *conf = 0; return 0; }
    double *ac = calloc(maxlag + 2, sizeof(double)), *sal = calloc(maxlag + 2, sizeof(double));
    if (!ac || !sal) { free(ac); free(sal); *conf = 0; return 0; }
    double mean = 0;
    for (int t = 0; t < nf; t++) mean += o[t];
    mean /= nf;
    for (int l = 0; l <= maxlag; l++) {
        double v = 0;
        for (int t = l; t < nf; t++) v += (o[t] - mean) * (o[t - l] - mean);
        ac[l] = v / (nf - l);
    }
    double best = -1e30, t0 = 60 * fr / 120.0;
    int bestl = 0;
    int lmin = (int)(60 * fr / 220), lmax = (int)(60 * fr / 50);
    if (lmax > maxlag - 1) lmax = maxlag - 1;
    for (int l = lmin; l <= lmax; l++) {
        double v = ac[l] + 0.5 * bt_at(ac, maxlag, 2.0 * l) + 0.5 * bt_at(ac, maxlag, l / 2.0) + 0.25 * (bt_at(ac, maxlag, l / 4.0) + bt_at(ac, maxlag, l * 0.75));
        double oct = log2(l / t0);
        sal[l] = v * exp(-0.5 * oct * oct / (0.9 * 0.9));
    }
    for (int l = lmin + 1; l < lmax; l++)
        if (sal[l] > best && sal[l] >= sal[l - 1] && sal[l] >= sal[l + 1]) { best = sal[l]; bestl = l; }
    double lag = 0;
    if (bestl > 0) {
        double a = sal[bestl - 1], c = sal[bestl + 1], d = a - 2 * sal[bestl] + c;
        lag = bestl + (d != 0 ? 0.5 * (a - c) / d : 0);
        *conf = ac[0] > 0 ? ac[bestl] / ac[0] : 0;
    } else *conf = 0;
    free(ac); free(sal);
    return lag;
}

/* beats along the curve: each where onsets are strong and the step from the one before is near the period */
static int bt_track(const float *o, int nf, double period, int *beats, int cap) {
    if (nf < 4 || period < 2) return 0;
    double *score = malloc(sizeof(double) * nf);
    int *back = malloc(sizeof(int) * nf);
    if (!score || !back) { free(score); free(back); return 0; }
    int dmin = (int)(period * 0.5), dmax = (int)(period * 2 + 1);
    if (dmin < 1) dmin = 1;
    double tight = 400;
    for (int t = 0; t < nf; t++) {
        double best = 0; int from = -1;
        for (int d = dmin; d <= dmax && d <= t; d++) {
            double x = log(d / period);
            double v = score[t - d] - tight * x * x;
            if (from < 0 || v > best) { best = v; from = t - d; }
        }
        score[t] = o[t] + (from >= 0 && best > 0 ? best : 0);
        back[t] = from >= 0 && best > 0 ? from : -1;
    }
    /* the end: the best score in the last period, among the frames with an onset */
    int end = nf - 1;
    double top = -1;
    for (int t = nf - 1; t >= 0 && t >= nf - 1 - (int)period * 2; t--) if (score[t] > top) { top = score[t]; end = t; }
    int n = 0;
    for (int t = end; t >= 0 && n < cap; t = back[t]) beats[n++] = t;
    for (int i = 0; i < n / 2; i++) { int x = beats[i]; beats[i] = beats[n - 1 - i]; beats[n - 1 - i] = x; }
    free(score); free(back);
    return n;
}

API int eg_beat_done(void *h, BeatOut *out, float *beats_out, int cap) {
    Beat *b = h;
    memset(out, 0, sizeof *out);
    out->key = -1;
    if (!b) return 0;
    double fr = (double)b->rate / b->hop;
    double off = (double)b->n * BT_LAG / b->rate;   /* where in its window a frame's onset is */
    out->length = (double)b->total / b->rate;
    int nf = b->nf;
    /* where the sound is */
    int f0 = 0, f1 = nf - 1;
    while (f0 < nf && b->lvl[f0] < -45) f0++;
    while (f1 > f0 && b->lvl[f1] < -45) f1--;
    out->music_from = f0 < nf ? f0 / fr : 0;
    out->music_to = f0 < nf ? (f1 * b->hop + b->n) / (double)b->rate : 0;
    if (out->music_to > out->length) out->music_to = out->length;
    double lsum = 0; int ln = 0;
    for (int t = f0; t <= f1 && t < nf; t++) { lsum += pow(10, b->lvl[t] / 10); ln++; }
    out->loud_db = ln ? 10 * log10(lsum / ln + 1e-12) : -120;
    int nb = 0;
    if (nf > (int)(fr * 4)) {
        float *o = bt_curve(b->on, nf, fr);
        float *pu = o ? bt_pulse(o, nf) : NULL;
        double conf = 0;
        double lag = pu ? bt_tempo(pu, nf, fr, &conf) : 0;
        int *bt = lag > 0 ? malloc(sizeof(int) * (size_t)(nf / (lag * 0.5) + 8)) : NULL;
        if (bt) {
            nb = bt_track(pu, nf, lag, bt, (int)(nf / (lag * 0.5) + 8));
            /* on the beat or between? Where the kick drum and the snare are (their onsets by how much louder it got), as in
               most music: the bass and the top (a snare is noise, its top far above a hi-hat's). Not the middle, where chords
               and a bass played between the beats are as loud as the snare: in funk they'd put the beats between. */
            double clear = 0;
            if (nb > 8) {
                double mk = 0, mh = 0;
                for (int k = f0; k <= f1 && k < nf; k++) { mk += b->kick[k]; mh += b->high[k]; }
                mk = mk > 0 ? (f1 - f0 + 1) / mk : 0; mh = mh > 0 ? (f1 - f0 + 1) / mh : 0;
                double on_b = 0, on_h = 0;
                for (int i = 0; i + 1 < nb; i++) {
                    int kb = bt[i], kh = (bt[i] + bt[i + 1]) / 2;
                    double vb = 0, vh = 0;
                    for (int j = -2; j <= 2; j++) {
                        if (kb + j >= 0 && kb + j < nf) { double v = b->kick[kb + j] * mk + b->high[kb + j] * mh; if (v > vb) vb = v; }
                        if (kh + j >= 0 && kh + j < nf) { double v = b->kick[kh + j] * mk + b->high[kh + j] * mh; if (v > vh) vh = v; }
                    }
                    on_b += vb; on_h += vh;
                }
                if (on_h > on_b * 1.15) {
                    for (int i = 0; i + 1 < nb; i++) bt[i] = (bt[i] + bt[i + 1]) / 2;
                    nb--;
                }
                double hi = on_b > on_h ? on_b : on_h, lo = on_b > on_h ? on_h : on_b;
                clear = hi > 0 ? 1 - lo / hi : 0;
            }
            /* each beat a little finer: the top of the onset peak near it, between frames */
            double *t = malloc(sizeof(double) * (nb > 0 ? nb : 1));
            for (int i = 0; i < nb && t; i++) {
                int k = bt[i];
                for (int j = bt[i] - 2; j <= bt[i] + 2; j++) if (j >= 0 && j < nf && o[j] > o[k]) k = j;
                double x = k;
                if (k > 0 && k < nf - 1 && o[k] >= o[k - 1] && o[k] >= o[k + 1]) {
                    double a = o[k - 1], c = o[k + 1], d = a - 2 * o[k] + c;
                    if (d != 0) x = k + 0.5 * (a - c) / d;
                }
                t[i] = x / fr + off;
            }
            /* beats in silence at either end don't count */
            int i0 = 0, i1 = nb;
            while (i0 < i1 && t && t[i0] < out->music_from - 0.05) i0++;
            while (i1 > i0 && t && t[i1 - 1] > out->music_to + 0.05) i1--;
            if (t && i1 - i0 >= 8) {
                /* the tempo: the steps between beats, the middle half of them; then a line through the beats where they keep to it */
                int m = i1 - i0 - 1;
                double *st = malloc(sizeof(double) * m);
                for (int i = 0; i < m && st; i++) st[i] = t[i0 + i + 1] - t[i0 + i];
                double med = 0;
                if (st) {
                    for (int i = 1; i < m; i++) { double v = st[i]; int j = i - 1; while (j >= 0 && st[j] > v) { st[j + 1] = st[j]; j--; } st[j + 1] = v; }
                    med = st[m / 2];
                    free(st);
                }
                double sx = 0, sy = 0, sxx = 0, sxy = 0; int c = 0;
                for (int i = i0; i < i1; i++) {
                    double k = floor((t[i] - t[i0]) / med + 0.5);
                    if (fabs(t[i] - t[i0] - k * med) > med * 0.25) continue;   /* out of step: left out */
                    sx += k; sy += t[i]; sxx += k * k; sxy += k * t[i]; c++;
                }
                double per = c > 2 && c * sxx - sx * sx > 0 ? (c * sxy - sx * sy) / (c * sxx - sx * sx) : med;
                out->period = per > 0 ? per : med;
                out->phase = c > 2 ? (sy - out->period * sx) / c : t[i0];
                out->bpm = 60.0 / out->period;
                /* how clear: onsets on the beats against those anywhere */
                double on_b = 0, on_all = 0;
                for (int i = i0; i < i1; i++) on_b += pu[bt[i]];
                for (int k = f0; k <= f1 && k < nf; k++) on_all += pu[k];
                on_b /= (i1 - i0); on_all /= (f1 - f0 + 1);
                double q = on_all > 0 ? on_b / on_all : 0;   /* 1: no better than anywhere */
                double cf = (q - 1.2) / 2.3;
                out->conf = cf < 0 ? 0 : cf > 1 ? 1 : cf;
                out->clear = clear;
                (void)conf;
                /* the downbeat: of four, the one with the most bass onsets and where the harmony after it is least like the one before */
                double sc[4] = {0};
                double cfr = (double)b->rate / b->hop2;
                for (int i = i0; i < i1; i++) {
                    int k = bt[i];
                    double lo = 0;
                    for (int j = k - 1; j <= k + 1; j++) if (j >= 0 && j < nf && b->onlow[j] > lo) lo = b->onlow[j];
                    double half = (double)b->n2 / 2 / b->rate;
                    int ci = (int)((t[i] + out->period / 2 - half) * cfr + 0.5), cj = (int)((t[i] - out->period / 2 - half) * cfr + 0.5);
                    double ch = 0;
                    if (ci >= 0 && ci < b->nc && cj >= 0 && cj < b->nc) {
                        const float *p = b->chroma + (size_t)ci * 24, *q2 = b->chroma + (size_t)cj * 24;
                        double d = 0, na = 0, nb2 = 0;
                        for (int z = 0; z < 24; z++) { d += p[z] * q2[z]; na += p[z] * p[z]; nb2 += q2[z] * q2[z]; }
                        ch = na > 0 && nb2 > 0 ? 1 - d / sqrt(na * nb2) : 0;
                    }
                    sc[(i - i0) % 4] += lo + 2 * ch;
                }
                int dn = 0;
                for (int z = 1; z < 4; z++) if (sc[z] > sc[dn]) dn = z;
                out->down = dn;
                nb = i1 - i0;
                for (int i = 0; i < nb && i < cap; i++) beats_out[i] = (float)t[i0 + i];
            } else {
                nb = 0;
            }
            free(t);
            free(bt);
        }
        /* how much happens: the mean onset strength, before it was divided by its spread */
        double os = 0;
        for (int k = f0; k <= f1 && k < nf; k++) os += b->on[k];
        out->onset = f1 >= f0 ? os / (f1 - f0 + 1) : 0;
        free(o);
        free(pu);
    }
    out->nbeats = nb;
    /* the key */
    /* the start and the end count more: songs mostly begin and end at home */
    double tre[12] = {0}, bas[12] = {0};
    double span = out->music_to - out->music_from;
    for (int i = 0; i < b->nc; i++) {
        const float *c = b->chroma + (size_t)i * 24;
        double at = ((double)i * b->hop2 + b->n2 / 2) / b->rate, wt = 1;
        if (span > 20 && (at < out->music_from + span * 0.08 || at > out->music_to - span * 0.12)) wt = 1.5;
        double mt = 0, mb = 0;
        for (int z = 0; z < 12; z++) { if (c[z] > mt) mt = c[z]; if (c[12 + z] > mb) mb = c[12 + z]; }
        for (int z = 0; z < 12; z++) { if (mt > 0) tre[z] += wt * c[z] / mt; if (mb > 0) bas[z] += wt * c[12 + z] / mb; }
    }
    double tt = 0;
    for (int z = 0; z < 12; z++) tt += tre[z] + bas[z];
    if (tt > 0 && b->nc >= 8) {
        double sc[24], best = -2, second = -2;
        int bk = -1;
        for (int k = 0; k < 24; k++) {
            const double *p = k < 12 ? KK_MAJ : KK_MIN;
            sc[k] = bt_corr(tre, p, k % 12) + 0.6 * bt_corr(bas, p, k % 12);
            if (sc[k] > best) { second = best; best = sc[k]; bk = k; }
            else if (sc[k] > second) second = sc[k];
        }
        out->key = bk % 12;
        out->minor = bk >= 12;
        double kc = (best - second) / 0.3;
        out->key_conf = kc < 0 ? 0 : kc > 1 ? 1 : kc;
    }
    /* how it sounds */
    double nt = b->ncep > 0 ? b->ncep : 1;
    out->bright = b->cent / nt;
    for (int c = 0; c < BT_CEPS; c++) {
        double m = b->cep[c] / nt, v = b->cep2[c] / nt - m * m;
        out->vec[c] = (float)m;
        out->vec[BT_CEPS + c] = (float)sqrt(v > 0 ? v : 0);
    }
    /* calm to lively: level, how much happens, tempo, brightness */
    double lv = (out->loud_db + 30) / 22, on = out->onset / 0.08, te = out->bpm > 0 ? (out->bpm - 60) / 120 : 0.3,
           br = out->bright > 0 ? log2(out->bright / 250) / log2(12.0) : 0;
    lv = lv < 0 ? 0 : lv > 1 ? 1 : lv; on = on < 0 ? 0 : on > 1 ? 1 : on; te = te < 0 ? 0 : te > 1 ? 1 : te; br = br < 0 ? 0 : br > 1 ? 1 : br;
    out->energy = 0.25 * lv + 0.4 * on + 0.15 * te * (0.4 + 0.6 * out->conf) + 0.2 * br;
    int v = 2 * BT_CEPS;
    out->vec[v++] = (float)(out->bpm > 0 ? log2(out->bpm / 120) : 0);
    out->vec[v++] = (float)out->conf;
    out->vec[v++] = (float)(out->key >= 0 ? cos(2 * PI * ((out->key * 7 + (out->minor ? 3 * 7 : 0)) % 12) / 12) * out->key_conf : 0);   /* the circle of fifths, */
    out->vec[v++] = (float)(out->key >= 0 ? sin(2 * PI * ((out->key * 7 + (out->minor ? 3 * 7 : 0)) % 12) / 12) * out->key_conf : 0);   /* a minor key at its relative major */
    out->vec[v++] = (float)out->minor;
    out->vec[v++] = (float)out->energy;
    out->vec[v++] = (float)out->loud_db;
    out->vec[v++] = (float)out->onset;
    out->vec[v++] = (float)log2(out->bright > 50 ? out->bright : 50);
    /* the rest stay 0: room for more without a new layout */
    return nb;
}

/* how far each of n songs is from one: the weighed distance of their numbers; a tempo twice or half as fast counts as near */
API void eg_near(const float *vecs, int n, int dim, const float *q, const float *w, float *out) {
    int tempo = 2 * BT_CEPS;
    for (int i = 0; i < n; i++) {
        const float *v = vecs + (size_t)i * dim;
        double s = 0;
        for (int k = 0; k < dim; k++) {
            double d = v[k] - q[k];
            if (k == tempo && dim > tempo) { d = fabs(d); d = fmod(d, 1.0); if (d > 0.5) d = 1 - d; }
            s += w[k] * d * d;
        }
        out[i] = (float)sqrt(s);
    }
}

/* an onset curve, as fed so far (for tests): 0 all bands, 1 the bass, 2 kick, 3 snare; says how many frames, their rate in *fr */
API int eg_beat_curve(void *h, int which, float *out, int cap, double *fr) {
    Beat *b = h;
    if (!b) return 0;
    const float *c = which == 1 ? b->onlow : which == 2 ? b->kick : which == 3 ? b->snare : which == 4 ? b->high : b->on;
    int n = b->nf < cap ? b->nf : cap;
    if (out && c) memcpy(out, c, sizeof(float) * n);
    if (fr) *fr = (double)b->rate / b->hop;
    return b->nf;
}
