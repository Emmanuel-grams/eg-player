/* Lyrelight's sound engine for music.
 *
 * Songs are decoded by the FFmpeg program that comes with Lyrelight, each in a process of its own: a damaged file can end that
 * process, not the player. What it gives (64-bit samples) goes through a ring into
 *
 *     level -> two decks mixed -> equalizer -> enhancements (egfx.h) -> crossfeed -> balance / mono -> volume -> peak guard
 *     -> monitor section -> dither -> the device (Windows' mixer, exclusive, or ASIO: egasio.h)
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

enum { OUT_SHARED, OUT_EXCLUSIVE, OUT_NULL, OUT_FILE, OUT_ASIO };
#define OWN_DEVICE(k) ((k) == OUT_EXCLUSIVE || (k) == OUT_ASIO)   /* the device is Lyrelight's alone, at the rate it asks for */
#define MAXBANDS 40
#define AVG 64           /* frames over which the peak guard comes */
#define LOOK (AVG + 8)   /* and it looks ahead: a peak between samples is known six frames later */
#define TAPN 131072      /* frames kept for the analyzer, a power of two above its largest size */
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
    double vfrac;              /* read at another speed (AutoMix): how far between rd and the frame after it */
    char err[400];
    int errlen;
} Deck;

#define CMP_DATA
#include "egcmp.h"
#undef CMP_DATA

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
#include "egmeter.h"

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
    /* in this song: how often the peak guard came in and for how many frames, the most it took away (0..1, 1: nothing), samples
       beyond full scale as they left */
    LONG64 guard_events, guard_frames, overs;
    double guard_most;
    int guard_on, dither, resampler, follow, monitor;   /* as set; monitor: 1 while the monitor section changes what's heard */
    int latency, buf_frames, asio_type;                 /* frames the device is behind, its buffer; ASIO's kind of sample, or -1 */
    int dropouts;              /* the device wasn't given its sound in time, or said it couldn't keep up */
    int noise;                 /* the calibration noise: 1 left, 2 right, 3 both */
} State;

typedef struct Cmd {
    struct Cmd *next;
    int what;                  /* 1 play 2 next 3 seek 4 stop 5 output 6 quit 7 reopen 8 rate 9 the next one anew */
    wchar_t *path, *file;
    double begin, end, start, gain;
    LONG64 id;
    int flag;
    LONG64 from;               /* AutoMix (2): the song this one follows; its time where this one comes in, where its speed begins to change, */
    double mix_out, mix_ramp, mix_speed, mix_len;   /* that speed, how long (this one's seconds) they overlap; mix_len 0: none; */
    double mix_end, mix_speed_end;                  /* the speed it has changed to by its time mix_end */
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
    /* AutoMix: the next song comes in on the beat. am_on 1: planned for the change from am_from to am_to; the going one's speed
       changes from am_ramp to am_out (its own seconds), where the next one comes in, and the two overlap for am_len (the next one's) */
    int am_on;
    LONG64 am_from, am_to;
    double am_out, am_ramp, am_speed, am_len, am_end, am_speed_end;   /* its speed changes on to am_speed_end at am_end */
    double old_speed, old_v1, old_r0, old_r1;   /* the one going, while they overlap: its frames per frame out (old_speed, changing to
                                                   old_v1 between its frames old_r0 and old_r1) */
    LONG64 automixes;          /* how many changes were AutoMix's */
    struct { wchar_t song[1024], file[1024], pan[320]; double begin; int used; LONG64 when; } stems[4];
                               /* songs that play from their stems (stems.py): the file of them, and how they're mixed */
    /* karaoke: the voice turned down by kar (0..1), kar_now on its way there */
    double kar, kar_now, kar_lo, kar_hi;   /* and the part of the middle taken away, in Hz */
    int kar_rate;
    double kar_made[2];
    Biquad kb[8];              /* the middle's crossovers: below 150 Hz (2), above (2); of that, below 7 kHz (2), above (2) */
    double kz[8][2];
    /* output */
    int kind;
    wchar_t dev_id[300], file[1024];
    IMMDeviceEnumerator *en;
    IAudioClient *client;
    IAudioRenderClient *rc;
    HANDLE event, render;
    volatile LONG render_stop, lost, drained, opened;
    int out_rate, out_ch, out_bits, out_valid, out_float, bytes;   /* out_float: 1 floats, 2 doubles */
    int out_right;             /* the valid bits are the lowest of the sample's (some ASIO devices), not the highest */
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
    int guard_on;              /* the peak guard: 1 (the usual), or off */
    int dither_mode;           /* below 32 bits: 0 none, 1 TPDF (the usual), 2 TPDF shaped away from where hearing is keenest */
    int resampler;             /* 0 FFmpeg's own, soxr at 1: 20 bits, 2: 28 bits (the usual), 3: 33 bits */
    int follow;                /* exclusive and ASIO: the device changes to the song's rate (the usual); 0: it keeps its own */
    int asio_left, asio_right, asio_buf;   /* the device's channels for left and right; frames in a buffer, 0: the driver's choice */
    double mon_from[4], mon_to[4], mon_t;  /* the monitor section: left' = a l + b r, right' = c l + d r, changing over 10 ms */
    int mon_on;
    volatile LONG noise;       /* pink noise for calibrating, in place of the music: 1 left, 2 right, 3 both */
    double pink[7], pink_gain;
    unsigned nrng;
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
    int d_i, h_i, a_i, guard_left, guard_was;
    LONG64 guard_song, guard_events, guard_frames, overs;
    double guard_most;
    double ns[2][9];           /* the shaped dither's errors, the latest first */
    unsigned rng;
    double *mix, *tmp;
    UINT32 mix_n;
    float tap[TAPN][2];
    volatile LONG64 tap_w;
    /* meters: as decoded (0), after the equalizer and the enhancements (1), as it leaves (2) */
    Meter meter[3];
    UINT32 meter_n;            /* how many frames of this buffer are music, not the silence after it */
    LONG64 meter_song;
    int meter_per_song;
    float mtap[2][TAPN][2];
    LONG64 mtap_w[2];
    Cmp cmp;                   /* versions compared, in memory */
    /* told */
    LONG64 changes, cur_id, error_id, played;
    int ended, errors, xruns, opens, neutral;
    volatile LONG dropouts;
    double guard_shown;
    double pk[2], sq[2];
    LONG64 sqn;
    wchar_t error[400];
    double pos0;               /* where in the song the deck's first frame is */
    LONG64 ended_id;
} Engine;

static void produce(Engine *e, BYTE *to, UINT32 n);
#include "egasio.h"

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
                LONG64 space = d->cap - 4 - (d->wr - d->rd);   /* the few before rd kept, for reading between frames */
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

/* how a song is converted to another rate: FFmpeg's own converter, or soxr, more exact as it goes */
static const wchar_t *const RESAMPLER[4] = {L"", L":resampler=soxr:precision=20", L":resampler=soxr:precision=28", L":resampler=soxr:precision=33"};

static void cmd_free(Cmd *c);

/* the next song, if it's being decoded already, is asked for again: it's decoded anew when its turn comes */
static void next_again(Engine *e) {
    Deck *n;
    AcquireSRWLockExclusive(&e->lock);
    n = e->next;
    e->next = NULL;
    ReleaseSRWLockExclusive(&e->lock);
    if (!n) return;
    Cmd *r = calloc(1, sizeof *r);
    r->path = dupw(n->path); r->begin = n->begin; r->end = n->end; r->gain = n->gain; r->id = n->id; r->start = n->start;
    AcquireSRWLockExclusive(&e->lock);
    if (!e->next_req) { e->next_req = r; r = NULL; }
    ReleaseSRWLockExclusive(&e->lock);
    cmd_free(r);
    deck_free(n);
}

static Deck *deck_open(Engine *e, const Cmd *c, double start, int resample) {
    Deck *d = calloc(1, sizeof *d);
    if (!d) return NULL;
    d->path = dupw(c->path);
    d->begin = c->begin; d->end = c->end; d->start = start; d->gain = c->gain; d->id = c->id; d->limit = -1;
    d->resample = resample;
    AcquireSRWLockShared(&e->lock);
    d->speed = e->speed;
    wchar_t filter[800], src[1024] = L"";
    wcscpy(filter, e->filter);
    double skip = d->begin;
    for (int i = 0; i < 4; i++)   /* from its stems, mixed as asked: the file of them begins where the song does */
        if (e->stems[i].used && !_wcsicmp(e->stems[i].song, d->path) && fabs(e->stems[i].begin - d->begin) < 1e-3) {
            wcscpy(src, e->stems[i].file);
            swprintf(filter, 800, e->filter[0] ? L"%ls,%ls" : L"%ls", e->stems[i].pan, e->filter);
            skip = 0;
            break;
        }
    const wchar_t *how = RESAMPLER[e->resampler & 3];
    ReleaseSRWLockShared(&e->lock);
    const wchar_t *from = src[0] ? src : d->path;
    SECURITY_ATTRIBUTES sa = {sizeof sa, NULL, TRUE};
    HANDLE w = NULL, ew = NULL, nul = INVALID_HANDLE_VALUE;
    size_t n = wcslen(from) + wcslen(e->ffmpeg) + 2400;
    wchar_t *cmd = malloc(n * sizeof(wchar_t)), af[1200] = L"", ss[64] = L"";
    if (skip + start > 0) swprintf(ss, 64, L"-ss %.6f", skip + start);
    if (filter[0] && resample) swprintf(af, 1200, L"-af \"%ls,aresample=%d%ls\"", filter, resample, how);
    else if (filter[0]) swprintf(af, 1200, L"-af \"%ls\"", filter);
    else if (resample) swprintf(af, 1200, L"-af \"aresample=%d%ls\"", resample, how);
    swprintf(cmd, n, L"\"%ls\" -nostdin -hide_banner -v error -protocol_whitelist file,pipe %ls -i \"file:%ls\" -map 0:a:0 -vn -sn -dn "
             L"-map_metadata -1 %ls -c:a pcm_f64le -bitexact -f wav pipe:1", e->ffmpeg, ss, from, af);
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

/* the same, read at a speed (frames of the deck a frame out): v0 up to r0, changing evenly to v1 at r1, v1 after (where in the
   deck, frames from its first). Between frames, Catmull-Rom. Stops where the deck is `stop` frames in; returns how many frames out. */
static int vtake(Deck *d, double *out, int n, double a, double b, double r0, double v0, double r1, double v1, double stop) {
    double p = (double)d->rd + d->vfrac, g = d->gain;
    LONG64 wr = d->wr, last = wr - 1;
    int eof = d->eof, i;
    for (i = 0; i < n; i++) {
        if (p >= stop) break;
        LONG64 j = (LONG64)p;
        if (j > last || (!eof && j + 2 > last)) break;
        double f = p - (double)j, k = (a + (b - a) * (double)i / n) * g;
        LONG64 jm = j > 0 ? j - 1 : 0, j1 = j + 1 > last ? last : j + 1, j2 = j + 2 > last ? last : j + 2;
        const double *ym = d->ring + (jm % d->cap) * 2, *y0 = d->ring + (j % d->cap) * 2, *y1 = d->ring + (j1 % d->cap) * 2,
                     *y2 = d->ring + (j2 % d->cap) * 2;
        for (int c = 0; c < 2; c++) {
            double v = y0[c] + 0.5 * f * (y1[c] - ym[c] + f * (2 * ym[c] - 5 * y0[c] + 4 * y1[c] - y2[c] + f * (3 * (y0[c] - y1[c]) + y2[c] - ym[c])));
            out[i * 2 + c] += v * k;
        }
        p += p <= r0 ? v0 : p >= r1 ? v1 : v0 + (v1 - v0) * (p - r0) / (r1 - r0);
    }
    LONG64 r = (LONG64)p;
    if (r > wr) r = wr;
    d->vfrac = p - (double)r;
    if (d->vfrac < 0 || d->vfrac >= 1) d->vfrac = 0;
    MemoryBarrier();
    InterlockedExchange64(&d->rd, r);
    return i;
}

/* where in a deck (frames from its first) a time of the song is */
static double deck_frame(const Deck *d, double t) { return (t - d->start) / (d->speed > 0 ? d->speed : 1) * d->rate; }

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
        /* AutoMix: the next one comes in on the beat, where the plan says */
        int ramping = 0;
        double a_ramp = 0, a_out = 0;
        if (e->am_on == 1 && d->id == e->am_from && !e->old) {
            Deck *nx = e->next;
            int there = nx && nx->id == e->am_to && nx->ready && !nx->failed && nx->rate == d->rate;
            double pos = (double)d->rd + d->vfrac;
            a_ramp = deck_frame(d, e->am_ramp);
            a_out = deck_frame(d, e->am_out);
            if (pos >= a_out) {
                /* on the frame (it's read up to there): not after a jump past it, which would bring the next one in off the beat */
                if (there && !pausing && e->pause_gain >= 1 && avail(nx) > fade && pos < a_out + 2) {
                    e->old = d; e->cur = nx; e->next = NULL;
                    e->fade_at = 0;
                    e->fade_len = (LONG64)(e->am_len / (nx->speed > 0 ? nx->speed : 1) * nx->rate);
                    if (e->fade_len < fade) e->fade_len = fade;
                    e->old_speed = e->am_speed;
                    e->old_r0 = a_out; e->old_r1 = deck_frame(d, e->am_end); e->old_v1 = e->am_speed_end;
                    if (e->old_r1 <= e->old_r0) { e->old_r1 = e->old_r0 + 1; e->old_v1 = e->old_speed; }
                    e->am_on = 0;
                    e->changes++; e->automixes++; e->cur_id = nx->id; e->pos0 = nx->start;
                    continue;
                }
                e->am_on = 0;  /* not there in time, or paused: the usual way */
            } else if (pos + k >= a_ramp && (!there || pausing)) {
                e->am_on = 0;  /* its speed would begin to change, but the next one isn't there yet: the usual way */
            } else ramping = pos + k >= a_ramp;
        }
        /* the end is near and the songs overlap */
        if (e->xfade > 0 && d->eof && !e->old && e->next && e->next->ready && !e->next->failed && e->next->rate == d->rate && !pausing
            && !(e->am_on == 1 && d->id == e->am_from && e->next->id == e->am_to)) {
            LONG64 left = avail(d), xf = (LONG64)(e->xfade * d->rate);
            if (left <= xf && left > fade && avail(e->next) > fade) {
                e->old = d; e->cur = e->next; e->next = NULL; e->old_speed = e->old_v1 = 1;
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
            double oa = cos(x0 * PI / 2) * p0, ob = x1 >= 1 ? 0 : cos(x1 * PI / 2) * p1;
            if (e->old && (e->old_speed != 1 || e->old_v1 != 1 || e->old->vfrac))
                vtake(e->old, out + at * 2, k, oa, ob, e->old_r0, e->old_speed, e->old_r1, e->old_v1, 1e300);
            else if (e->old) take(e->old, out + at * 2, k, oa, ob, 1);
            take(d, out + at * 2, k, a * p0, b * p1, 1);
            e->fade_at += k;
            if (e->fade_at >= len) {
                bury(e, e->old);
                e->old = NULL;
                e->old_speed = e->old_v1 = 1;
                e->fade_in = 1;
                e->fade_len = 0;
            }
        } else if (ramping) {
            /* the going one's speed changes to the next one's tempo, and stops where the next one comes in */
            int m = vtake(d, out + at * 2, k, p0, p1, a_ramp, 1, a_out, e->am_speed, a_out);
            if (m < k) p1 = p0 + (p1 - p0) * m / k;
            if (!m && (double)d->rd + d->vfrac < a_out) { e->xruns++; break; }
            k = m;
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

static void meter_tap(Engine *e, int point, const double *buf) {
    int n = (int)e->meter_n;
    meter_run(&e->meter[point], buf, n, e->out_rate);
    for (int i = 0; i < n; i++) {
        LONG64 w = e->mtap_w[point]++;
        e->mtap[point][w & (TAPN - 1)][0] = (float)buf[i * 2];
        e->mtap[point][w & (TAPN - 1)][1] = (float)buf[i * 2 + 1];
    }
}

/* Karaoke: the voice turned down. A voice is sung in the middle (as loud left as right), and mostly between kar_lo and kar_hi: that
   part of the middle is taken away, by e->kar. What's below (the bass, the kick drum) and above it stays, and all that's to one side.
   Linkwitz-Riley crossovers (two Butterworth sections each), so the three parts add up to the whole again. */
static inline double kar_bq(const Biquad *b, double *z, double x) {
    double y = b->b0 * x + z[0];
    z[0] = b->b1 * x - b->a1 * y + z[1];
    z[1] = b->b2 * x - b->a2 * y;
    return y;
}

static void karaoke(Engine *e, double *buf, UINT32 n, int rate) {
    double want = e->kar;
    if (want <= 0 && e->kar_now <= 0) return;
    if (e->kar_rate != rate || e->kar_made[0] != e->kar_lo || e->kar_made[1] != e->kar_hi) {
        for (int i = 0; i < 8; i++) e->kb[i] = biquad(i < 2 ? 3 : i < 4 ? 4 : i < 6 ? 3 : 4, i < 4 ? e->kar_lo : e->kar_hi, 0, 0.70710678118654752, rate);
        memset(e->kz, 0, sizeof e->kz);
        e->kar_rate = rate;
        e->kar_made[0] = e->kar_lo; e->kar_made[1] = e->kar_hi;
    }
    double step = 1.0 / (rate * 0.05);
    for (UINT32 i = 0; i < n; i++) {
        if (e->kar_now != want) e->kar_now = fabs(want - e->kar_now) <= step ? want : e->kar_now + (want > e->kar_now ? step : -step);
        double l = buf[i * 2], r = buf[i * 2 + 1], m = (l + r) * 0.5, sd = (l - r) * 0.5;
        double lo = kar_bq(&e->kb[1], e->kz[1], kar_bq(&e->kb[0], e->kz[0], m));
        double up = kar_bq(&e->kb[3], e->kz[3], kar_bq(&e->kb[2], e->kz[2], m));
        double mid = kar_bq(&e->kb[5], e->kz[5], kar_bq(&e->kb[4], e->kz[4], up));
        double hi = kar_bq(&e->kb[7], e->kz[7], kar_bq(&e->kb[6], e->kz[6], up));
        m = lo + mid * (1 - e->kar_now) + hi;
        buf[i * 2] = m + sd;
        buf[i * 2 + 1] = m - sd;
    }
    if (e->kar_now <= 0) memset(e->kz, 0, sizeof e->kz);
}

static void dsp(Engine *e, double *buf, UINT32 n) {
    int rate = e->out_rate;
    karaoke(e, buf, n, rate);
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
    int fx_on = rack_on(&e->rack), guard_on = e->guard_on;
    int mono = e->mono, neutral = e->neutral && e->kar_now <= 0 && !eq_on && !fx_on && vol == 1 && e->vol_now == 1 && bal == 0 && cf == 0 && mono == 0;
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
        rack_run(&e->rack, buf, (int)n, rate, (e->cur || e->cmp.active) && !e->want_pause);
        double x = (now_s() - t0) / ((double)n / rate);
        e->rack.load += (x > e->rack.load ? .25 : .03) * (x - e->rack.load);
    } else {
        e->rack.load = 0;
        e->rack.lat = 0;
    }
    meter_tap(e, 1, buf);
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
        /* the peak guard, on every song: also one left as it is, whose own peaks may go over. What's needed now, its minimum
         * ahead, smoothly; where nothing goes over, nothing is changed. */
        double need = 1;
        if (guard_on) {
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
        if (g < 1) {  /* what it did */
            if (!e->guard_was) e->guard_events++;
            e->guard_frames++;
            if (g < e->guard_most) e->guard_most = g;
        }
        e->guard_was = g < 1;
        buf[i * 2] = ol;
        buf[i * 2 + 1] = or_;
        double a0 = fabs(ol), a1 = fabs(or_);
        e->overs += (a0 > 1) + (a1 > 1);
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
    e->neutral = neutral && worst >= 1;   /* left as it is, unless the peak guard came in */
    meter_run(&e->meter[2], buf, (int)e->meter_n, rate);
}

static double tpdf(Engine *e) {
    e->rng = e->rng * 1664525u + 1013904223u;
    double a = (double)(e->rng >> 8) / 16777216.0;
    e->rng = e->rng * 1664525u + 1013904223u;
    return a - (double)(e->rng >> 8) / 16777216.0;
}

/* Wannamaker's nine-tap filter (F-weighted, 1992): the error fed back so that the noise is about 24 dB lower near 3-4 kHz, where
   hearing is keenest, and higher above 15 kHz */
static const double SHAPE[9] = {2.412, -3.370, 3.937, -4.174, 3.353, -2.205, 1.281, -0.569, 0.0847};

/* a sample, in steps of the last bit, to a whole number: plainly rounded, with TPDF dither, or with dither and shaped error */
static inline double quantize(Engine *e, double v, int c, int dither) {
    if (dither == 2) {
        double *er = e->ns[c];
        if (v == 0) { memset(er, 0, sizeof e->ns[0]); return 0; }  /* silence stays silent */
        double w = v;
        for (int k = 0; k < 9; k++) w -= SHAPE[k] * er[k];
        double y = floor(w + tpdf(e) + 0.5), d = y - w;
        if (d > 1.5) d = 1.5;
        if (d < -1.5) d = -1.5;
        memmove(er + 1, er, 8 * sizeof(double));
        er[0] = d;
        return y;
    }
    if (dither == 1 && v != 0) v += tpdf(e);
    return floor(v + 0.5);
}

static void convert(Engine *e, const double *in, BYTE *out, UINT32 n) {
    int ch = e->out_ch, bytes = e->bytes;
    if (e->out_float == 2) {
        double *o = (double *)out;
        for (UINT32 i = 0; i < n; i++)
            for (int c = 0; c < ch; c++) *o++ = ch == 1 ? (in[i * 2] + in[i * 2 + 1]) * 0.5 : c < 2 ? in[i * 2 + c] : 0.0;
        return;
    }
    if (e->out_float) {
        float *o = (float *)out;
        for (UINT32 i = 0; i < n; i++)
            for (int c = 0; c < ch; c++) *o++ = ch == 1 ? (float)((in[i * 2] + in[i * 2 + 1]) * 0.5) : c < 2 ? (float)in[i * 2 + c] : 0.0f;
        return;
    }
    double scale = ldexp(1.0, e->out_valid - 1), top = scale - 1;
    int shift = e->out_right ? 0 : e->out_bits - e->out_valid, dither = !e->neutral && e->out_valid < 32 ? e->dither_mode : 0;
    for (UINT32 i = 0; i < n; i++)
        for (int c = 0; c < ch; c++) {
            double v = ch == 1 ? (in[i * 2] + in[i * 2 + 1]) * 0.5 : c < 2 ? in[i * 2 + c] : 0.0;
            v *= scale;
            if (c < 2) v = quantize(e, v, c, dither);
            if (v > top) v = top;
            if (v < -scale) v = -scale;
            INT32 s = (INT32)((UINT32)(INT32)v << shift);
            if (bytes == 2) { *(INT16 *)out = (INT16)s; }
            else if (bytes == 3) { out[0] = (BYTE)s; out[1] = (BYTE)(s >> 8); out[2] = (BYTE)(s >> 16); }
            else { *(INT32 *)out = s; }
            out += bytes;
        }
}

/* The monitor section: for listening only, after the meters and the analyzer, so they still show the music as it is. */
static void monitor(Engine *e, double *buf, UINT32 n) {
    if (e->mon_t >= 1 && !e->mon_on) return;
    double step = 1.0 / (e->out_rate * 0.01), m[4];
    memcpy(m, e->mon_to, sizeof m);
    for (UINT32 i = 0; i < n; i++) {
        if (e->mon_t < 1) {
            double t = e->mon_t;
            for (int k = 0; k < 4; k++) m[k] = e->mon_from[k] + (e->mon_to[k] - e->mon_from[k]) * t;
            e->mon_t = t + step >= 1 ? 1 : t + step;
            if (e->mon_t >= 1) memcpy(m, e->mon_to, sizeof m);
        }
        double l = buf[i * 2], r = buf[i * 2 + 1];
        buf[i * 2] = m[0] * l + m[1] * r;
        buf[i * 2 + 1] = m[2] * l + m[3] * r;
    }
}

/* Pink noise (Paul Kellet's filter), its RMS -20 dBFS as AES17 reckons it (a full-scale sine is 0 dB), at the volume chosen: what the
   level in dB is calibrated with. It goes past the monitor section, to the speaker asked for. */
static double pink_next(Engine *e) {
    e->nrng = e->nrng * 1664525u + 1013904223u;
    double w = (double)(e->nrng >> 8) / 8388608.0 - 1.0, *b = e->pink;
    b[0] = 0.99886 * b[0] + w * 0.0555179;
    b[1] = 0.99332 * b[1] + w * 0.0750759;
    b[2] = 0.96900 * b[2] + w * 0.1538520;
    b[3] = 0.86650 * b[3] + w * 0.3104856;
    b[4] = 0.55000 * b[4] + w * 0.5329522;
    b[5] = -0.7616 * b[5] - w * 0.0168980;
    double v = b[0] + b[1] + b[2] + b[3] + b[4] + b[5] + b[6] + w * 0.5362;
    b[6] = w * 0.115926;
    return v;
}

static void calibration(Engine *e, double *buf, UINT32 n) {
    int which = e->noise;
    if (!which) return;
    if (!e->pink_gain) {  /* its level, measured once */
        double sq = 0;
        e->nrng = 12345u;
        memset(e->pink, 0, sizeof e->pink);
        for (int i = 0; i < 1 << 20; i++) { double v = pink_next(e); sq += v * v; }
        e->pink_gain = 0.1 / sqrt(2.0) / sqrt(sq / (1 << 20));
    }
    double g = e->pink_gain * e->vol_now;
    for (UINT32 i = 0; i < n; i++) {
        double v = pink_next(e) * g;
        buf[i * 2] = which & 1 ? v : 0;
        buf[i * 2 + 1] = which & 2 ? v : 0;
    }
}

static void cmp_mix(Engine *e, double *out, UINT32 n);

static void produce(Engine *e, BYTE *to, UINT32 n) {
    AcquireSRWLockExclusive(&e->lock);
    LONG64 before = e->played;
    if (e->cmp.active) {
        cmp_mix(e, e->mix, n);
        e->meter_n = e->cmp.real;
    } else {
        mix_decks(e, e->mix, n);
        e->meter_n = (UINT32)(e->played - before);
    }
    if (e->meter_song != e->cur_id) {
        e->meter_song = e->cur_id;
        if (e->meter_per_song && e->cur_id)
            for (int p = 0; p < 3; p++) meter_reset(&e->meter[p]);
    }
    if (e->cur_id && e->guard_song != e->cur_id) {  /* a song begins; what it did in the last one is kept until then */
        e->guard_song = e->cur_id;
        e->guard_events = e->guard_frames = e->overs = 0;
        e->guard_most = 1;
    }
    meter_tap(e, 0, e->mix);
    dsp(e, e->mix, n);
    monitor(e, e->mix, n);
    calibration(e, e->mix, n);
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
            if (e->kind == OUT_FILE && e->cmp.active) {
                AcquireSRWLockShared(&e->lock);
                int held = (e->want_pause && e->pause_gain <= 0) || e->cmp.ended;
                ReleaseSRWLockShared(&e->lock);
                if (held) { Sleep(1); continue; }
            } else if (e->kind == OUT_FILE) {
                AcquireSRWLockShared(&e->lock);
                Deck *d = e->cur;
                int wait = !d || (avail(d) < n && !d->eof) || (d->eof && avail(d) < n && e->next && !e->next->ready) || (d->eof && e->next_req && !e->next)
                           || (e->am_on == 1 && d->id == e->am_from && !e->old && !(e->next && e->next->ready)
                               && (double)d->rd + n >= deck_frame(d, e->am_ramp));   /* AutoMix: the next one first */
                int over = d && d->eof && !avail(d) && !e->next && !e->next_req && e->drained;
                int held = e->want_pause && e->pause_gain <= 0;
                ReleaseSRWLockShared(&e->lock);
                if (!over) tail = 0;
                if (wait || held || (over && tail++ >= 1)) { Sleep(1); continue; }  /* what the peak guard still holds comes out, too */
            } else {
                double ahead = (double)done / e->out_rate - (now_s() - t0);
                if (ahead > 0.02) { Sleep((DWORD)(ahead * 1000 - 10)); continue; }
                if (ahead < -0.05 && done) { InterlockedIncrement(&e->dropouts); t0 = now_s() - (double)done / e->out_rate; }  /* late */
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
        double last = 0, period = (double)e->buf_frames / e->out_rate;
        int filled = 0;
        while (!e->render_stop) {
            DWORD w = WaitForSingleObject(e->event, 1000);
            if (e->render_stop) break;
            UINT32 n = e->buf_frames;
            double t = now_s();
            if (e->kind == OUT_SHARED) {
                hr = IAudioClient_GetCurrentPadding(e->client, &pad);
                if (FAILED(hr)) break;
                if (!pad && filled > 2) InterlockedIncrement(&e->dropouts);  /* ran dry */
                n -= pad;
                InterlockedExchange64(&e->latency, pad);
            } else {
                InterlockedExchange64(&e->latency, (LONG64)e->buf_frames);
                if (w == WAIT_TIMEOUT) continue;
                if (last && t - last > period * 1.9) InterlockedIncrement(&e->dropouts);  /* a buffer went by unfilled */
            }
            last = t;
            filled++;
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
    if (asio_owner() == e) asio_close(e);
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
    if (e->kind == OUT_ASIO) { InterlockedExchange(&e->opened, 1); e->silent_since = 0; return 1; }  /* the driver calls, from its own thread */
    e->render = CreateThread(NULL, 0, render_thread, e, 0, NULL);
    if (!e->render) return 0;
    InterlockedExchange(&e->opened, 1);
    e->silent_since = 0;
    return 1;
}

/* Opens the output for songs of this rate. In shared mode the device keeps its own. */
static int output_open(Engine *e, int rate) {
    output_close(e);
    e->out_right = 0;
    if (e->kind == OUT_ASIO) {
        int ok = asio_open(e, rate) && start_render(e, e->buf_frames + 16) && asio_start(e);
        if (!ok) output_close(e);
        return ok;
    }
    if (e->kind == OUT_NULL || e->kind == OUT_FILE) {
        e->out_rate = rate ? rate : 48000;
        e->out_ch = 2; e->out_bits = e->out_valid = 32; e->out_float = 0; e->bytes = 4;
        size_t fl = wcslen(e->file);
        if (e->kind == OUT_FILE && fl > 4 && !_wcsicmp(e->file + fl - 4, L".f32")) e->out_float = 1;   /* floats, as they are, for exporting */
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

/* the rate Windows' mixer uses the device at */
static int mix_rate(Engine *e) {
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

/* Which rate a deck has to be decoded at: 0, its own. */
static int wanted_rate(Engine *e) {
    if (e->kind != OUT_SHARED) return 0;
    if (e->opened) return e->out_rate;
    return mix_rate(e);
}

/* In exclusive mode and with ASIO: a rate the device takes, the file's own if it does. Asked to keep the device's own: that. */
static int device_rate(Engine *e, int rate) {
    if (e->kind == OUT_ASIO) return asio_rate(e, rate);
    if (e->kind != OUT_EXCLUSIVE) return rate;
    if (!e->follow) { int r = e->opened ? e->out_rate : mix_rate(e); if (r) return r; }  /* the rate Windows uses it at */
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
        if (OWN_DEVICE(e->kind) && rate && rate != d->rate) {  /* the device doesn't take it: converted, as well as can be */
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
                fail(e, d->id, e->kind == OUT_ASIO ? asio_error() : e->kind == OUT_EXCLUSIVE ? "The sound device is used by another program, or doesn't allow exclusive mode." : "There's no sound device.");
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
        e->old_speed = e->old_v1 = 1;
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
                e->am_on = c->path && c->mix_len > 0 && c->from;
                e->am_from = c->from; e->am_to = c->id;
                e->am_out = c->mix_out; e->am_ramp = c->mix_ramp < c->mix_out ? c->mix_ramp : c->mix_out;
                e->am_speed = c->mix_speed > 0.5 && c->mix_speed < 2 ? c->mix_speed : 1;
                e->am_len = c->mix_len;
                e->am_end = c->mix_end > c->mix_out ? c->mix_end : c->mix_out;
                e->am_speed_end = c->mix_speed_end > 0.5 && c->mix_speed_end < 2 ? c->mix_speed_end : e->am_speed;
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
            } else if (c->what == 8) {  /* the converter or the device's rate: decoded anew where it matters */
                int ownr = OWN_DEVICE(e->kind);
                if (ownr && (e->cur || e->pending)) {
                    double at = position(e);
                    output_close(e);
                    if (e->pending) restart_at(e, e->pending->start);
                    else restart_at(e, at);
                } else if (e->pending && e->pending->resample) restart_at(e, e->pending->start);
                else if (e->cur && e->cur->resample) restart_at(e, position(e));
            } else if (c->what == 5 || c->what == 7) {
                double at = position(e);
                if (c->what == 7 && c->flag) output_close(e);
                if (c->what == 5) {
                    output_close(e);
                    e->kind = c->flag;
                    wcsncpy(e->dev_id, c->path ? c->path : L"", 299);
                    wcsncpy(e->file, c->file ? c->file : L"", 1023);
                }
                e->lost = 0;
                next_again(e);   /* decoded for the output of before */
                if (e->pending) restart_at(e, e->pending->start);
                else if (e->cur) restart_at(e, at);
            } else if (c->what == 9) {   /* only the next song changed (its stems): the one playing goes on */
                next_again(e);
            }
            cmd_free(c);
        }
        if (e->pending && e->pending->ready) take_over(e);
        bury_dead(e);
        /* the next song is decoded as soon as this one is */
        Cmd *r = NULL;
        AcquireSRWLockExclusive(&e->lock);
        if (e->next_req && !e->next && !e->pending && e->cur
            && (e->cur->eof || (e->am_on == 1 && e->cur->id == e->am_from && e->next_req->id == e->am_to   /* AutoMix: in time for it */
                                && (double)e->cur->rd >= deck_frame(e->cur, e->am_ramp) - 8.0 * e->cur->rate))) { r = e->next_req; e->next_req = NULL; }
        ReleaseSRWLockExclusive(&e->lock);
        if (r) {
            Deck *n = deck_open(e, r, r->start, wanted_rate(e));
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
        if (e->next && e->next->ready && OWN_DEVICE(e->kind) && !e->next->resample && e->next->rate != e->out_rate) {
            int rate = device_rate(e, e->next->rate);
            if (rate && rate != e->next->rate) {  /* not one the device takes */
                Deck *n = e->next;
                Cmd c = {0};
                c.path = n->path; c.begin = n->begin; c.end = n->end; c.gain = n->gain; c.id = n->id;
                Deck *m = deck_open(e, &c, n->start, rate);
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
        int silent = e->opened && (e->kind <= OUT_EXCLUSIVE || e->kind == OUT_ASIO) && ((e->paused && e->want_pause) || !(e->cur || e->cmp.active)) && !e->pending && !e->noise;
        if (!silent) e->silent_since = 0;
        else if (!e->silent_since) e->silent_since = t;
        else if (t - e->silent_since > (OWN_DEVICE(e->kind) ? 1.0 : 8.0)) {
            output_close(e);
            e->silent_since = 0;
        }
        if (!e->opened && !e->want_pause && e->cur && !e->pending && !e->lost && (e->kind <= OUT_NULL || e->kind == OUT_ASIO)) {  /* goes on after a pause */
            if (!output_open(e, e->cur->rate)) { if (t > e->retry_at) { e->retry_at = t + 0.7; InterlockedExchange(&e->lost, 1); } }
            else if (e->out_rate != e->cur->rate) restart_at(e, position(e));
        }
        if (e->opened && e->out_rate && e->cur && !e->pending && e->cur->rate != e->out_rate) restart_at(e, position(e));
        /* the calibration noise: the device is opened for it */
        if (e->noise && !e->opened && !e->pending && !e->lost && t > e->retry_at && e->kind != OUT_FILE) {
            int r = e->cur ? e->cur->rate : e->out_rate ? e->out_rate : 48000;
            if (OWN_DEVICE(e->kind)) { int d = device_rate(e, r); if (d) r = d; }
            if (!output_open(e, r)) { e->retry_at = t + 0.7; InterlockedExchange(&e->lost, 1); }
        }
        /* comparing: the device is opened when there's something to hear */
        if (e->cmp.active && !e->opened && !e->want_pause && !e->lost && t > e->retry_at) {
            if (!output_open(e, e->cmp.rate)) { e->retry_at = t + 0.7; InterlockedExchange(&e->lost, 1); }
        }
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
    e->old_speed = e->old_v1 = 1;
    e->guard_env = e->guard_shown = e->guard_most = 1;
    e->guard_on = e->dither_mode = e->follow = 1;
    e->resampler = 2;
    e->asio_right = 1;
    e->mon_from[0] = e->mon_from[3] = e->mon_to[0] = e->mon_to[3] = e->mon_t = 1;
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
    for (int s = 0; s < CMP_SLOTS; s++) free(e->cmp.buf[s]);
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

/* The next song, from `start` (its seconds), and AutoMix's plan for the change to it: from the song `from`, which goes on at its own
   speed until `ramp` (its seconds), then changes speed evenly to `speed` (its frames a frame out) at `out`, where this one comes in,
   and on to `speed_end` by `end`; the two overlap for `len` (this one's seconds), the one going out, the other in. len 0: no AutoMix,
   the usual change. */
API void eg_next_mix(Engine *e, const wchar_t *path, double start, double begin, double end, double gain, LONG64 id, LONG64 from, double out,
                     double ramp, double speed, double mix_end, double speed_end, double len) {
    Cmd *c = song(2, path, start, begin, end, gain, id);
    c->from = from; c->mix_out = out; c->mix_ramp = ramp; c->mix_speed = speed; c->mix_len = len;
    c->mix_end = mix_end; c->mix_speed_end = speed_end;
    push(e, c);
}

/* how many changes so far were AutoMix's */
API LONG64 eg_automixes(Engine *e) { return e->automixes; }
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

/* The path's own settings: the peak guard on or off; dither 0 none, 1 TPDF, 2 shaped; the converter 0..3 (see RESAMPLER); whether
   the device follows the song's rate. A song is decoded anew where the converter or the rate it needs has changed. */
API void eg_path(Engine *e, int guard, int dither, int resampler, int follow) {
    AcquireSRWLockExclusive(&e->lock);
    int again = (resampler & 3) != e->resampler || (!!follow != e->follow && OWN_DEVICE(e->kind));
    e->guard_on = !!guard;
    e->dither_mode = dither < 0 || dither > 2 ? 1 : dither;
    e->resampler = resampler & 3;
    e->follow = !!follow;
    ReleaseSRWLockExclusive(&e->lock);
    if (again) {
        Cmd *c = calloc(1, sizeof *c);
        c->what = 8;
        push(e, c);
    }
}

/* ASIO: which of the device's channels take left and right (the same one: both, mixed), frames in a buffer (0: the driver's choice).
   Used from the next time it opens; if it's open now, it opens again. */
API void eg_asio(Engine *e, int left, int right, int frames) {
    AcquireSRWLockExclusive(&e->lock);
    int again = e->kind == OUT_ASIO && (left != e->asio_left || right != e->asio_right || frames != e->asio_buf);
    e->asio_left = left < 0 ? 0 : left;
    e->asio_right = right < 0 ? 0 : right;
    e->asio_buf = frames < 0 ? 0 : frames;
    ReleaseSRWLockExclusive(&e->lock);
    if (again) {
        Cmd *c = calloc(1, sizeof *c);
        c->what = 7;
        c->flag = 1;
        push(e, c);
    }
}

/* The monitor section: 0 stereo, 1 mono (the middle alone), 2 the sides alone, 3 left alone, 4 right alone (both in both speakers);
   left and right exchanged; left or right turned over (its polarity). Changes over 10 ms, so it doesn't click. */
API void eg_monitor(Engine *e, int mode, int swap, int flip_left, int flip_right) {
    static const double M[5][4] = {{1, 0, 0, 1}, {.5, .5, .5, .5}, {.5, -.5, .5, -.5}, {1, 0, 1, 0}, {0, 1, 0, 1}};
    double m[4];
    memcpy(m, M[mode < 0 || mode > 4 ? 0 : mode], sizeof m);
    if (swap) { double a = m[0], b = m[1]; m[0] = m[2]; m[1] = m[3]; m[2] = a; m[3] = b; }
    if (flip_left) { m[0] = -m[0]; m[1] = -m[1]; }
    if (flip_right) { m[2] = -m[2]; m[3] = -m[3]; }
    AcquireSRWLockExclusive(&e->lock);
    if (memcmp(m, e->mon_to, sizeof m)) {
        double t = e->mon_t;
        for (int k = 0; k < 4; k++) e->mon_from[k] = e->mon_from[k] + (e->mon_to[k] - e->mon_from[k]) * (t < 1 ? t : 1);
        memcpy(e->mon_to, m, sizeof m);
        e->mon_t = e->opened ? 0 : 1;
        if (e->mon_t >= 1) memcpy(e->mon_from, m, sizeof m);
    }
    e->mon_on = !(m[0] == 1 && m[1] == 0 && m[2] == 0 && m[3] == 1);
    ReleaseSRWLockExclusive(&e->lock);
}

/* calibration noise: 0 off, 1 left, 2 right, 3 both */
API void eg_noise(Engine *e, int which) {
    InterlockedExchange(&e->noise, which & 3);
    SetEvent(e->wakeup);
}

/* karaoke: the voice turned down, 0 (not at all) to 1 (as far as it goes), over 50 ms; what's taken away of the middle, lo to hi Hz */
API void eg_karaoke(Engine *e, double amount, double lo, double hi) {
    AcquireSRWLockExclusive(&e->lock);
    e->kar = amount < 0 ? 0 : amount > 1 ? 1 : amount;
    e->kar_lo = lo < 40 ? 40 : lo > 400 ? 400 : lo;
    e->kar_hi = hi < 2000 ? 2000 : hi > 16000 ? 16000 : hi;
    ReleaseSRWLockExclusive(&e->lock);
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
    rack_need(&e->rack, n, ids, types, settings, need);
    ReleaseSRWLockShared(&e->lock);
    for (int i = 0; i < n; i++) made[i] = need[i] ? fx_make(e, ids[i], types[i], settings + i * FXP, rate) : NULL;
    AcquireSRWLockExclusive(&e->lock);
    rack_place(&e->rack, n, ids, types, settings, made, need);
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

/* What one of them shows the engineer's view: the most it took away or added in up to four bands (dB), the highest peaks in and out
   since it was last read, the level its detector sees (dB), how late it is (frames), whether it broke, how far it's faded in.
   Reading starts the next time over. Says whether it's there. */
static int fx_read(Rack *r, int id, double *out) {
    for (int i = 0; i < r->n; i++) {
        Fx *f = r->f[i];
        if (f->id != id || f->on_to <= 0) continue;
        for (int k = 0; k < 4; k++) out[k] = f->gr[k];
        out[4] = f->pk_in; out[5] = f->pk_out; out[6] = f->lvl; out[7] = f->lat; out[8] = f->broken; out[9] = f->on;
        InterlockedIncrement(&f->taken);
        return 1;
    }
    return 0;
}
API int eg_fx_read(Engine *e, int id, double *out) {
    AcquireSRWLockShared(&e->lock);
    int got = fx_read(&e->rack, id, out);
    ReleaseSRWLockShared(&e->lock);
    return got;
}

/* For tests: a rack of its own, set and run as the engine does, with no device. `instant`: what's new is there at once, not faded in. */
API Rack *eg_rack_new(void) {
    Rack *r = calloc(1, sizeof *r);
    if (r) r->gain = 1;
    return r;
}
API void eg_rack_set(Rack *r, int n, const int *ids, const int *types, const double *settings, int rate, int instant) {
    Fx *made[FXMAX];
    int need[FXMAX];
    if (n > FXMAX / 2) n = FXMAX / 2;
    rack_need(r, n, ids, types, settings, need);
    for (int i = 0; i < n; i++) made[i] = need[i] ? fx_new(ids[i], types[i], settings + i * FXP, rate, NULL) : NULL;
    rack_place(r, n, ids, types, settings, made, need);
    for (int i = 0; i < n; i++) fx_free(made[i]);
    if (instant)
        for (int k = 0; k < r->n; k++) {
            Fx *f = r->f[k];
            f->on = f->on_to;
            if (f->was) { fx_free(f->was); f->was = NULL; }
        }
    rack_tidy(r);
}
API int eg_rack_run(Rack *r, double *buf, int frames, int rate) {
    unsigned old = _mm_getcsr();
    _mm_setcsr(old | 0x8040);
    for (int at = 0; at < frames; at += 480) rack_run(r, buf + (size_t)at * 2, frames - at < 480 ? frames - at : 480, rate, 1);
    _mm_setcsr(old);
    rack_tidy(r);
    return r->lat;
}
API int eg_rack_read(Rack *r, int id, double *out) { return fx_read(r, id, out); }
API void eg_rack_free(Rack *r) {
    if (!r) return;
    rack_tidy(r);
    for (int i = 0; i < r->n; i++) fx_free(r->f[i]);
    free(r);
}

/* For the engineer's view: what comes out of these processors, made fresh each time, for a sine at each of these levels (dBFS): its
   peak over the last fifth, in dBFS. Their curves as measured, not as drawn. */
API int eg_fx_curve(int n, const int *ids, const int *types, const double *ps, int rate, const double *levels, int nl, double freq, double seconds, double *out) {
    int frames = (int)(seconds * rate);
    if (frames < 2000) frames = 2000;
    double *buf = malloc(sizeof(double) * 2 * (size_t)frames);
    if (!buf || rate < 2000) { free(buf); return 0; }
    for (int k = 0; k < nl; k++) {
        Rack *r = eg_rack_new();
        if (!r) break;
        eg_rack_set(r, n, ids, types, ps, rate, 1);
        double a = pow(10, levels[k] / 20), pk = 0;
        for (int i = 0; i < frames; i++) buf[i * 2] = buf[i * 2 + 1] = a * sin(2 * PI * freq * i / rate);
        eg_rack_run(r, buf, frames, rate);
        for (int i = frames - frames / 5; i < frames; i++) pk = fmax(pk, fmax(fabs(buf[i * 2]), fabs(buf[i * 2 + 1])));
        out[k] = 20 * log10(pk + 1e-30);
        eg_rack_free(r);
    }
    free(buf);
    return 1;
}

/* For the engineer's view: an equalizer's curve as its formulas give it, in dB at these frequencies. `p` as the equalizer for
   engineers takes it: length, gain, then ten bands of kind, Hz, dB, Q, sections. */
API void eg_eq_curve(const double *p, int rate, const double *hz, int n, double *db) {
    Biquad c[LPB * 4];
    int m = lpeq_biquads(p, rate, c);
    for (int i = 0; i < n; i++) {
        double w = 2 * PI * clampd(hz[i], 0, rate * .5) / rate, g = dbl(p[1]);
        for (int k = 0; k < m; k++) g *= bq_mag(&c[k], w);
        db[i] = 20 * log10(g + 1e-30);
    }
}

/* ...and as it comes out of these processors, made fresh: a click (on both sides) run through them, measured at these frequencies.
   The left side, in dB. Says how late they are, in frames, or -1. */
API int eg_fx_response(int n, const int *ids, const int *types, const double *ps, int rate, const double *hz, int nh, double seconds, double *db) {
    int frames = (int)(seconds * rate), lat;
    if (frames < 4096) frames = 4096;
    double *buf = calloc((size_t)frames * 2, sizeof(double));
    Rack *r = eg_rack_new();
    if (!buf || !r || rate < 2000) { free(buf); eg_rack_free(r); return -1; }
    eg_rack_set(r, n, ids, types, ps, rate, 1);
    buf[0] = buf[1] = .01;
    lat = eg_rack_run(r, buf, frames, rate);
    for (int k = 0; k < nh; k++) {
        double w = 2 * PI * hz[k] / rate, c = 2 * cos(w), s1 = 0, s2 = 0;
        for (int i = 0; i < frames; i++) { double s0 = buf[i * 2] + c * s1 - s2; s2 = s1; s1 = s0; }
        double re = s1 - s2 * cos(w), im = s2 * sin(w);
        db[k] = 10 * log10((re * re + im * im) / 1e-4 + 1e-30);
    }
    free(buf);
    eg_rack_free(r);
    return lat;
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

/* A song plays from its stems (a file of 8 channels: drums, bass, other, vocals, each a pair), mixed by `pan` (FFmpeg's pan filter, to
   stereo); `file` empty: from itself again. Where it's playing (or next), it's decoded anew from where it is. */
API void eg_stems(Engine *e, const wchar_t *song, double begin, const wchar_t *file, const wchar_t *pan) {
    if (!song || !song[0]) return;
    int changed = 0;
    AcquireSRWLockExclusive(&e->lock);
    int at = -1, free_one = -1, oldest = 0;
    for (int i = 0; i < 4; i++) {
        if (e->stems[i].used && !_wcsicmp(e->stems[i].song, song) && fabs(e->stems[i].begin - begin) < 1e-3) at = i;
        if (!e->stems[i].used && free_one < 0) free_one = i;
        if (e->stems[i].when < e->stems[oldest].when) oldest = i;
    }
    if (!file || !file[0] || !pan || !pan[0]) {
        if (at >= 0) { e->stems[at].used = 0; changed = 1; }
    } else {
        if (at < 0) at = free_one >= 0 ? free_one : oldest;
        changed = !e->stems[at].used || wcscmp(e->stems[at].file, file) || wcscmp(e->stems[at].pan, pan);
        wcsncpy(e->stems[at].song, song, 1023);
        wcsncpy(e->stems[at].file, file, 1023);
        wcsncpy(e->stems[at].pan, pan, 319);
        e->stems[at].begin = begin;
        e->stems[at].used = 1;
        e->stems[at].when = GetTickCount64();
    }
    /* playing (or about to): decoded anew from where it is; next, and decoded already: that one alone anew (one only asked for
       yet finds its stems when it's opened) */
    int now = changed && ((e->cur && !_wcsicmp(e->cur->path, song)) || (e->pending && !_wcsicmp(e->pending->path, song)));
    int next = changed && !now && e->next && !_wcsicmp(e->next->path, song);
    ReleaseSRWLockExclusive(&e->lock);
    if (now || next) {
        Cmd *c = calloc(1, sizeof *c);
        c->what = now ? 7 : 9;
        push(e, c);
    }
}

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
    if (e->cmp.active) {
        LONG64 p = (e->cmp.owns ? e->cmp.own[e->cmp.sel] : e->cmp.at) - (e->opened ? e->latency + LOOK + e->rack.lat : 0);
        s->pos = e->cmp.rate && p > 0 ? (double)p / e->cmp.rate : 0;
        s->playing = !e->want_pause && !e->cmp.ended;
    }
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
    s->guard_events = e->guard_events;
    s->guard_frames = e->guard_frames;
    s->overs = e->overs;
    s->guard_most = e->guard_most;
    s->guard_on = e->guard_on;
    s->dither = e->dither_mode;
    s->resampler = e->resampler;
    s->follow = e->follow;
    s->monitor = e->mon_on || e->mon_t < 1;
    s->latency = e->opened ? (int)e->latency : 0;
    s->buf_frames = e->opened ? (int)e->buf_frames : 0;
    s->asio_type = e->opened && e->kind == OUT_ASIO ? asio_type() : -1;
    s->dropouts = e->dropouts + (e->kind == OUT_ASIO ? asio_dropouts() : 0);
    s->noise = e->noise;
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
static void fft(double *re, double *im, int n) {
    for (int i = 1, j = 0; i < n; i++) {
        int bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) { double t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
    }
    for (int len = 2; len <= n; len <<= 1) {
        double a = -2 * PI / len, wr = cos(a), wi = sin(a);
        for (int i = 0; i < n; i += len) {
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
}

static double hann[FN];
static void hann_ready(void) {
    static int ready;
    if (!ready) { for (int i = 0; i < FN; i++) hann[i] = 0.5 - 0.5 * cos(2 * PI * i / FN); ready = 1; }
}

#include "egana.h"

/* the last n frames at a point, left and right by turns; 0 if there's nothing to take them from */
static int ana_take(Engine *e, int point, float *lr, int n) {
    if (!e->opened) return 0;
    AcquireSRWLockShared(&e->lock);
    for (int i = 0; i < n; i++) {
        const float *t;
        LONG64 at;
        if (point == 2) { at = e->tap_w - e->latency - n + i; t = e->tap[at & (TAPN - 1)]; }
        else { int p = point == 0 ? 0 : 1; at = e->mtap_w[p] - n + i; t = e->mtap[p][at & (TAPN - 1)]; }
        lr[i * 2] = at < 0 ? 0 : t[0];
        lr[i * 2 + 1] = at < 0 ? 0 : t[1];
    }
    ReleaseSRWLockShared(&e->lock);
    return 1;
}

API int eg_analyze(Engine *e, int point, int chan, int n, int win, int reduce, float *out, float *out2, int cols, double fmin, double fmax) {
    if (n < 256 || n > ANA_MAX) return 0;
    float *lr = malloc(sizeof(float) * n * 2);
    int ok = lr && ana_take(e, point, lr, n) && ana_core(lr, n, e->out_rate ? e->out_rate : 48000, chan, win, reduce, out, out2, cols, fmin, fmax);
    free(lr);
    return ok;
}

/* the same over frames from elsewhere (a file, a test): the last n of them, or all with silence before */
API int eg_analyze_buf(const float *frames, int count, int rate, int chan, int n, int win, int reduce, float *out, float *out2, int cols, double fmin, double fmax) {
    if (n < 256 || n > ANA_MAX || count < 0) return 0;
    float *lr = calloc((size_t)n * 2, sizeof(float));
    if (!lr) return 0;
    int take = count < n ? count : n;
    memcpy(lr + (size_t)(n - take) * 2, frames + (size_t)(count - take) * 2, sizeof(float) * take * 2);
    int ok = ana_core(lr, n, rate, chan, win, reduce, out, out2, cols, fmin, fmax);
    free(lr);
    return ok;
}

#include "egcmp.h"
#include "egcheck.h"
#include "egbeat.h"
#include "egfix.h"

/* frames of music made since the engine was made: with the look-ahead, where a file's music begins and ends */
API LONG64 eg_played(Engine *e) {
    AcquireSRWLockShared(&e->lock);
    LONG64 p = e->played;
    ReleaseSRWLockShared(&e->lock);
    return p;
}

/* the histogram of levels at a point: for left, then right, LVB steps, those below and those at full scale */
API int eg_levels(Engine *e, int point, unsigned *out) {
    if (point < 0 || point > 2) point = 2;
    AcquireSRWLockShared(&e->lock);
    memcpy(out, e->meter[point].lv, sizeof e->meter[point].lv);
    ReleaseSRWLockShared(&e->lock);
    return LVB;
}

API int eg_spectrum(Engine *e, float *out, int bands, double fmin, double fmax) {
    hann_ready();
    double *win = hann;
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
    fft(re, im, FN);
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

/* ------------------------------------------------------------------ meters */
API void eg_meter(Engine *e, int point, MeterOut *o) {
    if (point < 0 || point > 2) point = 2;
    AcquireSRWLockExclusive(&e->lock);
    meter_read(&e->meter[point], o);
    ReleaseSRWLockExclusive(&e->lock);
}

/* what: 0 start anew, 1 pause, 2 go on, 3 anew with every song, 4 across songs, 5 the histogram of levels anew; point -1: all three */
API void eg_meter_ctl(Engine *e, int point, int what) {
    AcquireSRWLockExclusive(&e->lock);
    for (int p = 0; p < 3; p++) {
        if (point >= 0 && p != point) continue;
        Meter *m = &e->meter[p];
        if (what == 0) meter_reset(m);
        else if (what == 1) m->paused = 1;
        else if (what == 2) m->paused = 0;
        else if (what == 5) memset(m->lv, 0, sizeof m->lv);
    }
    if (what == 3) e->meter_per_song = 1;
    if (what == 4) e->meter_per_song = 0;
    ReleaseSRWLockExclusive(&e->lock);
}

/* how alike left and right are in each band, -1 to 1, from the last FN frames at that point */
API int eg_correlation(Engine *e, int point, float *out, int bands, double fmin, double fmax) {
    hann_ready();
    double *buf = malloc(sizeof(double) * FN * 4);
    if (!buf || !e->opened) { free(buf); for (int b = 0; b < bands; b++) out[b] = 0; return 0; }
    double *lr = buf, *li = buf + FN, *rr = buf + 2 * FN, *ri = buf + 3 * FN;
    AcquireSRWLockShared(&e->lock);
    for (int i = 0; i < FN; i++) {
        const float *t;
        LONG64 at;
        if (point == 2) { at = e->tap_w - e->latency - FN + i; t = e->tap[at & (TAPN - 1)]; }
        else { int p = point == 0 ? 0 : 1; at = e->mtap_w[p] - FN + i; t = e->mtap[p][at & (TAPN - 1)]; }
        lr[i] = at < 0 ? 0 : t[0] * hann[i];
        rr[i] = at < 0 ? 0 : t[1] * hann[i];
        li[i] = ri[i] = 0;
    }
    int rate = e->out_rate ? e->out_rate : 48000;
    ReleaseSRWLockShared(&e->lock);
    fft(lr, li, FN);
    fft(rr, ri, FN);
    double span = log(fmax / fmin);
    int any = 0;
    for (int b = 0; b < bands; b++) {
        double f0 = fmin * exp(span * b / bands), f1 = fmin * exp(span * (b + 1) / bands), xy = 0, xx = 0, yy = 0;
        int k0 = (int)floor(f0 * FN / rate), k1 = (int)ceil(f1 * FN / rate);
        if (k1 <= k0) k1 = k0 + 1;
        for (int k = k0; k < k1 && k < FN / 2; k++) {
            xy += lr[k] * rr[k] + li[k] * ri[k];
            xx += lr[k] * lr[k] + li[k] * li[k];
            yy += rr[k] * rr[k] + ri[k] * ri[k];
        }
        out[b] = xx * yy > 1e-18 ? (float)(xy / sqrt(xx * yy)) : 0;
        any |= xx * yy > 1e-18;
    }
    free(buf);
    return any;
}

/* a meter of its own, for tests and for files: */
API Meter *eg_meter_new(int rate) {
    Meter *m = calloc(1, sizeof *m);
    if (m) meter_init(m, rate);
    return m;
}
API void eg_meter_feed(Meter *m, const double *buf, int n) { meter_run(m, buf, n, m->rate); }
API void eg_meter_feedf(Meter *m, const float *buf, LONG64 n) {
    double tmp[2048];
    for (LONG64 at = 0; at < n; at += 1024) {
        int k = (int)(n - at < 1024 ? n - at : 1024);
        for (int i = 0; i < k * 2; i++) tmp[i] = buf[at * 2 + i];
        meter_run(m, tmp, k, m->rate);
    }
}
API void eg_meter_get(Meter *m, MeterOut *o) { meter_read(m, o); }
API void eg_meter_free(Meter *m) { free(m); }
API int eg_meter_levels(Meter *m, unsigned *out) { memcpy(out, m->lv, sizeof m->lv); return LVB; }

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
