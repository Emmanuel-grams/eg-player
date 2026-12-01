/* Lyrelight's sound engine for music.
 *
 * Songs are decoded by the FFmpeg program that comes with Lyrelight, each in a process of its own: a damaged file can end that
 * process, not the player. What it gives (64-bit samples) goes through a ring into
 *
 *     level -> two decks mixed -> equalizer -> enhancements (egfx.h) -> crossfeed -> balance / mono -> volume -> peak guard -> the device
 *
 * all in 64 bits. With nothing switched on every sample reaches the device's buffer as it was in the file.
 *
 * Threads: the caller's (only sets things), one that controls (opens devices and decoders, may take its time), one per song that
 * reads, and one that renders, which never waits for any of them.
 */
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <objbase.h>
#include <initguid.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <propsys.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#define API __declspec(dllexport)

DEFINE_GUID(EG_CLSID_Enum, 0xBCDE0395, 0xE52F, 0x467C, 0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E);
DEFINE_GUID(EG_IID_Enum, 0xA95664D2, 0x9614, 0x4F35, 0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6);
DEFINE_GUID(EG_IID_Client, 0x1CB9AD4C, 0xDBFA, 0x4C32, 0xB1, 0x78, 0xC2, 0xF5, 0x68, 0xA7, 0x03, 0xB2);
DEFINE_GUID(EG_IID_Render, 0xF294ACFC, 0x3146, 0x4483, 0xA7, 0xBF, 0xAD, 0xDC, 0xA7, 0xC2, 0x60, 0xE2);
DEFINE_GUID(EG_FLOAT, 0x00000003, 0x0000, 0x0010, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71);
DEFINE_GUID(EG_PCM, 0x00000001, 0x0000, 0x0010, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71);
static const PROPERTYKEY EG_NAME = {{0xA45C254E, 0xDF1C, 0x4EFD, {0x80, 0x20, 0x67, 0xD1, 0x46, 0xA8, 0x50, 0xE0}}, 14};

typedef HANDLE(WINAPI *AvSet)(LPCWSTR, LPDWORD);
typedef BOOL(WINAPI *AvRevert)(HANDLE);

enum { OUT_SHARED, OUT_EXCLUSIVE, OUT_NULL, OUT_FILE };
#define MAXBANDS 40
#define AVG 64           /* frames over which the peak guard comes */
#define LOOK (AVG + 8)   /* and it looks ahead: a peak between samples is known six frames later */
#define TAPN 16384       /* frames kept for the spectrum, a power of two */
#define PI 3.14159265358979323846

/* ------------------------------------------------------------------ a song being decoded */
typedef struct Deck {
    wchar_t *path;
    double begin, end, start;  /* the part of the file; where in that part */
    double gain;               /* linear */
    LONG64 id;
    double speed;
    int resample;              /* asked for this rate; 0: the file's own */
    HANDLE proc, job, pipe, errpipe, thread, errthread;
    volatile LONG stop, ready, eof, failed;
    int rate, ch;
    double *ring;              /* stereo */
    LONG64 cap, limit;         /* frames; how many may be read in all, -1: until the end */
    volatile LONG64 wr, rd;
    char err[400];
    int errlen;
} Deck;

typedef struct Biquad { double b0, b1, b2, a1, a2; } Biquad;
typedef struct EqSet {
    int n;
    double type[MAXBANDS], f[MAXBANDS], g[MAXBANDS], q[MAXBANDS], pre;
} EqSet;
typedef struct EqRun {
    int n, rate;
    double pre;
    Biquad c[MAXBANDS];
    double z[MAXBANDS][2][2];
} EqRun;

static Biquad biquad(int type, double f, double g, double q, double rate);
#include "egfx.h"

typedef struct State {
    LONG64 id, changes;        /* the song that sounds; how often one followed another by itself */
    double pos;
    int playing, paused, ended, errors, xruns, lost;
    int rate, out_rate, out_bits, out_channels, kind, neutral, resampled, opens;
    double guard;              /* how much the peak guard takes away, 0..1 (1: nothing) */
    float peak[2], rms[2];
    LONG64 error_id;
    wchar_t error[400], device[160];
    double fx_load, fx_gain;   /* how much of the time there is the enhancements take; what keeps the level */
    int fx_n, fx_lat, fx_broken;
} State;

typedef struct Cmd {
    struct Cmd *next;
    int what;                  /* 1 play 2 next 3 seek 4 stop 5 output 6 quit 7 reopen */
    wchar_t *path, *file;
    double begin, end, start, gain;
    LONG64 id;
    int flag;
} Cmd;

typedef struct Engine {
    wchar_t ffmpeg[1024], filter[400];
    double speed;
    SRWLOCK lock;              /* short: pointers and settings */
    Cmd *cmds;
    HANDLE wakeup, control;
    volatile LONG quit;
    /* decks */
    Deck *cur, *next, *old, *pending, *dead[64];
    Cmd *next_req;
    double next_tried;
    LONG64 fade_at, fade_len;
    double fade_in;            /* the new one's own rise after a cut */
    /* output */
    int kind;
    wchar_t dev_id[300], file[1024];
    IMMDeviceEnumerator *en;
    IAudioClient *client;
    IAudioRenderClient *rc;
    HANDLE event, render;
    volatile LONG render_stop, lost, drained, opened;
    int out_rate, out_ch, out_bits, out_valid, out_float, bytes;
    UINT32 buf_frames;
    wchar_t cur_dev[300], dev_name[160];
    FILE *fout;
    volatile LONG64 latency;
    double silent_since, retry_at, checked_at;
    /* what's asked for */
    volatile LONG paused, want_pause;
    double pause_gain;
    double volume, vol_now, balance, crossfeed;
    int mono;                  /* 0 stereo 1 mono 2 left and right exchanged */
    double xfade;              /* seconds */
    EqSet eq;
    volatile LONG eq_serial;
    /* inside the renderer */
    LONG eq_seen;
    EqRun run[2];
    int run_i, run_rate;
    double run_mix;
    Rack rack;
    struct { int id, n, rate; double *d; } ir[4];
    double xf_lp[2], xf_dl[2][128];
    int xf_i;
    double delay[LOOK][2], req[LOOK], avg[AVG], avg_sum, guard_env, hist[12][2];
    int d_i, h_i, a_i, guard_left;
    unsigned rng;
    double *mix, *tmp;
    UINT32 mix_n;
    float tap[TAPN][2];
    volatile LONG64 tap_w;
    /* told */
    LONG64 changes, cur_id, error_id, played;
    int ended, errors, xruns, opens, neutral;
    double guard_shown;
    double pk[2], sq[2];
    LONG64 sqn;
    wchar_t error[400];
    double pos0;               /* where in the song the deck's first frame is */
    LONG64 ended_id;
} Engine;

static double now_s(void) {
    static LARGE_INTEGER f;
    LARGE_INTEGER t;
    if (!f.QuadPart) QueryPerformanceFrequency(&f);
    QueryPerformanceCounter(&t);
    return (double)t.QuadPart / (double)f.QuadPart;
}

static wchar_t *dupw(const wchar_t *s) {
    if (!s) return NULL;
    size_t n = wcslen(s) + 1;
    wchar_t *r = malloc(n * sizeof(wchar_t));
    if (r) memcpy(r, s, n * sizeof(wchar_t));
    return r;
}

/* ------------------------------------------------------------------ decoding */
static int read_all(Deck *d, void *to, DWORD n) {
    BYTE *p = to;
    while (n) {
        DWORD got = 0;
        if (d->stop || !ReadFile(d->pipe, p, n, &got, NULL) || !got) return 0;
        p += got;
        n -= got;
    }
    return 1;
}

static DWORD WINAPI err_thread(void *arg) {
    Deck *d = arg;
    char buf[256];
    DWORD got;
    while (ReadFile(d->errpipe, buf, sizeof buf, &got, NULL) && got) {
        int room = (int)sizeof d->err - 1 - d->errlen, k = (int)got < room ? (int)got : room;
        if (k > 0) {
            memcpy(d->err + d->errlen, buf, k);
            d->errlen += k;
            d->err[d->errlen] = 0;
        }
    }
    return 0;
}

static int read_header(Deck *d) {
    BYTE h[12], c[8], f[64];
    if (!read_all(d, h, 12) || memcmp(h, "RIFF", 4) || memcmp(h + 8, "WAVE", 4)) return 0;
    for (;;) {
        if (!read_all(d, c, 8)) return 0;
        DWORD n = c[4] | c[5] << 8 | c[6] << 16 | (DWORD)c[7] << 24;
        if (!memcmp(c, "data", 4)) return d->rate > 0;
        if (!memcmp(c, "fmt ", 4)) {
            if (n < 16 || n > sizeof f || !read_all(d, f, n)) return 0;
            d->ch = f[2] | f[3] << 8;
            d->rate = f[4] | f[5] << 8 | f[6] << 16 | (int)f[7] << 24;
            if ((f[14] | f[15] << 8) != 64 || d->ch < 1 || d->ch > 16 || d->rate < 2000 || d->rate > 3200000) return 0;
        } else {
            if (n > 1 << 24) return 0;
            n += n & 1;
            while (n) {
                DWORD k = n < sizeof f ? n : sizeof f;
                if (!read_all(d, f, k)) return 0;
                n -= k;
            }
        }
    }
}

/* two channels out of any number, the usual way */
static void to_stereo(const double *in, int ch, double *out, int n) {
    const double h = 0.70710678118654752;
    if (ch == 2) { memcpy(out, in, (size_t)n * 16); return; }
    for (int i = 0; i < n; i++, in += ch, out += 2) {
        double l, r;
        if (ch == 1) { l = r = in[0]; }
        else {
            l = in[0]; r = in[1];
            double k = 1.0;
            if (ch == 3) { l += h * in[2]; r += h * in[2]; k += h; }
            else if (ch == 4) { l += h * in[2]; r += h * in[3]; k += h; }
            else if (ch == 5) { l += h * in[2] + h * in[3]; r += h * in[2] + h * in[4]; k += 2 * h; }
            else {
                l += h * in[2] + h * in[4]; r += h * in[2] + h * in[5]; k += 2 * h;
                if (ch >= 8) { l += h * in[6]; r += h * in[7]; k += h; }
            }
            l /= k; r /= k;
        }
        out[0] = l; out[1] = r;
    }
}

static DWORD WINAPI read_thread(void *arg) {
    Deck *d = arg;
    int ok = read_header(d);
    if (ok) {
        d->cap = (LONG64)d->rate * 16;
        d->ring = malloc((size_t)d->cap * 16);
        if (d->end > 0) {
            LONG64 a = llround((d->begin + d->start) * d->rate), b = llround(d->end * d->rate);
            d->limit = (LONG64)((double)(b - a) / d->speed);
            if (d->limit < 0) d->limit = 0;
        }
        ok = d->ring != NULL;
    }
    if (ok) {
        int bytes = d->ch * 8, have = 0, room = 4096;
        BYTE *in = malloc((size_t)room * bytes + 64);
        double *st = malloc((size_t)room * 16);
        LONG64 told = 0;
        while (in && st && !d->stop) {
            DWORD got = 0;
            if (d->limit >= 0 && d->wr >= d->limit) break;
            if (!ReadFile(d->pipe, in + have, (DWORD)(room * bytes - have), &got, NULL) || !got) break;
            have += (int)got;
            int n = have / bytes;
            if (d->limit >= 0 && d->wr + n > d->limit) n = (int)(d->limit - d->wr);
            to_stereo((double *)in, d->ch, st, n);
            for (int i = 0; i < n && !d->stop;) {
                LONG64 space = d->cap - (d->wr - d->rd);
                if (space <= 0) { Sleep(8); continue; }
                LONG64 at = d->wr % d->cap, k = n - i;
                if (k > space) k = space;
                if (k > d->cap - at) k = d->cap - at;
                memcpy(d->ring + at * 2, st + i * 2, (size_t)k * 16);
                MemoryBarrier();
                InterlockedAdd64(&d->wr, k);
                i += (int)k;
                if (!told && d->wr >= d->rate / 8) { told = 1; InterlockedExchange(&d->ready, 1); }
            }
            int used = have / bytes * bytes;
            memmove(in, in + used, have - used);
            have -= used;
        }
        free(in);
        free(st);
    }
    if (!ok || (!d->wr && !d->stop && !(d->limit == 0))) InterlockedExchange(&d->failed, 1);
    InterlockedExchange(&d->eof, 1);
    InterlockedExchange(&d->ready, 1);
    return 0;
}

static void deck_free(Deck *d) {
    if (!d) return;
    InterlockedExchange(&d->stop, 1);
    if (d->proc) TerminateProcess(d->proc, 1);
    if (d->thread) {
        for (int i = 0; i < 400 && WaitForSingleObject(d->thread, 10) == WAIT_TIMEOUT; i++) CancelSynchronousIo(d->thread);
        CloseHandle(d->thread);
    }
    if (d->errthread) {
        for (int i = 0; i < 200 && WaitForSingleObject(d->errthread, 10) == WAIT_TIMEOUT; i++) CancelSynchronousIo(d->errthread);
        CloseHandle(d->errthread);
    }
    if (d->pipe) CloseHandle(d->pipe);
    if (d->errpipe) CloseHandle(d->errpipe);
    if (d->proc) CloseHandle(d->proc);
    if (d->job) CloseHandle(d->job);
    free(d->ring);
    free(d->path);
    free(d);
}

static Deck *deck_open(Engine *e, const Cmd *c, double start, int resample) {
    Deck *d = calloc(1, sizeof *d);
    if (!d) return NULL;
    d->path = dupw(c->path);
    d->begin = c->begin; d->end = c->end; d->start = start; d->gain = c->gain; d->id = c->id; d->limit = -1;
    d->resample = resample;
    AcquireSRWLockShared(&e->lock);
    d->speed = e->speed;
    wchar_t filter[400];
    wcscpy(filter, e->filter);
    ReleaseSRWLockShared(&e->lock);
    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    HANDLE w = NULL, ew = NULL, nul = INVALID_HANDLE_VALUE;
    size_t n = wcslen(d->path) + wcslen(e->ffmpeg) + 1200;
    wchar_t *cmd = malloc(n * sizeof(wchar_t)), af[600] = L"", ss[64] = L"";
    if (d->begin + start > 0) swprintf(ss, 64, L"-ss %.6f", d->begin + start);
    if (filter[0] && resample) swprintf(af, 600, L"-af \"%ls,aresample=%d:resampler=soxr:precision=28\"", filter, resample);
    else if (filter[0]) swprintf(af, 600, L"-af \"%ls\"", filter);
    else if (resample) swprintf(af, 600, L"-af \"aresample=%d:resampler=soxr:precision=28\"", resample);
    swprintf(cmd, n, L"\"%ls\" -nostdin -hide_banner -v error -protocol_whitelist file,pipe %ls -i \"file:%ls\" -map 0:a:0 -vn -sn -dn "
             L"-map_metadata -1 %ls -c:a pcm_f64le -bitexact -f wav pipe:1", e->ffmpeg, ss, d->path, af);
    STARTUPINFOEXW si = {0};
    PROCESS_INFORMATION pi = {0};
    int ok = CreatePipe(&d->pipe, &w, &sa, 1 << 20) && CreatePipe(&d->errpipe, &ew, &sa, 1 << 14);
    if (ok) {
        SetHandleInformation(d->pipe, HANDLE_FLAG_INHERIT, 0);
        SetHandleInformation(d->errpipe, HANDLE_FLAG_INHERIT, 0);
        nul = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_EXISTING, 0, NULL);
        /* only these three handles go to the new process: one that kept another's pipe open would keep it from ending */
        HANDLE give[3] = {w, ew, nul};
        SIZE_T sz = 0;
        InitializeProcThreadAttributeList(NULL, 1, 0, &sz);
        LPPROC_THREAD_ATTRIBUTE_LIST al = malloc(sz);
        si.StartupInfo.cb = sizeof si;
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        si.StartupInfo.hStdInput = nul;
        si.StartupInfo.hStdOutput = w;
        si.StartupInfo.hStdError = ew;
        ok = al && InitializeProcThreadAttributeList(al, 1, 0, &sz)
             && UpdateProcThreadAttribute(al, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, give, sizeof give, NULL, NULL);
        if (ok) {
            si.lpAttributeList = al;
            ok = CreateProcessW(e->ffmpeg, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED | EXTENDED_STARTUPINFO_PRESENT,
                                NULL, NULL, &si.StartupInfo, &pi);
            DeleteProcThreadAttributeList(al);
        }
        free(al);
    }
    if (ok) {
        d->proc = pi.hProcess;
        d->job = CreateJobObjectW(NULL, NULL);  /* it ends when Lyrelight does, however that happens */
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION li = {0};
        li.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (d->job) {
            SetInformationJobObject(d->job, JobObjectExtendedLimitInformation, &li, sizeof li);
            AssignProcessToJobObject(d->job, pi.hProcess);
        }
        ResumeThread(pi.hThread);
        CloseHandle(pi.hThread);
    } else {
        _snprintf(d->err, sizeof d->err - 1, "ffmpeg couldn't be started (%lu)", GetLastError());
        d->failed = d->eof = d->ready = 1;
    }
    if (w) CloseHandle(w);
    if (ew) CloseHandle(ew);
    if (nul != INVALID_HANDLE_VALUE) CloseHandle(nul);
    free(cmd);
    if (ok) {
        d->errthread = CreateThread(NULL, 0, err_thread, d, 0, NULL);
        d->thread = CreateThread(NULL, 0, read_thread, d, 0, NULL);
        if (d->thread) SetThreadPriority(d->thread, THREAD_PRIORITY_ABOVE_NORMAL);
        else d->failed = d->eof = d->ready = 1;
    }
    return d;
}

/* ------------------------------------------------------------------ the equalizer's filters (Robert Bristow-Johnson's) */
static Biquad biquad(int type, double f, double g, double q, double rate) {
    Biquad r = {1, 0, 0, 0, 0};
    if (f <= 0 || f >= rate * 0.499 || q <= 0) return r;
    double A = pow(10, g / 40), w = 2 * PI * f / rate, c = cos(w), s = sin(w), al = s / (2 * q), a0, sa = 2 * sqrt(A) * al;
    switch (type) {
    case 1: /* low shelf */
        a0 = (A + 1) + (A - 1) * c + sa;
        r.b0 = A * ((A + 1) - (A - 1) * c + sa); r.b1 = 2 * A * ((A - 1) - (A + 1) * c); r.b2 = A * ((A + 1) - (A - 1) * c - sa);
        r.a1 = -2 * ((A - 1) + (A + 1) * c); r.a2 = (A + 1) + (A - 1) * c - sa;
        break;
    case 2: /* high shelf */
        a0 = (A + 1) - (A - 1) * c + sa;
        r.b0 = A * ((A + 1) + (A - 1) * c + sa); r.b1 = -2 * A * ((A - 1) + (A + 1) * c); r.b2 = A * ((A + 1) + (A - 1) * c - sa);
        r.a1 = 2 * ((A - 1) - (A + 1) * c); r.a2 = (A + 1) - (A - 1) * c - sa;
        break;
    case 3: /* low pass */
        a0 = 1 + al;
        r.b0 = r.b2 = (1 - c) / 2; r.b1 = 1 - c; r.a1 = -2 * c; r.a2 = 1 - al;
        break;
    case 4: /* high pass */
        a0 = 1 + al;
        r.b0 = r.b2 = (1 + c) / 2; r.b1 = -(1 + c); r.a1 = -2 * c; r.a2 = 1 - al;
        break;
    case 5: /* a peak whose width is given in octaves, as FFmpeg's equalizer has it */
        al = s * sinh(log(2) / 2 * q * w / s);
        /* fall through */
    default: /* peak */
        a0 = 1 + al / A;
        r.b0 = 1 + al * A; r.b1 = -2 * c; r.b2 = 1 - al * A; r.a1 = -2 * c; r.a2 = 1 - al / A;
    }
    r.b0 /= a0; r.b1 /= a0; r.b2 /= a0; r.a1 /= a0; r.a2 /= a0;
    return r;
}

static void eq_prepare(EqRun *r, const EqSet *s, int rate) {
    memset(r, 0, sizeof *r);
    r->rate = rate;
    r->pre = pow(10, s->pre / 20);
    for (int i = 0; i < s->n; i++)
        if (s->g[i] != 0 || s->type[i] == 3 || s->type[i] == 4) r->c[r->n++] = biquad((int)s->type[i], s->f[i], s->g[i], s->q[i], rate);
    if (!r->n && s->pre == 0) r->pre = 1;
}

static inline void eq_run(EqRun *r, double *l, double *rr) {
    double v[2] = {*l * r->pre, *rr * r->pre};
    for (int i = 0; i < r->n; i++) {
        const Biquad *b = &r->c[i];
        for (int k = 0; k < 2; k++) {
            double x = v[k], *z = r->z[i][k], y = b->b0 * x + z[0];
            z[0] = b->b1 * x - b->a1 * y + z[1];
            z[1] = b->b2 * x - b->a2 * y;
            v[k] = y;
        }
    }
    *l = v[0];
    *rr = v[1];
}

/* ------------------------------------------------------------------ rendering */
/* ITU-R BS.1770's interpolation, for peaks between the samples */
static const double TP[4][12] = {
    {0.0017089843750, 0.0109863281250, -0.0196533203125, 0.0332031250000, -0.0594482421875, 0.1373291015625, 0.9721679687500, -0.1022949218750, 0.0476074218750, -0.0266113281250, 0.0148925781250, -0.0083007812500},
    {-0.0291748046875, 0.0292968750000, -0.0517578125000, 0.0891113281250, -0.1665039062500, 0.4650878906250, 0.7797851562500, -0.2003173828125, 0.1015625000000, -0.0582275390625, 0.0330810546875, -0.0189208984375},
    {-0.0189208984375, 0.0330810546875, -0.0582275390625, 0.1015625000000, -0.2003173828125, 0.7797851562500, 0.4650878906250, -0.1665039062500, 0.0891113281250, -0.0517578125000, 0.0292968750000, -0.0291748046875},
    {-0.0083007812500, 0.0148925781250, -0.0266113281250, 0.0476074218750, -0.1022949218750, 0.9721679687500, 0.1373291015625, -0.0594482421875, 0.0332031250000, -0.0196533203125, 0.0109863281250, 0.0017089843750}};

static LONG64 avail(Deck *d) { return d ? d->wr - d->rd : 0; }

/* takes up to n frames out of a deck, adding them with a gain that goes from a to b */
static int take(Deck *d, double *out, int n, double a, double b, int add) {
    LONG64 have = avail(d);
    if (n > have) n = (int)have;
    double g = d->gain;
    for (int i = 0; i < n; i++) {
        const double *s = d->ring + ((d->rd + i) % d->cap) * 2;
        double k = a == b ? a * g : (a + (b - a) * (double)i / n) * g;
        if (add) { out[i * 2] += s[0] * k; out[i * 2 + 1] += s[1] * k; }
        else if (k == 1.0) { out[i * 2] = s[0]; out[i * 2 + 1] = s[1]; }
        else { out[i * 2] = s[0] * k; out[i * 2 + 1] = s[1] * k; }
    }
    MemoryBarrier();
    InterlockedAdd64(&d->rd, n);
    return n;
}

static void bury(Engine *e, Deck *d) {
    if (!d) return;
    for (int i = 0; i < 64; i++)
        if (!e->dead[i]) { e->dead[i] = d; return; }
}

static void mix_decks(Engine *e, double *out, UINT32 n) {
    UINT32 at = 0;
    int clean = 1;
    memset(out, 0, (size_t)n * 16);
    int pausing = e->want_pause;
    while (at < n) {
        if (pausing && e->pause_gain <= 0) { InterlockedExchange(&e->paused, 1); break; }
        if (!pausing) InterlockedExchange(&e->paused, 0);
        Deck *d = e->cur;
        if (!d) break;
        int k = (int)(n - at), fade = e->out_rate / 100;
        /* the end is near and the songs overlap */
        if (e->xfade > 0 && d->eof && !e->old && e->next && e->next->ready && !e->next->failed && e->next->rate == d->rate && !pausing) {
            LONG64 left = avail(d), xf = (LONG64)(e->xfade * d->rate);
            if (left <= xf && left > fade && avail(e->next) > fade) {
                e->old = d; e->cur = e->next; e->next = NULL;
                e->fade_at = 0; e->fade_len = left;
                e->changes++; e->cur_id = e->cur->id; e->pos0 = e->cur->start;
                continue;
            }
        }
        double p0 = e->pause_gain, p1 = p0;
        if (pausing || p0 < 1) {
            if (k > fade) k = fade;
            double step = (double)k / fade;
            p1 = pausing ? p0 - step : p0 + step;
            if (p1 < 0) p1 = 0;
            if (p1 > 1) p1 = 1;
            clean = 0;
        }
        double a = 1, b = 1;
        if (e->old || e->fade_in < 1) {
            clean = 0;
            LONG64 len = e->fade_len > 0 ? e->fade_len : fade;
            if (k > len - e->fade_at) k = (int)(len - e->fade_at);
            if (k > 512) k = 512;
            if (k < 1) k = 1;
            double x0 = (double)e->fade_at / len, x1 = (double)(e->fade_at + k) / len;
            a = sin(x0 * PI / 2); b = sin(x1 * PI / 2);
            if (x1 >= 1) b = 1;
        }
        LONG64 have = avail(d);
        if (have <= 0) {
            if (d->eof) {
                Deck *nx = e->next;
                if (nx && nx->ready && !nx->failed && nx->rate == e->out_rate && avail(nx) > 0) {
                    e->cur = nx; e->next = NULL;
                    e->changes++; e->cur_id = nx->id; e->pos0 = nx->start;
                    bury(e, d);
                    continue;  /* not one sample between them */
                }
                InterlockedExchange(&e->drained, 1);
            } else {
                e->xruns++;
            }
            break;
        }
        if (k > have) k = (int)have;
        if (e->old || e->fade_in < 1) {
            LONG64 len = e->fade_len > 0 ? e->fade_len : fade;
            double x0 = (double)e->fade_at / len, x1 = (double)(e->fade_at + k) / len;
            b = x1 >= 1 ? 1 : sin(x1 * PI / 2);
            if (e->old) take(e->old, out + at * 2, k, cos(x0 * PI / 2) * p0, x1 >= 1 ? 0 : cos(x1 * PI / 2) * p1, 1);
            take(d, out + at * 2, k, a * p0, b * p1, 1);
            e->fade_at += k;
            if (e->fade_at >= len) {
                bury(e, e->old);
                e->old = NULL;
                e->fade_in = 1;
                e->fade_len = 0;
            }
        } else {
            take(d, out + at * 2, k, p0, p1, 0);
        }
        e->pause_gain = p1;
        if (d->gain != 1.0) clean = 0;
        at += k;
    }
    e->played += at;
    e->neutral = clean;
}

static void dsp(Engine *e, double *buf, UINT32 n) {
    int rate = e->out_rate;
    if (e->eq_seen != e->eq_serial || e->run_rate != rate) {
        int same = e->run_rate == rate;
        EqSet s = e->eq;
        e->eq_seen = e->eq_serial;
        e->run_i ^= 1;
        eq_prepare(&e->run[e->run_i], &s, rate);
        e->run_mix = same ? 0 : 1;
        e->run_rate = rate;
    }
    EqRun *now = &e->run[e->run_i], *was = &e->run[e->run_i ^ 1];
    int eq_on = now->n || now->pre != 1 || e->run_mix < 1;
    double vol = e->volume, bal = e->balance, cf = e->crossfeed;
    int fx_on = rack_on(&e->rack);
    int mono = e->mono, neutral = e->neutral && !eq_on && !fx_on && vol == 1 && e->vol_now == 1 && bal == 0 && cf == 0 && mono == 0;
    double lg = bal > 0 ? 1 - bal : 1, rg = bal < 0 ? 1 + bal : 1, vstep = 1.0 / (rate * 0.03), mstep = 1.0 / (rate * 0.03);
    int dl = (int)(rate * 0.00027);
    if (dl > 127) dl = 127;
    if (dl < 1) dl = 1;
    double lpk = 1 - exp(-2 * PI * 700 / rate);
    const double CEIL = 0.944;  /* -0.5 dB, as peaks between the samples can only be estimated */
    double rel = 1.0 / (rate * 0.12);
    double worst = 1;
    if (eq_on)
        for (UINT32 i = 0; i < n; i++) {
            double l = buf[i * 2], r = buf[i * 2 + 1];
            if (e->run_mix < 1) {
                double l2 = l, r2 = r, m = e->run_mix;
                eq_run(was, &l2, &r2);
                eq_run(now, &l, &r);
                l = l * m + l2 * (1 - m);
                r = r * m + r2 * (1 - m);
                e->run_mix = m + mstep > 1 ? 1 : m + mstep;
            } else {
                eq_run(now, &l, &r);
            }
            buf[i * 2] = l;
            buf[i * 2 + 1] = r;
        }
    if (fx_on) {
        double t0 = now_s();
        rack_run(&e->rack, buf, (int)n, rate, e->cur && !e->want_pause);
        double x = (now_s() - t0) / ((double)n / rate);
        e->rack.load += (x > e->rack.load ? .25 : .03) * (x - e->rack.load);
    } else {
        e->rack.load = 0;
        e->rack.lat = 0;
    }
    for (UINT32 i = 0; i < n; i++) {
        double l = buf[i * 2], r = buf[i * 2 + 1];
        if (!neutral) {
            if (cf > 0) {  /* a little of each side, later and duller, for the other ear */
                int j = (e->xf_i - dl) & 127;
                e->xf_lp[0] += lpk * (e->xf_dl[0][j] - e->xf_lp[0]);
                e->xf_lp[1] += lpk * (e->xf_dl[1][j] - e->xf_lp[1]);
                e->xf_dl[0][e->xf_i] = l;
                e->xf_dl[1][e->xf_i] = r;
                e->xf_i = (e->xf_i + 1) & 127;
                double c = cf * 0.5, k = 1 / (1 + c * 0.6);
                double nl = (l + c * e->xf_lp[1]) * k, nr = (r + c * e->xf_lp[0]) * k;
                l = nl;
                r = nr;
            }
            if (mono == 1) l = r = (l + r) * 0.5;
            else if (mono == 2) { double t = l; l = r; r = t; }
            if (e->vol_now != vol) {
                double dv = vol - e->vol_now;
                e->vol_now = fabs(dv) <= vstep ? vol : e->vol_now + (dv > 0 ? vstep : -vstep);
            }
            l *= e->vol_now * lg;
            r *= e->vol_now * rg;
        }
        /* the peak guard: what's needed now, its minimum ahead, smoothly */
        double need = 1;
        if (!neutral) {
            e->hist[e->h_i][0] = l;
            e->hist[e->h_i][1] = r;
            double top = fabs(l) > fabs(r) ? fabs(l) : fabs(r);
            if (top > 0.5)
                for (int ph = 0; ph < 4; ph++) {
                    double sl = 0, sr = 0;
                    for (int t = 0, j = e->h_i; t < 12; t++, j = j ? j - 1 : 11) { sl += TP[ph][t] * e->hist[j][0]; sr += TP[ph][t] * e->hist[j][1]; }
                    sl = fabs(sl); sr = fabs(sr);
                    if (sl > top) top = sl;
                    if (sr > top) top = sr;
                }
            e->h_i = e->h_i == 11 ? 0 : e->h_i + 1;
            if (top > CEIL) need = CEIL / top;
        }
        int di = e->d_i;
        double ol = e->delay[di][0], or_ = e->delay[di][1], g = 1;
        if (e->avg_sum != AVG) {  /* the mean of what was needed since this frame came in: never more than it needed itself */
            if (!e->a_i) { double s = 0; for (int j = 0; j < AVG; j++) s += e->avg[j]; e->avg_sum = s; }
            g = e->avg_sum / AVG;
            if (g > 1) g = 1;
            if (g < worst) worst = g;
        }
        e->delay[di][0] = l;
        e->delay[di][1] = r;
        e->req[di] = need;
        double lo = 1;
        if (need < 1) e->guard_left = LOOK;
        if (e->guard_left > 0) {
            e->guard_left--;
            for (int j = 0; j < LOOK; j++) if (e->req[j] < lo) lo = e->req[j];
        }
        if (lo < e->guard_env) e->guard_env = lo;
        else if (e->guard_env < 1) { e->guard_env += rel; if (e->guard_env > lo) e->guard_env = lo; }
        e->avg_sum += e->guard_env - e->avg[e->a_i];
        e->avg[e->a_i] = e->guard_env;
        e->a_i = (e->a_i + 1) & (AVG - 1);
        e->d_i = di + 1 == LOOK ? 0 : di + 1;
        if (g != 1) { ol *= g; or_ *= g; }
        buf[i * 2] = ol;
        buf[i * 2 + 1] = or_;
        double a0 = fabs(ol), a1 = fabs(or_);
        if (a0 > e->pk[0]) e->pk[0] = a0;
        if (a1 > e->pk[1]) e->pk[1] = a1;
        e->sq[0] += ol * ol;
        e->sq[1] += or_ * or_;
        LONG64 w = e->tap_w++;
        e->tap[w & (TAPN - 1)][0] = (float)ol;
        e->tap[w & (TAPN - 1)][1] = (float)or_;
    }
    e->sqn += n;
    e->guard_shown = worst < e->guard_shown ? worst : e->guard_shown + (1 - e->guard_shown) * 0.1;
    e->neutral = neutral;
}

static double tpdf(Engine *e) {
    e->rng = e->rng * 1664525u + 1013904223u;
    double a = (double)(e->rng >> 8) / 16777216.0;
    e->rng = e->rng * 1664525u + 1013904223u;
    return a - (double)(e->rng >> 8) / 16777216.0;
}

static void convert(Engine *e, const double *in, BYTE *out, UINT32 n) {
    int ch = e->out_ch, bytes = e->bytes;
    if (e->out_float) {
        float *o = (float *)out;
        for (UINT32 i = 0; i < n; i++)
            for (int c = 0; c < ch; c++) *o++ = ch == 1 ? (float)((in[i * 2] + in[i * 2 + 1]) * 0.5) : c < 2 ? (float)in[i * 2 + c] : 0.0f;
        return;
    }
    double scale = ldexp(1.0, e->out_valid - 1), top = scale - 1;
    int shift = e->out_bits - e->out_valid, dither = !e->neutral && e->out_valid < 32;
    for (UINT32 i = 0; i < n; i++)
        for (int c = 0; c < ch; c++) {
            double v = ch == 1 ? (in[i * 2] + in[i * 2 + 1]) * 0.5 : c < 2 ? in[i * 2 + c] : 0.0;
            v *= scale;
            if (dither && v != 0) v += tpdf(e);
            v = floor(v + 0.5);
            if (v > top) v = top;
            if (v < -scale) v = -scale;
            INT32 s = (INT32)((UINT32)(INT32)v << shift);
            if (bytes == 2) { *(INT16 *)out = (INT16)s; }
            else if (bytes == 3) { out[0] = (BYTE)s; out[1] = (BYTE)(s >> 8); out[2] = (BYTE)(s >> 16); }
            else { *(INT32 *)out = s; }
            out += bytes;
        }
}

static void produce(Engine *e, BYTE *to, UINT32 n) {
    AcquireSRWLockExclusive(&e->lock);
    mix_decks(e, e->mix, n);
    dsp(e, e->mix, n);
    ReleaseSRWLockExclusive(&e->lock);
    convert(e, e->mix, to, n);
}

static DWORD WINAPI render_thread(void *arg) {
    Engine *e = arg;
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    _mm_setcsr(_mm_getcsr() | 0x8040);  /* numbers too small to matter are nothing: working with them would take a hundred times as long */
    HMODULE av = LoadLibraryW(L"avrt.dll");
    AvSet set = av ? (AvSet)(void *)GetProcAddress(av, "AvSetMmThreadCharacteristicsW") : NULL;
    AvRevert rev = av ? (AvRevert)(void *)GetProcAddress(av, "AvRevertMmThreadCharacteristics") : NULL;
    DWORD ti = 0;
    HANDLE mm = set ? set(L"Pro Audio", &ti) : NULL;
    if (!mm) SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_TIME_CRITICAL);
    if (e->kind == OUT_FILE || e->kind == OUT_NULL) {
        UINT32 n = e->out_rate / 100;
        BYTE *b = malloc((size_t)n * e->out_ch * e->bytes);
        double t0 = now_s();
        LONG64 done = 0;
        int tail = 0;
        while (b && !e->render_stop) {
            if (e->kind == OUT_FILE) {
                AcquireSRWLockShared(&e->lock);
                Deck *d = e->cur;
                int wait = !d || (avail(d) < n && !d->eof) || (d->eof && avail(d) < n && e->next && !e->next->ready) || (d->eof && e->next_req && !e->next);
                int over = d && d->eof && !avail(d) && !e->next && !e->next_req && e->drained;
                int held = e->want_pause && e->pause_gain <= 0;
                ReleaseSRWLockShared(&e->lock);
                if (!over) tail = 0;
                if (wait || held || (over && tail++ >= 1)) { Sleep(1); continue; }  /* what the peak guard still holds comes out, too */
            } else {
                double ahead = (double)done / e->out_rate - (now_s() - t0);
                if (ahead > 0.02) { Sleep((DWORD)(ahead * 1000 - 10)); continue; }
            }
            produce(e, b, n);
            done += n;
            if (e->fout) fwrite(b, (size_t)e->out_ch * e->bytes, n, e->fout);
        }
        free(b);
    } else {
        BYTE *p;
        UINT32 pad;
        HRESULT hr = S_OK;
        while (!e->render_stop) {
            DWORD w = WaitForSingleObject(e->event, 1000);
            if (e->render_stop) break;
            UINT32 n = e->buf_frames;
            if (e->kind == OUT_SHARED) {
                hr = IAudioClient_GetCurrentPadding(e->client, &pad);
                if (FAILED(hr)) break;
                n -= pad;
                InterlockedExchange64(&e->latency, pad);
            } else {
                InterlockedExchange64(&e->latency, (LONG64)e->buf_frames);
                if (w == WAIT_TIMEOUT) continue;
            }
            if (!n) continue;
            hr = IAudioRenderClient_GetBuffer(e->rc, n, &p);
            if (FAILED(hr)) break;
            produce(e, p, n);
            hr = IAudioRenderClient_ReleaseBuffer(e->rc, n, 0);
            if (FAILED(hr)) break;
        }
        if (FAILED(hr)) InterlockedExchange(&e->lost, 1);
    }
    if (mm && rev) rev(mm);
    if (av) FreeLibrary(av);
    CoUninitialize();
    return 0;
}

/* ------------------------------------------------------------------ devices */
static IMMDevice *find_device(Engine *e) {
    IMMDevice *d = NULL;
    if (!e->en && FAILED(CoCreateInstance(&EG_CLSID_Enum, NULL, CLSCTX_ALL, &EG_IID_Enum, (void **)&e->en))) return NULL;
    if (e->dev_id[0] && SUCCEEDED(IMMDeviceEnumerator_GetDevice(e->en, e->dev_id, &d))) {
        DWORD st = 0;
        if (SUCCEEDED(IMMDevice_GetState(d, &st)) && st == DEVICE_STATE_ACTIVE) return d;
        IMMDevice_Release(d);
        d = NULL;
    }
    if (FAILED(IMMDeviceEnumerator_GetDefaultAudioEndpoint(e->en, eRender, eMultimedia, &d))) return NULL;
    return d;
}

static void device_name(IMMDevice *d, wchar_t *out, int cap) {
    IPropertyStore *ps = NULL;
    out[0] = 0;
    if (SUCCEEDED(IMMDevice_OpenPropertyStore(d, STGM_READ, &ps))) {
        PROPVARIANT v;
        memset(&v, 0, sizeof v);
        if (SUCCEEDED(IPropertyStore_GetValue(ps, &EG_NAME, &v)) && v.vt == VT_LPWSTR && v.pwszVal) {
            wcsncpy(out, v.pwszVal, cap - 1);
            out[cap - 1] = 0;
            CoTaskMemFree(v.pwszVal);
        }
        IPropertyStore_Release(ps);
    }
}

static void wfx(WAVEFORMATEXTENSIBLE *w, int rate, int bits, int valid, int flt) {
    memset(w, 0, sizeof *w);
    w->Format.wFormatTag = WAVE_FORMAT_EXTENSIBLE;
    w->Format.nChannels = 2;
    w->Format.nSamplesPerSec = rate;
    w->Format.wBitsPerSample = (WORD)bits;
    w->Format.nBlockAlign = (WORD)(bits / 8 * 2);
    w->Format.nAvgBytesPerSec = rate * w->Format.nBlockAlign;
    w->Format.cbSize = 22;
    w->Samples.wValidBitsPerSample = (WORD)valid;
    w->dwChannelMask = 3;
    w->SubFormat = flt ? EG_FLOAT : EG_PCM;
}

static const int FORMATS[][3] = {{32, 32, 0}, {32, 24, 0}, {24, 24, 0}, {16, 16, 0}, {32, 32, 1}};

static int exclusive_format(IAudioClient *c, int rate, WAVEFORMATEXTENSIBLE *w) {
    for (int i = 0; i < 5; i++) {
        wfx(w, rate, FORMATS[i][0], FORMATS[i][1], FORMATS[i][2]);
        if (IAudioClient_IsFormatSupported(c, AUDCLNT_SHAREMODE_EXCLUSIVE, (WAVEFORMATEX *)w, NULL) == S_OK) return 1;
    }
    return 0;
}

static void output_close(Engine *e) {
    if (e->render) {
        InterlockedExchange(&e->render_stop, 1);
        if (e->event) SetEvent(e->event);
        WaitForSingleObject(e->render, 5000);
        CloseHandle(e->render);
        e->render = NULL;
    }
    if (e->client) { IAudioClient_Stop(e->client); }
    if (e->rc) { IAudioRenderClient_Release(e->rc); e->rc = NULL; }
    if (e->client) { IAudioClient_Release(e->client); e->client = NULL; }
    if (e->event) { CloseHandle(e->event); e->event = NULL; }
    if (e->fout) { fclose(e->fout); e->fout = NULL; }
    InterlockedExchange(&e->opened, 0);
    InterlockedExchange64(&e->latency, 0);
}

static int start_render(Engine *e, UINT32 n) {
    if (e->mix_n < n) {
        free(e->mix);
        e->mix = malloc((size_t)n * 16);
        e->mix_n = e->mix ? n : 0;
    }
    if (!e->mix) return 0;
    AcquireSRWLockExclusive(&e->lock);  /* nothing renders now; the enhancements are made anew for this rate */
    for (int i = 0; i < e->rack.n; i++) {
        Fx *f = e->rack.f[i];
        if (f->rate == e->out_rate) continue;
        Fx *g = fx_new(f->id, f->type, f->to, e->out_rate, f);
        if (g) { g->on = g->on_to = f->on_to; e->rack.f[i] = g; fx_free(f); }
    }
    ReleaseSRWLockExclusive(&e->lock);
    e->render_stop = e->lost = e->drained = 0;
    e->opens++;
    e->render = CreateThread(NULL, 0, render_thread, e, 0, NULL);
    if (!e->render) return 0;
    InterlockedExchange(&e->opened, 1);
    e->silent_since = 0;
    return 1;
}

/* Opens the output for songs of this rate. In shared mode the device keeps its own. */
static int output_open(Engine *e, int rate) {
    output_close(e);
    if (e->kind >= OUT_NULL) {
        e->out_rate = rate ? rate : 48000;
        e->out_ch = 2; e->out_bits = e->out_valid = 32; e->out_float = 0; e->bytes = 4;
        wcscpy(e->dev_name, e->kind == OUT_FILE ? L"File" : L"None");
        if (e->file[0]) e->fout = _wfopen(e->file, L"ab");
        return start_render(e, e->out_rate / 100 + 16);
    }
    IMMDevice *d = find_device(e);
    if (!d) return 0;
    wchar_t *id = NULL;
    if (SUCCEEDED(IMMDevice_GetId(d, &id))) { wcsncpy(e->cur_dev, id, 299); CoTaskMemFree(id); }
    device_name(d, e->dev_name, 160);
    HRESULT hr = IMMDevice_Activate(d, &EG_IID_Client, CLSCTX_ALL, NULL, (void **)&e->client);
    WAVEFORMATEXTENSIBLE w;
    int ok = 0;
    if (SUCCEEDED(hr) && e->kind == OUT_EXCLUSIVE) {
        REFERENCE_TIME def = 0, mn = 0;
        if (exclusive_format(e->client, rate, &w) && SUCCEEDED(IAudioClient_GetDevicePeriod(e->client, &def, &mn))) {
            hr = IAudioClient_Initialize(e->client, AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, def, def, (WAVEFORMATEX *)&w, NULL);
            if (hr == AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED) {
                UINT32 f = 0;
                IAudioClient_GetBufferSize(e->client, &f);
                IAudioClient_Release(e->client);
                e->client = NULL;
                def = (REFERENCE_TIME)(10000.0 * 1000 / rate * f + 0.5);
                hr = IMMDevice_Activate(d, &EG_IID_Client, CLSCTX_ALL, NULL, (void **)&e->client);
                if (SUCCEEDED(hr))
                    hr = IAudioClient_Initialize(e->client, AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, def, def, (WAVEFORMATEX *)&w, NULL);
            }
            ok = SUCCEEDED(hr);
            e->out_rate = rate; e->out_ch = 2; e->out_bits = w.Format.wBitsPerSample; e->out_valid = w.Samples.wValidBitsPerSample;
            e->out_float = IsEqualGUID(&w.SubFormat, &EG_FLOAT);
        }
    } else if (SUCCEEDED(hr)) {
        WAVEFORMATEX *mixf = NULL;
        hr = IAudioClient_GetMixFormat(e->client, &mixf);
        if (SUCCEEDED(hr)) {
            hr = IAudioClient_Initialize(e->client, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_EVENTCALLBACK, 800000, 0, mixf, NULL);
            ok = SUCCEEDED(hr) && mixf->wBitsPerSample == 32;
            e->out_rate = mixf->nSamplesPerSec; e->out_ch = mixf->nChannels; e->out_bits = e->out_valid = 32; e->out_float = 1;
            CoTaskMemFree(mixf);
        }
    }
    IMMDevice_Release(d);
    e->bytes = e->out_bits / 8;
    if (ok) {
        e->event = CreateEventW(NULL, FALSE, FALSE, NULL);
        ok = e->event && SUCCEEDED(IAudioClient_SetEventHandle(e->client, e->event)) && SUCCEEDED(IAudioClient_GetBufferSize(e->client, &e->buf_frames))
             && SUCCEEDED(IAudioClient_GetService(e->client, &EG_IID_Render, (void **)&e->rc));
        if (ok) {
            BYTE *p;
            if (SUCCEEDED(IAudioRenderClient_GetBuffer(e->rc, e->buf_frames, &p))) IAudioRenderClient_ReleaseBuffer(e->rc, e->buf_frames, AUDCLNT_BUFFERFLAGS_SILENT);
            ok = start_render(e, e->buf_frames + 16) && SUCCEEDED(IAudioClient_Start(e->client));
        }
    }
    if (!ok) output_close(e);
    return ok;
}

/* Which rate a deck has to be decoded at: 0, its own. */
static int wanted_rate(Engine *e) {
    if (e->kind != OUT_SHARED) return 0;
    if (e->opened) return e->out_rate;
    int rate = 0;
    IMMDevice *d = find_device(e);
    if (d) {
        IAudioClient *c = NULL;
        WAVEFORMATEX *m = NULL;
        if (SUCCEEDED(IMMDevice_Activate(d, &EG_IID_Client, CLSCTX_ALL, NULL, (void **)&c))) {
            if (SUCCEEDED(IAudioClient_GetMixFormat(c, &m))) { rate = m->nSamplesPerSec; CoTaskMemFree(m); }
            IAudioClient_Release(c);
        }
        IMMDevice_Release(d);
    }
    return rate;
}

/* In exclusive mode: a rate the device takes, the file's own if it does. */
static int device_rate(Engine *e, int rate) {
    if (e->kind != OUT_EXCLUSIVE) return rate;
    int best = 0;
    IMMDevice *d = find_device(e);
    if (d) {
        IAudioClient *c = NULL;
        if (SUCCEEDED(IMMDevice_Activate(d, &EG_IID_Client, CLSCTX_ALL, NULL, (void **)&c))) {
            WAVEFORMATEXTENSIBLE w;
            static const int R[] = {44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000};
            if (exclusive_format(c, rate, &w)) best = rate;
            for (int i = 0; !best && i < 8; i++) if (R[i] >= rate && R[i] % rate == 0 && exclusive_format(c, R[i], &w)) best = R[i];
            for (int i = 7; !best && i >= 0; i--) if (R[i] < rate && rate % R[i] == 0 && exclusive_format(c, R[i], &w)) best = R[i];
            for (int i = 7; !best && i >= 0; i--) if (exclusive_format(c, R[i], &w)) best = R[i];
            IAudioClient_Release(c);
        }
        IMMDevice_Release(d);
    }
    return best;
}

/* ------------------------------------------------------------------ control */
static void fail(Engine *e, LONG64 id, const char *why) {
    AcquireSRWLockExclusive(&e->lock);
    e->error_id = id;
    e->error[0] = 0;
    MultiByteToWideChar(CP_UTF8, 0, why, -1, e->error, 399);
    e->error[399] = 0;
    e->errors++;
    ReleaseSRWLockExclusive(&e->lock);
}

static void cmd_free(Cmd *c) {
    if (!c) return;
    free(c->path);
    free(c->file);
    free(c);
}

static void bury_dead(Engine *e) {
    Deck *list[64];
    int n = 0;
    AcquireSRWLockExclusive(&e->lock);
    for (int i = 0; i < 64; i++) if (e->dead[i]) { list[n++] = e->dead[i]; e->dead[i] = NULL; }
    ReleaseSRWLockExclusive(&e->lock);
    while (n) deck_free(list[--n]);
}

/* the pending deck can sound now */
static void take_over(Engine *e) {
    Deck *d = e->pending;
    if (d->failed) {
        e->pending = NULL;
        fail(e, d->id, d->err[0] ? d->err : "The file can't be read.");
        Deck *c;
        AcquireSRWLockExclusive(&e->lock);
        c = e->cur;
        e->cur = NULL;
        bury(e, c);
        ReleaseSRWLockExclusive(&e->lock);
        deck_free(d);
        return;
    }
    if (!e->opened || e->out_rate != d->rate) {
        int rate = device_rate(e, d->rate);
        if (e->kind == OUT_EXCLUSIVE && rate && rate != d->rate) {  /* the device doesn't take it: converted, as well as can be */
            Cmd c = {0};
            c.path = d->path; c.begin = d->begin; c.end = d->end; c.gain = d->gain; c.id = d->id;
            Deck *n = deck_open(e, &c, d->start, rate);
            e->pending = n;
            deck_free(d);
            return;
        }
        Deck *c;
        output_close(e);
        AcquireSRWLockExclusive(&e->lock);
        c = e->cur;
        e->cur = NULL;
        bury(e, c);
        bury(e, e->old);
        e->old = NULL;
        ReleaseSRWLockExclusive(&e->lock);
        if (!output_open(e, d->rate)) {
            if (now_s() < e->retry_at) return;
            e->retry_at = now_s() + 0.7;
            if (!e->lost) {
                InterlockedExchange(&e->lost, 2);
                fail(e, d->id, e->kind == OUT_EXCLUSIVE ? "The sound device is used by another program, or doesn't allow exclusive mode." : "There's no sound device.");
            }
            return;  /* tried again until there is one */
        }
        if (e->out_rate != d->rate && e->kind == OUT_SHARED) {  /* the device's rate has changed meanwhile */
            Cmd c2 = {0};
            c2.path = d->path; c2.begin = d->begin; c2.end = d->end; c2.gain = d->gain; c2.id = d->id;
            Deck *n = deck_open(e, &c2, d->start, e->out_rate);
            e->pending = n;
            deck_free(d);
            return;
        }
    }
    AcquireSRWLockExclusive(&e->lock);
    e->pending = NULL;
    if (e->old) { bury(e, e->old); e->old = NULL; }
    if (e->cur && !e->paused && !(e->cur->eof && !avail(e->cur))) {
        e->old = e->cur;
        e->fade_at = 0;
        e->fade_len = 0;
        e->fade_in = 0;
    } else {
        bury(e, e->cur);
        e->fade_in = d->start > 0 ? 0 : 1;  /* from the start of a song: as it is, from the first sample */
        e->fade_at = e->fade_len = 0;
    }
    e->cur = d;
    e->cur_id = d->id;
    e->pos0 = d->start;
    InterlockedExchange(&e->drained, 0);
    ReleaseSRWLockExclusive(&e->lock);
    e->silent_since = 0;
}

static void restart_at(Engine *e, double pos) {
    Cmd c = {0};
    AcquireSRWLockShared(&e->lock);
    Deck *d = e->pending ? e->pending : e->cur;
    if (d) { c.path = dupw(d->path); c.begin = d->begin; c.end = d->end; c.gain = d->gain; c.id = d->id; }
    ReleaseSRWLockShared(&e->lock);
    if (!c.path) return;
    Deck *p = e->pending;
    e->pending = NULL;
    deck_free(p);
    if (pos < 0) pos = 0;
    e->pending = deck_open(e, &c, pos, wanted_rate(e));
    free(c.path);
}

static double position(Engine *e) {
    Deck *d = e->cur;
    if (!d) return 0;
    double lat = (double)(e->latency + LOOK + e->rack.lat), p = e->pos0 + ((double)d->rd - lat) / (d->rate ? d->rate : 1) * d->speed;
    return p < e->pos0 ? e->pos0 : p;
}

static DWORD WINAPI control_thread(void *arg) {
    Engine *e = arg;
    CoInitializeEx(NULL, COINIT_MULTITHREADED);
    while (!e->quit) {
        WaitForSingleObject(e->wakeup, e->pending ? 4 : e->cur ? 10 : 100);
        for (;;) {
            AcquireSRWLockExclusive(&e->lock);
            Cmd *c = e->cmds;
            if (c) e->cmds = c->next;
            ReleaseSRWLockExclusive(&e->lock);
            if (!c) break;
            if (c->what == 1) {
                Deck *p = e->pending, *n;
                Cmd *r;
                e->pending = NULL;
                AcquireSRWLockExclusive(&e->lock);
                n = e->next; r = e->next_req;
                e->next = NULL; e->next_req = NULL;
                ReleaseSRWLockExclusive(&e->lock);
                deck_free(p);
                deck_free(n);
                cmd_free(r);
                e->lost = 0;
                e->pending = deck_open(e, c, c->start, wanted_rate(e));
            } else if (c->what == 2) {
                Deck *n;
                Cmd *r;
                AcquireSRWLockExclusive(&e->lock);
                n = e->next; r = e->next_req;
                e->next = NULL; e->next_req = c->path ? c : NULL;
                ReleaseSRWLockExclusive(&e->lock);
                deck_free(n);
                cmd_free(r);
                if (c->path) continue;  /* kept */
            } else if (c->what == 3) {
                restart_at(e, c->start);
            } else if (c->what == 4) {
                Deck *p = e->pending, *n, *d, *o;
                Cmd *r;
                e->pending = NULL;
                output_close(e);
                AcquireSRWLockExclusive(&e->lock);
                d = e->cur; n = e->next; r = e->next_req; o = e->old;
                e->cur = e->next = e->old = NULL; e->next_req = NULL; e->cur_id = 0;
                ReleaseSRWLockExclusive(&e->lock);
                deck_free(p); deck_free(d); deck_free(n); deck_free(o);
                cmd_free(r);
            } else if (c->what == 5 || c->what == 7) {
                double at = position(e);
                if (c->what == 5) {
                    output_close(e);
                    e->kind = c->flag;
                    wcsncpy(e->dev_id, c->path ? c->path : L"", 299);
                    wcsncpy(e->file, c->file ? c->file : L"", 1023);
                }
                e->lost = 0;
                Deck *n;
                AcquireSRWLockExclusive(&e->lock);
                n = e->next;
                e->next = NULL;  /* decoded for the output of before; asked for again below */
                ReleaseSRWLockExclusive(&e->lock);
                if (n) {
                    Cmd *r = calloc(1, sizeof *r);
                    r->path = dupw(n->path); r->begin = n->begin; r->end = n->end; r->gain = n->gain; r->id = n->id;
                    AcquireSRWLockExclusive(&e->lock);
                    if (!e->next_req) { e->next_req = r; r = NULL; }
                    ReleaseSRWLockExclusive(&e->lock);
                    cmd_free(r);
                    deck_free(n);
                }
                if (e->pending) restart_at(e, e->pending->start);
                else if (e->cur) restart_at(e, at);
            }
            cmd_free(c);
        }
        if (e->pending && e->pending->ready) take_over(e);
        bury_dead(e);
        /* the next song is decoded as soon as this one is */
        Cmd *r = NULL;
        AcquireSRWLockExclusive(&e->lock);
        if (e->next_req && !e->next && !e->pending && e->cur && e->cur->eof) { r = e->next_req; e->next_req = NULL; }
        ReleaseSRWLockExclusive(&e->lock);
        if (r) {
            Deck *n = deck_open(e, r, 0, wanted_rate(e));
            AcquireSRWLockExclusive(&e->lock);
            e->next = n;
            ReleaseSRWLockExclusive(&e->lock);
            cmd_free(r);
        }
        if (e->next && e->next->ready && e->next->failed) {
            Deck *n;
            AcquireSRWLockExclusive(&e->lock);
            n = e->next;
            e->next = NULL;
            ReleaseSRWLockExclusive(&e->lock);
            fail(e, n->id, n->err[0] ? n->err : "The file can't be read.");
            deck_free(n);
        }
        if (e->next && e->next->ready && e->kind == OUT_EXCLUSIVE && !e->next->resample && e->next->rate != e->out_rate) {
            int rate = device_rate(e, e->next->rate);
            if (rate && rate != e->next->rate) {  /* not one the device takes */
                Deck *n = e->next;
                Cmd c = {0};
                c.path = n->path; c.begin = n->begin; c.end = n->end; c.gain = n->gain; c.id = n->id;
                Deck *m = deck_open(e, &c, 0, rate);
                AcquireSRWLockExclusive(&e->lock);
                e->next = m;
                ReleaseSRWLockExclusive(&e->lock);
                deck_free(n);
            }
        }
        /* this one is over */
        if (e->drained && e->cur && !e->pending) {
            Deck *n = e->next, *d;
            if (n && !n->ready) {
                /* not decoded yet: the renderer waits for it */
            } else if (n && n->rate != e->out_rate && avail(n)) {  /* another rate: what's in the device is played out first */
                double wait = e->out_rate ? (double)(e->latency + LOOK + e->rack.lat) / e->out_rate : 0;
                if (e->kind != OUT_FILE) Sleep((DWORD)(wait * 1000) + 5);
                AcquireSRWLockExclusive(&e->lock);
                e->next = NULL;
                e->changes++;
                ReleaseSRWLockExclusive(&e->lock);
                e->pending = n;
                take_over(e);
            } else if (!n && !e->next_req) {
                AcquireSRWLockExclusive(&e->lock);
                d = e->cur;
                if (d && d->eof && !avail(d)) {
                    e->ended_id = d->id;
                    e->ended++;
                    e->cur = NULL;
                    e->cur_id = 0;
                    bury(e, d);
                }
                ReleaseSRWLockExclusive(&e->lock);
                InterlockedExchange(&e->drained, 0);
            }
        }
        /* the device has gone, or another one is the usual one now */
        double t = now_s();
        if (e->lost == 1 && t > e->retry_at) {
            e->retry_at = t + 0.5;
            double at = position(e);
            output_close(e);
            e->lost = 0;
            if (e->pending) restart_at(e, e->pending->start);
            else if (e->cur) restart_at(e, at);
        }
        if (e->opened && e->kind <= OUT_EXCLUSIVE && t - e->checked_at > 1) {
            e->checked_at = t;
            IMMDevice *d = find_device(e);
            if (d) {
                wchar_t *id = NULL;
                if (SUCCEEDED(IMMDevice_GetId(d, &id))) {
                    if (wcscmp(id, e->cur_dev) && (e->cur || e->pending) && !e->pending) {
                        double at = position(e);
                        CoTaskMemFree(id);
                        id = NULL;
                        output_close(e);
                        restart_at(e, at);
                    }
                    if (id) CoTaskMemFree(id);
                }
                IMMDevice_Release(d);
            }
        }
        /* paused or over: the device is let go after a while, at once-ish when nobody else can use it */
        int silent = e->opened && e->kind <= OUT_EXCLUSIVE && ((e->paused && e->want_pause) || !e->cur) && !e->pending;
        if (!silent) e->silent_since = 0;
        else if (!e->silent_since) e->silent_since = t;
        else if (t - e->silent_since > (e->kind == OUT_EXCLUSIVE ? 1.0 : 8.0)) {
            output_close(e);
            e->silent_since = 0;
        }
        if (!e->opened && !e->want_pause && e->cur && !e->pending && !e->lost && e->kind <= OUT_NULL) {  /* goes on after a pause */
            if (!output_open(e, e->cur->rate)) { if (t > e->retry_at) { e->retry_at = t + 0.7; InterlockedExchange(&e->lost, 1); } }
            else if (e->out_rate != e->cur->rate) restart_at(e, position(e));
        }
        if (e->opened && e->out_rate && e->cur && !e->pending && e->cur->rate != e->out_rate) restart_at(e, position(e));
    }
    output_close(e);
    deck_free(e->pending);
    deck_free(e->cur);
    deck_free(e->next);
    deck_free(e->old);
    e->pending = e->cur = e->next = e->old = NULL;
    bury_dead(e);
    cmd_free(e->next_req);
    if (e->en) IMMDeviceEnumerator_Release(e->en);
    CoUninitialize();
    return 0;
}

static void push(Engine *e, Cmd *c) {
    c->next = NULL;
    AcquireSRWLockExclusive(&e->lock);
    if (c->what == 3) {  /* only the last of several seeks matters */
        for (Cmd *k = e->cmds; k; k = k->next)
            if (k->what == 3 && !k->next) { k->start = c->start; ReleaseSRWLockExclusive(&e->lock); cmd_free(c); return; }
    }
    Cmd **p = &e->cmds;
    while (*p) p = &(*p)->next;
    *p = c;
    ReleaseSRWLockExclusive(&e->lock);
    SetEvent(e->wakeup);
}

/* ------------------------------------------------------------------ for Python */
API Engine *eg_create(const wchar_t *ffmpeg) {
    Engine *e = calloc(1, sizeof *e);
    if (!e) return NULL;
    wcsncpy(e->ffmpeg, ffmpeg, 1023);
    InitializeSRWLock(&e->lock);
    e->speed = e->volume = e->vol_now = 1;
    e->fade_in = 1;
    e->pause_gain = 1;
    e->guard_env = e->guard_shown = 1;
    e->avg_sum = AVG;
    e->rng = 22695477u;
    for (int i = 0; i < LOOK; i++) e->req[i] = 1;
    for (int i = 0; i < AVG; i++) e->avg[i] = 1;
    e->run[0].pre = e->run[1].pre = 1;
    e->rack.gain = 1;
    e->run_mix = 1;
    e->wakeup = CreateEventW(NULL, FALSE, FALSE, NULL);
    e->control = CreateThread(NULL, 0, control_thread, e, 0, NULL);
    if (!e->control) { free(e); return NULL; }
    return e;
}

API void eg_destroy(Engine *e) {
    if (!e) return;
    InterlockedExchange(&e->quit, 1);
    SetEvent(e->wakeup);
    WaitForSingleObject(e->control, 15000);
    CloseHandle(e->control);
    CloseHandle(e->wakeup);
    while (e->cmds) { Cmd *c = e->cmds; e->cmds = c->next; cmd_free(c); }
    free(e->mix);
    rack_tidy(&e->rack);
    for (int i = 0; i < e->rack.n; i++) fx_free(e->rack.f[i]);
    for (int i = 0; i < 4; i++) free(e->ir[i].d);
    free(e);
}

static Cmd *song(int what, const wchar_t *path, double start, double begin, double end, double gain, LONG64 id) {
    Cmd *c = calloc(1, sizeof *c);
    c->what = what;
    c->path = dupw(path);
    c->start = start; c->begin = begin; c->end = end; c->gain = gain; c->id = id;
    return c;
}

API void eg_play(Engine *e, const wchar_t *path, double start, double begin, double end, double gain, LONG64 id, int paused) {
    InterlockedExchange(&e->want_pause, paused);
    if (paused) e->pause_gain = 0;
    push(e, song(1, path, start, begin, end, gain, id));
}

API void eg_next(Engine *e, const wchar_t *path, double begin, double end, double gain, LONG64 id) { push(e, song(2, path, 0, begin, end, gain, id)); }
API void eg_seek(Engine *e, double t) { push(e, song(3, NULL, t, 0, 0, 1, 0)); }
API void eg_stop(Engine *e) { push(e, song(4, NULL, 0, 0, 0, 1, 0)); }
API void eg_pause(Engine *e, int on) {
    InterlockedExchange(&e->want_pause, on);
    if (!on) { e->silent_since = 0; }
    SetEvent(e->wakeup);
}

API void eg_output(Engine *e, int kind, const wchar_t *device, const wchar_t *file) {
    Cmd *c = calloc(1, sizeof *c);
    c->what = 5;
    c->flag = kind;
    c->path = dupw(device);
    c->file = dupw(file);
    push(e, c);
}

API void eg_volume(Engine *e, double v) { AcquireSRWLockExclusive(&e->lock); e->volume = v; ReleaseSRWLockExclusive(&e->lock); }
API void eg_shape(Engine *e, double balance, int mono, double crossfeed, double xfade) {
    AcquireSRWLockExclusive(&e->lock);
    e->balance = balance < -1 ? -1 : balance > 1 ? 1 : balance;
    e->mono = mono;
    e->crossfeed = crossfeed;
    e->xfade = xfade < 0 ? 0 : xfade > 12 ? 12 : xfade;
    ReleaseSRWLockExclusive(&e->lock);
}

API void eg_gain(Engine *e, LONG64 id, double gain) {
    AcquireSRWLockExclusive(&e->lock);
    if (e->cur && e->cur->id == id) e->cur->gain = gain;
    if (e->next && e->next->id == id) e->next->gain = gain;
    if (e->next_req && e->next_req->id == id) e->next_req->gain = gain;
    ReleaseSRWLockExclusive(&e->lock);
}

API void eg_eq(Engine *e, int n, const double *bands, double pre) {
    AcquireSRWLockExclusive(&e->lock);
    if (n > MAXBANDS) n = MAXBANDS;
    e->eq.n = n;
    e->eq.pre = pre;
    for (int i = 0; i < n; i++, bands += 4) { e->eq.type[i] = bands[0]; e->eq.f[i] = bands[1]; e->eq.g[i] = bands[2]; e->eq.q[i] = bands[3]; }
    InterlockedIncrement(&e->eq_serial);
    ReleaseSRWLockExclusive(&e->lock);
}

static Fx *fx_make(Engine *e, int id, int type, const double *p, int rate) {
    if (type != FX_CONV) return fx_new(id, type, p, rate, NULL);
    Fx like;
    memset(&like, 0, sizeof like);
    double *copy = NULL;
    AcquireSRWLockShared(&e->lock);
    for (int i = 0; i < 4; i++)
        if (e->ir[i].d && e->ir[i].id == id && e->ir[i].rate == rate) {
            copy = malloc(sizeof(double) * 2 * e->ir[i].n);
            if (copy) { memcpy(copy, e->ir[i].d, sizeof(double) * 2 * e->ir[i].n); like.ir_n = e->ir[i].n; like.ir_rate = rate; }
        }
    ReleaseSRWLockShared(&e->lock);
    like.ir = copy;
    Fx *f = fx_new(id, type, p, rate, copy ? &like : NULL);
    free(copy);
    return f;
}

static void fx_bury(Engine *e, Fx **dead, int n) {
    (void)e;
    for (int i = 0; i < n; i++) fx_free(dead[i]);
}

/* The enhancements, in their order: an id each, what it is, FXP settings. Those that are there already go on as they are. */
API int eg_fx(Engine *e, int n, const int *ids, const int *types, const double *settings, int match) {
    Fx *made[FXMAX], *dead[FXMAX * 2];
    int rate, nd, need[FXMAX];
    if (n > FXMAX / 2) n = FXMAX / 2;
    AcquireSRWLockShared(&e->lock);
    rate = e->out_rate ? e->out_rate : 48000;
    for (int i = 0, last = -1; i < n; i++) {
        int at = -1;
        for (int k = 0; k < e->rack.n; k++) if (e->rack.f[k] == rack_find(&e->rack, ids[i], types[i])) at = k;
        need[i] = at < 0 || at < last;
        if (!need[i]) last = at;
    }
    ReleaseSRWLockShared(&e->lock);
    for (int i = 0; i < n; i++) made[i] = need[i] ? fx_make(e, ids[i], types[i], settings + i * FXP, rate) : NULL;
    AcquireSRWLockExclusive(&e->lock);
    rack_place(&e->rack, n, ids, types, settings, made);
    if (e->rack.match != match) { e->rack.match = match; e->rack.in_ms = e->rack.out_ms = 0; }
    nd = e->rack.ndead;
    memcpy(dead, e->rack.dead, sizeof(Fx *) * nd);
    e->rack.ndead = 0;
    ReleaseSRWLockExclusive(&e->lock);
    for (int i = 0; i < n; i++) if (made[i]) fx_free(made[i]);
    fx_bury(e, dead, nd);
    return n;
}

/* The recording a convolver works with, left and right by turns, at this rate. */
API void eg_fx_ir(Engine *e, int id, const double *d, int n, int rate) {
    double *copy = n > 0 ? malloc(sizeof(double) * 2 * n) : NULL, *old = NULL;
    if (copy) memcpy(copy, d, sizeof(double) * 2 * n);
    double p[FXP];
    int there = 0, at = -1;
    AcquireSRWLockExclusive(&e->lock);
    for (int i = 0; i < 4; i++) if (e->ir[i].d && e->ir[i].id == id) at = i;
    for (int i = 0; i < 4 && at < 0; i++) if (!e->ir[i].d) at = i;
    if (at < 0) at = 0;
    old = e->ir[at].d;
    e->ir[at].id = id; e->ir[at].n = copy ? n : 0; e->ir[at].rate = rate; e->ir[at].d = copy;
    for (int i = 0; i < e->rack.n; i++)
        if (e->rack.f[i]->id == id && e->rack.f[i]->type == FX_CONV && e->rack.f[i]->on_to > 0) { there = 1; memcpy(p, e->rack.f[i]->to, sizeof p); }
    int now = e->out_rate ? e->out_rate : 48000;
    ReleaseSRWLockExclusive(&e->lock);
    free(old);
    if (!there) return;
    Fx *f = fx_make(e, id, FX_CONV, p, now);
    AcquireSRWLockExclusive(&e->lock);
    for (int i = 0; f && i < e->rack.n && e->rack.n < FXMAX; i++) {
        Fx *g = e->rack.f[i];
        if (g->id == id && g->type == FX_CONV && g->on_to > 0) {
            g->on_to = 0; g->id = -1;
            f->on = 0; f->on_to = 1;
            memmove(e->rack.f + i + 1, e->rack.f + i, sizeof(Fx *) * (e->rack.n - i));
            e->rack.f[i] = f;
            e->rack.n++;
            f = NULL;
        }
    }
    ReleaseSRWLockExclusive(&e->lock);
    fx_free(f);
}

/* For tests: one alone, on a piece of sound. Says whether it went well. */
API int eg_fx_test(int type, const double *p, double *buf, int n, int rate, int *lat) {
    unsigned old = _mm_getcsr();
    _mm_setcsr(old | 0x8040);
    Fx *f = fx_new(1, type, p, rate, NULL);
    if (!f) return 0;
    for (int at = 0; at < n && !f->broken; at += FXN) FXT[type].run(f, buf + at * 2, n - at < FXN ? n - at : FXN);
    int ok = !f->broken;
    if (lat) *lat = f->lat;
    fx_free(f);
    _mm_setcsr(old);
    return ok;
}

API int eg_fx_types(void) { return FX_TYPES; }

/* speed and pitch, done while decoding; `speed`: how much faster the song goes by */
API void eg_filter(Engine *e, const wchar_t *filter, double speed) {
    AcquireSRWLockExclusive(&e->lock);
    wcsncpy(e->filter, filter ? filter : L"", 399);
    e->speed = speed > 0 ? speed : 1;
    ReleaseSRWLockExclusive(&e->lock);
    Cmd *c = calloc(1, sizeof *c);
    c->what = 7;
    push(e, c);
}

API void eg_poll(Engine *e, State *s) {
    memset(s, 0, sizeof *s);
    AcquireSRWLockExclusive(&e->lock);
    s->id = e->cur_id;
    s->changes = e->changes;
    s->pos = position(e);
    s->playing = e->cur != NULL || e->pending != NULL;
    s->paused = e->want_pause;
    s->ended = e->ended;
    s->errors = e->errors;
    s->xruns = e->xruns;
    s->lost = e->lost;
    s->rate = e->cur ? e->cur->rate : 0;
    s->out_rate = e->opened ? e->out_rate : 0;
    s->out_bits = e->out_float ? 32 : e->out_valid;
    s->out_channels = e->out_ch;
    s->kind = e->kind;
    s->neutral = e->neutral;
    s->resampled = e->cur ? e->cur->resample : 0;
    s->opens = e->opens;
    s->guard = e->guard_shown;
    s->fx_load = e->rack.load;
    s->fx_gain = e->rack.gain;
    s->fx_lat = e->rack.lat;
    for (int i = 0; i < e->rack.n; i++) { s->fx_n += e->rack.f[i]->on_to > 0; s->fx_broken += e->rack.f[i]->broken; }
    for (int c = 0; c < 2; c++) {
        s->peak[c] = (float)e->pk[c];
        s->rms[c] = e->sqn ? (float)sqrt(e->sq[c] / (double)e->sqn) : 0;
        e->pk[c] = e->sq[c] = 0;
    }
    e->sqn = 0;
    s->error_id = e->error_id;
    wcscpy(s->error, e->error);
    wcscpy(s->device, e->dev_name);
    ReleaseSRWLockExclusive(&e->lock);
}

/* ------------------------------------------------------------------ the spectrum */
#define FN 4096
API int eg_spectrum(Engine *e, float *out, int bands, double fmin, double fmax) {
    static double win[FN];
    static int ready;
    if (!ready) { for (int i = 0; i < FN; i++) win[i] = 0.5 - 0.5 * cos(2 * PI * i / FN); ready = 1; }
    double *re = malloc(sizeof(double) * FN), *im = calloc(FN, sizeof(double));
    int rate = e->out_rate ? e->out_rate : 48000;
    if (!re || !im || !e->opened || (e->want_pause && e->paused)) {
        for (int i = 0; i < bands; i++) out[i] = -120;
        free(re); free(im);
        return 0;
    }
    LONG64 end = e->tap_w - e->latency;
    for (int i = 0; i < FN; i++) {
        LONG64 at = end - FN + i;
        const float *t = e->tap[at & (TAPN - 1)];
        re[i] = at < 0 ? 0 : (t[0] + t[1]) * 0.5 * win[i];
    }
    for (int i = 1, j = 0; i < FN; i++) {
        int bit = FN >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) { double t = re[i]; re[i] = re[j]; re[j] = t; }
    }
    for (int len = 2; len <= FN; len <<= 1) {
        double a = -2 * PI / len, wr = cos(a), wi = sin(a);
        for (int i = 0; i < FN; i += len) {
            double cr = 1, ci = 0;
            for (int k = 0; k < len / 2; k++) {
                int p = i + k, q = p + len / 2;
                double xr = re[q] * cr - im[q] * ci, xi = re[q] * ci + im[q] * cr;
                re[q] = re[p] - xr; im[q] = im[p] - xi;
                re[p] += xr; im[p] += xi;
                double t = cr * wr - ci * wi;
                ci = cr * wi + ci * wr;
                cr = t;
            }
        }
    }
    double lr = log(fmax / fmin);
    for (int b = 0; b < bands; b++) {
        double f0 = fmin * exp(lr * b / bands), f1 = fmin * exp(lr * (b + 1) / bands), k0 = f0 * FN / rate, k1 = f1 * FN / rate, top = 0;
        if (k1 - k0 < 1.5) {  /* between two lines: as much as is there */
            double m = (k0 + k1) / 2;
            int k = (int)m;
            double x = m - k;
            if (k + 1 < FN / 2) {
                double p0 = re[k] * re[k] + im[k] * im[k], p1 = re[k + 1] * re[k + 1] + im[k + 1] * im[k + 1];
                top = p0 * (1 - x) + p1 * x;
            }
        } else
            for (int k = (int)ceil(k0); k <= (int)k1 && k < FN / 2; k++) {
                double p = re[k] * re[k] + im[k] * im[k];
                if (p > top) top = p;
            }
        out[b] = (float)(10 * log10(top * 16.0 / ((double)FN * FN) + 1e-12));
    }
    free(re);
    free(im);
    return 1;
}

/* the last n frames that sounded, for the strings of the stage */
API int eg_wave(Engine *e, float *out, int n) {
    if (!e->opened || n > TAPN / 2) return 0;
    LONG64 end = e->tap_w - e->latency;
    for (int i = 0; i < n; i++) {
        LONG64 at = end - n + i;
        out[i] = at < 0 ? 0 : (e->tap[at & (TAPN - 1)][0] + e->tap[at & (TAPN - 1)][1]) * 0.5f;
    }
    return 1;
}

/* the same, left and right by turns */
API int eg_scope(Engine *e, float *out, int n) {
    if (!e->opened || n > TAPN / 2) return 0;
    LONG64 end = e->tap_w - e->latency;
    for (int i = 0; i < n; i++) {
        LONG64 at = end - n + i;
        out[i * 2] = at < 0 ? 0 : e->tap[at & (TAPN - 1)][0];
        out[i * 2 + 1] = at < 0 ? 0 : e->tap[at & (TAPN - 1)][1];
    }
    return 1;
}

/* "id \t name \t 1 if it's the usual one \n" for every device */
API int eg_devices(wchar_t *out, int cap) {
    HRESULT co = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    IMMDeviceEnumerator *en = NULL;
    IMMDeviceCollection *col = NULL;
    IMMDevice *def = NULL;
    wchar_t *did = NULL;
    int at = 0, count = 0;
    out[0] = 0;
    if (SUCCEEDED(CoCreateInstance(&EG_CLSID_Enum, NULL, CLSCTX_ALL, &EG_IID_Enum, (void **)&en))) {
        if (SUCCEEDED(IMMDeviceEnumerator_GetDefaultAudioEndpoint(en, eRender, eMultimedia, &def))) { IMMDevice_GetId(def, &did); IMMDevice_Release(def); }
        if (SUCCEEDED(IMMDeviceEnumerator_EnumAudioEndpoints(en, eRender, DEVICE_STATE_ACTIVE, &col))) {
            UINT n = 0;
            IMMDeviceCollection_GetCount(col, &n);
            for (UINT i = 0; i < n; i++) {
                IMMDevice *d = NULL;
                wchar_t *id = NULL, name[160];
                if (FAILED(IMMDeviceCollection_Item(col, i, &d))) continue;
                device_name(d, name, 160);
                if (SUCCEEDED(IMMDevice_GetId(d, &id))) {
                    int need = (int)(wcslen(id) + wcslen(name)) + 8;
                    if (at + need < cap) { at += swprintf(out + at, cap - at, L"%ls\t%ls\t%d\n", id, name, did && !wcscmp(id, did)); count++; }
                    CoTaskMemFree(id);
                }
                IMMDevice_Release(d);
            }
            IMMDeviceCollection_Release(col);
        }
        IMMDeviceEnumerator_Release(en);
    }
    if (did) CoTaskMemFree(did);
    if (SUCCEEDED(co)) CoUninitialize();
    return count;
}

/* which of these rates a device takes in exclusive mode: one bit each */
API int eg_rates(const wchar_t *device, const int *rates, int n) {
    HRESULT co = CoInitializeEx(NULL, COINIT_MULTITHREADED);
    Engine *e = calloc(1, sizeof *e);
    int bits = 0;
    if (device) wcsncpy(e->dev_id, device, 299);
    IMMDevice *d = find_device(e);
    if (d) {
        IAudioClient *c = NULL;
        WAVEFORMATEXTENSIBLE w;
        if (SUCCEEDED(IMMDevice_Activate(d, &EG_IID_Client, CLSCTX_ALL, NULL, (void **)&c))) {
            for (int i = 0; i < n && i < 31; i++) if (exclusive_format(c, rates[i], &w)) bits |= 1 << i;
            IAudioClient_Release(c);
        }
        IMMDevice_Release(d);
    }
    if (e->en) IMMDeviceEnumerator_Release(e->en);
    free(e);
    if (SUCCEEDED(co)) CoUninitialize();
    return bits;
}
