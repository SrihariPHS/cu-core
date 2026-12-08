// cu-cli (fast client): minimal C client for the cu-core daemon.
// Links only libSystem, so startup is ~1 ms instead of the Swift runtime's ~8 ms.
// Protocol: one tab-separated line "op\targ..." over ~/.cu/core.sock; the
// daemon replies with the result text (or "ERROR: ...").
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/socket.h>
#include <sys/un.h>

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: cu-cli <op> [args...]\n");
        return 1;
    }
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) { perror("socket"); return 1; }
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    const char *home = getenv("HOME");
    snprintf(addr.sun_path, sizeof(addr.sun_path), "%s/.cu/core.sock", home ? home : "");
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        // Start the daemon once, then retry.
        if (fork() == 0) {
            execlp("cu-core", "cu-core", (char *)NULL);
            execl("/Users/srihari/bin/cu-core", "cu-core", (char *)NULL);
            _exit(127);
        }
        usleep(150000);
        if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
            fprintf(stderr, "error: daemon not running\n");
            return 1;
        }
    }
    char line[1 << 20];
    size_t len = 0;
    for (int i = 1; i < argc && len < sizeof(line) - 2; i++) {
        if (i > 1) line[len++] = '\t';
        size_t argLen = strlen(argv[i]);
        if (len + argLen >= sizeof(line) - 2) argLen = sizeof(line) - 2 - len;
        memcpy(line + len, argv[i], argLen);
        len += argLen;
    }
    line[len++] = '\n';
    if (write(fd, line, len) < 0) { perror("write"); return 1; }
    char buf[1 << 20];
    ssize_t total = 0, n;
    while ((n = read(fd, buf + total, sizeof(buf) - 1 - total)) > 0) {
        total += n;
        if (memchr(buf, '\n', total)) break;
    }
    if (total <= 0) return 1;
    buf[total] = 0;
    if (strncmp(buf, "ERROR: ", 7) == 0) {
        fprintf(stderr, "%s", buf);
        return 1;
    }
    fwrite(buf, 1, total, stdout);
    return 0;
}
