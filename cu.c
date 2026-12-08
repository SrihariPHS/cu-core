// cu: client for the cu-core daemon. libSystem only, ~1 ms to start.
//   cu mcp            MCP over stdio (pipes to the daemon's socket)
//   cu <op> args...   one call, e.g.  cu state Calculator   cu act Calculator '[{"click":"e7"}]'
#include <poll.h>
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

static int pipe_mcp(int sock) {
    struct pollfd fds[2] = {{.fd = 0, .events = POLLIN}, {.fd = sock, .events = POLLIN}};
    char buf[65536];
    for (;;) {
        if (poll(fds, 2, -1) < 0) return 1;
        for (int i = 0; i < 2; i++) {
            if (!(fds[i].revents & (POLLIN | POLLHUP))) continue;
            ssize_t n = read(fds[i].fd, buf, sizeof buf);
            if (n <= 0) return 0;
            if (write_all(i == 0 ? sock : 1, buf, (size_t)n) < 0) return 1;
        }
    }
}

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: cu mcp | cu ping | cu apps | cu state <app> [find] | cu menu <app> [path]\n"
                        "       cu act <app> '<json steps>' | cu shot [app] | cu js <code>\n");
        return 2;
    }
    int sock = connect_daemon();
    if (sock < 0) return 1;
    if (strcmp(argv[1], "mcp") == 0) return pipe_mcp(sock);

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
