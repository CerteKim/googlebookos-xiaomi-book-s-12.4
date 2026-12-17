/*
 * Xiaomi Book S 12.4 (a51) Zero-Polling Power, Lid & USB OTG Daemon.
 *
 * Purely event-driven via poll(..., -1) — 0 periodic wakeups while idle:
 *   1. gpio-keys evdev (POLLIN):
 *      - SW_LID=1 -> /system/bin/cmd input keyevent SLEEP (223)
 *      - SW_LID=0 -> /system/bin/cmd input keyevent WAKEUP (224)
 *   2. /sys/class/backlight/backlight/actual_brightness (POLLPRI):
 *      - Screen off or lid closed -> suspend USB 2717:5032 cover keyboard
 *        (power/wakeup=disabled, power/control=auto, authorized=0) so keyboard
 *        backlight turns off immediately under suspend.screen_only=Y.
 *      - Screen on and lid open -> restore authorized=1, power/control=on.
 *   3. NETLINK_KOBJECT_UEVENT (POLLIN):
 *      - Backlight uevents (backup for screen-on/off transitions).
 *      - Type-C / power_supply / udc uevents -> bridge pmic_glink_ucsi port0
 *        data_role to a600000.usb-role-switch + Android g1 configfs ADB
 *        (disabled when booted with gbos.storage=usb).
 */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <linux/netlink.h>
#include <poll.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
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

static int path_exists(const char *path) {
    struct stat st;
    return stat(path, &st) == 0;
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

static char g_kbd_port_disable[360] = "";

static int resolve_kbd_port_disable(char *out, size_t out_sz) {
    char usb_dir[320];
    if (find_kbd_usb_dir(usb_dir, sizeof(usb_dir)) == 0) {
        const char *base = strrchr(usb_dir, '/');
        int bus = 0, port = 0;
        if (base && sscanf(base + 1, "%d-%d", &bus, &port) == 2 && bus > 0 && port > 0) {
            char cand[360];
            snprintf(cand, sizeof(cand),
                     "/sys/bus/usb/devices/usb%d/%d-0:1.0/usb%d-port%d/disable",
                     bus, bus, bus, port);
            if (path_exists(cand)) {
                snprintf(g_kbd_port_disable, sizeof(g_kbd_port_disable), "%s", cand);
            }
        }
    }
    if (g_kbd_port_disable[0] == '\0' &&
        path_exists("/sys/bus/usb/devices/usb1/1-0:1.0/usb1-port2/disable")) {
        snprintf(g_kbd_port_disable, sizeof(g_kbd_port_disable),
                 "/sys/bus/usb/devices/usb1/1-0:1.0/usb1-port2/disable");
    }
    if (g_kbd_port_disable[0] == '\0') return -1;
    snprintf(out, out_sz, "%s", g_kbd_port_disable);
    return 0;
}

static void set_kbd_active(int active) {
    char port_disable[360];
    if (resolve_kbd_port_disable(port_disable, sizeof(port_disable)) != 0) return;

    /* Hardware-disable the USB root-hub port (equivalent to replugging the cover):
     * SINO WEALTH 2717:5032 firmware gets stuck flooding -EOVERFLOW (-75) after
     * USB runtime suspend without a port reset, while USB_QUIRK_RESET_RESUME
     * inhibits runtime autosuspend whenever usbhid holds needs_remote_wakeup=1. */
    char cur[16] = "";
    int want = active ? 0 : 1;
    if (read_sysfs_str(port_disable, cur, sizeof(cur)) == 0 && atoi(cur) == want) return;

    int rc = write_sysfs_str(port_disable, want ? "1\n" : "0\n");
    klog("a51-lid-kbd-watch: keyboard port %s -> %s (disable=%d, rc=%d)\n",
         port_disable, active ? "wake" : "sleep", want, rc);
}

static void run_android_async(char *const argv[]) {
    pid_t pid = fork();
    if (pid == 0) {
        pid_t pid2 = fork();
        if (pid2 == 0) {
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

static int run_android_capture(char *const argv[], char *out, size_t out_sz) {
    int pfd[2];
    if (pipe(pfd) < 0) return -1;
    pid_t pid = fork();
    if (pid == 0) {
        close(pfd[0]);
        dup2(pfd[1], STDOUT_FILENO);
        close(pfd[1]);
        int devnull = open("/dev/null", O_WRONLY);
        if (devnull >= 0) {
            dup2(devnull, STDERR_FILENO);
            close(devnull);
        }
        char *const envp[] = {
            "PATH=/system/bin:/system/xbin",
            "ANDROID_ROOT=/system",
            "ANDROID_DATA=/data",
            NULL
        };
        execve("/bin/busybox", argv, envp);
        _exit(127);
    }
    close(pfd[1]);
    ssize_t total = 0;
    if (pid > 0) {
        while (total < (ssize_t)out_sz - 1) {
            ssize_t n = read(pfd[0], out + total, out_sz - 1 - (size_t)total);
            if (n <= 0) break;
            total += n;
        }
        int status = 0;
        (void)waitpid(pid, &status, 0);
    }
    close(pfd[0]);
    out[total] = '\0';
    while (total > 0 && (out[total - 1] == '\n' || out[total - 1] == '\r' || out[total - 1] == ' ')) {
        out[--total] = '\0';
    }
    return 0;
}

static void handle_lid_change(int closed) {
    /* AOSP PhoneWindowManager natively handles SW_LID sleep/wake via
     * /vendor/overlay/a51-lid-overlay.apk (config_lidControlsSleep=true). */
    int screen_on = is_screen_on();
    klog("a51-lid-kbd-watch: SW_LID=%d (screen_on=%d, native AOSP lid policy)\n",
         closed, screen_on);
}

static int g_usb_otg_enabled = 1;
static int g_last_usb_bound = 0; /* 1 when adb bound on a600000.usb */
static int g_last_want_dev = -1; /* edge-trigger role switch; never spam on battery uevents */

static void sync_usb_gadget(void) {
    if (!g_usb_otg_enabled) return;

    const char *role_node = "/sys/class/usb_role/a600000.usb-role-switch/role";
    const char *g1_udc = "/proc/1/root/config/usb_gadget/g1/UDC";

    int partner = path_exists("/sys/class/typec/port0/port0-partner");
    char vbus[16] = "0", drole[64] = "", cur_role[32] = "";
    (void)read_sysfs_str("/sys/class/power_supply/qcom-battmgr-usb/online", vbus, sizeof(vbus));
    (void)read_sysfs_str("/sys/class/typec/port0/data_role", drole, sizeof(drole));
    int has_role = (read_sysfs_str(role_node, cur_role, sizeof(cur_role)) == 0);

    int want_dev = ((partner || vbus[0] == '1') && strstr(drole, "[device]") != NULL) ? 1 : 0;
    int role_changed = (want_dev != g_last_want_dev);
    g_last_want_dev = want_dev;

    if (want_dev) {
        if (role_changed && has_role && strcmp(cur_role, "device") != 0) {
            int rc = write_sysfs_str(role_node, "device\n");
            klog("a51-lid-kbd-watch: usb partner=%d vbus=%s drole=%s cur=%s -> role=device (rc=%d)\n",
                 partner, vbus, drole, cur_role, rc);
            if (rc == 0) {
                for (int i = 0; i < 20 && !path_exists("/sys/class/udc/a600000.usb"); i++) {
                    usleep(100000);
                }
            }
        }
        if (path_exists("/sys/class/udc/a600000.usb") &&
            path_exists("/proc/1/root/config/usb_gadget/g1")) {
            char cur_udc[64] = "";
            (void)read_sysfs_str(g1_udc, cur_udc, sizeof(cur_udc));
            char adb_en[16] = "0";
            char *const get_adb[] = {
                "/bin/busybox", "nsenter", "-t", "1", "-m", "-r", "--",
                "/system/bin/settings", "get", "global", "adb_enabled", NULL
            };
            (void)run_android_capture(get_adb, adb_en, sizeof(adb_en));
            if (adb_en[0] == '1') {
                if (strcmp(cur_udc, "a600000.usb") != 0 || !g_last_usb_bound) {
                    klog("a51-lid-kbd-watch: binding g1 UDC=a600000.usb cfg=adb\n");
                    char *const bind_cmd[] = {
                        "/bin/busybox", "sh", "-c",
                        "/bin/busybox nsenter -t 1 -m -r -- /system/bin/setprop sys.usb.configfs 1; "
                        "/bin/busybox nsenter -t 1 -m -r -- /system/bin/setprop sys.usb.controller a600000.usb; "
                        "/bin/busybox nsenter -t 1 -m -r -- /system/bin/setprop sys.usb.config none; "
                        "sleep 1; "
                        "/bin/busybox nsenter -t 1 -m -r -- /system/bin/setprop sys.usb.config adb",
                        NULL
                    };
                    run_android_async(bind_cmd);
                    g_last_usb_bound = 1;
                }
            } else if (g_last_usb_bound || strcmp(cur_udc, "a600000.usb") == 0) {
                klog("a51-lid-kbd-watch: adb_enabled=0 -> unbinding g1 UDC\n");
                char *const unbind_cmd[] = {
                    "/bin/busybox", "nsenter", "-t", "1", "-m", "-r", "--",
                    "/system/bin/setprop", "sys.usb.config", "none", NULL
                };
                run_android_async(unbind_cmd);
                g_last_usb_bound = 0;
            }
        }
    } else if (role_changed || g_last_usb_bound) {
        if (g_last_usb_bound) {
            char *const unbind_cmd[] = {
                "/bin/busybox", "nsenter", "-t", "1", "-m", "-r", "--",
                "/system/bin/setprop", "sys.usb.config", "none", NULL
            };
            run_android_async(unbind_cmd);
        }
        if (has_role && strcmp(cur_role, "device") == 0) {
            int rc = write_sysfs_str(role_node, "host\n");
            klog("a51-lid-kbd-watch: usb partner=%d vbus=%s drole=%s -> role=host (rc=%d)\n",
                 partner, vbus, drole, rc);
        }
        g_last_usb_bound = 0;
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

static int open_uevent_socket(void) {
    int fd = socket(AF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC, NETLINK_KOBJECT_UEVENT);
    if (fd < 0) return -1;
    struct sockaddr_nl sa;
    memset(&sa, 0, sizeof(sa));
    sa.nl_family = AF_NETLINK;
    sa.nl_pid = (unsigned int)getpid();
    sa.nl_groups = 1;
    if (bind(fd, (struct sockaddr *)&sa, sizeof(sa)) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

static int find_stylus_inhibit_path(char *out, size_t out_sz) {
    DIR *d = opendir("/sys/class/input");
    if (!d) return -1;
    struct dirent *de;
    while ((de = readdir(d)) != NULL) {
        if (strncmp(de->d_name, "input", 5) != 0) continue;
        char name_path[320], name[128] = "";
        snprintf(name_path, sizeof(name_path), "/sys/class/input/%s/name", de->d_name);
        if (read_sysfs_str(name_path, name, sizeof(name)) == 0 &&
            strcmp(name, "hid-over-i2c 4858:121A Stylus") == 0) {
            snprintf(out, out_sz, "/sys/class/input/%s/inhibited", de->d_name);
            closedir(d);
            return path_exists(out) ? 0 : -1;
        }
    }
    closedir(d);
    return -1;
}

static void sync_stylus_dock_gate(void) {
    /* While the Xiaomi Smart Pen is docked on RA9530 (1-003b), it sits inside
     * the HIMX1234 digitizer's sensing zone and emits ghost BTN_TOOL_PEN hover
     * events (which warp the cursor awake and wake Android during sleep).
     * Inhibit the Stylus input node natively via sysfs while pen_present == 1. */
    char present[16] = "";
    if (read_sysfs_str("/sys/bus/i2c/devices/1-003b/pen_present", present, sizeof(present)) != 0)
        return;
    int want = (present[0] == '1') ? 1 : (present[0] == '0') ? 0 : -1;
    if (want < 0) return;

    char inh_path[340], cur[16] = "";
    if (find_stylus_inhibit_path(inh_path, sizeof(inh_path)) != 0) return;
    if (read_sysfs_str(inh_path, cur, sizeof(cur)) == 0 && atoi(cur) == want) return;

    int rc = write_sysfs_str(inh_path, want ? "1\n" : "0\n");
    klog("a51-lid-kbd-watch: stylus pen_present=%d -> %s=%d (rc=%d)\n",
         want, inh_path, want, rc);
}

static int open_pen_present_notify(void) {
    int fd = open("/sys/bus/i2c/devices/1-003b/pen_present", O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        char dummy[32];
        (void)read(fd, dummy, sizeof(dummy));
    }
    return fd;
}

static int open_backlight_notify(void) {
    int fd = open("/sys/class/backlight/backlight/actual_brightness", O_RDONLY | O_CLOEXEC);
    if (fd >= 0) {
        char dummy[32];
        (void)read(fd, dummy, sizeof(dummy));
    }
    return fd;
}

static int open_settings_inotify(void) {
    int fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
    if (fd < 0) return -1;
    if (inotify_add_watch(fd, "/proc/1/root/data/system/users/0",
                          IN_MOVED_TO | IN_CLOSE_WRITE) < 0) {
        close(fd);
        return -1;
    }
    return fd;
}

int main(void) {
    char cmdline[1024] = "";
    if (read_sysfs_str("/proc/cmdline", cmdline, sizeof(cmdline)) == 0 &&
        strstr(cmdline, "gbos.storage=usb") != NULL) {
        g_usb_otg_enabled = 0;
    }

    int lid_fd = -1;
    for (int i = 0; i < 60 && lid_fd < 0; i++) {
        lid_fd = open_lid_evdev();
        if (lid_fd < 0) sleep(1);
    }

    int bl_fd = open_backlight_notify();
    int pen_fd = open_pen_present_notify();
    int nl_fd = open_uevent_socket();
    int in_fd = g_usb_otg_enabled ? open_settings_inotify() : -1;
    klog("a51-lid-kbd-watch: event-driven mode (lid_fd=%d bl_fd=%d pen_fd=%d nl_fd=%d in_fd=%d usb_otg=%d)\n",
         lid_fd, bl_fd, pen_fd, nl_fd, in_fd, g_usb_otg_enabled);

    int lid_closed = 0;
    if (lid_fd >= 0) {
        unsigned char sw_bits[(SW_MAX / 8) + 1];
        memset(sw_bits, 0, sizeof(sw_bits));
        if (ioctl(lid_fd, EVIOCGSW(sizeof(sw_bits)), sw_bits) >= 0) {
            lid_closed = (sw_bits[SW_LID / 8] >> (SW_LID % 8)) & 1;
            klog("a51-lid-kbd-watch: initial SW_LID=%d\n", lid_closed);
        }
    }

    int last_want_kbd = -1;
    {
        int want_kbd = (is_screen_on() && !lid_closed) ? 1 : 0;
        last_want_kbd = want_kbd;
        set_kbd_active(want_kbd);
        sync_usb_gadget();
        sync_stylus_dock_gate();
    }

    for (;;) {
        struct pollfd pfds[5];
        int nfds = 0;
        int idx_lid = -1, idx_bl = -1, idx_pen = -1, idx_nl = -1, idx_in = -1;

        if (lid_fd >= 0) {
            idx_lid = nfds;
            pfds[nfds].fd = lid_fd;
            pfds[nfds].events = POLLIN;
            pfds[nfds].revents = 0;
            nfds++;
        }
        if (bl_fd >= 0) {
            idx_bl = nfds;
            pfds[nfds].fd = bl_fd;
            pfds[nfds].events = POLLPRI | POLLERR;
            pfds[nfds].revents = 0;
            nfds++;
        }
        if (pen_fd >= 0) {
            idx_pen = nfds;
            pfds[nfds].fd = pen_fd;
            pfds[nfds].events = POLLPRI | POLLERR;
            pfds[nfds].revents = 0;
            nfds++;
        }
        if (nl_fd >= 0) {
            idx_nl = nfds;
            pfds[nfds].fd = nl_fd;
            pfds[nfds].events = POLLIN;
            pfds[nfds].revents = 0;
            nfds++;
        }
        if (in_fd >= 0) {
            idx_in = nfds;
            pfds[nfds].fd = in_fd;
            pfds[nfds].events = POLLIN;
            pfds[nfds].revents = 0;
            nfds++;
        }
        if (nfds == 0) {
            pause();
            continue;
        }

        /* Infinite timeout (-1): zero periodic CPU wakeups! */
        int prc = poll(pfds, (nfds_t)nfds, -1);
        if (prc < 0) {
            if (errno == EINTR) continue;
            break;
        }

        int check_kbd = 0;
        int check_usb = 0;
        int check_pen = 0;

        if (idx_lid >= 0 && (pfds[idx_lid].revents & POLLIN)) {
            struct input_event ev;
            ssize_t n = read(lid_fd, &ev, sizeof(ev));
            if (n == (ssize_t)sizeof(ev) && ev.type == EV_SW && ev.code == SW_LID) {
                int closed = ev.value ? 1 : 0;
                if (closed != lid_closed) {
                    lid_closed = closed;
                    handle_lid_change(lid_closed);
                    check_kbd = 1;
                }
            }
        }

        if (idx_bl >= 0 && (pfds[idx_bl].revents & (POLLPRI | POLLERR))) {
            char dummy[32];
            (void)lseek(bl_fd, 0, SEEK_SET);
            (void)read(bl_fd, dummy, sizeof(dummy));
            check_kbd = 1;
        }

        if (idx_pen >= 0 && (pfds[idx_pen].revents & (POLLPRI | POLLERR))) {
            char dummy[32];
            (void)lseek(pen_fd, 0, SEEK_SET);
            (void)read(pen_fd, dummy, sizeof(dummy));
            check_pen = 1;
        }

        if (idx_nl >= 0 && (pfds[idx_nl].revents & POLLIN)) {
            char buf[2048];
            ssize_t n = recv(nl_fd, buf, sizeof(buf) - 1, MSG_DONTWAIT);
            if (n > 0) {
                buf[n] = '\0';
                /* Netlink uevent messages are NUL-separated key=value strings. */
                for (ssize_t i = 0; i < n; i++) {
                    if (buf[i] == '\0') buf[i] = '\n';
                }
                if (strstr(buf, "SUBSYSTEM=backlight") != NULL) {
                    check_kbd = 1;
                }
                if (strstr(buf, "SUBSYSTEM=input") != NULL) {
                    check_pen = 1;
                }
                if (strstr(buf, "SUBSYSTEM=typec") != NULL ||
                    strstr(buf, "SUBSYSTEM=udc") != NULL ||
                    (strstr(buf, "SUBSYSTEM=power_supply") != NULL &&
                     strstr(buf, "qcom-battmgr-usb") != NULL)) {
                    check_usb = 1;
                }
            }
        }

        if (idx_in >= 0 && (pfds[idx_in].revents & POLLIN)) {
            char ibuf[1024];
            ssize_t n = read(in_fd, ibuf, sizeof(ibuf));
            for (ssize_t off = 0; off + (ssize_t)sizeof(struct inotify_event) <= n; ) {
                struct inotify_event *ie = (struct inotify_event *)(ibuf + off);
                if (ie->len > 0 && strstr(ie->name, "settings_global") != NULL) {
                    check_usb = 1;
                }
                off += (ssize_t)sizeof(struct inotify_event) + (ssize_t)ie->len;
            }
        }

        if (check_kbd) {
            int want_kbd = (is_screen_on() && !lid_closed) ? 1 : 0;
            if (want_kbd != last_want_kbd) {
                last_want_kbd = want_kbd;
                set_kbd_active(want_kbd);
            }
        }
        if (check_usb) {
            sync_usb_gadget();
        }
        if (check_pen) {
            sync_stylus_dock_gate();
        }
    }

    if (in_fd >= 0) close(in_fd);
    if (nl_fd >= 0) close(nl_fd);
    if (pen_fd >= 0) close(pen_fd);
    if (bl_fd >= 0) close(bl_fd);
    if (lid_fd >= 0) close(lid_fd);
    return 0;
}
