// cu: client for the cu-core daemon. libSystem only, ~1 ms to start.
//   cu mcp            MCP over stdio (pipes to the daemon's socket)
//   cu <op> args...   one call, e.g.  cu state Calculator   cu act Calculator '[{"click":"e7"}]'
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <mach-o/dyld.h>
#include <libgen.h>

extern char **environ;

static int try_connect(const struct sockaddr_un *addr) {
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd >= 0 && connect(fd, (const struct sockaddr *)addr, sizeof(*addr)) == 0) return fd;
    if (fd >= 0) close(fd);
    return -1;
}

static void start_daemon(void) {
    // Prefer the app bundle: launched by LaunchServices, macOS grants
    // Accessibility to CuCore itself rather than to whoever started it.
    char app[1024];
    const char *home = getenv("HOME");
    const char *bundles[] = {"/Applications/CuCore.app", NULL};
    snprintf(app, sizeof app, "%s/Applications/CuCore.app", home ? home : "");
    struct stat st;
    const char *bundle = stat(app, &st) == 0 ? app : (stat(bundles[0], &st) == 0 ? bundles[0] : NULL);
    pid_t pid;
    if (bundle) {
        char *argv[] = {"open", "-g", "-j", (char *)bundle, NULL};
        posix_spawn(&pid, "/usr/bin/open", NULL, NULL, argv, environ);
        return;
    }
    // Dev fallback: cu-core next to this binary.
    char self[1024], daemon[1100];
    uint32_t size = sizeof self;
    if (_NSGetExecutablePath(self, &size) != 0) return;
    snprintf(daemon, sizeof daemon, "%s/cu-core", dirname(self));
    char *argv[] = {"cu-core", NULL};
    posix_spawnattr_t attr;
    posix_spawnattr_init(&attr);
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSID);
    posix_spawn(&pid, daemon, NULL, &attr, argv, environ);
}

static int connect_daemon(void) {
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    const char *sock = getenv("CU_SOCK");
    const char *home = getenv("HOME");
    int n = sock ? snprintf(addr.sun_path, sizeof addr.sun_path, "%s", sock) : snprintf(addr.sun_path, sizeof addr.sun_path, "%s/.cu/core.sock", home ? home : "");
    if (n < 0 || (size_t)n >= sizeof addr.sun_path) { fprintf(stderr, "cu: the socket path is too long (CU_SOCK)\n"); return -1; }  // cut short it would be another one
    int fd = try_connect(&addr);
    if (fd >= 0) return fd;
    start_daemon();
    for (int i = 0; i < 200 && fd < 0; i++) {  // up to 2 s
        usleep(10000);
        fd = try_connect(&addr);
    }
    if (fd < 0) fprintf(stderr, "cu: cannot reach cu-core at %s\n", addr.sun_path);
    return fd;
}

static int write_all(int fd, const char *p, size_t n) {
    while (n > 0) {
        ssize_t w = write(fd, p, n);
        if (w <= 0) return -1;
        p += w; n -= (size_t)w;
    }
    return 0;
}

static void *need(void *p) { if (!p) { fprintf(stderr, "cu: out of memory\n"); exit(1); } return p; }

// The id of a JSON-RPC line ("id":7 or "id":"x"), copied as written, or NULL for a notification. Our own scan: it only has
// to find a top-level id in the messages MCP clients send.
static char *request_id(const char *line, size_t n) {
    int depth = 0;
    for (size_t i = 0; i < n; i++) {
        char c = line[i];
        if (c == '{' || c == '[') depth++;
        else if (c == '}' || c == ']') depth--;
        else if (c == '"') {
            size_t end = i + 1;
            while (end < n && line[end] != '"') end += line[end] == '\\' ? 2 : 1;
            if (end >= n) return NULL;
            size_t j = end + 1;
            while (j < n && (line[j] == ' ' || line[j] == '\t')) j++;
            if (depth == 1 && end - i == 3 && memcmp(line + i, "\"id\"", 4) == 0 && j < n && line[j] == ':') {
                do j++; while (j < n && (line[j] == ' ' || line[j] == '\t'));
                size_t k = j;
                if (k < n && line[k] == '"') { for (k++; k < n && line[k] != '"'; k += line[k] == '\\' ? 2 : 1) {} k++; }
                else while (k < n && !strchr(",} \t\r", line[k])) k++;
                if (k > n || k == j || memcmp(line + j, "null", 4) == 0) return NULL;
                char *id = need(malloc(k - j + 1));
                memcpy(id, line + j, k - j); id[k - j] = 0;
                return id;
            }
            i = end;
        }
    }
    return NULL;
}

static unsigned hex4(const char *p) { unsigned v = 0; for (int i = 0; i < 4 && p[i]; i++) v = v * 16 + (unsigned)(p[i] <= '9' ? p[i] - '0' : (p[i] | 32) - 'a' + 10); return v; }

// What an id says, whichever way it is escaped: the daemon may write "\u00e9" or "\/" differently from the client.
static void plain(const char *s, char *out) {
    while (*s) {
        if (*s != '\\') { *out++ = *s++; continue; }
        s++;
        if (*s != 'u') { const char *from = "bfnrt", *to = "\b\f\n\r\t", *at = *s ? strchr(from, *s) : NULL; *out++ = at ? to[at - from] : *s; if (*s) s++; continue; }
        if (strlen(s) < 5) { *out = 0; return; }
        unsigned c = hex4(s + 1); s += 5;
        if (c >= 0xD800 && c < 0xDC00 && s[0] == '\\' && s[1] == 'u' && strlen(s) >= 6) { c = 0x10000 + ((c - 0xD800) << 10) + (hex4(s + 2) - 0xDC00); s += 6; }
        if (c < 0x80) *out++ = (char)c;
        else if (c < 0x800) { *out++ = (char)(0xC0 | c >> 6); *out++ = (char)(0x80 | (c & 63)); }
        else if (c < 0x10000) { *out++ = (char)(0xE0 | c >> 12); *out++ = (char)(0x80 | (c >> 6 & 63)); *out++ = (char)(0x80 | (c & 63)); }
        else { *out++ = (char)(0xF0 | c >> 18); *out++ = (char)(0x80 | (c >> 12 & 63)); *out++ = (char)(0x80 | (c >> 6 & 63)); *out++ = (char)(0x80 | (c & 63)); }
    }
    *out = 0;
}
static int same_id(const char *a, const char *b) {
    if (strcmp(a, b) == 0) return 1;
    char *x = need(malloc(strlen(a) + 1)), *y = need(malloc(strlen(b) + 1));
    plain(a, x); plain(b, y);
    int same = strcmp(x, y) == 0;
    free(x); free(y);
    return same;
}

static char **open_ids = NULL;  // asked and not answered yet
static size_t open_count = 0, open_cap = 0;

static void track(const char *line, size_t n, int sent) {
    char *id = request_id(line, n);
    if (!id) return;
    if (sent) {
        if (open_count == open_cap) open_ids = need(realloc(open_ids, (open_cap = open_cap ? open_cap * 2 : 64) * sizeof *open_ids));
        open_ids[open_count++] = id;
        return;
    }
    for (size_t i = 0; i < open_count; i++)
        if (same_id(open_ids[i], id)) { free(open_ids[i]); open_ids[i] = open_ids[--open_count]; break; }
    free(id);
}

// The daemon restarted (update, crash): answer what it still owed with an error, so the client is never left
// waiting, and carry on with the new daemon. Steps may already have run, so nothing is sent twice.
static int reconnect(int old, int text_only) {
    static const char head[] = "{\"jsonrpc\":\"2.0\",\"id\":", tail[] = ",\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"cu-core restarted during this call, and some of its steps may have been done: check state before repeating it\"}]}}\n";
    close(old);
    for (size_t i = 0; i < open_count; i++) {
        write_all(1, head, sizeof head - 1); write_all(1, open_ids[i], strlen(open_ids[i])); write_all(1, tail, sizeof tail - 1);
        free(open_ids[i]);
    }
    open_count = 0;
    int fd = connect_daemon();
    if (fd >= 0 && text_only) {
        static const char preface[] = "{\"jsonrpc\":\"2.0\",\"method\":\"cu/options\",\"params\":{\"text_only\":true}}\n";
        if (write_all(fd, preface, sizeof preface - 1) < 0) { close(fd); return -1; }
    }
    return fd;
}

struct lines { char *data; size_t len, cap; };

enum { MAX_MCP_LINE_BUFFER = 8 * 1024 * 1024 };

// Append what was read and pass on whole lines, noting which requests are open. Returns where to send from now on:
// a daemon that went away is replaced, and what it had not been sent yet goes to the new one. -1 if there is nobody.
static int forward(struct lines *l, const char *buf, size_t n, int to, int sent, int text_only) {
    if (n > MAX_MCP_LINE_BUFFER || l->len > MAX_MCP_LINE_BUFFER - n) {
        fprintf(stderr, "cu: MCP request or response exceeds 8 MiB\n");
        return -1;
    }
    if (l->len + n > l->cap) { l->cap = (l->len + n) * 2; l->data = need(realloc(l->data, l->cap)); }
    memcpy(l->data + l->len, buf, n);
    l->len += n;
    size_t start = 0;
    for (size_t i = l->len - n; i < l->len; i++) {
        if (l->data[i] != '\n') continue;
        track(l->data + start, i - start, sent);
        if (write_all(to, l->data + start, i + 1 - start) < 0 && (!sent || (to = reconnect(to, text_only)) < 0)) return -1;
        start = i + 1;
    }
    memmove(l->data, l->data + start, l->len -= start);
    return to;
}

static int pipe_mcp(int sock, int text_only) {
    struct lines in = {0}, out = {0};
    char *buf = need(malloc(1 << 16));
    int said_all = 0;
    signal(SIGPIPE, SIG_IGN);
    if (text_only) {
        static const char preface[] = "{\"jsonrpc\":\"2.0\",\"method\":\"cu/options\",\"params\":{\"text_only\":true}}\n";
        if (write_all(sock, preface, sizeof preface - 1) < 0) { close(sock); return 1; }
    }
    for (;;) {
        // A client that has said all it wants to say still gets its answers, as long as it is there to read them.
        if (said_all) {
            struct pollfd reader = {.fd = 1, .events = POLLOUT};
            if (open_count == 0 || (poll(&reader, 1, 0) > 0 && (reader.revents & (POLLHUP | POLLERR | POLLNVAL)))) return 0;
        }
        struct pollfd fds[2] = {{.fd = said_all ? -1 : 0, .events = POLLIN}, {.fd = sock, .events = POLLIN}};
        if (poll(fds, 2, said_all ? 500 : -1) < 0) return 1;
        if (fds[1].revents) {
            ssize_t n = read(sock, buf, 1 << 16);
            if (n <= 0) { out.len = 0; if ((sock = reconnect(sock, text_only)) < 0) return 1; continue; }
            if (forward(&out, buf, (size_t)n, 1, 0, text_only) < 0) return 0;
        }
        if (fds[0].revents) {
            ssize_t n = read(0, buf, 1 << 16);
            if (n <= 0) { said_all = 1; if (in.len == 0) continue; buf[0] = '\n'; n = 1; }  // the last line may lack its end
            if ((sock = forward(&in, buf, (size_t)n, sock, 1, text_only)) < 0) return 1;
        }
    }
}

int main(int argc, char **argv) {
    int text_only = 0;
    if (argc > 1 && strcmp(argv[1], "--text-only") == 0) {
        text_only = 1;
        for (int i = 1; i + 1 < argc; i++) argv[i] = argv[i + 1];
        argc--;
    }
    if (argc > 2 && strcmp(argv[argc - 1], "--text-only") == 0 && strcmp(argv[1], "mcp") == 0) {
        text_only = 1;
        argc--;
    }
    int asked = argc > 1 && (strcmp(argv[1], "--help") == 0 || strcmp(argv[1], "-h") == 0 || strcmp(argv[1], "help") == 0);
    if (argc < 2 || asked) {
        fprintf(asked ? stdout : stderr,
                "usage: cu [--text-only] mcp | cu doctor | cu apps | cu open <app> [file or url] | cu state <app> [find] | cu read <app> <id>\n"
                "       cu menu <app> [path] | cu act <app> '<json steps>' | cu shot [app] | cu record [app] [seconds] [output.mov] | cu quit <app>\n"
                "       cu browser [steps-json] | cu browser_prepare [port] | cu get_browser_state [port] | cu browser_cdp <method> [target_id]\n"
                "       cu test <flow.json>   run UI tests in the background, exit 1 if any fails\n"
                "\n"
                "       cu state Calculator\n"
                "       cu act Calculator '[{\"type\":\"12*34\"},{\"key\":\"return\"}]'\n");
        return asked ? 0 : 2;
    }
    int sock = connect_daemon();
    if (sock < 0) return 1;
    if (strcmp(argv[1], "mcp") == 0) return pipe_mcp(sock, text_only);
    if (text_only) { fprintf(stderr, "cu: --text-only is only valid with mcp\n"); close(sock); return 2; }

    // The daemon has its own working directory: give it full paths.
    int file = strcmp(argv[1], "test") == 0 ? 2 : (strcmp(argv[1], "open") == 0 ? 3 : 0);
    if (file && file < argc) { char *full = realpath(argv[file], NULL); if (full) argv[file] = full; }

    size_t cap = 4096, len = 0;
    char *line = need(malloc(cap));
    for (int i = 1; i < argc; i++) {
        size_t n = strlen(argv[i]);
        if (len + n + 2 > cap) { cap = (len + n + 2) * 2; line = need(realloc(line, cap)); }
        if (i > 1) line[len++] = '\t';
        for (size_t j = 0; j < n; j++) line[len++] = argv[i][j] == '\n' ? ' ' : argv[i][j];
    }
    line[len++] = '\n';
    if (write_all(sock, line, len) < 0) return 1;

    // Reply is one line; the daemon encodes inner newlines as 0x1E.
    size_t rcap = 65536, rlen = 0;
    char *reply = need(malloc(rcap));
    int whole = 0;
    while (!whole) {
        if (rlen + 4096 > rcap) { rcap *= 2; reply = need(realloc(reply, rcap)); }
        ssize_t n = read(sock, reply + rlen, rcap - rlen);
        if (n <= 0) break;
        rlen += (size_t)n;
        whole = memchr(reply + rlen - n, '\n', (size_t)n) != NULL;
    }
    if (!whole) { fprintf(stderr, "cu: cu-core stopped before it answered; some steps may have been done, so look before repeating them\n"); return 1; }
    for (size_t i = 0; i < rlen; i++) if (reply[i] == 0x1e) reply[i] = '\n';
    int err = rlen >= 7 && memcmp(reply, "ERROR: ", 7) == 0;
    fwrite(reply, 1, rlen, err ? stderr : stdout);
    return err;
}
