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
    if (sock) snprintf(addr.sun_path, sizeof addr.sun_path, "%s", sock);
    else snprintf(addr.sun_path, sizeof addr.sun_path, "%s/.cu/core.sock", getenv("HOME"));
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

// The id of a JSON-RPC line ("id":7 or "id":"x"), copied as written. Our own scan: it only has to find a
// top-level id in the compact messages MCP clients send. Empty for notifications.
static void request_id(const char *line, size_t n, char *out, size_t cap) {
    int depth = 0, string = 0;
    out[0] = 0;
    for (size_t i = 0; i + 5 < n; i++) {
        char c = line[i];
        if (string) { if (c == '\\') i++; else if (c == '"') string = 0; continue; }
        if (c == '{' || c == '[') depth++;
        else if (c == '}' || c == ']') depth--;
        else if (c == '"') {
            if (depth == 1 && memcmp(line + i, "\"id\"", 4) == 0) {
                size_t j = i + 4, k = 0;
                while (j < n && (line[j] == ' ' || line[j] == ':')) j++;
                int quoted = j < n && line[j] == '"';
                do { out[k++] = line[j++]; } while (j < n && k + 2 < cap && (quoted ? line[j - 1] != '"' || k == 1 : line[j] != ',' && line[j] != '}' && line[j] != ' '));
                out[k] = 0;
                return;
            }
            string = 1;
        }
    }
}

#define MAX_OPEN 64
static char open_ids[MAX_OPEN][80];
static int open_count = 0;

static void track(const char *line, size_t n, int sent) {
    char id[80];
    request_id(line, n, id, sizeof id);
    if (!id[0]) return;
    if (sent) { if (open_count < MAX_OPEN) strcpy(open_ids[open_count++], id); return; }
    for (int i = 0; i < open_count; i++)
        if (strcmp(open_ids[i], id) == 0) { memmove(open_ids[i], open_ids[--open_count], 80); return; }
}

// The daemon restarted (update, crash): answer what it still owed with an error, so the client is never left
// waiting, and carry on with the new daemon. Steps may already have run, so nothing is sent twice.
static int reconnect(int old) {
    close(old);
    for (int i = 0; i < open_count; i++) {
        char out[400];
        int n = snprintf(out, sizeof out, "{\"jsonrpc\":\"2.0\",\"id\":%s,\"result\":{\"isError\":true,\"content\":[{\"type\":\"text\",\"text\":\"cu-core restarted during this call: check state before repeating it\"}]}}\n", open_ids[i]);
        write_all(1, out, (size_t)n);
    }
    open_count = 0;
    return connect_daemon();
}

struct lines { char *data; size_t len, cap; };

// Append what was read and pass on whole lines, noting which requests are open. Returns where to send from now on:
// a daemon that went away is replaced, and what it had not been sent yet goes to the new one. -1 if there is nobody.
static int forward(struct lines *l, const char *buf, size_t n, int to, int sent) {
    if (l->len + n > l->cap) { l->cap = (l->len + n) * 2; l->data = realloc(l->data, l->cap); }
    memcpy(l->data + l->len, buf, n);
    l->len += n;
    size_t start = 0;
    for (size_t i = l->len - n; i < l->len; i++) {
        if (l->data[i] != '\n') continue;
        track(l->data + start, i - start, sent);
        if (write_all(to, l->data + start, i + 1 - start) < 0 && (!sent || (to = reconnect(to)) < 0)) return -1;
        start = i + 1;
    }
    memmove(l->data, l->data + start, l->len -= start);
    return to;
}

static int pipe_mcp(int sock) {
    struct lines in = {0}, out = {0};
    char *buf = malloc(1 << 16);
    signal(SIGPIPE, SIG_IGN);
    for (;;) {
        struct pollfd fds[2] = {{.fd = 0, .events = POLLIN}, {.fd = sock, .events = POLLIN}};
        if (poll(fds, 2, -1) < 0) return 1;
        if (fds[1].revents) {
            ssize_t n = read(sock, buf, 1 << 16);
            if (n <= 0) { out.len = 0; if ((sock = reconnect(sock)) < 0) return 1; continue; }
            if (forward(&out, buf, (size_t)n, 1, 0) < 0) return 0;
        }
        if (fds[0].revents) {
            ssize_t n = read(0, buf, 1 << 16);
            if (n <= 0) return 0;
            if ((sock = forward(&in, buf, (size_t)n, sock, 1)) < 0) return 1;
        }
    }
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: cu mcp | cu ping | cu apps | cu open <app> [file or url] | cu state <app> [find] | cu read <app> <id>\n"
                        "       cu menu <app> [path] | cu act <app> '<json steps>' | cu shot [app] | cu quit <app>\n"
                        "       cu test <flow.json>   run UI tests in the background, exit 1 if any fails\n");
        return 2;
    }
    int sock = connect_daemon();
    if (sock < 0) return 1;
    if (strcmp(argv[1], "mcp") == 0) return pipe_mcp(sock);

    // The daemon has its own working directory: give it full paths.
    int file = strcmp(argv[1], "test") == 0 ? 2 : (strcmp(argv[1], "open") == 0 ? 3 : 0);
    if (file && file < argc) { char *full = realpath(argv[file], NULL); if (full) argv[file] = full; }

    size_t cap = 4096, len = 0;
    char *line = malloc(cap);
    for (int i = 1; i < argc; i++) {
        size_t n = strlen(argv[i]);
        if (len + n + 2 > cap) { cap = (len + n + 2) * 2; line = realloc(line, cap); }
        if (i > 1) line[len++] = '\t';
        for (size_t j = 0; j < n; j++) line[len++] = argv[i][j] == '\n' ? ' ' : argv[i][j];
    }
    line[len++] = '\n';
    if (write_all(sock, line, len) < 0) return 1;

    // Reply is one line; the daemon encodes inner newlines as 0x1E.
    size_t rcap = 65536, rlen = 0;
    char *reply = malloc(rcap);
    for (;;) {
        if (rlen + 4096 > rcap) { rcap *= 2; reply = realloc(reply, rcap); }
        ssize_t n = read(sock, reply + rlen, rcap - rlen);
        if (n <= 0) break;
        rlen += (size_t)n;
        if (memchr(reply + rlen - n, '\n', (size_t)n)) break;
    }
    for (size_t i = 0; i < rlen; i++) if (reply[i] == 0x1e) reply[i] = '\n';
    int err = rlen >= 7 && memcmp(reply, "ERROR: ", 7) == 0;
    fwrite(reply, 1, rlen, err ? stderr : stdout);
    return err;
}
