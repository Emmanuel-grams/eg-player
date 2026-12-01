/* Lyrelight's side of Windows' media controls: the volume menu, the lock screen, media keys and headset buttons.
 *
 * Windows calls back on threads of its own. Nothing of the player runs there: a press is written into a small
 * queue, and the player reads the queue on its own thread (egm_next). What the player wants shown goes the other
 * way, through a worker thread, so a slow or broken Windows service never holds up the player.
 *
 * The objects Windows calls are static and the DLL stays loaded until the process ends: a press that arrives late
 * finds them still there.
 *
 * Built by build.ps1 and setup.ps1 with the Zig C compiler; used by egplayer/mediakeys.py.
 */
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#define _UNICODE
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <objbase.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

#ifdef EGM_TEST
#include "egmedia_test.h" /* guarded memory and made-up failures, for the crash tests */
#else
#define FAIL_POINT(hr) (hr)
#endif

#define API __declspec(dllexport)

/* the order and the names are those of Windows' metadata (Windows.Media.winmd) */
enum { STATUS_CLOSED, STATUS_CHANGING, STATUS_STOPPED, STATUS_PLAYING, STATUS_PAUSED };
enum { TYPE_UNKNOWN, TYPE_MUSIC, TYPE_VIDEO };
enum { EV_SEEK = 100, EV_SHOW = 101 }; /* below that: SystemMediaTransportControlsButton */

enum { SMTC_PUT_STATUS = 7, SMTC_GET_UPDATER = 8, SMTC_PUT_ENABLED = 11, SMTC_PUT_PLAY = 13, SMTC_PUT_STOP = 15,
       SMTC_PUT_PAUSE = 17, SMTC_PUT_FORWARD = 21, SMTC_PUT_REWIND = 23, SMTC_PUT_PREVIOUS = 25, SMTC_PUT_NEXT = 27,
       SMTC_ADD_PRESSED = 32, SMTC_REMOVE_PRESSED = 33 };
enum { SMTC2_PUT_RATE = 11, SMTC2_TIMELINE = 12, SMTC2_ADD_POSITION = 13, SMTC2_REMOVE_POSITION = 14 };
enum { UPD_PUT_TYPE = 7, UPD_PUT_THUMBNAIL = 11, UPD_GET_MUSIC = 12, UPD_GET_VIDEO = 13, UPD_CLEAR = 16, UPD_UPDATE = 17 };
enum { PROPS_PUT_TITLE = 7, VIDEO_PUT_SUBTITLE = 9, MUSIC_PUT_ARTIST = 11 };
enum { TL_PUT_START = 7, TL_PUT_END = 9, TL_PUT_MIN = 11, TL_PUT_MAX = 13, TL_PUT_POSITION = 15 };

#define G(name, a, b, c, d0, d1, d2, d3, d4, d5, d6, d7) \
    static const IID name = { a, b, c, { d0, d1, d2, d3, d4, d5, d6, d7 } }
G(ID_IUnknown, 0x00000000, 0x0000, 0x0000, 0xc0, 0, 0, 0, 0, 0, 0, 0x46);
G(ID_IAgileObject, 0x94ea2b94, 0xe9cc, 0x49e0, 0xc0, 0xff, 0xee, 0x64, 0xca, 0x8f, 0x5b, 0x90);
G(ID_Interop, 0xddb0472d, 0xc911, 0x4a1f, 0x86, 0xd9, 0xdc, 0x3d, 0x71, 0xa9, 0x5f, 0x5a);
G(ID_Smtc, 0x99fa3ff4, 0x1742, 0x42a6, 0x90, 0x2e, 0x08, 0x7d, 0x41, 0xf9, 0x65, 0xec);
G(ID_Smtc2, 0xea98d2f6, 0x7f3c, 0x4af2, 0xa5, 0x86, 0x72, 0x88, 0x98, 0x08, 0xef, 0xb1);
G(ID_Timeline, 0x5125316a, 0xc3a2, 0x475b, 0x85, 0x07, 0x93, 0x53, 0x4d, 0xc8, 0x8f, 0x15);
G(ID_PressedHandler, 0x0557e996, 0x7b23, 0x5bae, 0xaa, 0x81, 0xea, 0x0d, 0x67, 0x11, 0x43, 0xa4);
G(ID_PositionHandler, 0x44e34f15, 0xbdc0, 0x50a7, 0xac, 0xe4, 0x39, 0xe9, 0x1f, 0xb7, 0x53, 0xf1);
G(ID_PressedArgs, 0xb7f47116, 0xa56f, 0x4dc8, 0x9e, 0x11, 0x92, 0x03, 0x1f, 0x4a, 0x87, 0xc2);
G(ID_PositionArgs, 0xb4493f88, 0xeb28, 0x4961, 0x9c, 0x14, 0x33, 0x5e, 0x44, 0xf3, 0xe1, 0x25);
G(ID_RefStatics, 0x857309dc, 0x3fbf, 0x4e7d, 0x98, 0x6f, 0xef, 0x3b, 0x1a, 0x07, 0xa9, 0x64);
G(ID_RandomAccessStream, 0x905a0fe1, 0xbc53, 0x11df, 0x8c, 0x49, 0x00, 0x1e, 0x4f, 0xc6, 0x86, 0xda);

#define MAX_TEXT 512
#define MAX_PICTURE (4u << 20)
#define QUEUE 64
#ifndef RETRY_MS
#define RETRY_MS 5000
#endif
#ifndef MAX_RETRIES
#define MAX_RETRIES 12
#endif
#define CLOSE_MS 2000

/* ------------------------------------------------------------------------------------------- shared state */
typedef struct {
    int enabled, status;
    int play, pause, stop, next, previous, forward, rewind, seek;
    double position, duration, rate;
} EgmState; /* mirrored in mediakeys.py */

typedef struct { int type; wchar_t *title, *subtitle; BYTE *picture; UINT size; } Media;
typedef struct { int what; double value; } Press;

static SRWLOCK g_lock = SRWLOCK_INIT;
static HANDLE g_wake, g_thread;
static HMODULE g_self;
static BOOL g_quit, g_accepting, g_state_new, g_media_new, g_stuck;
static EgmState g_state;
static Media g_media;
static Press g_queue[QUEUE];
static UINT g_head, g_count;
static HRESULT g_result = S_FALSE; /* S_FALSE: not tried yet */
static LONG g_presses, g_dropped;

static void push(int what, double value)
{
    AcquireSRWLockExclusive(&g_lock);
    if (g_accepting) {
        Press *last = g_count ? &g_queue[(g_head + g_count - 1) % QUEUE] : NULL;
        g_presses++;
        if (last && last->what == what && (what == EV_SEEK || what == EV_SHOW)) {
            last->value = value; /* only the latest place counts */
        } else {
            if (g_count == QUEUE) { /* nobody reads: the oldest goes */
                g_head = (g_head + 1) % QUEUE;
                g_count--;
                g_dropped++;
            }
            g_queue[(g_head + g_count) % QUEUE] = (Press){ what, value };
            g_count++;
        }
    }
    ReleaseSRWLockExclusive(&g_lock);
}

/* ------------------------------------------------------------------------------------------- COM, by hand */
typedef struct { void **vt; } Obj;
#define SLOT(o, n, ...) ((HRESULT (STDMETHODCALLTYPE *)(void *, ##__VA_ARGS__))(((Obj *)(o))->vt[n]))

static void drop(void *pp)
{
    Obj **o = pp;
    if (*o) ((ULONG (STDMETHODCALLTYPE *)(void *))((*o)->vt[2]))(*o);
    *o = NULL;
}

static HRESULT query(void *o, const IID *iid, void **out) { return SLOT(o, 0, const IID *, void **)(o, iid, out); }
static HRESULT get_obj(void *o, int n, void **out) { return SLOT(o, n, void **)(o, out); }
static HRESULT put_bool(void *o, int n, int v) { return FAIL_POINT(SLOT(o, n, BYTE)(o, v ? 1 : 0)); }
static HRESULT put_int(void *o, int n, int v) { return FAIL_POINT(SLOT(o, n, int)(o, v)); }
static HRESULT put_i64(void *o, int n, INT64 v) { return SLOT(o, n, INT64)(o, v); }
static HRESULT put_double(void *o, int n, double v) { return SLOT(o, n, double)(o, v); }
static HRESULT put_ptr(void *o, int n, void *v) { return FAIL_POINT(SLOT(o, n, void *)(o, v)); }

static struct {
    HRESULT (WINAPI *RoInitialize)(int);
    void (WINAPI *RoUninitialize)(void);
    HRESULT (WINAPI *RoActivateInstance)(void *, void **);
    HRESULT (WINAPI *RoGetActivationFactory)(void *, const IID *, void **);
    HRESULT (WINAPI *WindowsCreateString)(const wchar_t *, UINT32, void **);
    HRESULT (WINAPI *WindowsDeleteString)(void *);
    HRESULT (WINAPI *CreateRandomAccessStreamOverStream)(void *, int, const IID *, void **);
    void *(WINAPI *SHCreateMemStream)(const BYTE *, UINT);
} api;

static BOOL load_api(void)
{
    HMODULE combase = LoadLibraryExW(L"combase.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    HMODULE shcore = LoadLibraryExW(L"shcore.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    HMODULE shlwapi = LoadLibraryExW(L"shlwapi.dll", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!combase || !shcore || !shlwapi) return FALSE;
#define GET(m, f) do { FARPROC p = GetProcAddress(m, #f); if (!p) return FALSE; memcpy(&api.f, &p, sizeof p); } while (0)
    GET(combase, RoInitialize);
    GET(combase, RoUninitialize);
    GET(combase, RoActivateInstance);
    GET(combase, RoGetActivationFactory);
    GET(combase, WindowsCreateString);
    GET(combase, WindowsDeleteString);
    GET(shcore, CreateRandomAccessStreamOverStream);
    GET(shlwapi, SHCreateMemStream);
#undef GET
    return TRUE;
}

/* A name in Windows' string type, or NULL (which is the empty one). */
static void *hstring(const wchar_t *s)
{
    void *h = NULL;
    size_t n = s ? wcsnlen(s, MAX_TEXT) : 0;
    if (n == MAX_TEXT && IS_HIGH_SURROGATE(s[n - 1])) n--;
    if (!n || FAILED(api.WindowsCreateString(s, (UINT32)n, &h))) return NULL;
    return h;
}

static HRESULT put_text(void *o, int n, const wchar_t *s)
{
    void *h = hstring(s);
    HRESULT hr = SLOT(o, n, void *)(o, h);
    if (h) api.WindowsDeleteString(h);
    return hr;
}

static HRESULT factory(const wchar_t *name, const IID *iid, void **out)
{
    void *h = hstring(name);
    HRESULT hr = api.RoGetActivationFactory(h, iid, out);
    if (h) api.WindowsDeleteString(h);
    return hr;
}

/* ------------------------------------------------------------------------------------------- what Windows calls */
typedef struct { const void *const *vt; const IID *iid; int slot; } Handler;

static HRESULT STDMETHODCALLTYPE handler_query(Handler *self, const IID *iid, void **out)
{
    if (!out) return E_POINTER;
    if (IsEqualGUID(iid, &ID_IUnknown) || IsEqualGUID(iid, &ID_IAgileObject) || IsEqualGUID(iid, self->iid)) {
        *out = self;
        return S_OK;
    }
    *out = NULL;
    return E_NOINTERFACE;
}

static ULONG STDMETHODCALLTYPE handler_addref(Handler *self) { (void)self; return 2; }
static ULONG STDMETHODCALLTYPE handler_release(Handler *self) { (void)self; return 1; }

static HRESULT STDMETHODCALLTYPE pressed(Handler *self, void *sender, void *args)
{
    void *a = NULL;
    int button = -1;
    (void)self; (void)sender;
    if (args && SUCCEEDED(query(args, &ID_PressedArgs, &a))) {
        if (SUCCEEDED(SLOT(a, 6, int *)(a, &button)) && button >= 0 && button < EV_SEEK) push(button, 0);
        drop(&a);
    }
    return S_OK;
}

static HRESULT STDMETHODCALLTYPE moved(Handler *self, void *sender, void *args)
{
    void *a = NULL;
    INT64 t = 0;
    (void)self; (void)sender;
    if (args && SUCCEEDED(query(args, &ID_PositionArgs, &a))) {
        if (SUCCEEDED(SLOT(a, 6, INT64 *)(a, &t))) push(EV_SEEK, t / 1e7);
        drop(&a);
    }
    return S_OK;
}

static const void *const pressed_vt[] = { handler_query, handler_addref, handler_release, pressed };
static const void *const moved_vt[] = { handler_query, handler_addref, handler_release, moved };
static Handler on_pressed = { pressed_vt, &ID_PressedHandler, 0 };
static Handler on_moved = { moved_vt, &ID_PositionHandler, 0 };

/* ------------------------------------------------------------------------------------------- the worker */
typedef struct {
    HWND window;
    void *smtc, *smtc2, *updater;
    INT64 pressed_token, moved_token;
    BOOL has_pressed, has_moved, sent;
    EgmState shown;
} Controls;

static LRESULT CALLBACK window_proc(HWND w, UINT msg, WPARAM wp, LPARAM lp)
{
    switch (msg) {
    case WM_ACTIVATE: /* somebody clicked the video in Windows' media controls */
        if (LOWORD(wp) != WA_INACTIVE) push(EV_SHOW, 0);
        return 0;
    case WM_CLOSE:
        return 0;
    }
    return DefWindowProcW(w, msg, wp, lp);
}

static void controls_close(Controls *c)
{
    if (c->smtc) {
        put_int(c->smtc, SMTC_PUT_STATUS, STATUS_CLOSED);
        if (c->updater) {
            SLOT(c->updater, UPD_CLEAR)(c->updater);
            SLOT(c->updater, UPD_UPDATE)(c->updater);
        }
        put_bool(c->smtc, SMTC_PUT_ENABLED, 0);
        if (c->has_pressed) put_i64(c->smtc, SMTC_REMOVE_PRESSED, c->pressed_token);
    }
    if (c->smtc2 && c->has_moved) put_i64(c->smtc2, SMTC2_REMOVE_POSITION, c->moved_token);
    drop(&c->updater);
    drop(&c->smtc2);
    drop(&c->smtc);
    c->has_pressed = c->has_moved = c->sent = FALSE;
    if (c->window) DestroyWindow(c->window);
    c->window = NULL;
}

static HRESULT controls_open(Controls *c)
{
    void *interop = NULL;
    HRESULT hr;
    memset(c, 0, sizeof *c);
    c->window = CreateWindowExW(WS_EX_TOOLWINDOW, L"EGPlayerMedia", L"Lyrelight", WS_POPUP, 0, 0, 0, 0, NULL, NULL, g_self, NULL);
    if (!c->window) return HRESULT_FROM_WIN32(GetLastError());
    hr = factory(L"Windows.Media.SystemMediaTransportControls", &ID_Interop, &interop);
    if (SUCCEEDED(hr)) hr = FAIL_POINT(SLOT(interop, 6, HWND, const IID *, void **)(interop, c->window, &ID_Smtc, &c->smtc));
    drop(&interop);
    if (SUCCEEDED(hr)) hr = query(c->smtc, &ID_Smtc2, &c->smtc2);
    if (SUCCEEDED(hr)) hr = get_obj(c->smtc, SMTC_GET_UPDATER, &c->updater);
    if (SUCCEEDED(hr)) hr = put_bool(c->smtc, SMTC_PUT_ENABLED, 0);
    if (SUCCEEDED(hr)) {
        hr = FAIL_POINT(SLOT(c->smtc, SMTC_ADD_PRESSED, void *, INT64 *)(c->smtc, &on_pressed, &c->pressed_token));
        c->has_pressed = SUCCEEDED(hr);
    }
    if (SUCCEEDED(hr)) {
        hr = SLOT(c->smtc2, SMTC2_ADD_POSITION, void *, INT64 *)(c->smtc2, &on_moved, &c->moved_token);
        c->has_moved = SUCCEEDED(hr);
    }
    if (FAILED(hr)) controls_close(c);
    return hr;
}

/* The picture as Windows wants it. Without one, or with one that can't be used: NULL. */
static void *picture(const Media *m)
{
    void *mem = NULL, *stream = NULL, *statics = NULL, *ref = NULL;
    if (!m->picture || !m->size) return NULL;
    mem = api.SHCreateMemStream(m->picture, m->size);
    if (mem && SUCCEEDED(api.CreateRandomAccessStreamOverStream(mem, 0, &ID_RandomAccessStream, &stream))
            && SUCCEEDED(factory(L"Windows.Storage.Streams.RandomAccessStreamReference", &ID_RefStatics, &statics))
            && FAILED(SLOT(statics, 8, void *, void **)(statics, stream, &ref)))
        ref = NULL;
    drop(&statics);
    drop(&stream);
    drop(&mem);
    return ref;
}

static HRESULT show_media(Controls *c, const Media *m)
{
    void *props = NULL, *ref = NULL;
    BOOL music = m->type == TYPE_MUSIC;
    HRESULT hr = SLOT(c->updater, UPD_CLEAR)(c->updater);
    if (SUCCEEDED(hr)) hr = put_int(c->updater, UPD_PUT_TYPE, music ? TYPE_MUSIC : TYPE_VIDEO);
    if (SUCCEEDED(hr)) hr = get_obj(c->updater, music ? UPD_GET_MUSIC : UPD_GET_VIDEO, &props);
    if (SUCCEEDED(hr)) {
        put_text(props, PROPS_PUT_TITLE, m->title);
        put_text(props, music ? MUSIC_PUT_ARTIST : VIDEO_PUT_SUBTITLE, m->subtitle);
    }
    drop(&props);
    if (SUCCEEDED(hr) && (ref = picture(m))) {
        put_ptr(c->updater, UPD_PUT_THUMBNAIL, ref);
        drop(&ref);
    }
    if (SUCCEEDED(hr)) hr = FAIL_POINT(SLOT(c->updater, UPD_UPDATE)(c->updater));
    return hr;
}

static HRESULT show_timeline(Controls *c, const EgmState *s)
{
    void *any = NULL, *tl = NULL, *name = hstring(L"Windows.Media.SystemMediaTransportControlsTimelineProperties");
    INT64 end = (INT64)(s->duration * 1e7), at = (INT64)(s->position * 1e7);
    HRESULT hr = api.RoActivateInstance(name, &any);
    if (name) api.WindowsDeleteString(name);
    if (SUCCEEDED(hr)) hr = query(any, &ID_Timeline, &tl);
    if (SUCCEEDED(hr)) {
        put_i64(tl, TL_PUT_START, 0);
        put_i64(tl, TL_PUT_END, end);
        put_i64(tl, TL_PUT_MIN, s->seek ? 0 : at);
        put_i64(tl, TL_PUT_MAX, s->seek ? end : at);
        put_i64(tl, TL_PUT_POSITION, at);
        hr = FAIL_POINT(SLOT(c->smtc2, SMTC2_TIMELINE, void *)(c->smtc2, tl));
    }
    drop(&tl);
    drop(&any);
    return hr;
}

static HRESULT show_state(Controls *c, const EgmState *s, BOOL all)
{
    const EgmState *o = &c->shown;
    HRESULT hr = S_OK;
#define PUT(call, field) if (SUCCEEDED(hr) && (all || o->field != s->field)) hr = call
    if (s->enabled) {
        PUT(put_bool(c->smtc, SMTC_PUT_PLAY, s->play), play);
        PUT(put_bool(c->smtc, SMTC_PUT_PAUSE, s->pause), pause);
        PUT(put_bool(c->smtc, SMTC_PUT_STOP, s->stop), stop);
        PUT(put_bool(c->smtc, SMTC_PUT_NEXT, s->next), next);
        PUT(put_bool(c->smtc, SMTC_PUT_PREVIOUS, s->previous), previous);
        PUT(put_bool(c->smtc, SMTC_PUT_FORWARD, s->forward), forward);
        PUT(put_bool(c->smtc, SMTC_PUT_REWIND, s->rewind), rewind);
        PUT(put_double(c->smtc2, SMTC2_PUT_RATE, s->rate), rate);
        PUT(put_int(c->smtc, SMTC_PUT_STATUS, s->status), status);
        PUT(put_bool(c->smtc, SMTC_PUT_ENABLED, 1), enabled);
        if (SUCCEEDED(hr) && (all || o->position != s->position || o->duration != s->duration || o->seek != s->seek))
            hr = show_timeline(c, s);
    } else if (all || o->enabled) {
        hr = put_int(c->smtc, SMTC_PUT_STATUS, STATUS_CLOSED);
        if (SUCCEEDED(hr)) hr = put_bool(c->smtc, SMTC_PUT_ENABLED, 0);
    }
#undef PUT
    if (SUCCEEDED(hr)) {
        c->shown = *s;
        if (!s->enabled) c->shown.status = -1;
    }
    return hr;
}

static void media_free(Media *m)
{
    free(m->title);
    free(m->subtitle);
    free(m->picture);
    memset(m, 0, sizeof *m);
}

static DWORD WINAPI worker(LPVOID unused)
{
    Controls c;
    Media media;
    WNDCLASSW wc;
    HRESULT init = E_FAIL, hr;
    BOOL open = FALSE, first = TRUE, has_media = FALSE;
    int retries = 0;
    ULONGLONG retry_at = 0, opened_at = 0;
    (void)unused;

    memset(&c, 0, sizeof c);
    memset(&media, 0, sizeof media);
    memset(&wc, 0, sizeof wc);
    wc.lpfnWndProc = window_proc;
    wc.hInstance = g_self;
    wc.lpszClassName = L"EGPlayerMedia";
    RegisterClassW(&wc);
    if (load_api()) init = api.RoInitialize(1 /* multithreaded */);
    if (FAILED(init)) {
        AcquireSRWLockExclusive(&g_lock);
        g_result = init;
        ReleaseSRWLockExclusive(&g_lock);
        return 0;
    }
    for (;;) {
        EgmState state;
        BOOL quit, state_new, media_new;
        MSG msg;
        DWORD wait = INFINITE;

        if (!open && retries <= MAX_RETRIES) {
            ULONGLONG now = GetTickCount64();
            if (now >= retry_at) {
                hr = controls_open(&c);
                open = SUCCEEDED(hr);
                AcquireSRWLockExclusive(&g_lock);
                g_result = hr;
                if (open) g_state_new = TRUE; /* everything again */
                ReleaseSRWLockExclusive(&g_lock);
                first = TRUE;
                opened_at = GetTickCount64();
                if (open && has_media && FAILED(show_media(&c, &media))) { /* shown before Windows' side went away */
                    controls_close(&c);
                    open = FALSE;
                }
                if (!open) {
                    retries++;
                    retry_at = GetTickCount64() + RETRY_MS;
                }
            }
            if (!open) {
                now = GetTickCount64();
                wait = retries > MAX_RETRIES ? INFINITE : retry_at > now ? (DWORD)(retry_at - now) : 0;
            }
        }
        if (open) {
            AcquireSRWLockShared(&g_lock);
            if (g_quit || g_state_new || g_media_new) wait = 0;
            ReleaseSRWLockShared(&g_lock);
        }
        MsgWaitForMultipleObjectsEx(1, &g_wake, wait, QS_ALLINPUT, MWMO_INPUTAVAILABLE);
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }

        AcquireSRWLockExclusive(&g_lock);
        quit = g_quit;
        state = g_state;
        state_new = g_state_new && open;
        media_new = g_media_new;
        if (state_new) g_state_new = FALSE;
        if (media_new) {
            media_free(&media);
            media = g_media;
            memset(&g_media, 0, sizeof g_media);
            g_media_new = FALSE;
            has_media = TRUE;
        }
        ReleaseSRWLockExclusive(&g_lock);
        if (quit) break;
        if (!open) continue;

        hr = media_new ? show_media(&c, &media) : S_OK;
        if (SUCCEEDED(hr) && (state_new || first)) {
            hr = show_state(&c, &state, first);
            if (SUCCEEDED(hr)) first = FALSE;
        }
        if (FAILED(hr)) { /* Windows' side is gone (its service was restarted): start over in a while */
            controls_close(&c);
            open = FALSE;
            retry_at = GetTickCount64() + RETRY_MS;
            retries = GetTickCount64() - opened_at > 60000 ? 1 : retries + 1;
            AcquireSRWLockExclusive(&g_lock);
            g_result = hr;
            ReleaseSRWLockExclusive(&g_lock);
        }
    }
    if (open) controls_close(&c);
    media_free(&media);
    api.RoUninitialize();
    return 0;
}

/* ------------------------------------------------------------------------------------------- for the player */
/* All of these are for one thread, the player's. */
static double sane(double x, double most) { return x >= 0 && x <= most ? x : x > most ? most : 0; /* not a number: 0 */ }

static wchar_t *copy_text(const wchar_t *s)
{
    size_t n = s ? wcsnlen(s, MAX_TEXT) : 0;
    wchar_t *t = malloc((n + 1) * sizeof *t);
    if (t) {
        if (n) memcpy(t, s, n * sizeof *t);
        t[n] = 0;
    }
    return t;
}

/* Starts. Returns at once; egm_result says how it went. */
API HRESULT egm_open(void)
{
    HRESULT hr = S_OK;
    if (g_stuck) return E_FAIL;
    if (g_thread) return S_FALSE;
    if (!g_self && !GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_PIN | GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS,
                                       (LPCWSTR)(void *)&egm_open, &g_self)) return HRESULT_FROM_WIN32(GetLastError());
    if (!g_wake) g_wake = CreateEventW(NULL, FALSE, FALSE, NULL);
    if (!g_wake) return E_OUTOFMEMORY;
    AcquireSRWLockExclusive(&g_lock);
    g_quit = FALSE;
    g_accepting = TRUE;
    g_head = g_count = 0;
    g_result = S_FALSE;
    ReleaseSRWLockExclusive(&g_lock);
    g_thread = CreateThread(NULL, 0, worker, NULL, 0, NULL);
    if (!g_thread) hr = HRESULT_FROM_WIN32(GetLastError());
    return hr;
}

API HRESULT egm_result(void)
{
    HRESULT hr;
    AcquireSRWLockShared(&g_lock);
    hr = g_result;
    ReleaseSRWLockShared(&g_lock);
    return hr;
}

API void egm_state(const EgmState *s)
{
    EgmState t;
    if (!s || !g_thread) return;
    t = *s;
    t.duration = sane(t.duration, 1e9);
    t.position = sane(t.position, t.duration > 0 ? t.duration : 1e9);
    t.rate = t.rate > 0 ? sane(t.rate, 100) : 1;
    if (t.status < STATUS_STOPPED || t.status > STATUS_PAUSED) t.status = STATUS_PAUSED;
    AcquireSRWLockExclusive(&g_lock);
    g_state = t;
    g_state_new = TRUE;
    ReleaseSRWLockExclusive(&g_lock);
    SetEvent(g_wake);
}

API void egm_media(int type, const wchar_t *title, const wchar_t *subtitle, const void *data, UINT size)
{
    Media m, old;
    if (!g_thread) return;
    memset(&m, 0, sizeof m);
    m.type = type;
    m.title = copy_text(title);
    m.subtitle = copy_text(subtitle);
    if (data && size && size <= MAX_PICTURE && (m.picture = malloc(size))) {
        memcpy(m.picture, data, size);
        m.size = size;
    }
    AcquireSRWLockExclusive(&g_lock);
    old = g_media;
    g_media = m;
    g_media_new = TRUE;
    ReleaseSRWLockExclusive(&g_lock);
    media_free(&old);
    SetEvent(g_wake);
}

/* The next press, oldest first. Returns 0 when there's none. */
API int egm_next(int *what, double *value)
{
    int got = 0;
    AcquireSRWLockExclusive(&g_lock);
    if (g_count) {
        if (what) *what = g_queue[g_head].what;
        if (value) *value = g_queue[g_head].value;
        g_head = (g_head + 1) % QUEUE;
        g_count--;
        got = 1;
    }
    ReleaseSRWLockExclusive(&g_lock);
    return got;
}

API void egm_counts(LONG *presses, LONG *dropped)
{
    AcquireSRWLockShared(&g_lock);
    *presses = g_presses;
    *dropped = g_dropped;
    ReleaseSRWLockShared(&g_lock);
}

/* Ends. Returns whether the worker ended in time; if it didn't, it's left behind and never started again. */
API int egm_close(void)
{
    Media left;
    if (!g_thread) return 1;
    AcquireSRWLockExclusive(&g_lock);
    g_accepting = FALSE;
    g_quit = TRUE;
    g_head = g_count = 0;
    ReleaseSRWLockExclusive(&g_lock);
    SetEvent(g_wake);
    if (WaitForSingleObject(g_thread, CLOSE_MS) != WAIT_OBJECT_0) {
        g_stuck = TRUE;
        return 0;
    }
    CloseHandle(g_thread);
    g_thread = NULL;
    AcquireSRWLockExclusive(&g_lock);
    left = g_media;
    memset(&g_media, 0, sizeof g_media);
    g_media_new = g_state_new = FALSE;
    ReleaseSRWLockExclusive(&g_lock);
    media_free(&left);
    return 1;
}
