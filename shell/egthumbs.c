/* Lyrelight thumbnail provider: shows a video frame (or an audio file's cover) in Explorer for files
 * whose default app is Lyrelight.
 *
 * It is a small COM DLL (IThumbnailProvider) with no FFmpeg code of its own. It runs the bundled
 * ..\bin\ffprobe.exe and ..\bin\ffmpeg.exe, reads one BMP frame from a pipe and returns it as a bitmap.
 * A damaged file can therefore only take down that helper process, never Explorer, and every helper is
 * limited in time and memory and dies with its job object.
 *
 * Built by build.ps1 with the Zig C compiler; registered by installer/assoc.iss (tools/gen_installer_assoc.py).
 */
#define WIN32_LEAN_AND_MEAN
#define COBJMACROS
#define UNICODE
#define _UNICODE
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <objbase.h>
#include <initguid.h>
#include <shobjidl.h>
#include <propsys.h>
#include <thumbcache.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>

/* Keep in sync with tools/gen_installer_assoc.py */
DEFINE_GUID(CLSID_EGThumbs, 0x5d0f7c1e, 0x3a94, 0x4e0b, 0x9c, 0x62, 0x1b, 0x7a, 0xe8, 0x4d, 0x20, 0xf3);

#define MAX_EDGE 1024               /* largest thumbnail made; Explorer scales from there */
#define TOTAL_MS 12000              /* time budget for one file */
#define MAX_OUTPUT (32u << 20)
#define MEMORY_LIMIT ((SIZE_T)2 << 30)

static HINSTANCE g_inst;
static LONG g_refs;                 /* live objects + server locks */

/* ------------------------------------------------------------------------------------ helper process */
typedef struct { BYTE *data; DWORD size; DWORD exit_code; } Output;

/* Runs `cmd` hidden and collects its stdout. Returns FALSE on failure, timeout or oversized output. */
static BOOL run_tool(const wchar_t *exe, wchar_t *cmd, ULONGLONG deadline, Output *out)
{
    SECURITY_ATTRIBUTES sa = { sizeof sa, NULL, TRUE };
    HANDLE rd = NULL, wr = NULL, nul = INVALID_HANDLE_VALUE, job = NULL;
    STARTUPINFOEXW si;
    PROCESS_INFORMATION pi;
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION lim;
    SIZE_T attr_size = 0;
    DWORD cap = 0;
    BOOL ok = FALSE, attr_ready = FALSE;

    memset(out, 0, sizeof *out);
    memset(&si, 0, sizeof si);
    memset(&pi, 0, sizeof pi);
    si.StartupInfo.cb = sizeof si;

    if (!CreatePipe(&rd, &wr, &sa, 1 << 20)) goto done;
    SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
    nul = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa,
                      OPEN_EXISTING, 0, NULL);
    if (nul == INVALID_HANDLE_VALUE) goto done;

    /* inherit only these two handles, whatever else the host process has open */
    InitializeProcThreadAttributeList(NULL, 1, 0, &attr_size);
    si.lpAttributeList = malloc(attr_size);
    if (!si.lpAttributeList || !InitializeProcThreadAttributeList(si.lpAttributeList, 1, 0, &attr_size)) goto done;
    attr_ready = TRUE;
    HANDLE inherit[2] = { wr, nul };
    if (!UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, inherit,
                                   sizeof inherit, NULL, NULL)) goto done;
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdInput = nul;
    si.StartupInfo.hStdOutput = wr;
    si.StartupInfo.hStdError = nul;

    job = CreateJobObjectW(NULL, NULL);
    if (!job) goto done;
    memset(&lim, 0, sizeof lim);
    lim.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_ACTIVE_PROCESS |
        JOB_OBJECT_LIMIT_PROCESS_MEMORY | JOB_OBJECT_LIMIT_DIE_ON_UNHANDLED_EXCEPTION;
    lim.BasicLimitInformation.ActiveProcessLimit = 1;
    lim.ProcessMemoryLimit = MEMORY_LIMIT;
    if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, &lim, sizeof lim)) goto done;

    if (!CreateProcessW(exe, cmd, NULL, NULL, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED |
                        EXTENDED_STARTUPINFO_PRESENT | BELOW_NORMAL_PRIORITY_CLASS, NULL, NULL,
                        &si.StartupInfo, &pi)) goto done;
    if (!AssignProcessToJobObject(job, pi.hProcess)) { TerminateProcess(pi.hProcess, 1); goto done; }
    ResumeThread(pi.hThread);
    CloseHandle(wr);
    wr = NULL;

    for (;;) {
        DWORD avail = 0, got = 0;
        BOOL exited = WaitForSingleObject(pi.hProcess, 0) == WAIT_OBJECT_0;  /* before the peek: no lost tail */
        if (!PeekNamedPipe(rd, NULL, 0, NULL, &avail, NULL)) avail = 0;
        if (avail) {
            if (out->size + avail > MAX_OUTPUT) goto done;
            if (out->size + avail > cap) {
                DWORD ncap = (out->size + avail) * 2;
                BYTE *n = realloc(out->data, ncap);
                if (!n) goto done;
                out->data = n;
                cap = ncap;
            }
            if (!ReadFile(rd, out->data + out->size, avail, &got, NULL)) goto done;
            out->size += got;
        } else if (exited) {
            break;
        } else if (GetTickCount64() > deadline) {
            goto done;
        } else {
            WaitForSingleObject(pi.hProcess, 4);
        }
    }
    GetExitCodeProcess(pi.hProcess, &out->exit_code);
    ok = TRUE;

done:
    if (job) CloseHandle(job);      /* kills the helper if it is still running */
    if (pi.hThread) CloseHandle(pi.hThread);
    if (pi.hProcess) CloseHandle(pi.hProcess);
    if (attr_ready) DeleteProcThreadAttributeList(si.lpAttributeList);
    free(si.lpAttributeList);
    if (nul != INVALID_HANDLE_VALUE) CloseHandle(nul);
    if (wr) CloseHandle(wr);
    if (rd) CloseHandle(rd);
    if (!ok) { free(out->data); memset(out, 0, sizeof *out); }
    return ok;
}

/* <folder of this DLL>\..\bin\<name> */
static BOOL tool_path(const wchar_t *name, wchar_t *buf, DWORD n)
{
    wchar_t self[1024], *p;
    DWORD len = GetModuleFileNameW(g_inst, self, 1024);
    if (!len || len >= 1024) return FALSE;
    if (!(p = wcsrchr(self, L'\\'))) return FALSE;
    *p = 0;
    if (!(p = wcsrchr(self, L'\\'))) return FALSE;
    *p = 0;
    if (wcslen(self) + wcslen(name) + 8 > n) return FALSE;
    wcscpy(buf, self);
    wcscat(buf, L"\\bin\\");
    wcscat(buf, name);
    return GetFileAttributesW(buf) != INVALID_FILE_ATTRIBUTES;
}

/* ------------------------------------------------------------------------------------ probing */
typedef struct { double duration; BOOL has_video, has_cover, hdr; } Probe;

static void probe_file(const wchar_t *path, ULONGLONG deadline, Probe *pr)
{
    wchar_t exe[1200];
    size_t n = wcslen(path) + 1600;
    wchar_t *cmd;
    Output out;

    memset(pr, 0, sizeof *pr);
    if (!tool_path(L"ffprobe.exe", exe, 1200) || !(cmd = malloc(n * sizeof *cmd))) return;
    /* protocol_whitelist: a playlist posing as a video must not reach the network */
    _snwprintf(cmd, n, L"\"%ls\" -v quiet -protocol_whitelist file -show_entries "
               L"format=duration:stream=codec_type,color_transfer:stream_disposition=attached_pic "
               L"-of default=nw=1 -i \"file:%ls\"", exe, path);
    cmd[n - 1] = 0;
    if (run_tool(exe, cmd, deadline, &out)) {
        char *text = realloc(out.data, (size_t)out.size + 1);
        if (text) {
            BOOL in_video = FALSE, video_seen_hdr = FALSE, pending = FALSE;
            char *ctx = NULL, *line;
            text[out.size] = 0;
            for (line = strtok_s(text, "\r\n", &ctx); line; line = strtok_s(NULL, "\r\n", &ctx)) {
                if (!strncmp(line, "codec_type=", 11)) {
                    in_video = !strcmp(line + 11, "video");
                    pending = in_video;
                    video_seen_hdr = FALSE;
                } else if (in_video && !strncmp(line, "color_transfer=", 15)) {
                    video_seen_hdr = !strcmp(line + 15, "smpte2084") || !strcmp(line + 15, "arib-std-b67");
                } else if (pending && !strncmp(line, "DISPOSITION:attached_pic=", 25)) {
                    if (line[25] == '1') pr->has_cover = TRUE;
                    else if (!pr->has_video) { pr->has_video = TRUE; pr->hdr = video_seen_hdr; }
                    pending = FALSE;
                } else if (!strncmp(line, "duration=", 9)) {
                    pr->duration = atof(line + 9);
                }
            }
            free(text);
        } else {
            free(out.data);
        }
    }
    free(cmd);
}

/* ------------------------------------------------------------------------------------ one frame */
static DWORD rd32(const BYTE *p) { return p[0] | p[1] << 8 | p[2] << 16 | (DWORD)p[3] << 24; }

/* 32-bit BMP from FFmpeg -> top-down 32-bit DIB section. `*dull` is set for a (nearly) uniform picture. */
static HBITMAP bmp_to_dib(const Output *o, BOOL *dull)
{
    BITMAPINFO bi;
    void *bits = NULL;
    HBITMAP h;
    LONG w, hgt;
    DWORD off, x, y, count = 0;
    unsigned long long sum = 0, sq = 0;
    BOOL top_down;

    if (o->size < 54 || o->data[0] != 'B' || o->data[1] != 'M') return NULL;
    off = rd32(o->data + 10);
    w = (LONG)rd32(o->data + 18);
    hgt = (LONG)rd32(o->data + 22);
    top_down = hgt < 0;
    if (top_down) hgt = -hgt;
    if (w < 1 || hgt < 1 || w > 4 * MAX_EDGE || hgt > 4 * MAX_EDGE) return NULL;
    if ((o->data[28] | o->data[29] << 8) != 32) return NULL;
    if (off > o->size || (unsigned long long)w * hgt * 4 > o->size - off) return NULL;

    memset(&bi, 0, sizeof bi);
    bi.bmiHeader.biSize = sizeof bi.bmiHeader;
    bi.bmiHeader.biWidth = w;
    bi.bmiHeader.biHeight = -hgt;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = BI_RGB;
    h = CreateDIBSection(NULL, &bi, DIB_RGB_COLORS, &bits, NULL, 0);
    if (!h) return NULL;
    for (y = 0; y < (DWORD)hgt; y++) {
        const BYTE *src = o->data + off + (size_t)(top_down ? y : (DWORD)hgt - 1 - y) * w * 4;
        BYTE *dst = (BYTE *)bits + (size_t)y * w * 4;
        memcpy(dst, src, (size_t)w * 4);
        for (x = 0; x < (DWORD)w; x++) {
            DWORD lum = (dst[x * 4] * 29u + dst[x * 4 + 1] * 150u + dst[x * 4 + 2] * 77u) >> 8;
            dst[x * 4 + 3] = 0xFF;
            sum += lum;
            sq += (unsigned long long)lum * lum;
            count++;
        }
    }
    {
        double mean = (double)sum / count, var = (double)sq / count - mean * mean;
        *dull = var < 60.0;         /* standard deviation below ~8/255: black, white or a fade */
    }
    GdiFlush();
    return h;
}

/* t < 0: decode from the start without seeking. `map` is the stream to use. */
static HBITMAP grab(const wchar_t *path, double t, BOOL keyframes, const wchar_t *map, BOOL hdr, UINT cx,
                    ULONGLONG deadline, BOOL *dull)
{
    wchar_t exe[1200], seek[96] = L"";
    size_t n = wcslen(path) + 2600;
    wchar_t *cmd;
    Output out;
    HBITMAP h = NULL;

    if (!tool_path(L"ffmpeg.exe", exe, 1200) || !(cmd = malloc(n * sizeof *cmd))) return NULL;
    if (t >= 0)
        _snwprintf(seek, 96, L"-ss %d.%03d -noaccurate_seek ", (int)t, (int)((t - (int)t) * 1000));
    _snwprintf(cmd, n,
               L"\"%ls\" -v quiet -nostdin -protocol_whitelist file -threads 4 %ls%ls-i \"file:%ls\" -map %ls "
               L"-an -sn -dn -frames:v 1 -vf \"scale=w='max(1,trunc(iw*sar))':h=ih,"
               L"scale=w='min(%u,iw)':h='min(%u,ih)':force_original_aspect_ratio=decrease%ls,format=bgra\" "
               L"-c:v bmp -f image2pipe pipe:1",
               exe, seek, keyframes ? L"-skip_frame nokey " : L"", path, map, cx, cx,
               hdr ? L",zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
                     L"zscale=t=bt709:m=bt709:r=pc" : L"");
    cmd[n - 1] = 0;
    if (run_tool(exe, cmd, deadline, &out)) {
        h = bmp_to_dib(&out, dull);
        free(out.data);
    }
    free(cmd);
    return h;
}

static HBITMAP make_thumbnail(const wchar_t *path, UINT cx)
{
    ULONGLONG deadline = GetTickCount64() + TOTAL_MS;
    static const double points[] = { 0.10, 0.30, 0.50 };
    HBITMAP best = NULL, h;
    BOOL dull = FALSE;
    Probe pr;
    int i;

    if (cx < 16) cx = 16;
    if (cx > MAX_EDGE) cx = MAX_EDGE;
    probe_file(path, deadline, &pr);

    if (pr.has_video) {
        /* a frame a little way in, skipping black or blank pictures (intros, fades) */
        for (i = 0; i < 3 && pr.duration >= 1.0; i++) {
            double t = pr.duration * points[i];
            if (i == 0 && t > 60) t = 60;
            h = grab(path, t, TRUE, L"0:V:0", pr.hdr, cx, deadline, &dull);
            if (!h) break;
            if (best) DeleteObject(best);
            best = h;
            if (!dull) return best;
        }
        if (best) return best;
        h = grab(path, -1, FALSE, L"0:V:0", pr.hdr, cx, deadline, &dull);
        if (!h && pr.hdr) h = grab(path, -1, FALSE, L"0:V:0", FALSE, cx, deadline, &dull);
        if (h) return h;
    }
    if (pr.has_cover) return grab(path, -1, FALSE, L"0:v:0", FALSE, cx, deadline, &dull);
    return NULL;
}

/* ------------------------------------------------------------------------------------ COM object */
typedef struct {
    IThumbnailProvider thumb;
    IInitializeWithFile file;
    IInitializeWithItem item;
    LONG ref;
    wchar_t *path;
} Provider;

#define FROM_FILE(p) CONTAINING_RECORD(p, Provider, file)
#define FROM_ITEM(p) CONTAINING_RECORD(p, Provider, item)

static HRESULT prov_qi(Provider *s, REFIID riid, void **ppv)
{
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    if (IsEqualIID(riid, &IID_IUnknown) || IsEqualIID(riid, &IID_IThumbnailProvider)) *ppv = &s->thumb;
    else if (IsEqualIID(riid, &IID_IInitializeWithFile)) *ppv = &s->file;
    else if (IsEqualIID(riid, &IID_IInitializeWithItem)) *ppv = &s->item;
    else return E_NOINTERFACE;
    InterlockedIncrement(&s->ref);
    return S_OK;
}

static ULONG prov_release(Provider *s)
{
    LONG r = InterlockedDecrement(&s->ref);
    if (!r) {
        free(s->path);
        free(s);
        InterlockedDecrement(&g_refs);
    }
    return r;
}

static HRESULT prov_set(Provider *s, const wchar_t *path)
{
    if (s->path) return HRESULT_FROM_WIN32(ERROR_ALREADY_INITIALIZED);
    if (!path || !*path || wcslen(path) > 30000) return E_INVALIDARG;
    s->path = _wcsdup(path);
    return s->path ? S_OK : E_OUTOFMEMORY;
}

static HRESULT STDMETHODCALLTYPE T_QI(IThumbnailProvider *p, REFIID i, void **v) { return prov_qi((Provider *)p, i, v); }
static ULONG STDMETHODCALLTYPE T_AddRef(IThumbnailProvider *p) { return InterlockedIncrement(&((Provider *)p)->ref); }
static ULONG STDMETHODCALLTYPE T_Release(IThumbnailProvider *p) { return prov_release((Provider *)p); }
static HRESULT STDMETHODCALLTYPE T_Get(IThumbnailProvider *p, UINT cx, HBITMAP *bmp, WTS_ALPHATYPE *alpha)
{
    Provider *s = (Provider *)p;
    DWORD attr;
    if (!bmp || !alpha) return E_POINTER;
    *bmp = NULL;
    *alpha = WTSAT_RGB;
    if (!s->path) return E_UNEXPECTED;
    /* never pull a cloud-only file (OneDrive etc.) down just to draw its picture */
    attr = GetFileAttributesW(s->path);
    if (attr == INVALID_FILE_ATTRIBUTES ||
        (attr & (FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)))
        return E_FAIL;
    *bmp = make_thumbnail(s->path, cx);
    return *bmp ? S_OK : E_FAIL;
}
static IThumbnailProviderVtbl g_thumb_vtbl = { T_QI, T_AddRef, T_Release, T_Get };

static HRESULT STDMETHODCALLTYPE F_QI(IInitializeWithFile *p, REFIID i, void **v) { return prov_qi(FROM_FILE(p), i, v); }
static ULONG STDMETHODCALLTYPE F_AddRef(IInitializeWithFile *p) { return InterlockedIncrement(&FROM_FILE(p)->ref); }
static ULONG STDMETHODCALLTYPE F_Release(IInitializeWithFile *p) { return prov_release(FROM_FILE(p)); }
static HRESULT STDMETHODCALLTYPE F_Init(IInitializeWithFile *p, LPCWSTR path, DWORD mode) { return prov_set(FROM_FILE(p), path); }
static IInitializeWithFileVtbl g_file_vtbl = { F_QI, F_AddRef, F_Release, F_Init };

static HRESULT STDMETHODCALLTYPE I_QI(IInitializeWithItem *p, REFIID i, void **v) { return prov_qi(FROM_ITEM(p), i, v); }
static ULONG STDMETHODCALLTYPE I_AddRef(IInitializeWithItem *p) { return InterlockedIncrement(&FROM_ITEM(p)->ref); }
static ULONG STDMETHODCALLTYPE I_Release(IInitializeWithItem *p) { return prov_release(FROM_ITEM(p)); }
static HRESULT STDMETHODCALLTYPE I_Init(IInitializeWithItem *p, IShellItem *it, DWORD mode)
{
    wchar_t *path = NULL;
    HRESULT hr;
    if (!it) return E_INVALIDARG;
    hr = IShellItem_GetDisplayName(it, SIGDN_FILESYSPATH, &path);
    if (FAILED(hr)) return hr;
    hr = prov_set(FROM_ITEM(p), path);
    CoTaskMemFree(path);
    return hr;
}
static IInitializeWithItemVtbl g_item_vtbl = { I_QI, I_AddRef, I_Release, I_Init };

/* ------------------------------------------------------------------------------------ class factory */
static HRESULT STDMETHODCALLTYPE CF_QI(IClassFactory *p, REFIID riid, void **ppv)
{
    if (!ppv) return E_POINTER;
    if (IsEqualIID(riid, &IID_IUnknown) || IsEqualIID(riid, &IID_IClassFactory)) { *ppv = p; return S_OK; }
    *ppv = NULL;
    return E_NOINTERFACE;
}
static ULONG STDMETHODCALLTYPE CF_AddRef(IClassFactory *p) { return 2; }
static ULONG STDMETHODCALLTYPE CF_Release(IClassFactory *p) { return 1; }
static HRESULT STDMETHODCALLTYPE CF_Create(IClassFactory *p, IUnknown *outer, REFIID riid, void **ppv)
{
    Provider *s;
    HRESULT hr;
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    if (outer) return CLASS_E_NOAGGREGATION;
    if (!(s = calloc(1, sizeof *s))) return E_OUTOFMEMORY;
    s->thumb.lpVtbl = &g_thumb_vtbl;
    s->file.lpVtbl = &g_file_vtbl;
    s->item.lpVtbl = &g_item_vtbl;
    s->ref = 1;
    InterlockedIncrement(&g_refs);
    hr = prov_qi(s, riid, ppv);
    prov_release(s);
    return hr;
}
static HRESULT STDMETHODCALLTYPE CF_Lock(IClassFactory *p, BOOL lock)
{
    if (lock) InterlockedIncrement(&g_refs); else InterlockedDecrement(&g_refs);
    return S_OK;
}
static IClassFactoryVtbl g_cf_vtbl = { CF_QI, CF_AddRef, CF_Release, CF_Create, CF_Lock };
static IClassFactory g_cf = { &g_cf_vtbl };

/* exported through egthumbs.def */
STDAPI DllGetClassObject(REFCLSID clsid, REFIID riid, LPVOID *ppv)
{
    if (!ppv) return E_POINTER;
    *ppv = NULL;
    if (!IsEqualCLSID(clsid, &CLSID_EGThumbs)) return CLASS_E_CLASSNOTAVAILABLE;
    return CF_QI(&g_cf, riid, ppv);
}

STDAPI DllCanUnloadNow(void) { return g_refs == 0 ? S_OK : S_FALSE; }

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID reserved)
{
    if (reason == DLL_PROCESS_ATTACH) {
        g_inst = inst;
        DisableThreadLibraryCalls(inst);
    }
    return TRUE;
}
