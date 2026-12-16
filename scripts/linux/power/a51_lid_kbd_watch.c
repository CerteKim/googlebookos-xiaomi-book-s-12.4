/*
 * Xiaomi Book S 12.4 (a51) Lid Switch & Magnetic Keyboard Backlight daemon.
 *
 * 1. Watches /dev/input/event* carrying EV_SW SW_LID (gpio-keys hall sensor):
 *    - Lid closed (SW_LID=1) -> /system/bin/cmd input keyevent SLEEP (223)
 *    - Lid opened (SW_LID=0) -> /system/bin/cmd input keyevent WAKEUP (224)
 *    (AOSP generic overlay leaves config_lidControlsSleep=false, so SW_LID
 *     alone does not put the display to sleep.)
 *
 * 2. Watches panel backlight (/sys/class/backlight/backlight/{brightness,bl_power}):
 *    - Screen off or lid closed -> deconfigures/suspends SINO WEALTH cover
 *      keyboard (USB 2717:5032) via sysfs authorized=0 + power/control=auto +
 *      power/wakeup=disabled so the keyboard backlight turns off immediately
 *      even under GooglebookOS suspend.screen_only=Y.
 *    - Screen on and lid open -> restores authorized=1 + power/control=on.
 */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <poll.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef SW_LID
#define SW_LID 0x00
#endif

static void klog(const char *fmt, ...) {
    char buf[256];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n <= 0) return;
    fputs(buf, stdout);
    fflush(stdout);
    int kfd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
    if (kfd >= 0) {
        (void)write(kfd, buf, (size_t)n);
        close(kfd);
    }
    int lfd = open("/media/esp/a51-logs/lid-kbd.log", O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
    if (lfd >= 0) {
        (void)write(lfd, buf, (size_t)n);
        fsync(lfd);
        close(lfd);
    }
}

static int read_sysfs_str(const char *path, char *out, size_t out_sz) {
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = read(fd, out, out_sz - 1);
    close(fd);
    if (n <= 0) return -1;
    out[n] = '\0';
    while (n > 0 && (out[n - 1] == '\n' || out[n - 1] == '\r' || out[n - 1] == ' ')) {
        out[--n] = '\0';
    }
    return 0;
}

static int write_sysfs_str(const char *path, const char *val) {
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = write(fd, val, strlen(val));
    close(fd);
    return (n < 0) ? -1 : 0;
}

static int is_screen_on(void) {
    char buf[64];
    if (read_sysfs_str("/sys/class/backlight/backlight/brightness", buf, sizeof(buf)) == 0) {
        if (atoi(buf) <= 0) return 0;
    }
    if (read_sysfs_str("/sys/class/backlight/backlight/bl_power", buf, sizeof(buf)) == 0) {
        if (atoi(buf) != 0) return 0;
    }
    return 1;
}

static int find_kbd_usb_dir(char *out, size_t out_sz) {
    DIR *d = opendir("/sys/bus/usb/devices");
    if (!d) return -1;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (de->d_name[0] == '.' || strchr(de->d_name, ':') != NULL) continue;
        char vid_path[320], pid_path[320], vid[16], pid[16];
        snprintf(vid_path, sizeof(vid_path), "/sys/bus/usb/devices/%s/idVendor", de->d_name);
        snprintf(pid_path, sizeof(pid_path), "/sys/bus/usb/devices/%s/idProduct", de->d_name);
        if (read_sysfs_str(vid_path, vid, sizeof(vid)) == 0 &&
            read_sysfs_str(pid_path, pid, sizeof(pid)) == 0 &&
            strcmp(vid, "2717") == 0 && strcmp(pid, "5032") == 0) {
            snprintf(out, out_sz, "/sys/bus/usb/devices/%s", de->d_name);
            closedir(d);
            return 0;
        }
    }
    closedir(d);
    return -1;
}

static void set_kbd_active(int active) {
    char usb_dir[320];
    if (find_kbd_usb_dir(usb_dir, sizeof(usb_dir)) != 0) return;

    char p_auth[360], p_ctrl[360], p_delay[360], p_wake[360];
    snprintf(p_auth, sizeof(p_auth), "%s/authorized", usb_dir);
    snprintf(p_ctrl, sizeof(p_ctrl), "%s/power/control", usb_dir);
    snprintf(p_delay, sizeof(p_delay), "%s/power/autosuspend_delay_ms", usb_dir);
    snprintf(p_wake, sizeof(p_wake), "%s/power/wakeup", usb_dir);

    char cur_auth[16] = {0};
    (void)read_sysfs_str(p_auth, cur_auth, sizeof(cur_auth));
    int is_auth = (cur_auth[0] == '1');

    if (!active) {
        (void)write_sysfs_str(p_wake, "disabled\n");
        (void)write_sysfs_str(p_delay, "0\n");
        (void)write_sysfs_str(p_ctrl, "auto\n");
        if (is_auth) {
            int rc = write_sysfs_str(p_auth, "0\n");
            klog("a51-lid-kbd-watch: keyboard %s -> sleep (authorized=0, rc=%d)\n", usb_dir, rc);
        }
    } else {
        if (!is_auth) {
            int rc = write_sysfs_str(p_auth, "1\n");
            klog("a51-lid-kbd-watch: keyboard %s -> wake (authorized=1, rc=%d)\n", usb_dir, rc);
        }
        (void)write_sysfs_str(p_ctrl, "on\n");
    }
}

static int open_lid_evdev(void) {
    DIR *d = opendir("/dev/input");
    if (!d) return -1;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strncmp(de->d_name, "event", 5) != 0) continue;
        char path[300];
        snprintf(path, sizeof(path), "/dev/input/%s", de->d_name);
        int fd = open(path, O_RDONLY | O_CLOEXEC);
        if (fd < 0) continue;

        unsigned char ev_bits[(EV_MAX / 8) + 1];
        unsigned char sw_bits[(SW_MAX / 8) + 1];
        memset(ev_bits, 0, sizeof(ev_bits));
        memset(sw_bits, 0, sizeof(sw_bits));
        if (ioctl(fd, EVIOCGBIT(0, sizeof(ev_bits)), ev_bits) >= 0 &&
            (ev_bits[EV_SW / 8] & (1 << (EV_SW % 8))) &&
            ioctl(fd, EVIOCGBIT(EV_SW, sizeof(sw_bits)), sw_bits) >= 0 &&
            (sw_bits[SW_LID / 8] & (1 << (SW_LID % 8)))) {
            char name[128] = {0};
            (void)ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name);
            klog("a51-lid-kbd-watch: opened lid switch %s (%s)\n", path, name);
            closedir(d);
            return fd;
        }
        close(fd);
    }
    closedir(d);
    return -1;
}

static void send_android_keyevent(const char *keycode) {
    pid_t pid = fork();
    if (pid == 0) {
        /* Double-fork so the poll loop never blocks waiting for Android cmd. */
        pid_t pid2 = fork();
        if (pid2 == 0) {
            char *const argv[] = {
                "/bin/busybox", "nsenter", "-t", "1", "-m", "-r", "--",
                "/system/bin/cmd", "input", "keyevent", (char *)keycode, NULL
            };
            char *const envp[] = {
                "PATH=/system/bin:/system/xbin",
                "ANDROID_ROOT=/system",
                "ANDROID_DATA=/data",
                NULL
            };
            execve("/bin/busybox", argv, envp);
            _exit(127);
        }
        _exit(0);
    } else if (pid > 0) {
        int status = 0;
        (void)waitpid(pid, &status, 0);
    }
}

static void handle_lid_change(int closed) {
    int screen_on = is_screen_on();
    klog("a51-lid-kbd-watch: SW_LID=%d (screen_on=%d) -> cmd input keyevent %s\n",
         closed, screen_on, closed ? "SLEEP(223)" : "WAKEUP(224)");
    send_android_keyevent(closed ? "223" : "224");
}

int main(void) {
    int lid_fd = -1;
    for (int i = 0; i < 60 && lid_fd < 0; i++) {
        lid_fd = open_lid_evdev();
        if (lid_fd < 0) sleep(1);
    }

    int lid_closed = 0;
    if (lid_fd >= 0) {
        unsigned char sw_bits[(SW_MAX / 8) + 1];
        memset(sw_bits, 0, sizeof(sw_bits));
        if (ioctl(lid_fd, EVIOCGSW(sizeof(sw_bits)), sw_bits) >= 0) {
            lid_closed = (sw_bits[SW_LID / 8] >> (SW_LID % 8)) & 1;
            klog("a51-lid-kbd-watch: initial SW_LID=%d\n", lid_closed);
        }
    } else {
        klog("a51-lid-kbd-watch: SW_LID evdev not found; running keyboard backlight watcher only\n");
    }

    int last_want_kbd = -1;
    for (;;) {
        if (lid_fd >= 0) {
            struct pollfd pfd;
            pfd.fd = lid_fd;
            pfd.events = POLLIN;
            pfd.revents = 0;
            int prc = poll(&pfd, 1, 500);
            if (prc > 0 && (pfd.revents & POLLIN)) {
                struct input_event ev;
                ssize_t n = read(lid_fd, &ev, sizeof(ev));
                if (n == (ssize_t)sizeof(ev) && ev.type == EV_SW && ev.code == SW_LID) {
                    int closed = ev.value ? 1 : 0;
                    if (closed != lid_closed) {
                        lid_closed = closed;
                        handle_lid_change(lid_closed);
                    }
                }
            }
            /* Also re-check EVIOCGSW in case an event was coalesced. */
            unsigned char sw_bits[(SW_MAX / 8) + 1];
            memset(sw_bits, 0, sizeof(sw_bits));
            if (ioctl(lid_fd, EVIOCGSW(sizeof(sw_bits)), sw_bits) >= 0) {
                int closed = (sw_bits[SW_LID / 8] >> (SW_LID % 8)) & 1;
                if (closed != lid_closed) {
                    lid_closed = closed;
                    handle_lid_change(lid_closed);
                }
            }
        } else {
            usleep(500000);
        }

        int screen_on = is_screen_on();
        int want_kbd = (screen_on && !lid_closed) ? 1 : 0;
        if (want_kbd != last_want_kbd) {
            last_want_kbd = want_kbd;
            set_kbd_active(want_kbd);
        } else if (!want_kbd) {
            /* Keep keyboard suspended if hot-plugged while screen is off. */
            set_kbd_active(0);
        }
    }

    if (lid_fd >= 0) close(lid_fd);
    return 0;
}
