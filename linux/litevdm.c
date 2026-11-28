/* liteVDM for X11. Workspace numbers in EWMH are zero-based. */
#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum {
    SUPPORTED, COUNT, CURRENT, CLIENTS, STACKING, ACTIVE, DESKTOP, STATE, ABOVE,
    STICKY, SKIP_TASKBAR, SKIP_PAGER, TYPE, DOCK, BACKGROUND, PROTOCOLS, DELETE,
    ATOM_COUNT
};
static char *atom_names[ATOM_COUNT] = {
    "_NET_SUPPORTED", "_NET_NUMBER_OF_DESKTOPS", "_NET_CURRENT_DESKTOP",
    "_NET_CLIENT_LIST", "_NET_CLIENT_LIST_STACKING", "_NET_ACTIVE_WINDOW",
    "_NET_WM_DESKTOP", "_NET_WM_STATE", "_NET_WM_STATE_ABOVE", "_NET_WM_STATE_STICKY",
    "_NET_WM_STATE_SKIP_TASKBAR", "_NET_WM_STATE_SKIP_PAGER", "_NET_WM_WINDOW_TYPE",
    "_NET_WM_WINDOW_TYPE_DOCK", "_NET_WM_WINDOW_TYPE_DESKTOP", "WM_PROTOCOLS",
    "WM_DELETE_WINDOW"
};

enum { GRIP = 14, TILE = 88, GAP = 4, STEP = TILE + GAP, HEIGHT = 56, TOOL = 24 };
static Display *display;
static Window root, panel, last_active;
static Atom atoms[ATOM_COUNT];
static GC gc;
static XFontStruct *font;
static unsigned long background, tile, line, accent, ink, window_fill;
static unsigned long count, current, first;
static int screen_w, screen_h, visible, panel_w;
static int drag_x, drag_y;
static bool dragging, running = true, can_resize, can_move;

static int handle_x_error(Display *d, XErrorEvent *error) {
    /* A client can close between reading the window list and its geometry. */
    if (error->error_code != BadWindow && error->error_code != BadDrawable) {
        char message[128];
        XGetErrorText(d, error->error_code, message, sizeof message);
        fprintf(stderr, "liteVDM: %s (X request %u)\n", message, error->request_code);
    }
    return 0;
}

static unsigned long *property(Window w, Atom property_atom, Atom type, long limit,
                               unsigned long *items) {
    Atom actual;
    int format;
    unsigned long remaining;
    unsigned char *data = NULL;
    *items = 0;
    int status = XGetWindowProperty(display, w, property_atom, 0, limit, False, type,
                                    &actual, &format, items, &remaining, &data);
    if (status == Success && actual == type && format == 32 && *items > 0)
        return (unsigned long *)data;
    if (data) XFree(data);
    *items = 0;
    return NULL;
}

static unsigned long scalar(Window w, int key, Atom type, unsigned long fallback) {
    unsigned long n;
    unsigned long *p = property(w, atoms[key], type, 1, &n);
    if (!p) return fallback;
    unsigned long result = p[0];
    XFree(p);
    return result;
}

static bool contains(const unsigned long *values, unsigned long n, unsigned long value) {
    for (unsigned long i = 0; i < n; ++i)
        if (values[i] == value) return true;
    return false;
}

static unsigned long colour(const char *name, unsigned long fallback) {
    XColor exact, rgb;
    return XAllocNamedColor(display, DefaultColormap(display, DefaultScreen(display)),
                            name, &rgb, &exact) ? rgb.pixel : fallback;
}

static void fill(Drawable out, unsigned long col, int x, int y, int w, int h) {
    if (w < 1 || h < 1) return;
    XSetForeground(display, gc, col);
    XFillRectangle(display, out, gc, x, y, (unsigned)w, (unsigned)h);
}

static void text_at(Drawable out, int x, int y, const char *text) {
    XSetForeground(display, gc, ink);
    XDrawString(display, out, gc, x, y, text, (int)strlen(text));
}

static void refresh_layout(void) {
    XWindowAttributes a;
    if (!XGetWindowAttributes(display, root, &a)) return;
    screen_w = a.width;
    screen_h = a.height;
    count = scalar(root, COUNT, XA_CARDINAL, 1);
    if (count < 1) count = 1;
    if (count > 65536) count = 65536;
    current = scalar(root, CURRENT, XA_CARDINAL, 0);
    if (current >= count) current = count - 1;
    int slots = (screen_w - GRIP - 2 * TOOL - GAP) / STEP;
    if (slots < 1) slots = 1;
    visible = (unsigned long)slots < count ? slots : (int)count;
    first = current / (unsigned long)visible * (unsigned long)visible;
    if (first + (unsigned long)visible > count) first = count - (unsigned long)visible;
    int width = GRIP + visible * STEP + 2 * TOOL + GAP;
    if (panel && panel_w != width) XResizeWindow(display, panel, (unsigned)width, HEIGHT);
    panel_w = width;
}

static bool window_is_app(Window w) {
    unsigned long n;
    unsigned long *types = property(w, atoms[TYPE], XA_ATOM, 32, &n);
    bool excluded = contains(types, n, atoms[DOCK]) || contains(types, n, atoms[BACKGROUND]);
    if (types) XFree(types);
    if (excluded) return false;
    unsigned long *states = property(w, atoms[STATE], XA_ATOM, 64, &n);
    excluded = contains(states, n, atoms[SKIP_PAGER]);
    if (states) XFree(states);
    return !excluded;
}

static int clamp(int n, int lo, int hi) {
    if (hi < lo) return lo;
    return n < lo ? lo : n > hi ? hi : n;
}

static void draw_clients(Drawable out) {
    unsigned long n;
    unsigned long *wins = property(root, atoms[STACKING], XA_WINDOW, 8192, &n);
    if (!wins) wins = property(root, atoms[CLIENTS], XA_WINDOW, 8192, &n);
    for (unsigned long i = 0; i < n; ++i) {
        Window w = wins[i];
        if (w == panel) continue;
        XSelectInput(display, w, PropertyChangeMask | StructureNotifyMask);
        unsigned long desk = scalar(w, DESKTOP, XA_CARDINAL, 0xffffffffUL);
        bool shared = (desk & 0xffffffffUL) == 0xffffffffUL;
        if (!shared && (desk < first || desk >= first + (unsigned long)visible)) continue;
        if (!window_is_app(w)) continue;
        XWindowAttributes attr;
        int x, y;
        Window child;
        if (!XGetWindowAttributes(display, w, &attr) ||
            !XTranslateCoordinates(display, w, root, 0, 0, &x, &y, &child)) continue;
        const int map_w = TILE - 12, map_h = HEIGHT - 24;
        int x1 = clamp((int)((long)x * map_w / screen_w), 0, map_w - 1);
        int y1 = clamp((int)((long)y * map_h / screen_h), 0, map_h - 1);
        int x2 = clamp((int)(((long)x + attr.width) * map_w / screen_w), x1 + 1, map_w);
        int y2 = clamp((int)(((long)y + attr.height) * map_h / screen_h), y1 + 1, map_h);
        for (int col = 0; col < visible; ++col) {
            if (!shared && desk != first + (unsigned long)col) continue;
            int left = GRIP + col * STEP + 5 + x1, top = 7 + y1;
            fill(out, w == last_active ? accent : line, left, top, x2 - x1, y2 - y1);
            fill(out, window_fill, left + 1, top + 1, x2 - x1 - 2, y2 - y1 - 2);
        }
    }
    if (wins) XFree(wins);
}

static void draw(void) {
    refresh_layout();
    Window active = scalar(root, ACTIVE, XA_WINDOW, None);
    if (active && active != panel && window_is_app(active)) last_active = active;
    Pixmap out = XCreatePixmap(display, panel, (unsigned)panel_w, HEIGHT,
                               (unsigned)DefaultDepth(display, DefaultScreen(display)));
    fill(out, background, 0, 0, panel_w, HEIGHT);
    for (int i = 0; i < 4; ++i) fill(out, line, 5, 18 + 6 * i, 3, 2);
    for (int i = 0; i < visible; ++i) {
        int x = GRIP + i * STEP;
        bool selected = current == first + (unsigned long)i;
        fill(out, selected ? accent : line, x, 2, TILE, HEIGHT - 4);
        fill(out, tile, x + 2, 4, TILE - 4, HEIGHT - 8);
    }
    draw_clients(out);
    for (int i = 0; i < visible; ++i) {
        char number[24];
        snprintf(number, sizeof number, "%lu", first + (unsigned long)i + 1);
        text_at(out, GRIP + i * STEP + 5, HEIGHT - 7, number);
    }
    int tools = GRIP + visible * STEP;
    fill(out, can_resize ? accent : line, tools + 6, HEIGHT / 2 - 1, 12, 2);
    fill(out, can_resize ? accent : line, tools + 11, HEIGHT / 2 - 6, 2, 12);
    XSetForeground(display, gc, ink);
    XDrawLine(display, out, gc, tools + TOOL + 8, 24, tools + TOOL + 16, 32);
    XDrawLine(display, out, gc, tools + TOOL + 16, 24, tools + TOOL + 8, 32);
    XCopyArea(display, out, panel, gc, 0, 0, (unsigned)panel_w, HEIGHT, 0, 0);
    XFreePixmap(display, out);
    XFlush(display);
}

static void request(int message, Window target, long a, long b) {
    XEvent event = {0};
    event.xclient.type = ClientMessage;
    event.xclient.window = target;
    event.xclient.message_type = atoms[message];
    event.xclient.format = 32;
    event.xclient.data.l[0] = a;
    event.xclient.data.l[1] = b;
    XSendEvent(display, root, False, SubstructureRedirectMask | SubstructureNotifyMask, &event);
    XFlush(display);
}

static void button(XButtonEvent e) {
    if (e.button == Button4 || e.button == Button5) {
        long dest = (long)current + (e.button == Button4 ? -1 : 1);
        if (dest >= 0 && (unsigned long)dest < count) request(CURRENT, root, dest, (long)e.time);
        return;
    }
    if (e.x < GRIP) {
        if (e.button == Button1) { dragging = true; drag_x = e.x; drag_y = e.y; }
        return;
    }
    int column = (e.x - GRIP) / STEP;
    if (column < visible) {
        if ((e.x - GRIP) % STEP >= TILE) return;
        unsigned long dest = first + (unsigned long)column;
        if (e.button == Button1) request(CURRENT, root, (long)dest, (long)e.time);
        if (e.button == Button3 && can_move && last_active && window_is_app(last_active)) {
            unsigned long from = scalar(last_active, DESKTOP, XA_CARDINAL, 0xffffffffUL);
            if (from == current && from != dest) request(DESKTOP, last_active, (long)dest, 2);
        }
        if (e.button == Button2 && can_resize && count > 1 && dest == count - 1)
            request(COUNT, root, (long)count - 1, 0);
        return;
    }
    if (e.button != Button1) return;
    if (e.x < GRIP + visible * STEP + TOOL) {
        if (can_resize && count < 65536) request(COUNT, root, (long)count + 1, 0);
    } else {
        running = false;
    }
}

static bool handle(XEvent *e) {
    switch (e->type) {
    case Expose:
        return e->xexpose.window == panel && e->xexpose.count == 0;
    case PropertyNotify: {
        Atom a = e->xproperty.atom;
        return a == atoms[COUNT] || a == atoms[CURRENT] || a == atoms[ACTIVE] ||
               a == atoms[CLIENTS] || a == atoms[STACKING] || a == atoms[DESKTOP] ||
               a == atoms[STATE] || a == atoms[TYPE];
    }
    case MapNotify: case UnmapNotify: case DestroyNotify: case ConfigureNotify:
        return true;
    case ButtonPress: button(e->xbutton); break;
    case ButtonRelease: dragging = false; break;
    case MotionNotify:
        if (dragging)
            XMoveWindow(display, panel, clamp(e->xmotion.x_root - drag_x, 0, screen_w - panel_w),
                        clamp(e->xmotion.y_root - drag_y, 0, screen_h - HEIGHT));
        break;
    case ClientMessage:
        if (e->xclient.window == panel && e->xclient.message_type == atoms[PROTOCOLS] &&
            (Atom)e->xclient.data.l[0] == atoms[DELETE]) running = false;
        break;
    }
    return false;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--version")) { puts("liteVDM 1.0.0 (Linux X11)"); return 0; }
    if (argc > 1) {
        puts("Usage: liteVDM-linux-x86_64 [--version | --help]\n"
             "Click to switch workspace. Right-click to move the active window. Drag the grip to reposition.");
        return argc == 2 && !strcmp(argv[1], "--help") ? 0 : 2;
    }
    const char *session = getenv("XDG_SESSION_TYPE"), *wayland = getenv("WAYLAND_DISPLAY");
    if ((session && !strcmp(session, "wayland")) ||
        ((!session || !*session) && wayland && *wayland)) {
        fputs("liteVDM requires an X11 desktop session. Select an X11 session at login.\n", stderr);
        return 1;
    }
    display = XOpenDisplay(NULL);
    if (!display) { fputs("liteVDM could not open the X11 display.\n", stderr); return 1; }
    XSetErrorHandler(handle_x_error);
    root = DefaultRootWindow(display);
    XInternAtoms(display, atom_names, ATOM_COUNT, False, atoms);
    unsigned long n;
    unsigned long *supported = property(root, atoms[SUPPORTED], XA_ATOM, 4096, &n);
    bool compatible = contains(supported, n, atoms[CURRENT]) &&
                      scalar(root, COUNT, XA_CARDINAL, 0) > 0;
    can_resize = contains(supported, n, atoms[COUNT]);
    can_move = contains(supported, n, atoms[DESKTOP]);
    if (supported) XFree(supported);
    if (!compatible) {
        fputs("liteVDM requires an X11 window manager with EWMH workspaces.\n", stderr);
        XCloseDisplay(display);
        return 1;
    }
    refresh_layout();
    unsigned long black = BlackPixel(display, DefaultScreen(display));
    unsigned long white = WhitePixel(display, DefaultScreen(display));
    background = colour("#10151d", black); tile = colour("#192331", black);
    window_fill = colour("#304356", black); accent = colour("#52caff", white);
    line = colour("#63788a", white); ink = colour("#e7f0f7", white);
    panel = XCreateSimpleWindow(display, root, 40, 40, (unsigned)panel_w, HEIGHT,
                                0, background, background);
    XStoreName(display, panel, "liteVDM");
    XClassHint class_hint = { .res_name = "litevdm", .res_class = "LiteVDM" };
    XSetClassHint(display, panel, &class_hint);
    XWMHints hints = { .flags = InputHint, .input = False };
    XSetWMHints(display, panel, &hints);
    XSizeHints position = { .flags = USPosition, .x = 40, .y = 40 };
    XSetWMNormalHints(display, panel, &position);
    unsigned long all = 0xffffffffUL;
    Atom flags[] = {atoms[ABOVE], atoms[STICKY], atoms[SKIP_TASKBAR], atoms[SKIP_PAGER]};
    XChangeProperty(display, panel, atoms[DESKTOP], XA_CARDINAL, 32, PropModeReplace,
                    (unsigned char *)&all, 1);
    XChangeProperty(display, panel, atoms[TYPE], XA_ATOM, 32, PropModeReplace,
                    (unsigned char *)&atoms[DOCK], 1);
    XChangeProperty(display, panel, atoms[STATE], XA_ATOM, 32, PropModeReplace,
                    (unsigned char *)flags, 4);
    XSetWMProtocols(display, panel, &atoms[DELETE], 1);
    XSelectInput(display, root, PropertyChangeMask | StructureNotifyMask);
    XSelectInput(display, panel, ExposureMask | ButtonPressMask | ButtonReleaseMask |
                                Button1MotionMask | StructureNotifyMask);
    gc = XCreateGC(display, panel, 0, NULL);
    font = XLoadQueryFont(display, "fixed");
    if (font) XSetFont(display, gc, font->fid);
    XMapRaised(display, panel);
    draw();
    while (running) {
        bool dirty = false;
        do {
            XEvent e;
            XNextEvent(display, &e);
            if (handle(&e)) dirty = true;
        } while (running && XPending(display));
        if (dirty && running) draw();
    }
    if (font) XFreeFont(display, font);
    XFreeGC(display, gc);
    XDestroyWindow(display, panel);
    XCloseDisplay(display);
    return 0;
}
