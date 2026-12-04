/* Lyrelight on the taskbar: the buttons under the window's preview (previous, play or pause, next), how far the song or
 * video is on the taskbar button, and the list a right-click on the button shows (recent videos, playlists).
 *
 * The buttons and the progress are set on the window's own thread, where Qt has COM started already. The list is
 * written on a thread of the caller's: Windows keeps it in files, which may take a moment.
 *
 * Nothing here calls back into the player. Windows tells the window of a click on a button with WM_COMMAND, which
 * egplayer/taskbar.py reads in the window's nativeEvent.
 *
 * Built by build.ps1 and setup.ps1 with the Zig C compiler; used by egplayer/taskbar.py.
 */
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#define UNICODE
#define _UNICODE
#ifndef _WIN32_WINNT
#define _WIN32_WINNT 0x0A00
#endif
#include <windows.h>
#include <objbase.h>
#include <objectarray.h>
#include <propsys.h>
#include <shobjidl.h>
#include <wchar.h>

#define API __declspec(dllexport)

/* Windows' own ids, so nothing has to be found at link time */
#define G(name, a, b, c, d0, d1, d2, d3, d4, d5, d6, d7) \
    static const GUID name = { a, b, c, { d0, d1, d2, d3, d4, d5, d6, d7 } }
G(ID_TaskbarList, 0x56fdf344, 0xfd6d, 0x11d0, 0x95, 0x8a, 0x00, 0x60, 0x97, 0xc9, 0xa0, 0x90);
G(ID_ITaskbarList3, 0xea1afb91, 0x9e28, 0x4b86, 0x90, 0xe9, 0x9e, 0x9f, 0x8a, 0x5e, 0xef, 0xaf);
G(ID_DestinationList, 0x77f10cf0, 0x3db5, 0x4966, 0xb5, 0x20, 0xb7, 0xc5, 0x4f, 0xd3, 0x5e, 0xd6);
G(ID_ICustomDestinationList, 0x6332debf, 0x87b5, 0x4670, 0x90, 0xc0, 0x5e, 0x57, 0xb4, 0x08, 0xa4, 0x9e);
G(ID_ObjectCollection, 0x2d3468c1, 0x36a7, 0x43b6, 0xac, 0x24, 0xd3, 0xf0, 0x2f, 0xd9, 0x60, 0x7a);
G(ID_IObjectCollection, 0x5632b1a4, 0xe38a, 0x400a, 0x92, 0x8a, 0xd4, 0xcd, 0x63, 0x23, 0x02, 0x95);
G(ID_IObjectArray, 0x92ca9dcd, 0x5622, 0x4bba, 0xa8, 0x05, 0x5e, 0x9f, 0x54, 0x1b, 0xd8, 0xc9);
G(ID_ShellLink, 0x00021401, 0x0000, 0x0000, 0xc0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46);
G(ID_IShellLinkW, 0x000214f9, 0x0000, 0x0000, 0xc0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46);
G(ID_IPropertyStore, 0x886d8eeb, 0x8cf2, 0x4446, 0x8d, 0x02, 0xcd, 0xba, 0x1d, 0xbd, 0xcf, 0x99);
static const PROPERTYKEY KEY_TITLE = { { 0xf29f85e0, 0x4ff9, 0x1068, { 0xab, 0x91, 0x08, 0x00, 0x2b, 0x27, 0xb3, 0xd9 } }, 2 };

#define MAX_BUTTONS 7    /* Windows' limit */
#define MAX_ARGS 2048    /* a link's arguments: a path, quoted, and a word or two */

/* ------------------------------------------------------------------------------- the buttons and the progress */
static ITaskbarList3 *bar;   /* the window thread's */
static int added;            /* the buttons are added once; after that they can only be changed (or hidden) */
static int started;          /* CoInitializeEx said yes here, so egt_close says it back */

/* The taskbar's helper, for the window's thread; again after egt_reset. 0: ready; else Windows' answer. */
API int egt_open(void)
{
    HRESULT hr;
    if (bar)
        return 0;
    hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    if (SUCCEEDED(hr))
        started = 1;
    else if (hr != RPC_E_CHANGED_MODE)
        return (int)hr;
    hr = CoCreateInstance(&ID_TaskbarList, NULL, CLSCTX_INPROC_SERVER, &ID_ITaskbarList3, (void **)&bar);
    if (FAILED(hr)) {
        bar = NULL;
        return (int)hr;
    }
    hr = ITaskbarList3_HrInit(bar);
    if (FAILED(hr)) {
        ITaskbarList3_Release(bar);
        bar = NULL;
        return (int)hr;
    }
    return 0;
}

/* The taskbar started again (Explorer restarted): its buttons are gone, and are added anew. */
API void egt_reset(void)
{
    if (bar)
        ITaskbarList3_Release(bar);
    bar = NULL;
    added = 0;
}

API void egt_close(void)
{
    egt_reset();
    if (started)
        CoUninitialize();
    started = 0;
}

/* Up to 7 buttons, the first time added, after that changed. ids: what WM_COMMAND says when one is clicked (its low
 * word); flags: THBF_* (enabled 0, disabled 1, hidden 8). Windows keeps copies of the icons. */
API int egt_buttons(HWND w, int n, const UINT *ids, const HICON *icons, const wchar_t *const *tips, const UINT *flags)
{
    THUMBBUTTON b[MAX_BUTTONS];
    HRESULT hr;
    int i;
    if (!bar)
        return (int)E_POINTER;
    if (n < 0 || n > MAX_BUTTONS || !ids || !icons || !tips || !flags)
        return (int)E_INVALIDARG;
    ZeroMemory(b, sizeof b);
    for (i = 0; i < n; i++) {
        b[i].dwMask = THB_ICON | THB_TOOLTIP | THB_FLAGS;
        b[i].iId = ids[i];
        b[i].hIcon = icons[i];
        b[i].dwFlags = (THUMBBUTTONFLAGS)flags[i];
        if (tips[i])
            wcsncpy(b[i].szTip, tips[i], (sizeof b[i].szTip / sizeof b[i].szTip[0]) - 1);
    }
    hr = added ? ITaskbarList3_ThumbBarUpdateButtons(bar, w, (UINT)n, b) : ITaskbarList3_ThumbBarAddButtons(bar, w, (UINT)n, b);
    if (FAILED(hr) && !added)    /* they're there still (the window was only hidden): changed, then */
        hr = ITaskbarList3_ThumbBarUpdateButtons(bar, w, (UINT)n, b);
    if (SUCCEEDED(hr))
        added = 1;
    return (int)hr;
}

/* state: TBPF_* (none 0, busy 1, normal 2, error 4, paused 8); done of total, for normal, error and paused. */
API int egt_progress(HWND w, int state, ULONGLONG done, ULONGLONG total)
{
    HRESULT hr = S_OK;
    if (!bar)
        return (int)E_POINTER;
    if ((state & (TBPF_NORMAL | TBPF_ERROR | TBPF_PAUSED)) && total > 0)
        hr = ITaskbarList3_SetProgressValue(bar, w, done > total ? total : done, total);
    if (SUCCEEDED(hr))
        hr = ITaskbarList3_SetProgressState(bar, w, (TBPFLAG)state);
    return (int)hr;
}

/* ------------------------------------------------------------------------------------------------- the list */
static wchar_t *put(wchar_t *at, wchar_t *end, const wchar_t *s)
{
    size_t n = wcslen(s);
    if (at && at + n + 2 <= end) {     /* room for it, its end, and the list's end */
        memcpy(at, s, n * sizeof(wchar_t));
        at += n;
        *at++ = 0;
        *at = 0;
        return at;
    }
    return at;
}

/* Whether one of the links the user took off the list has these arguments */
static int gone(IObjectArray *removed, const wchar_t *args)
{
    UINT n = 0, i;
    wchar_t have[MAX_ARGS];
    if (!removed || FAILED(IObjectArray_GetCount(removed, &n)))
        return 0;
    for (i = 0; i < n; i++) {
        IShellLinkW *l = NULL;
        if (SUCCEEDED(IObjectArray_GetAt(removed, i, &ID_IShellLinkW, (void **)&l))) {
            int same = SUCCEEDED(IShellLinkW_GetArguments(l, have, MAX_ARGS)) && wcscmp(have, args) == 0;
            IShellLinkW_Release(l);
            if (same)
                return 1;
        }
    }
    return 0;
}

static IShellLinkW *link_to(const wchar_t *exe, const wchar_t *icon, const wchar_t *args, const wchar_t *title,
                            const wchar_t *tip)
{
    IShellLinkW *l = NULL;
    IPropertyStore *ps = NULL;
    PROPVARIANT v;
    size_t n;
    if (FAILED(CoCreateInstance(&ID_ShellLink, NULL, CLSCTX_INPROC_SERVER, &ID_IShellLinkW, (void **)&l)))
        return NULL;
    IShellLinkW_SetPath(l, exe);
    IShellLinkW_SetArguments(l, args);
    if (tip && *tip)
        IShellLinkW_SetDescription(l, tip);
    if (icon && *icon)
        IShellLinkW_SetIconLocation(l, icon, 0);
    if (SUCCEEDED(IShellLinkW_QueryInterface(l, &ID_IPropertyStore, (void **)&ps))) {
        PropVariantInit(&v);
        n = (wcslen(title) + 1) * sizeof(wchar_t);
        v.vt = VT_LPWSTR;
        v.pwszVal = (LPWSTR)CoTaskMemAlloc(n);
        if (v.pwszVal) {
            memcpy(v.pwszVal, title, n);
            IPropertyStore_SetValue(ps, &KEY_TITLE, &v);
            IPropertyStore_Commit(ps);
        }
        PropVariantClear(&v);
        IPropertyStore_Release(ps);
    }
    return l;
}

/* The list of the right-click on the taskbar button, written anew: n items, each in the group named by cats[i] (items of
 * a group come one after another). Each starts exe with args[i], shows titles[i], and tips[i] as its tooltip. The
 * arguments of the links the user took off the list since it was last written go into removed (each ended by a 0, the
 * whole by another), so they can be left out from now on. Called on a thread of its own.
 * Returns 0: written; 1: written, but Windows keeps no recent items (switched off in its settings), so the groups
 * aren't shown; else Windows' answer. */
API int egt_jump(const wchar_t *appid, const wchar_t *exe, const wchar_t *icon, int n, const wchar_t *const *cats,
                 const wchar_t *const *titles, const wchar_t *const *args, const wchar_t *const *tips,
                 wchar_t *removed, int removed_len)
{
    ICustomDestinationList *list = NULL;
    IObjectArray *was = NULL;
    UINT slots = 0, k, count = 0;
    HRESULT hr;
    int i = 0, denied = 0, co;
    wchar_t *at = removed, *end = removed ? removed + (removed_len > 0 ? removed_len : 0) : NULL;
    if (!appid || !exe || n < 0 || (n > 0 && (!cats || !titles || !args || !tips)))
        return (int)E_INVALIDARG;
    if (removed && removed_len >= 2)
        removed[0] = removed[1] = 0;
    else
        at = end = NULL;
    hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    co = SUCCEEDED(hr);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE)
        return (int)hr;
    hr = CoCreateInstance(&ID_DestinationList, NULL, CLSCTX_INPROC_SERVER, &ID_ICustomDestinationList, (void **)&list);
    if (SUCCEEDED(hr))
        hr = ICustomDestinationList_SetAppID(list, appid);
    if (SUCCEEDED(hr))
        hr = ICustomDestinationList_BeginList(list, &slots, &ID_IObjectArray, (void **)&was);
    if (SUCCEEDED(hr) && was && at && SUCCEEDED(IObjectArray_GetCount(was, &count))) {
        for (k = 0; k < count; k++) {
            IShellLinkW *l = NULL;
            wchar_t have[MAX_ARGS];
            if (SUCCEEDED(IObjectArray_GetAt(was, k, &ID_IShellLinkW, (void **)&l))) {
                if (SUCCEEDED(IShellLinkW_GetArguments(l, have, MAX_ARGS)) && have[0])
                    at = put(at, end, have);
                IShellLinkW_Release(l);
            }
        }
    }
    while (SUCCEEDED(hr) && i < n) {
        const wchar_t *cat = cats[i];
        IObjectCollection *group = NULL;
        IObjectArray *arr = NULL;
        UINT have = 0;
        HRESULT made = CoCreateInstance(&ID_ObjectCollection, NULL, CLSCTX_INPROC_SERVER, &ID_IObjectCollection, (void **)&group);
        for (; i < n && wcscmp(cats[i], cat) == 0; i++) {
            IShellLinkW *l;
            if (FAILED(made) || !args[i] || !titles[i] || wcslen(args[i]) >= MAX_ARGS || gone(was, args[i]))
                continue;
            l = link_to(exe, icon, args[i], titles[i], tips[i]);
            if (l) {
                IObjectCollection_AddObject(group, (IUnknown *)l);
                IShellLinkW_Release(l);
            }
        }
        if (SUCCEEDED(made)) {
            if (SUCCEEDED(IObjectCollection_GetCount(group, &have)) && have > 0
                && SUCCEEDED(IObjectCollection_QueryInterface(group, &ID_IObjectArray, (void **)&arr))) {
                HRESULT r = ICustomDestinationList_AppendCategory(list, cat, arr);
                if (r == E_ACCESSDENIED)
                    denied = 1;          /* recent items are off in Windows' settings: the list goes on without groups */
                IObjectArray_Release(arr);
            }
            IObjectCollection_Release(group);
        }
    }
    if (SUCCEEDED(hr))
        hr = ICustomDestinationList_CommitList(list);
    else if (list)
        ICustomDestinationList_AbortList(list);
    if (was)
        IObjectArray_Release(was);
    if (list)
        ICustomDestinationList_Release(list);
    if (co)
        CoUninitialize();
    if (FAILED(hr))
        return (int)hr;
    return denied ? 1 : 0;
}

/* No list at all for appid (switched off). Called on a thread of its own, as egt_jump. */
API int egt_clear(const wchar_t *appid)
{
    ICustomDestinationList *list = NULL;
    HRESULT hr;
    int co;
    if (!appid)
        return (int)E_INVALIDARG;
    hr = CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);
    co = SUCCEEDED(hr);
    if (FAILED(hr) && hr != RPC_E_CHANGED_MODE)
        return (int)hr;
    hr = CoCreateInstance(&ID_DestinationList, NULL, CLSCTX_INPROC_SERVER, &ID_ICustomDestinationList, (void **)&list);
    if (SUCCEEDED(hr)) {
        hr = ICustomDestinationList_DeleteList(list, appid);
        ICustomDestinationList_Release(list);
    }
    if (co)
        CoUninitialize();
    return (int)hr;
}
