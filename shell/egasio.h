/* ASIO (Steinberg's Audio Stream Input/Output): a sound device's own driver, past Windows' audio, as studios use it.
 *
 * A driver is a COM object inside Lyrelight's process. It's made on a thread of its own, a single-threaded apartment as drivers
 * expect, which also passes on their window messages; everything Lyrelight asks of it is asked on that thread. The driver calls
 * back from a thread of its own (bufferSwitch): there the music is made as for the other outputs (produce) and put in the two
 * channels chosen, in the kind of sample the device wants.
 *
 * There's one driver at a time in a process: the callbacks carry no pointer, so what they need is here, in AD.
 *
 * The types are Steinberg's, in shell/asio (ASIO SDK 2.3.4), used under the GNU GPL v3, one of the two licences it's offered under.
 * The driver's table of functions is written out below in C: on 64-bit Windows a C++ method is a function with `this` first.
 * ASIO is a trademark of Steinberg Media Technologies GmbH.
 */
#ifndef _WIN64
#error "the ASIO driver's table of functions below is laid out for 64-bit Windows"
#endif
#pragma pack(push, 4)
#include "asio/asiosys.h"
#include "asio/asio.h"
#pragma pack(pop)

typedef struct IASIO IASIO;
typedef struct IASIOVtbl {
    HRESULT (STDMETHODCALLTYPE *QueryInterface)(IASIO *, REFIID, void **);
    ULONG (STDMETHODCALLTYPE *AddRef)(IASIO *);
    ULONG (STDMETHODCALLTYPE *Release)(IASIO *);
    ASIOBool (*init)(IASIO *, void *sysHandle);
    void (*getDriverName)(IASIO *, char *name);
    long (*getDriverVersion)(IASIO *);
    void (*getErrorMessage)(IASIO *, char *text);
    ASIOError (*start)(IASIO *);
    ASIOError (*stop)(IASIO *);
    ASIOError (*getChannels)(IASIO *, long *ins, long *outs);
    ASIOError (*getLatencies)(IASIO *, long *in, long *out);
    ASIOError (*getBufferSize)(IASIO *, long *least, long *most, long *preferred, long *granularity);
    ASIOError (*canSampleRate)(IASIO *, ASIOSampleRate rate);
    ASIOError (*getSampleRate)(IASIO *, ASIOSampleRate *rate);
    ASIOError (*setSampleRate)(IASIO *, ASIOSampleRate rate);
    ASIOError (*getClockSources)(IASIO *, ASIOClockSource *clocks, long *n);
    ASIOError (*setClockSource)(IASIO *, long reference);
    ASIOError (*getSamplePosition)(IASIO *, ASIOSamples *pos, ASIOTimeStamp *stamp);
    ASIOError (*getChannelInfo)(IASIO *, ASIOChannelInfo *info);
    ASIOError (*createBuffers)(IASIO *, ASIOBufferInfo *infos, long n, long frames, ASIOCallbacks *callbacks);
    ASIOError (*disposeBuffers)(IASIO *);
    ASIOError (*controlPanel)(IASIO *);
    ASIOError (*future)(IASIO *, long selector, void *opt);
    ASIOError (*outputReady)(IASIO *);
} IASIOVtbl;
struct IASIO { const IASIOVtbl *v; };

#define ASIO_CH 64
#define ASIO_TEST L"Lyrelight test driver"
static const int ASIO_RATES[] = {44100, 48000, 88200, 96000, 176400, 192000, 352800, 384000};

/* what a driver says of itself, for Python */
typedef struct AsioInfo {
    int ok, inputs, outputs, least, most, preferred, granularity, type, in_lat, out_lat, version, rates;  /* rates: a bit for each ASIO_RATES */
    double rate;
    wchar_t name[64], error[200];
    wchar_t channels[ASIO_CH][32];
} AsioInfo;

enum { ASK_OPEN = 1, ASK_START, ASK_CLOSE, ASK_RATE, ASK_INFO, ASK_PANEL, ASK_RELEASE, ASK_LATENCY };

static struct {
    HANDLE thread, ask, done;
    CRITICAL_SECTION cs;       /* one question at a time */
    HWND wnd;
    volatile LONG stuck;       /* the driver stopped answering: asked nothing more */
    /* the question */
    int what, result, rate;
    Engine *e;
    const wchar_t *name;
    AsioInfo *info;
    /* the driver */
    IASIO *drv;
    HMODULE dll;
    wchar_t loaded[160];
    double let_go;             /* loaded but not playing: let go at this time (seconds, now_s's) */
    Engine *volatile owner;    /* the engine it plays for */
    volatile LONG running;
    ASIOBufferInfo bi[2];
    int nch, swap;
    long frames, out_lat, in_lat;
    ASIOSampleType type;
    int ready;                 /* the driver has outputReady() */
    double period;             /* seconds a buffer lasts */
    LONG64 last, qpf, calls;
    double worst;              /* the longest the music took to make, as a share of a buffer's time */
    volatile LONG late, slow, overloads, resets;
    BYTE *tmp;
    wchar_t test[MAX_PATH];    /* tests: the driver from this file, called ASIO_TEST */
    char err[300];
} AD;
static INIT_ONCE asio_once = INIT_ONCE_STATIC_INIT;

static double asio_now(void) {
    LARGE_INTEGER t;
    QueryPerformanceCounter(&t);
    return (double)t.QuadPart / AD.qpf;
}

static void asio_say(const char *fmt, ...) {
    va_list ap;
    va_start(ap, fmt);
    _vsnprintf(AD.err, sizeof AD.err - 1, fmt, ap);
    AD.err[sizeof AD.err - 1] = 0;
    va_end(ap);
}

static void asio_name(const wchar_t *w, char *out, int cap) {
    if (!WideCharToMultiByte(CP_UTF8, 0, w, -1, out, cap, NULL, NULL)) out[0] = 0;
    out[cap - 1] = 0;
}

/* ------------------------------------------------------------------ the driver's calls, from its own thread */
static void asio_switch(long index, ASIOBool direct) {
    Engine *e = AD.owner;
    (void)direct;
    if (!e || !AD.running || !AD.tmp || index < 0 || index > 1) return;
    LARGE_INTEGER t0, t1;
    QueryPerformanceCounter(&t0);
    if (AD.last && (double)(t0.QuadPart - AD.last) / AD.qpf > AD.period * 1.9) InterlockedIncrement(&AD.late);  /* a buffer went by unfilled */
    AD.last = t0.QuadPart;
    unsigned csr = _mm_getcsr();
    _mm_setcsr(csr | 0x8040);  /* numbers too small to matter are nothing */
    produce(e, AD.tmp, (UINT32)AD.frames);
    _mm_setcsr(csr);
    int b = e->bytes, n = AD.nch;
    for (int c = 0; c < n; c++) {
        BYTE *to = AD.bi[c].buffers[index];
        const BYTE *from = AD.tmp + c * b;
        if (!to) continue;
        for (long i = 0; i < AD.frames; i++, to += b, from += b * n) {
            if (!AD.swap) memcpy(to, from, b);
            else for (int k = 0; k < b; k++) to[k] = from[b - 1 - k];  /* the device wants the highest byte first */
        }
    }
    if (AD.ready) AD.drv->v->outputReady(AD.drv);
    QueryPerformanceCounter(&t1);
    double took = (double)(t1.QuadPart - t0.QuadPart) / AD.qpf / AD.period;
    if (took > AD.worst) AD.worst = took;
    if (took > 1) InterlockedIncrement(&AD.slow);
    AD.calls++;
}

static ASIOTime *asio_switch_time(ASIOTime *t, long index, ASIOBool direct) {
    asio_switch(index, direct);
    return t;
}

static void asio_rate_changed(ASIOSampleRate rate) {
    Engine *e = AD.owner;
    if (e && (int)rate != e->out_rate) InterlockedExchange(&e->lost, 1);  /* opened again, at the rate wanted */
}

static long asio_message(long selector, long value, void *message, double *opt) {
    (void)message; (void)opt;
    switch (selector) {
    case kAsioSelectorSupported:
        return value == kAsioResetRequest || value == kAsioEngineVersion || value == kAsioResyncRequest || value == kAsioLatenciesChanged
               || value == kAsioSupportsTimeInfo || value == kAsioOverload;
    case kAsioEngineVersion: return 2;
    case kAsioResetRequest: {  /* its settings changed (in its panel, say): opened again */
        Engine *e = AD.owner;
        InterlockedIncrement(&AD.resets);
        if (e) InterlockedExchange(&e->lost, 1);
        return 1;
    }
    case kAsioResyncRequest: InterlockedIncrement(&AD.late); return 1;
    case kAsioLatenciesChanged: if (AD.wnd) PostMessageW(AD.wnd, WM_APP + 71, 0, 0); return 1;
    case kAsioSupportsTimeInfo: return 0;
    case kAsioOverload: InterlockedIncrement(&AD.overloads); return 0;
    }
    return 0;
}

static ASIOCallbacks asio_calls = {asio_switch, asio_rate_changed, asio_message, asio_switch_time};

/* ------------------------------------------------------------------ on the driver's thread */
static void asio_unload(void) {
    if (AD.drv) { AD.drv->v->Release(AD.drv); AD.drv = NULL; }
    if (AD.dll) { FreeLibrary(AD.dll); AD.dll = NULL; }
    AD.loaded[0] = 0;
    AD.let_go = 0;
}

static int asio_load(const wchar_t *name) {
    char nm[200];
    if (!name || !name[0]) { asio_say("Choose an ASIO driver in Settings."); return 0; }
    if (AD.drv && !wcscmp(AD.loaded, name)) return 1;
    if (AD.drv && AD.owner) { asio_say("Another ASIO driver is in use."); return 0; }
    asio_unload();
    asio_name(name, nm, sizeof nm);
    IASIO *d = NULL;
    if (AD.test[0] && !wcscmp(name, ASIO_TEST)) {
        AD.dll = LoadLibraryW(AD.test);
        typedef HRESULT(WINAPI * GetClass)(REFCLSID, REFIID, void **);
        GetClass get = AD.dll ? (GetClass)(void *)GetProcAddress(AD.dll, "DllGetClassObject") : NULL;
        IClassFactory *cf = NULL;
        static const GUID any = {0x4c59524c, 0x4c47, 0x4854, {0x54, 0x45, 0x53, 0x54, 0x41, 0x53, 0x49, 0x4f}};
        if (get && SUCCEEDED(get(&any, &IID_IClassFactory, (void **)&cf)) && cf) {
            IClassFactory_CreateInstance(cf, NULL, &any, (void **)&d);
            IClassFactory_Release(cf);
        }
    } else {
        wchar_t key[300], id[64] = L"";
        DWORD n = sizeof id;
        CLSID clsid;
        swprintf(key, 300, L"SOFTWARE\\ASIO\\%ls", name);
        if (RegGetValueW(HKEY_LOCAL_MACHINE, key, L"CLSID", RRF_RT_REG_SZ, NULL, id, &n) == ERROR_SUCCESS && SUCCEEDED(CLSIDFromString(id, &clsid)))
            CoCreateInstance(&clsid, NULL, CLSCTX_INPROC_SERVER, &clsid, (void **)&d);  /* ASIO's way: the class's id asked for as the interface */
    }
    if (!d) {
        if (AD.dll) { FreeLibrary(AD.dll); AD.dll = NULL; }
        asio_say("The ASIO driver \"%s\" isn't installed, or couldn't be loaded.", nm);
        return 0;
    }
    if (!d->v->init(d, AD.wnd)) {
        char m[128] = "";
        d->v->getErrorMessage(d, m);
        m[127] = 0;
        d->v->Release(d);
        if (AD.dll) { FreeLibrary(AD.dll); AD.dll = NULL; }
        asio_say("The ASIO driver \"%s\" couldn't start%s%s", nm, m[0] ? ": " : ".", m);
        return 0;
    }
    AD.drv = d;
    wcsncpy(AD.loaded, name, 159);
    AD.loaded[159] = 0;
    return 1;
}

/* the buffer: as asked, made one the driver takes */
static long asio_frames(long least, long most, long preferred, long granularity, long want) {
    if (want <= 0 || least >= most) return preferred > 0 ? preferred : least;
    if (want < least) want = least;
    if (want > most) want = most;
    if (granularity == -1) {  /* powers of two */
        long best = preferred, gap = LONG_MAX;
        for (long f = 1; f <= most; f *= 2)
            if (f >= least && labs(f - want) < gap) { gap = labs(f - want); best = f; }
        return best;
    }
    if (granularity > 0) {
        long f = least + (want - least + granularity / 2) / granularity * granularity;
        return f > most ? most : f;
    }
    return preferred;
}

/* the format of a kind of sample: bytes, valid bits, floats, low bits, highest byte first; 0 if it can't be made */
static int asio_format(ASIOSampleType t, int *bytes, int *valid, int *flt, int *right, int *swap) {
    *flt = *right = *swap = 0;
    switch (t) {
    case ASIOSTInt16MSB: *swap = 1; /* fall through */
    case ASIOSTInt16LSB: *bytes = 2; *valid = 16; return 1;
    case ASIOSTInt24MSB: *swap = 1; /* fall through */
    case ASIOSTInt24LSB: *bytes = 3; *valid = 24; return 1;
    case ASIOSTInt32MSB: *swap = 1; /* fall through */
    case ASIOSTInt32LSB: *bytes = 4; *valid = 32; return 1;
    case ASIOSTFloat32MSB: *swap = 1; /* fall through */
    case ASIOSTFloat32LSB: *bytes = 4; *valid = 32; *flt = 1; return 1;
    case ASIOSTFloat64MSB: *swap = 1; /* fall through */
    case ASIOSTFloat64LSB: *bytes = 8; *valid = 64; *flt = 2; return 1;
    case ASIOSTInt32MSB16: case ASIOSTInt32MSB18: case ASIOSTInt32MSB20: case ASIOSTInt32MSB24: *swap = 1; t += 16; /* fall through */
    case ASIOSTInt32LSB16: case ASIOSTInt32LSB18: case ASIOSTInt32LSB20: case ASIOSTInt32LSB24:
        *bytes = 4; *right = 1; *valid = t == ASIOSTInt32LSB16 ? 16 : t == ASIOSTInt32LSB18 ? 18 : t == ASIOSTInt32LSB20 ? 20 : 24; return 1;
    }
    return 0;
}

static int asio_rate_for(int rate, int follow) {
    ASIOSampleRate now = 0;
    AD.drv->v->getSampleRate(AD.drv, &now);
    if (!follow && now > 0) return (int)now;
    if (rate <= 0) return now > 0 ? (int)now : 48000;
    IASIO *d = AD.drv;
    if (d->v->canSampleRate(d, rate) == ASE_OK) return rate;
    for (int i = 0; i < 8; i++) if (ASIO_RATES[i] >= rate && ASIO_RATES[i] % rate == 0 && d->v->canSampleRate(d, ASIO_RATES[i]) == ASE_OK) return ASIO_RATES[i];
    for (int i = 7; i >= 0; i--) if (ASIO_RATES[i] < rate && rate % ASIO_RATES[i] == 0 && d->v->canSampleRate(d, ASIO_RATES[i]) == ASE_OK) return ASIO_RATES[i];
    for (int i = 7; i >= 0; i--) if (d->v->canSampleRate(d, ASIO_RATES[i]) == ASE_OK) return ASIO_RATES[i];
    return now > 0 ? (int)now : 0;
}

static void asio_do(void) {
    Engine *e = AD.e;
    AD.result = 0;
    switch (AD.what) {
    case ASK_OPEN: {
        if (AD.owner && AD.owner != e) { asio_say("ASIO is in use by another player."); return; }
        if (AD.owner == e) return;
        if (!asio_load(AD.name)) return;
        IASIO *d = AD.drv;
        char nm[200];
        asio_name(AD.loaded, nm, sizeof nm);
        ASIOSampleRate now = 0;
        d->v->getSampleRate(d, &now);
        if (AD.rate > 0 && (int)now != AD.rate) {
            if (d->v->canSampleRate(d, AD.rate) != ASE_OK || d->v->setSampleRate(d, AD.rate) != ASE_OK) {
                asio_say("The ASIO driver \"%s\" can't play at %d Hz.", nm, AD.rate);
                return;
            }
            for (int i = 0; i < 50 && d->v->getSampleRate(d, &now) == ASE_OK && (int)now != AD.rate; i++) Sleep(10);  /* some take a moment */
        }
        long ins = 0, outs = 0, least = 0, most = 0, preferred = 0, gran = 0;
        if (d->v->getChannels(d, &ins, &outs) != ASE_OK || outs < 1) { asio_say("The ASIO driver \"%s\" has no outputs.", nm); return; }
        AcquireSRWLockShared(&e->lock);
        int left = e->asio_left, right = e->asio_right;
        long want = e->asio_buf;
        ReleaseSRWLockShared(&e->lock);
        if (left >= outs) left = 0;
        if (right >= outs) right = outs > 1 ? 1 : 0;
        AD.nch = left == right ? 1 : 2;
        if (d->v->getBufferSize(d, &least, &most, &preferred, &gran) != ASE_OK) { asio_say("The ASIO driver \"%s\" gave no buffer sizes.", nm); return; }
        AD.frames = asio_frames(least, most, preferred, gran, want);
        ASIOChannelInfo ci[2];
        int bytes = 0, valid = 0, flt = 0, rj = 0, sw = 0;
        for (int c = 0; c < AD.nch; c++) {
            memset(&ci[c], 0, sizeof ci[c]);
            ci[c].channel = c ? right : left;
            ci[c].isInput = ASIOFalse;
            if (d->v->getChannelInfo(d, &ci[c]) != ASE_OK) { asio_say("The ASIO driver \"%s\" didn't describe its outputs.", nm); return; }
        }
        if (AD.nch == 2 && ci[0].type != ci[1].type) { asio_say("The two outputs chosen take different kinds of samples: choose others."); return; }
        if (!asio_format(ci[0].type, &bytes, &valid, &flt, &rj, &sw)) { asio_say("The device takes a kind of sample Lyrelight doesn't make (%ld, DSD?).", (long)ci[0].type); return; }
        memset(AD.bi, 0, sizeof AD.bi);
        for (int c = 0; c < AD.nch; c++) { AD.bi[c].isInput = ASIOFalse; AD.bi[c].channelNum = c ? right : left; }
        AD.type = ci[0].type;
        AD.swap = sw;
        AD.tmp = calloc((size_t)AD.frames * AD.nch, 8);
        if (!AD.tmp) return;
        AD.owner = e;  /* before the buffers: some drivers call at once */
        if (d->v->createBuffers(d, AD.bi, AD.nch, AD.frames, &asio_calls) != ASE_OK) {
            AD.owner = NULL;
            free(AD.tmp);
            AD.tmp = NULL;
            asio_say("The ASIO driver \"%s\" couldn't make buffers of %ld frames.", nm, AD.frames);
            return;
        }
        AD.in_lat = AD.out_lat = 0;
        d->v->getLatencies(d, &AD.in_lat, &AD.out_lat);
        AD.ready = d->v->outputReady(d) == ASE_OK;
        AD.late = AD.slow = AD.overloads = AD.resets = 0;
        AD.worst = 0;
        AD.calls = 0;
        AD.last = 0;
        AD.let_go = 0;
        e->out_rate = (int)(now > 0 ? now : AD.rate);
        AD.period = (double)AD.frames / (e->out_rate ? e->out_rate : 48000);
        e->out_ch = AD.nch;
        e->bytes = bytes;
        e->out_bits = bytes * 8;
        e->out_valid = valid;
        e->out_float = flt;
        e->out_right = rj;
        e->buf_frames = (UINT32)AD.frames;
        InterlockedExchange64(&e->latency, AD.out_lat > 0 ? AD.out_lat : AD.frames);
        wcsncpy(e->dev_name, AD.loaded, 159);
        e->dev_name[159] = 0;
        swprintf(e->cur_dev, 300, L"asio:%ls", AD.loaded);
        AD.result = 1;
        return;
    }
    case ASK_START:
        if (AD.owner != e || !AD.drv) return;
        InterlockedExchange(&AD.running, 1);
        if (AD.drv->v->start(AD.drv) != ASE_OK) {
            InterlockedExchange(&AD.running, 0);
            asio_say("The ASIO driver wouldn't start playing.");
            return;
        }
        AD.result = 1;
        return;
    case ASK_CLOSE:
        if (AD.owner == e && AD.drv) {
            if (AD.running) AD.drv->v->stop(AD.drv);
            InterlockedExchange(&AD.running, 0);
            AD.drv->v->disposeBuffers(AD.drv);
            AD.owner = NULL;
            free(AD.tmp);
            AD.tmp = NULL;
        }
        if (!AD.owner) asio_unload();  /* the device is let go, for other programs */
        AD.result = 1;
        return;
    case ASK_RATE:
        if (AD.owner && AD.owner != e) { asio_say("ASIO is in use by another player."); return; }
        if (!asio_load(AD.name)) return;
        AD.result = asio_rate_for(AD.rate, e->follow);
        if (!AD.owner) AD.let_go = asio_now() + 5;
        return;
    case ASK_INFO: {
        AsioInfo *o = AD.info;
        int had = AD.drv && !wcscmp(AD.loaded, AD.name ? AD.name : L"");
        memset(o, 0, sizeof *o);
        if (!asio_load(AD.name)) { MultiByteToWideChar(CP_UTF8, 0, AD.err, -1, o->error, 199); return; }
        IASIO *d = AD.drv;
        long ins = 0, outs = 0, a = 0, b = 0, c = 0, g = 0, il = 0, ol = 0;
        char nm[32] = "";
        d->v->getDriverName(d, nm);
        nm[31] = 0;
        MultiByteToWideChar(CP_ACP, 0, nm, -1, o->name, 63);
        o->version = d->v->getDriverVersion(d);
        d->v->getChannels(d, &ins, &outs);
        d->v->getBufferSize(d, &a, &b, &c, &g);
        d->v->getSampleRate(d, &o->rate);
        if (AD.owner) { il = AD.in_lat; ol = AD.out_lat; } else d->v->getLatencies(d, &il, &ol);
        o->inputs = ins; o->outputs = outs; o->least = a; o->most = b; o->preferred = c; o->granularity = g; o->in_lat = il; o->out_lat = ol;
        for (int i = 0; i < 8; i++) if (d->v->canSampleRate(d, ASIO_RATES[i]) == ASE_OK) o->rates |= 1 << i;
        o->type = -1;
        for (long i = 0; i < outs && i < ASIO_CH; i++) {
            ASIOChannelInfo ci;
            memset(&ci, 0, sizeof ci);
            ci.channel = i;
            ci.isInput = ASIOFalse;
            if (d->v->getChannelInfo(d, &ci) == ASE_OK) {
                ci.name[31] = 0;
                MultiByteToWideChar(CP_ACP, 0, ci.name, -1, o->channels[i], 31);
                if (i == 0) o->type = ci.type;
            }
        }
        o->ok = 1;
        if (!AD.owner && !had) asio_unload();  /* asked about, not kept */
        AD.result = 1;
        return;
    }
    case ASK_PANEL:
        if (!asio_load(AD.name)) return;
        AD.result = AD.drv->v->controlPanel(AD.drv) == ASE_OK;
        if (!AD.owner) AD.let_go = asio_now() + 120;  /* its window may stay open a while */
        if (!AD.result) asio_say("This driver has no settings window.");
        return;
    case ASK_RELEASE:
        if (!AD.owner) asio_unload();
        AD.result = 1;
        return;
    }
}

static LRESULT CALLBACK asio_window(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == WM_APP + 71 && AD.drv && AD.owner) {  /* its latencies changed */
        long il = 0, ol = 0;
        if (AD.drv->v->getLatencies(AD.drv, &il, &ol) == ASE_OK) {
            AD.in_lat = il;
            AD.out_lat = ol;
            InterlockedExchange64(&AD.owner->latency, ol > 0 ? ol : AD.frames);
        }
        return 0;
    }
    return DefWindowProcW(h, m, w, l);
}

static DWORD WINAPI asio_thread(void *arg) {
    (void)arg;
    CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    HMODULE me = NULL;
    GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT, (LPCWSTR)(void *)asio_window, &me);
    WNDCLASSW wc;
    memset(&wc, 0, sizeof wc);
    wc.lpfnWndProc = asio_window;
    wc.hInstance = me;
    wc.lpszClassName = L"LyrelightASIO";
    RegisterClassW(&wc);
    AD.wnd = CreateWindowExW(0, L"LyrelightASIO", L"Lyrelight ASIO", WS_POPUP, 0, 0, 0, 0, NULL, NULL, me, NULL);  /* never shown */
    SetEvent(AD.done);
    for (;;) {
        DWORD r = MsgWaitForMultipleObjects(1, &AD.ask, FALSE, AD.let_go > 0 ? 250 : INFINITE, QS_ALLINPUT);
        if (r == WAIT_OBJECT_0) {
            asio_do();
            SetEvent(AD.done);
        }
        MSG msg;
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (AD.let_go > 0 && !AD.owner && asio_now() > AD.let_go) asio_unload();
    }
    return 0;
}

static BOOL CALLBACK asio_begin(PINIT_ONCE once, void *arg, void **ctx) {
    (void)once; (void)arg; (void)ctx;
    LARGE_INTEGER f;
    QueryPerformanceFrequency(&f);
    AD.qpf = f.QuadPart;
    InitializeCriticalSection(&AD.cs);
    AD.ask = CreateEventW(NULL, FALSE, FALSE, NULL);
    AD.done = CreateEventW(NULL, FALSE, FALSE, NULL);
    AD.thread = AD.ask && AD.done ? CreateThread(NULL, 0, asio_thread, NULL, 0, NULL) : NULL;
    if (AD.thread) WaitForSingleObject(AD.done, 10000);
    return TRUE;
}

/* asks the driver's thread, and waits: a driver may take its time, but one that doesn't answer in 20 s is given up on */
static int asio_ask(int what, Engine *e, const wchar_t *name, int rate, AsioInfo *info) {
    InitOnceExecuteOnce(&asio_once, asio_begin, NULL, NULL);
    if (!AD.thread) { asio_say("ASIO couldn't be started."); return 0; }
    EnterCriticalSection(&AD.cs);
    int r = 0;
    if (AD.stuck) {
        asio_say("The ASIO driver stopped answering: Lyrelight has to be started again to use it.");
    } else {
        AD.what = what; AD.e = e; AD.name = name; AD.rate = rate; AD.info = info; AD.result = 0;
        SetEvent(AD.ask);
        if (WaitForSingleObject(AD.done, 20000) == WAIT_OBJECT_0) r = AD.result;
        else { InterlockedExchange(&AD.stuck, 1); asio_say("The ASIO driver stopped answering."); }
    }
    LeaveCriticalSection(&AD.cs);
    return r;
}

/* ------------------------------------------------------------------ for the engine */
static Engine *asio_owner(void) { return AD.owner; }
static const char *asio_error(void) { return AD.err[0] ? AD.err : "The ASIO driver couldn't be opened."; }
static int asio_type(void) { return AD.owner ? (int)AD.type : -1; }
static int asio_dropouts(void) { return AD.owner ? (int)(AD.late + AD.slow + AD.overloads) : 0; }
static int asio_open(Engine *e, int rate) { AD.err[0] = 0; return asio_ask(ASK_OPEN, e, e->dev_id, rate, NULL); }
static int asio_start(Engine *e) { return asio_ask(ASK_START, e, e->dev_id, 0, NULL); }
static void asio_close(Engine *e) { asio_ask(ASK_CLOSE, e, e->dev_id, 0, NULL); }
static int asio_rate(Engine *e, int rate) { return asio_ask(ASK_RATE, e, e->dev_id, rate, NULL); }

/* ------------------------------------------------------------------ for Python */
/* "name \t description \n" for every ASIO driver installed */
API int eg_asio_drivers(wchar_t *out, int cap) {
    HKEY k;
    int at = 0, count = 0;
    out[0] = 0;
    if (RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\ASIO", 0, KEY_READ, &k) == ERROR_SUCCESS) {
        wchar_t name[160], desc[200];
        for (DWORD i = 0;; i++) {
            DWORD n = 160;
            if (RegEnumKeyExW(k, i, name, &n, NULL, NULL, NULL, NULL) != ERROR_SUCCESS) break;
            DWORD dn = sizeof desc;
            if (RegGetValueW(k, name, L"Description", RRF_RT_REG_SZ, NULL, desc, &dn) != ERROR_SUCCESS) wcscpy(desc, name);
            int need = (int)(wcslen(name) + wcslen(desc)) + 4;
            if (at + need < cap) { at += swprintf(out + at, cap - at, L"%ls\t%ls\n", name, desc); count++; }
        }
        RegCloseKey(k);
    }
    if (AD.test[0] && at + 60 < cap) { at += swprintf(out + at, cap - at, L"%ls\t%ls\n", ASIO_TEST, ASIO_TEST); count++; }
    return count;
}

/* what a driver says of itself. This loads it, which may take the device a moment; it's let go again unless it plays. */
API int eg_asio_info(const wchar_t *name, AsioInfo *out) {
    memset(out, 0, sizeof *out);
    int r = asio_ask(ASK_INFO, NULL, name, 0, out);
    if (!r && !out->error[0]) MultiByteToWideChar(CP_UTF8, 0, asio_error(), -1, out->error, 199);
    return r;
}

/* the driver's own settings window */
API int eg_asio_panel(const wchar_t *name, wchar_t *error, int cap) {
    int r = asio_ask(ASK_PANEL, NULL, name, 0, NULL);
    if (error && cap > 0) { error[0] = 0; if (!r) MultiByteToWideChar(CP_UTF8, 0, asio_error(), -1, error, cap); }
    return r;
}

/* a driver loaded only to be asked about, or for its panel, is let go now */
API void eg_asio_release(void) {
    if (AD.thread) asio_ask(ASK_RELEASE, NULL, L"", 0, NULL);
}

/* for tests: a driver from this file, listed as ASIO_TEST, in place of an installed one */
API void eg_asio_test(const wchar_t *dll) {
    wcsncpy(AD.test, dll ? dll : L"", MAX_PATH - 1);
    AD.test[MAX_PATH - 1] = 0;
}

/* for tests: calls, the longest one as a share of a buffer's time, late, slow, overloads, resets, frames, the device's latency */
API void eg_asio_stats(double *out) {
    out[0] = (double)AD.calls; out[1] = AD.worst; out[2] = AD.late; out[3] = AD.slow; out[4] = AD.overloads; out[5] = AD.resets;
    out[6] = (double)AD.frames; out[7] = AD.out_lat;
}
