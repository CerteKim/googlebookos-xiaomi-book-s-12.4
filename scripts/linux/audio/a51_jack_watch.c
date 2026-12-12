/*
 * Xiaomi Book S 12.4 (a51) 3.5mm Headset Jack watcher.
 * Listens on /dev/input/event* ("Xiaomi Book 12.4 Headset Jack") with zero polling
 * and switches WCD9340 output between built-in speakers and 3.5mm HPHL/HPHR.
 */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef SW_HEADPHONE_INSERT
#define SW_HEADPHONE_INSERT 0x02
#endif

static int open_jack_evdev(void) {
    DIR *d = opendir("/dev/input");
    if (!d) return -1;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strncmp(de->d_name, "event", 5) != 0) continue;
        char path[300];
        snprintf(path, sizeof(path), "/dev/input/%s", de->d_name);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0) continue;
        char name[128] = {0};
        if (ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name) >= 0) {
            if (strstr(name, "Headset Jack") != NULL) {
                printf("a51-jack-watch: opened %s (%s)\n", path, name);
                fflush(stdout);
                closedir(d);
                return fd;
            }
        }
        close(fd);
    }
    closedir(d);
    return -1;
}

static void apply_route(int headphone_plugged) {
    const char *mode = headphone_plugged ? "headphone" : "enable";
    printf("a51-jack-watch: switching audio route -> %s\n", mode);
    fflush(stdout);
    pid_t pid = fork();
    if (pid == 0) {
        char *const argv[] = {
            "/bin/busybox", "sh", "/bin/audio-speaker-route", (char *)mode, NULL
        };
        execv("/bin/busybox", argv);
        _exit(127);
    } else if (pid > 0) {
        int status = 0;
        waitpid(pid, &status, 0);
        printf("a51-jack-watch: route %s exit=%d\n", mode,
               WIFEXITED(status) ? WEXITSTATUS(status) : -1);
        fflush(stdout);
    }
}

int main(void) {
    int fd = -1;
    for (int i = 0; i < 60 && fd < 0; i++) {
        fd = open_jack_evdev();
        if (fd < 0) sleep(1);
    }
    if (fd < 0) {
        fprintf(stderr, "a51-jack-watch: Headset Jack evdev not found\n");
        return 0;
    }

    unsigned char sw_bits[(SW_MAX / 8) + 1];
    memset(sw_bits, 0, sizeof(sw_bits));
    if (ioctl(fd, EVIOCGSW(sizeof(sw_bits)), sw_bits) >= 0) {
        int plugged = (sw_bits[SW_HEADPHONE_INSERT / 8] >> (SW_HEADPHONE_INSERT % 8)) & 1;
        printf("a51-jack-watch: initial SW_HEADPHONE_INSERT=%d\n", plugged);
        fflush(stdout);
        if (plugged) {
            apply_route(1);
        }
    }

    struct input_event ev;
    for (;;) {
        ssize_t n = read(fd, &ev, sizeof(ev));
        if (n == (ssize_t)sizeof(ev)) {
            if (ev.type == EV_SW && ev.code == SW_HEADPHONE_INSERT) {
                apply_route(ev.value ? 1 : 0);
            }
        } else if (n < 0 && errno == EINTR) {
            continue;
        } else {
            break;
        }
    }
    close(fd);
    return 0;
}
