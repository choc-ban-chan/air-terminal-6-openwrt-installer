/* SPDX-License-Identifier: GPL-2.0-only */
#include "air6.h"
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libfdt.h>
#include <linux/watchdog.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>

#define WDP "/sys/module/air6_watchdog/parameters/"
#define RETIRE "/sys/module/air6_b01_retire/parameters/"
#define RUN(...) command((const char *const[]){__VA_ARGS__, NULL})

static struct air6_storage disks;
static char root_uuid[37];
static char ram[] = "/tmp/air6-boot.XXXXXX";
static char modules[5][32];
static size_t module_count;
static int handoff_attempted, misc_fd = -1;
static int ram_mounted, ethernet_started, load_attempted;
static _Alignas(8) unsigned char board[FDT_LIMIT + 65536];

static int text(const char *path, char *value, size_t capacity)
{
	ssize_t n = read_file(path, value, capacity - 1);
	if (n < 0) return -1;
	value[n] = 0;
	if (n && value[n - 1] == '\n') value[n - 1] = 0;
	return 0;
}

static int equals(const char *path, const char *expected)
{
	char value[8192];
	return text(path, value, sizeof(value)) || strcmp(value, expected) ? -1 : 0;
}

static const char *path(const char *name)
{
	static char value[256];
	if (snprintf(value, sizeof(value), "%s/%s", ram, name) >= (int)sizeof(value))
		abort();
	return value;
}

static int boot_context(void)
{
	char value[8192], *save, *token;
	int roots = 0, slots = 0, inits = 0;
	if (geteuid() || equals("/proc/1/comm", "procd") ||
	    equals("/proc/sys/kernel/osrelease", "5.4.238") ||
	    equals("/etc/knos-config/INPUT_VERSION", "1.01.46") ||
	    text("/proc/cmdline", value, sizeof(value))) return -1;
	for (token = strtok_r(value, " \t\n", &save); token; token = strtok_r(NULL, " \t\n", &save)) {
		if (!strncmp(token, "root=", 5)) {
			if (strcmp(token, "root=/dev/mmcblk0p39")) return -1;
			roots++;
		}
		if (!strncmp(token, "bootslot=", 9)) {
			if (strcmp(token, "bootslot=b")) return -1;
			slots++;
		}
		if (!strncmp(token, "init=", 5)) {
			if (strcmp(token, "init=/etc/preinit")) return -1;
			inits++;
		}
		if (!strcmp(token, "--") || !strcmp(token, "air6_bypass=1") ||
		    !strncmp(token, "rdinit=", 7) || !strncmp(token, "initcall_blacklist=", 19) ||
		    !strncmp(token, "initcall-blacklist=", 19)) return -1;
	}
	if (roots != 1 || slots != 1 || inits != 1) return -1;
	if (!text("/sys/bootinfo/powerup_reason", value, sizeof(value)) &&
	    (!strcmp(value, "kpanic") || !strcmp(value, "2sec_reboot_abnormal"))) return -1;
	return 0;
}

static int partition(unsigned int number, const char *label, const char *start, const char *size)
{
	char name[160], value[4096], expected[96];
	struct stat s;
	snprintf(name, sizeof(name), "/dev/mmcblk0p%u", number);
	if (stat(name, &s) || !S_ISBLK(s.st_mode)) return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/dev", number);
	snprintf(expected, sizeof(expected), "%u:%u", major(s.st_rdev), minor(s.st_rdev));
	if (equals(name, expected)) return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/start", number);
	if (equals(name, start)) return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/size", number);
	if (equals(name, size)) return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/uevent", number);
	if (text(name, value + 1, sizeof(value) - 2)) return -1;
	value[0] = '\n'; strcat(value, "\n");
	snprintf(expected, sizeof(expected), "\nPARTNAME=%s\n", label);
	return strstr(value, expected) ? 0 : -1;
}

static int boot_control(void)
{
	unsigned char control[20], expected[20] = {0,0,0,0,'B','C','A','B',1,2,0,0,14,0,1,0,0,15,0,1};
	struct stat st;
	char dev[64], actual[64];
	if (misc_fd < 0 || fstat(misc_fd, &st) || !S_ISBLK(st.st_mode) ||
	    text("/sys/class/block/mmcblk0p1/dev", dev, sizeof(dev))) return -1;
	snprintf(actual, sizeof(actual), "%u:%u", major(st.st_rdev), minor(st.st_rdev));
	if (strcmp(dev, actual) || pread(misc_fd, control, sizeof(control), 2048) != sizeof(control)) return -1;
	expected[18] = control[18];
	if (memcmp(control, expected, sizeof(control))) { error("unsupported Stock B boot control"); return -1; }
	if (control[18] > 1) {
		error("Stock B retry count indicates an unfinished boot; continuing stock startup"); return -1;
	}
	return 0;
}

static int storage(void)
{
	char mounts[32768], root[64], occupied[2][64], *save, *line;
	int rom = 0, overlay = 0;
	if (partition(1, "misc", "64", "1024") ||
	    partition(39, "rootfs_b", "1187904", "262144") ||
	    air6_layout(&disks) || air6_root_uuid(&disks.root, root_uuid) ||
	    air6_unused(&disks.kernel) || air6_unused(&disks.root) ||
	    equals("/sys/class/block/mmcblk0/size", "7667712") ||
	    equals("/sys/class/block/mmcblk0/queue/logical_block_size", "512") ||
	    text("/sys/class/block/mmcblk0p39/dev", root, sizeof(root)) ||
	    text("/proc/self/mountinfo", mounts, sizeof(mounts))) return -1;
	snprintf(occupied[0], sizeof(occupied[0]), "%u:%u", major(disks.kernel.dev), minor(disks.kernel.dev));
	snprintf(occupied[1], sizeof(occupied[1]), "%u:%u", major(disks.root.dev), minor(disks.root.dev));
	int rootfd = air6_open(&disks.root);
	if (rootfd < 0) return -1;
	int invalid = air6_root_valid(rootfd, disks.root.sectors);
	close(rootfd);
	if (invalid) return -1;
	for (line = strtok_r(mounts, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		char dev[64], target[256], options[256];
		if (sscanf(line, "%*u %*u %63s %*s %255s %255s", dev, target, options) != 3) return -1;
		if (!strcmp(dev, root) && !strcmp(target, "/rom") && strstr(line, " - squashfs ") &&
		    (!strcmp(options, "ro") || !strncmp(options, "ro,", 3))) rom++;
		char *upper = strstr(line, "upperdir=/overlay/upper");
		if (!strcmp(target, "/") && strstr(line, " - overlay ") && upper &&
		    (!upper[sizeof("upperdir=/overlay/upper") - 1] ||
		     upper[sizeof("upperdir=/overlay/upper") - 1] == ',')) overlay++;
		if (!strcmp(target, "/data")) return -1;
		for (unsigned int i = 0; i < 2; i++) if (!strcmp(dev, occupied[i])) return -1;
	}
	misc_fd = open("/dev/mmcblk0p1", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	return rom == 1 && overlay == 1 && !boot_control() ? 0 : -1;
}

static int stage(void)
{
	int fd = air6_open(&disks.kernel);
	struct air6_fit fit;
	if (fd < 0) return -1;
	int invalid = air6_fit_read(fd, disks.kernel.sectors * 512, &fit);
	close(fd);
	if (invalid) return -1;
	invalid = air6_fit_extract(&fit, ram);
	air6_fit_free(&fit);
	if (invalid) return -1;
	char input[256], output_path[256];
	snprintf(input, sizeof(input), "%s/board.dtb", ram);
	snprintf(output_path, sizeof(output_path), "%s/prepared.dtb", ram);
	return RUN(TOOLS "/prepare-air6-board", input, output_path);
}

static int available(const void *fdt, const char *name)
{
	int node = fdt_path_offset(fdt, name), len;
	if (node < 0) return 0;
	const char *status = fdt_getprop(fdt, node, "status", &len);
	return !status ? len == -FDT_ERR_NOTFOUND :
		(len == 5 && !memcmp(status, "okay", 5)) || (len == 3 && !memcmp(status, "ok", 3));
}

static int stock_property(const char *name, void *value, size_t capacity)
{
	char from[256];
	int found = 0, size = -1;
	for (unsigned int i = 0; i < 2; i++) {
		snprintf(from, sizeof(from), "/sys/firmware/devicetree/base/chosen%s/%s", i ? "@0" : "", name);
		struct stat s;
		if (lstat(from, &s)) { if (errno == ENOENT) continue; return -1; }
		if (!S_ISREG(s.st_mode) || found++) return -1;
		size = (int)read_file(from, value, capacity);
	}
	return size;
}

static int firmware(void)
{
	ssize_t size = read_file(path("prepared.dtb"), board, FDT_LIMIT);
	if (size < 0 || fdt_check_full(board, (size_t)size) || fdt_totalsize(board) != size ||
	    fdt_node_check_compatible(board, 0, "softbank,air-terminal-6") ||
	    fdt_open_into(board, board, sizeof(board))) return -1;
	int chosen = fdt_path_offset(board, "/chosen"), len;
	if (chosen < 0 || fdt_path_offset(board, "/chosen@0") >= 0 ||
	    fdt_getprop(board, chosen, "atag,devinfo", &len) || len != -FDT_ERR_NOTFOUND ||
	    fdt_getprop(board, chosen, "atag,chipid", &len) || len != -FDT_ERR_NOTFOUND) return -1;
	const char *provider = "/firmware/usb-calibration", *host = "/soc/usb@11201000";
	int usb = available(board, "/soc") && available(board, host);
	int calibration = available(board, "/firmware") && available(board, provider);
	if (usb && !calibration &&
	    (!available(board, "/soc/efuse@11d50b94") ||
	     fdt_node_check_compatible(board, fdt_path_offset(board, "/soc/efuse@11d50b94"),
				       "mediatek,efuse"))) return -1;
	if (calibration) {
		int node = fdt_path_offset(board, host);
		const char *role = fdt_getprop(board, node, "dr_mode", &len);
		if (!usb || fdt_node_check_compatible(board, node, "mediatek,mt6990-mtu3") ||
		    fdt_node_check_compatible(board, fdt_path_offset(board, provider), "mediatek,mt6990-usb-calibration") ||
		    !role || len != 5 || memcmp(role, "host", 5)) return -1;
		unsigned char devinfo[4096];
		int n = stock_property("atag,devinfo", devinfo, sizeof(devinfo));
		if (n < 4) return -1;
		uint32_t words = (uint32_t)devinfo[0] | (uint32_t)devinfo[1] << 8 |
			(uint32_t)devinfo[2] << 16 | (uint32_t)devinfo[3] << 24;
		if (words < 164 || words > (unsigned int)(n - 4) / 4 ||
		    fdt_setprop(board, chosen, "atag,devinfo", devinfo, n)) return -1;
	}
	unsigned char raw[64], revision[20] = {0};
	int n = stock_property("atag,chipid", raw, sizeof(raw));
	if (n < 20 || n % 4 || raw[16] > 1 || raw[17] || raw[18] || raw[19]) return -1;
	revision[16] = raw[16];
	if (fdt_setprop(board, chosen, "atag,chipid", revision, sizeof(revision))) return -1;
	fputs("AIR6_S00 stock_firmware_properties_prepared\n", stderr);
	return 0;
}

static int load_module(const char *name)
{
	char check[128], file[256];
	struct stat s;
	snprintf(check, sizeof(check), "/sys/module/%s", name);
	if (!lstat(check, &s) || errno != ENOENT || module_count == 5) return -1;
	snprintf(file, sizeof(file), TOOLS "/%s.ko", name);
	/* A failed insmod may have initialized hardware: require recovery. */
	strcpy(modules[module_count++], name);
	return RUN("insmod", file);
}

static int unload_module(const char *name)
{
	for (size_t i = 0; i < module_count; i++) if (!strcmp(modules[i], name)) {
		if (RUN("rmmod", name)) return -1;
		memmove(modules[i], modules[i + 1], (module_count - i - 1) * sizeof(modules[0]));
		module_count--;
		return 0;
	}
	return -1;
}

static int kexec(const char *operation)
{
	char preload[512], dtb[256], kernel[256], append[512];
	snprintf(preload, sizeof(preload), TOOLS "/redir.so");
	/* Preserve the caller's dynamic-loader chain. */
	const char *existing = getenv("LD_PRELOAD");
	if (existing && *existing) {
		if (strlen(existing) + strlen(preload) + 2 >= sizeof(preload)) return -1;
		strcat(preload, ":"); strcat(preload, existing);
	}
	pid_t child = fork(); int status;
	if (child < 0) return -1;
	if (!child) {
		if (setenv("LD_PRELOAD", preload, 1)) _exit(127);
		if (!strcmp(operation, "-l")) {
			snprintf(append, sizeof(append), "--append=console=ttyS0,115200 root=PARTUUID=%s rootfstype=squashfs rootwait ro bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3", root_uuid);
			snprintf(dtb, sizeof(dtb), "--dtb=%s/handoff.dtb", ram);
			snprintf(kernel, sizeof(kernel), "%s/Image", ram);
			execl(TOOLS "/kexec", "kexec", "-c", "-l", kernel, dtb, append, (char *)NULL);
		} else execl(TOOLS "/kexec", "kexec", "-c", operation, (char *)NULL);
		_exit(127);
	}
	do { if (waitpid(child, &status, 0) >= 0) break; if (errno != EINTR) return -1; } while (1);
	return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : -1;
}

static int stage_kexec(void)
{
	struct air6_storage current;
	char uuid[37];
	if (air6_layout(&current) || memcmp(&current, &disks, sizeof(disks)) ||
	    air6_root_uuid(&current.root, uuid) || strcmp(uuid, root_uuid) ||
	    air6_unused(&current.kernel) || air6_unused(&current.root)) {
		error("storage changed while preparing handoff"); return -1;
	}
	char first[8192], second[8192], dev[64];
	if (load_module("air6_mdma_footprint") ||
	    text("/sys/module/air6_mdma_footprint/parameters/physical", first, sizeof(first)) ||
	    reserve_fdt(board, sizeof(board), first) ||
	    write_file(path("handoff.dtb"), board, fdt_totalsize(board), 1) ||
	    load_module("kexec_mod_arm64") || load_module("kexec_mod") ||
	    /* The external module creates this attribute during initialization. */
	    equals("/sys/kernel/kexec_loaded", "0") ||
	    text("/sys/class/kexec/kexec/dev", dev, sizeof(dev))) return -1;
	unsigned int maj, min; char extra;
	if (sscanf(dev, "%u:%u%c", &maj, &min, &extra) != 2 || !maj || maj > 4095 || min) return -1;
	char devices[8192], expected[64];
	snprintf(expected, sizeof(expected), "%u kexec\n", maj);
	ssize_t length = read_file("/proc/devices", devices, sizeof(devices) - 1);
	if (length < 0) return -1;
	devices[length] = 0;
	if (!strstr(devices, expected)) return -1;
	/* /dev is private to this mount namespace. */
	if (mount("tmpfs", "/dev", "tmpfs", MS_NOSUID | MS_NOEXEC, "mode=0755") ||
	    mknod("/dev/null", S_IFCHR | 0600, makedev(1, 3)) ||
	    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1)) ||
	    mknod("/dev/zero", S_IFCHR | 0600, makedev(1, 5)) ||
	    mknod("/dev/urandom", S_IFCHR | 0600, makedev(1, 9)) ||
	    mknod("/dev/kexec", S_IFCHR | 0600, makedev(maj, min))) return -1;
	load_attempted = 1;
	if (kexec("-l") || equals("/sys/kernel/kexec_loaded", "1") ||
	    text("/sys/module/air6_mdma_footprint/parameters/physical", second, sizeof(second)) ||
	    strcmp(first, second) || unload_module("air6_mdma_footprint")) return -1;
	return 0;
}

struct watchdog { unsigned int mode, length, seconds, major, minor, attempted; };
static int snapshot(struct watchdog *s)
{
	char value[512], dev[64]; int used = 0;
	if (text(WDP "snapshot", value, sizeof(value)) ||
	    sscanf(value, "A6WD1 mode=%8x length=%8x seconds=%u major=%u minor=%u control_attempted=%u handoff_ready=0%n",
	           &s->mode, &s->length, &s->seconds, &s->major, &s->minor, &s->attempted, &used) != 6 ||
	    !used || value[used] || s->mode == UINT32_MAX || s->length == UINT32_MAX ||
	    !s->major || s->major > 4095 || s->minor || s->attempted > 1) return -1;
	snprintf(dev, sizeof(dev), "%u:%u", s->major, s->minor);
	return equals("/sys/class/watchdog/watchdog0/dev", dev);
}

static int watchdog_rpc(int release)
{
	char response[512];
	const char *args[] = {"/bin/ubus", "-S", "-t", "2", "call", "system", "watchdog",
		release ? "{\"magicclose\":true,\"stop\":true}" : NULL, NULL};
	if (output(args, response, sizeof(response))) return -1;
	/* ubus emits a flat object with string, boolean and integer fields. */
	char *at = response;
	int status = 0, magic = 0;
	while (isspace((unsigned char)*at)) at++;
	if (*at++ != '{') return -1;
	for (;;) {
		while (isspace((unsigned char)*at)) at++;
		if (*at++ != '"') return -1;
		char *key = at;
		while (*at && *at != '"' && *at != '\\' && (unsigned char)*at >= 32) at++;
		if (*at != '"') return -1;
		*at++ = 0;
		while (isspace((unsigned char)*at)) at++;
		if (*at++ != ':') return -1;
		while (isspace((unsigned char)*at)) at++;
		int is_status = !strcmp(key, "status"), is_magic = !strcmp(key, "magicclose");
		if (is_status) {
			if (status++ || *at++ != '"') return -1;
			const char *expected = release ? "offline" : "running";
			size_t length = strlen(expected);
			if (strncmp(at, expected, length) || at[length] != '"') return -1;
			at += length + 1;
		} else if (is_magic) {
			if (magic++) return -1;
			if (!strncmp(at, "true", 4)) at += 4;
			else if (!release && !strncmp(at, "false", 5)) at += 5;
			else return -1;
		} else {
			if (*at == '-') at++;
			if (!isdigit((unsigned char)*at)) return -1;
			if (*at == '0') at++;
			else while (isdigit((unsigned char)*at)) at++;
		}
		while (isspace((unsigned char)*at)) at++;
		if (*at == ',') { at++; continue; }
		if (*at++ != '}') return -1;
		while (isspace((unsigned char)*at)) at++;
		return !*at && status == 1 && magic == 1 ? 0 : -1;
	}
}

static int safe_watchdog(const struct watchdog *s)
{
	return (s->mode & 4) && !s->attempted && (!(s->mode & 1) || s->seconds >= 5);
}

static int watchdog_check(int *active)
{
	struct watchdog s;
	if (load_module("air6_watchdog")) return -1;
	int result = snapshot(&s);
	if (unload_module("air6_watchdog") || result || !safe_watchdog(&s)) return -1;
	*active = !!(s.mode & 1);
	return *active ? watchdog_rpc(0) : 0;
}

static int watchdog_arm(int active)
{
	struct watchdog before, after;
	if (load_module("air6_watchdog") || snapshot(&before) || !safe_watchdog(&before) ||
	    !!(before.mode & 1) != active) return -1;
	if (active && (watchdog_rpc(1) || snapshot(&after) || memcmp(&before, &after, sizeof(before)))) return -1;
	if (mknod(path("watchdog0"), S_IFCHR | 0600, makedev(before.major, before.minor))) return -1;
	int fd = open(path("watchdog0"), O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) return -1;
	struct stat s; struct watchdog_info info;
	int seconds = 31, ignored = 0; char value[32];
	snprintf(value, sizeof(value), "%d", fd);
	if (fstat(fd, &s) || !S_ISCHR(s.st_mode) || s.st_uid || s.st_rdev != makedev(before.major, before.minor) ||
	    ioctl(fd, WDIOC_GETSUPPORT, &info) || memcmp(info.identity, "mtk-wdt\0", 8) ||
	    (info.options & 0x8080) != 0x8080 || write_file(WDP "reset_fd", value, strlen(value), 0) ||
	    ioctl(fd, WDIOC_SETTIMEOUT, &seconds) || ioctl(fd, WDIOC_GETTIMEOUT, &seconds) || seconds != 31 ||
	    snapshot(&after) || after.major != before.major || after.minor != before.minor ||
	    after.attempted != 1 || (after.mode & 0x4d) != 5 || after.seconds != 31 ||
	    ioctl(fd, WDIOC_KEEPALIVE, &ignored)) {
		close(fd); return -1;
	}
	fputs("AIR6_S00 watchdog_acquired timeout=31\n", stderr);
	return fd;
}

static int ethernet(int up)
{
	char flags[64], *end;
	if (RUN("ifconfig", "eth0", up ? "up" : "down") ||
	    text("/sys/class/net/eth0/flags", flags, sizeof(flags))) return -1;
	errno = 0;
	unsigned long value = strtoul(flags, &end, 0);
	return !errno && !*end && !!(value & 1) == up ? 0 : -1;
}

static int unbind_usb(void)
{
	const char *drivers[] = {"xhci-mtk", "mtu3"};
	for (size_t i = 0; i < 2; i++) {
		char dir[128], target[512], unbind[256];
		snprintf(dir, sizeof(dir), "/sys/bus/platform/drivers/%s", drivers[i]);
		DIR *d = opendir(dir);
		if (!d) { if (errno == ENOENT) continue; return -1; }
		struct dirent *entry; int result = 0;
		while ((entry = readdir(d))) {
			struct stat s;
			snprintf(target, sizeof(target), "%s/%s", dir, entry->d_name);
			if (lstat(target, &s)) { result = -1; break; }
			if (!S_ISLNK(s.st_mode) || !strcmp(entry->d_name, "module")) continue;
			snprintf(unbind, sizeof(unbind), "%s/unbind", dir);
			if (write_file(unbind, entry->d_name, strlen(entry->d_name), 0) ||
			    !lstat(target, &s) || errno != ENOENT) { result = -1; break; }
		}
		closedir(d);
		if (result) return -1;
	}
	return 0;
}

static int quiesce(void)
{
	sync();
	if (RUN("mount", "-o", "remount,ro", "/") || RUN("mount", "-o", "remount,ro", "/overlay")) return -1;
	char value[32768], *save, *line; int root = 0, upper = 0;
	if (text("/proc/self/mounts", value, sizeof(value))) return -1;
	for (line = strtok_r(value, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		char at[256], type[64], options[512];
		if (sscanf(line, "%*s %255s %63s %511s", at, type, options) != 3) return -1;
		if (!strcmp(type, "ext4") || !strcmp(type, "overlay")) {
			if (strcmp(options, "ro") && strncmp(options, "ro,", 3)) return -1;
			if (!strcmp(at, "/") && !strcmp(type, "overlay")) root++;
			if (!strcmp(at, "/overlay") && !strcmp(type, "ext4")) upper++;
		}
	}
	return root == 1 && upper == 1 ? 0 : -1;
}

static int transfer(int active)
{
	if (quiesce()) return -1;
	int fd = watchdog_arm(active), ignored = 0;
	char report[8192];
	if (fd < 0) return -1;
	int result = ethernet(0) || unbind_usb() || load_module("air6_b01_retire") ||
		write_file(RETIRE "retire", "1\n", 2, 0) || text(RETIRE "report", report, sizeof(report)) ||
		!strstr(report, "smc_wdt_disable=0\nsmc_rstn_set=0\n") ||
		!strstr(report, "\nRESULT=RETIRED_OK ") || unload_module("air6_b01_retire") ||
		ioctl(fd, WDIOC_KEEPALIVE, &ignored) || kexec("-e");
	close(fd);
	(void)result;
	return -1; /* A successful handoff never returns. */
}

static int cleanup(void)
{
	if (load_attempted && (kexec("-u") || equals("/sys/kernel/kexec_loaded", "0"))) return -1;
	while (module_count) {
		char name[32]; strcpy(name, modules[module_count - 1]);
		if (unload_module(name)) return -1;
	}
	if (ethernet_started && ethernet(0)) return -1;
	if (ram_mounted && umount(ram)) return -1;
	return rmdir(ram);
}

int main(int argc, char **argv)
{
	(void)argv;
	setenv("PATH", "/usr/sbin:/usr/bin:/sbin:/bin", 1);
	if (argc != 1 || boot_context() || storage()) {
		error("Stock B admission refused"); return 1;
	}
	if (unshare(CLONE_NEWNS) || mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL) || !mkdtemp(ram)) return 1;
	if (mount("tmpfs", ram, "tmpfs", MS_NOSUID, "mode=0700")) { rmdir(ram); return 1; }
	ram_mounted = 1;
	struct statfs fs;
	int active, failed = statfs(ram, &fs) || fs.f_type != 0x01021994 ||
		(fs.f_flags & (MS_NOEXEC | MS_NODEV)) || stage() || firmware();
	char flags[64], *end;
	if (!failed) {
		if (text("/sys/class/net/eth0/flags", flags, sizeof(flags))) failed = 1;
		else {
			errno = 0; unsigned long value = strtoul(flags, &end, 0);
			if (errno || *end) failed = 1;
			else if (!(value & 1)) {
				ethernet_started = 1;
				failed = ethernet(1);
				for (unsigned int i = 0; !failed && i < 3; i++) {
					if (!equals("/sys/class/net/eth0/carrier", "1")) break;
					sleep(1);
				}
			}
		}
	}
	if (!failed) failed = stage_kexec() || watchdog_check(&active);
	struct air6_storage current;
	if (!failed && (air6_layout(&current) || memcmp(&current, &disks, sizeof(disks)))) {
		error("storage changed before handoff"); failed = 1;
	}
	if (!failed && !boot_control()) {
		/* After hardware handoff starts, failure requires a reset. */
		handoff_attempted = 1;
		transfer(active);
	}
	if (handoff_attempted || cleanup()) { error("recovery required after handoff attempt"); return 2; }
	error("handoff refused; continuing Stock B");
	return 1;
}
