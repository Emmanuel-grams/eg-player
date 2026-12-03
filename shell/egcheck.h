/* Checking files for faults, for egaudio.c: fed piece by piece as a file is decoded, so any length takes little memory.

   What it looks for: offset from zero (DC), clipping (three or more samples in a row at full scale), silence at the start, at the end
   and inside, dropouts (exact digital silence of at least 5 ms in the middle of loud music), clicks (a single sample far off the line
   its neighbours make while they agree with each other, which a drum's attack or music after silence doesn't do), opposite phases, what's lost in mono, and how many bits are used at all. */

typedef struct CheckOut {
    double dc[2], rms[2], peak[2];
    LONG64 clip_runs[2];
    double lead, trail, longest_gap;          /* seconds */
    LONG64 dropouts, clicks;
    double negative;                          /* share of 100 ms blocks (with music) whose left and right are opposite */
    double corr, mono_loss;                   /* overall; dB lost when left and right are summed */
    int bits;
    LONG64 frames;
    double first_click, first_dropout, first_clip;   /* seconds, -1 if none */
} CheckOut;

typedef struct Check {
    int rate, block, bi;
    LONG64 frames;
    double sum[2], sq[2], peak[2], xy, mid;
    LONG64 run[2], clip_runs[2];
    LONG64 blocks, loud_first, loud_last, gap_start, longest_gap, neg_blocks, music_blocks;
    double bmax, bsq[2], bxy;
    unsigned long long bits_or;
    double x1[2], x2[2];                      /* the last two samples, for the clicks */
    double cav[2];                            /* how far samples usually are off their neighbours' line */
    LONG64 dead, zeros;
    double loud_rms;                          /* the music just before, for the dropouts */
    LONG64 dropouts, clicks;
    double first_click, first_dropout, first_clip;
} Check;

static void check_init(Check *c, int rate) {
    memset(c, 0, sizeof *c);
    c->rate = rate;
    c->block = rate / 10;
    c->loud_first = c->loud_last = c->gap_start = -1;
    c->first_click = c->first_dropout = c->first_clip = -1;
}

static void check_block_end(Check *c) {
    double top = c->bmax;
    LONG64 b = c->blocks++;
    if (top > 0.001) {                        /* -60 dBFS: music */
        if (c->loud_first < 0) c->loud_first = b;
        if (c->gap_start >= 0 && c->loud_first >= 0) {
            LONG64 g = b - c->gap_start;
            if (g > c->longest_gap && c->gap_start > c->loud_first) c->longest_gap = g;
        }
        c->gap_start = -1;
        c->loud_last = b;
    } else if (c->gap_start < 0) {
        c->gap_start = b;
    }
    double e = c->bsq[0] + c->bsq[1];
    if (e / (2.0 * c->block) > 1e-5) {        /* above -50 dBFS */
        c->music_blocks++;
        if (c->bxy < 0 && c->bxy * c->bxy > 0.0001 * c->bsq[0] * c->bsq[1]) c->neg_blocks++;
    }
    c->bmax = 0; c->bsq[0] = c->bsq[1] = 0; c->bxy = 0; c->bi = 0;
}

static void check_feed(Check *c, const float *buf, LONG64 n) {
    double need_zero = c->rate * 0.005;
    for (LONG64 i = 0; i < n; i++) {
        double v[2] = { buf[i * 2], buf[i * 2 + 1] };
        double t = (double)c->frames / c->rate;
        int both_zero = v[0] == 0 && v[1] == 0;
        for (int k = 0; k < 2; k++) {
            double a = fabs(v[k]);
            c->sum[k] += v[k];
            c->sq[k] += v[k] * v[k];
            if (a > c->peak[k]) c->peak[k] = a;
            if (a >= 0.99995) { if (++c->run[k] == 3) { c->clip_runs[k]++; if (c->first_clip < 0) c->first_clip = t; } }
            else c->run[k] = 0;
            if (v[k] != 0) {
                long long q = llround(v[k] * 2147483648.0);
                c->bits_or |= (unsigned long long)(q < 0 ? -q : q);
            }
            if (a > c->bmax) c->bmax = a;
            c->bsq[k] += v[k] * v[k];
            /* the sample before last, against the line from its neighbours: an impulse stands off it, a step doesn't */
            if (c->frames >= 2) {
                double off = fabs(c->x1[k] - (c->x2[k] + v[k]) * 0.5);
                double usual = c->cav[k];
                /* ...and its neighbours agree with each other: music starting after silence isn't a click */
                if (c->dead <= 0 && c->frames > c->rate / 20 && off > 0.02 && off > 14 * usual + 0.004 && fabs(c->x2[k] - v[k]) < 0.25 * off) {
                    c->clicks++;
                    if (c->first_click < 0) c->first_click = t;
                    c->dead = c->rate / 50;
                }
                c->cav[k] += (off - usual) * (off > usual ? 0.02 : 0.005);
            }
            c->x2[k] = c->x1[k];
            c->x1[k] = v[k];
        }
        if (c->dead > 0) c->dead--;
        c->xy += v[0] * v[1];
        c->bxy += v[0] * v[1];
        c->mid += (v[0] + v[1]) * (v[0] + v[1]) * 0.25;
        /* dropouts: exact silence in both channels, at least 5 ms, right after loud music */
        double e = (v[0] * v[0] + v[1] * v[1]) * 0.5;
        if (both_zero) {
            c->zeros++;
        } else {
            if (c->zeros >= need_zero && c->loud_rms > 1e-4) {      /* the music before it was above -40 dBFS */
                c->dropouts++;
                if (c->first_dropout < 0) c->first_dropout = (double)(c->frames - c->zeros) / c->rate;
            }
            c->zeros = 0;
            c->loud_rms += (e - c->loud_rms) * (1.0 / (c->rate * 0.05));
        }
        c->frames++;
        if (++c->bi >= c->block) check_block_end(c);
    }
}

static void check_read(Check *c, CheckOut *o) {
    memset(o, 0, sizeof *o);
    double n = c->frames ? (double)c->frames : 1;
    for (int k = 0; k < 2; k++) {
        o->dc[k] = c->sum[k] / n;
        o->rms[k] = sqrt(c->sq[k] / n);
        o->peak[k] = c->peak[k];
        o->clip_runs[k] = c->clip_runs[k];
    }
    double bl = (double)c->block / c->rate;
    LONG64 blocks = c->blocks;
    if (c->loud_first < 0) { o->lead = o->trail = blocks * bl; }
    else { o->lead = c->loud_first * bl; o->trail = (blocks - 1 - c->loud_last) * bl; }
    o->longest_gap = c->longest_gap * bl;
    o->dropouts = c->dropouts;
    o->clicks = c->clicks;
    o->negative = c->music_blocks ? (double)c->neg_blocks / c->music_blocks : 0;
    o->corr = c->sq[0] * c->sq[1] > 1e-18 ? c->xy / sqrt(c->sq[0] * c->sq[1]) : 0;
    double avg = (c->sq[0] + c->sq[1]) * 0.5;
    o->mono_loss = avg > 1e-18 ? 10 * log10(c->mid / avg + 1e-30) : 0;
    int tz = 0;
    unsigned long long b = c->bits_or;
    if (!b) o->bits = 0;
    else { while (!(b & 1) && tz < 63) { b >>= 1; tz++; } o->bits = 32 - tz; }
    o->frames = c->frames;
    o->first_click = c->first_click; o->first_dropout = c->first_dropout; o->first_clip = c->first_clip;
}

API Check *eg_check_new(int rate) {
    Check *c = calloc(1, sizeof *c);
    if (c) check_init(c, rate);
    return c;
}
API void eg_check_feed(Check *c, const float *buf, LONG64 n) { check_feed(c, buf, n); }
API void eg_check_get(Check *c, CheckOut *o) { check_read(c, o); }
API void eg_check_free(Check *c) { free(c); }
