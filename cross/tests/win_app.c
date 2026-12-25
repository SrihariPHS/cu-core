/* A window with standard Windows controls. Writes what really happened to it to the file named by CU_APP_LOG.
   With the argument "user" it stands in for the user instead: a window in front that counts every loss of it.
     x86_64-w64-mingw32-gcc -municode -mwindows tests/win_app.c -o win_app.exe -lcomctl32 -lgdi32 */
#include <windows.h>
#include <commctrl.h>
#include <commdlg.h>
#include <stdio.h>

static HWND w, name, notes, gift, slow, fast, country, qty, list, status, colour; static int saved, menus, x = -1, y = -1, lost, shift; static WCHAR key[64] = L"", file[MAX_PATH] = L"";
static BOOL user;

static void put(FILE *f, const char *k, const WCHAR *v) {
    char b[8192]; WideCharToMultiByte(CP_UTF8, 0, v, -1, b, sizeof b, 0, 0);
    fprintf(f, "\"%s\":\"", k); for (char *c = b; *c; c++) { if (*c == '"' || *c == '\\') fprintf(f, "\\%c", *c); else if (*c == '\n') fputs("\\n", f); else if (*c != '\r') fputc(*c, f); } fprintf(f, "\",");
}
static void save(void) {
    WCHAR a[256] = L"", b[4096] = L"", c[64] = L"", p[MAX_PATH];
    if (!GetEnvironmentVariableW(user ? L"CU_USER_LOG" : L"CU_APP_LOG", p, MAX_PATH)) return;
    GetWindowTextW(name, a, 256); if (notes) GetWindowTextW(notes, b, 4096);
    if (country) { int i = SendMessage(country, CB_GETCURSEL, 0, 0); if (i >= 0) SendMessage(country, CB_GETLBTEXT, i, (LPARAM)c); }
    FILE *f = _wfopen(p, L"wb"); if (!f) return;
    fputc('{', f); put(f, "name", a); put(f, "notes", b); put(f, "country", c); put(f, "key", key); put(f, "file", file); if (colour) GetWindowTextW(colour, c, 64); put(f, "colour", c);
    fprintf(f, "\"gift\":%s,\"speed\":\"%s\",\"qty\":%d,\"row\":%d,\"saved\":%d,\"menus\":%d,\"x\":%d,\"y\":%d,\"shift\":%d,\"lost\":%d}", gift && SendMessage(gift, BM_GETCHECK, 0, 0) ? "true" : "false",
        fast && SendMessage(fast, BM_GETCHECK, 0, 0) ? "fast" : "slow", qty ? (int)SendMessage(qty, TBM_GETPOS, 0, 0) : 0, list ? (int)SendMessage(list, LVM_GETNEXTITEM, -1, LVNI_SELECTED) : -1, saved, menus, x, y, shift, lost);
    fclose(f);
}
/* Windows' own Save dialog. Loaded by hand, so that the build line stays as it is. */
static void save_as(HWND h) {
    BOOL (WINAPI *ask)(OPENFILENAMEW *) = (void *)GetProcAddress(LoadLibraryW(L"comdlg32.dll"), "GetSaveFileNameW");
    WCHAR p[MAX_PATH] = L"Untitled.txt";
    OPENFILENAMEW o = { .lStructSize = sizeof o, .hwndOwner = h, .lpstrFilter = L"Text\0*.txt\0All files\0*.*\0", .lpstrFile = p, .nMaxFile = MAX_PATH, .lpstrDefExt = L"txt", .Flags = OFN_EXPLORER | OFN_OVERWRITEPROMPT | OFN_NOCHANGEDIR };
    lstrcpyW(file, ask && ask(&o) ? p : L"cancelled"); save();
}
static LRESULT CALLBACK board(HWND h, UINT m, WPARAM a, LPARAM b) {
    if (m == WM_LBUTTONDOWN) { x = LOWORD(b); y = HIWORD(b); shift = (GetKeyState(VK_SHIFT) & 0x8000) != 0; save(); }
    if (m == WM_PAINT) { PAINTSTRUCT p; HDC d = BeginPaint(h, &p); TextOutW(d, 90, 40, L"HIT ME", 6); EndPaint(h, &p); return 0; }
    return DefWindowProc(h, m, a, b);
}
static LRESULT CALLBACK proc(HWND h, UINT m, WPARAM a, LPARAM b) {
    switch (m) {
    case WM_COMMAND:
        if (LOWORD(a) == 1 && HIWORD(a) == BN_CLICKED) { saved++; save(); MessageBoxW(h, L"Order saved.", L"Shop", MB_OK); return 0; }
        if (LOWORD(a) == 100 || LOWORD(a) == 101) { menus = LOWORD(a) - 99; SetWindowTextW(status, menus == 1 ? L"New order" : L"Marked bold"); lstrcpyW(key, HIWORD(a) == 1 ? L"accelerator" : L"menu"); save(); return 0; }
        if (LOWORD(a) == 102) { save_as(h); return 0; }
        if (LOWORD(a) == 103) { SetTimer(h, 2, 1500, 0); return 0; } /* a busy app: the dialog comes when the agent's call is long over */
        if (LOWORD(a) == 2) { SetWindowTextW(status, L"Loading"); SetTimer(h, 1, 1200, 0); return 0; }
        if (w) save(); break;
    case WM_TIMER: KillTimer(h, a); if (a == 2) { save_as(h); return 0; } SetWindowTextW(status, L"Price is $37"); return 0;
    case WM_HSCROLL: case WM_NOTIFY: if (w) save(); break;
    case WM_ACTIVATE: if (user) { WCHAR p[MAX_PATH], c[99] = L"", t[99] = L""; HWND f = GetForegroundWindow(); GetClassNameW(f, c, 99); GetWindowTextW(f, t, 99); if (GetEnvironmentVariableW(L"CU_USER_LOG", p, MAX_PATH - 8)) { wcscat(p, L".lost"); FILE *o = _wfopen(p, L"ab"); if (o) { fprintf(o, "%lu person %s, front is %ls %ls\n", GetTickCount(), LOWORD(a) == WA_INACTIVE ? "LOST" : "has it", c, t); fclose(o); } } }
        if (user && LOWORD(a) == WA_INACTIVE) { lost++; save(); } if (user && LOWORD(a) != WA_INACTIVE) { SetFocus(name); return 0; } break;
    case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProc(h, m, a, b);
}
static HWND add(const WCHAR *c, const WCHAR *t, DWORD s, int x, int y, int ww, int hh, int id) { HWND h = CreateWindowExW(0, c, t, WS_CHILD | WS_VISIBLE | s, x, y, ww, hh, w, (HMENU)(INT_PTR)id, GetModuleHandle(0), 0); SendMessage(h, WM_SETFONT, (WPARAM)GetStockObject(DEFAULT_GUI_FONT), 1); return h; }

int WINAPI wWinMain(HINSTANCE i, HINSTANCE p, LPWSTR args, int show) {
    user = wcscmp(args, L"user") == 0;
    INITCOMMONCONTROLSEX cc = { sizeof cc, ICC_WIN95_CLASSES | ICC_LISTVIEW_CLASSES }; InitCommonControlsEx(&cc);
    WNDCLASSW c = { .lpfnWndProc = proc, .hInstance = i, .hCursor = LoadCursor(0, IDC_ARROW), .hbrBackground = (HBRUSH)(COLOR_BTNFACE + 1), .lpszClassName = user ? L"CuUser" : L"CuShop" }; RegisterClassW(&c);
    c.lpfnWndProc = board; c.lpszClassName = L"CuBoard"; c.hbrBackground = GetStockObject(WHITE_BRUSH); RegisterClassW(&c);
    if (user) { w = CreateWindowW(L"CuUser", L"TheUser", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 10, 10, 760, 640, 0, 0, i, 0); name = add(L"EDIT", L"", WS_BORDER, 10, 10, 600, 400, 5); SetForegroundWindow(w); SetFocus(name); }
    else {
        HMENU bar = CreateMenu(), files = CreatePopupMenu(), format = CreatePopupMenu(); AppendMenuW(files, 0, 100, L"&New\tCtrl+N"); AppendMenuW(files, 0, 102, L"Save &as..."); AppendMenuW(files, 0, 103, L"Save &later..."); AppendMenuW(format, 0, 101, L"&Bold"); AppendMenuW(bar, MF_POPUP, (UINT_PTR)files, L"&File"); AppendMenuW(bar, MF_POPUP, (UINT_PTR)format, L"F&ormat");
        w = CreateWindowW(L"CuShop", L"Shop order", WS_OVERLAPPEDWINDOW, 40, 40, 620, 560, 0, bar, i, 0);
        add(L"STATIC", L"&Name:", 0, 10, 12, 60, 20, 50); name = add(L"EDIT", L"", WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL, 80, 10, 200, 22, 5);
        add(L"STATIC", L"N&otes:", 0, 10, 42, 60, 20, 51); notes = add(L"EDIT", L"", WS_BORDER | WS_TABSTOP | ES_MULTILINE | ES_WANTRETURN | WS_VSCROLL, 80, 40, 200, 70, 6);
        gift = add(L"BUTTON", L"Gift wrap", BS_AUTOCHECKBOX | WS_TABSTOP, 80, 118, 120, 20, 7);
        slow = add(L"BUTTON", L"Slow", BS_AUTORADIOBUTTON | WS_GROUP, 80, 142, 60, 20, 8); fast = add(L"BUTTON", L"Fast", BS_AUTORADIOBUTTON, 150, 142, 60, 20, 9); SendMessage(slow, BM_SETCHECK, 1, 0);
        add(L"STATIC", L"Country:", 0, 10, 172, 60, 20, 52); country = add(L"COMBOBOX", L"", CBS_DROPDOWNLIST | WS_VSCROLL | WS_TABSTOP, 80, 170, 150, 200, 10);
        for (int k = 0; k < 3; k++) SendMessageW(country, CB_ADDSTRING, 0, (LPARAM)(WCHAR *[]){ L"Australia", L"Japan", L"Brazil" }[k]); SendMessage(country, CB_SETCURSEL, 0, 0);
        add(L"STATIC", L"Quantity:", 0, 10, 204, 60, 20, 53); qty = add(TRACKBAR_CLASSW, L"Quantity", TBS_AUTOTICKS, 80, 200, 200, 30, 11); SendMessage(qty, TBM_SETRANGE, 1, MAKELONG(0, 10)); SendMessage(qty, TBM_SETPOS, 1, 1);
        list = add(WC_LISTVIEWW, L"Files", LVS_REPORT | WS_BORDER | LVS_SHOWSELALWAYS, 300, 10, 290, 220, 12); LVCOLUMNW col = { .mask = LVCF_TEXT | LVCF_WIDTH, .cx = 140, .pszText = L"File" }; SendMessage(list, LVM_INSERTCOLUMNW, 0, (LPARAM)&col); col.pszText = L"Size"; SendMessage(list, LVM_INSERTCOLUMNW, 1, (LPARAM)&col);
        for (int k = 0; k < 500; k++) { WCHAR t[32], s[32]; wsprintfW(t, L"file %d.txt", k + 1); wsprintfW(s, L"%d KB", k * 3); LVITEMW it = { .mask = LVIF_TEXT, .iItem = k, .pszText = t }; SendMessage(list, LVM_INSERTITEMW, 0, (LPARAM)&it); it.iSubItem = 1; it.pszText = s; SendMessage(list, LVM_SETITEMTEXTW, k, (LPARAM)&it); }
        add(L"BUTTON", L"Save order", WS_TABSTOP, 10, 250, 100, 26, 1); add(L"BUTTON", L"Load price", WS_TABSTOP, 120, 250, 100, 26, 2); status = add(L"STATIC", L"Ready", 0, 240, 255, 200, 20, 54); add(L"CuBoard", L"", WS_BORDER, 10, 290, 300, 120, 13);
        add(L"STATIC", L"Colour:", 0, 440, 253, 45, 20, 55); colour = add(L"COMBOBOX", L"", CBS_DROPDOWN | WS_VSCROLL | WS_TABSTOP, 486, 250, 106, 200, 14); SendMessageW(colour, CB_ADDSTRING, 0, (LPARAM)L"Dark red"); SendMessageW(colour, CB_ADDSTRING, 0, (LPARAM)L"Blue");
        WCHAR open[8]; ShowWindow(w, GetEnvironmentVariableW(L"CU_APP_BEHIND", open, 8) ? SW_SHOWNOACTIVATE : show);
    }
    save();
    ACCEL k = { FVIRTKEY | FCONTROL, 'N', 100 }; HACCEL keys = CreateAcceleratorTable(&k, 1);
    MSG m; while (GetMessage(&m, 0, 0, 0)) { if (!user && TranslateAccelerator(w, keys, &m)) continue; if (IsDialogMessage(w, &m)) continue; TranslateMessage(&m); DispatchMessage(&m); if (m.message == WM_KEYUP || m.message == WM_LBUTTONUP) save(); }
    return 0;
}
