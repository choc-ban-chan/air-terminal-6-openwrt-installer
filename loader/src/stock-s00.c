/* SPDX-License-Identifier: GPL-2.0-only */
#include "air6.h"
#include "stock-release.h"
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <libfdt.h>
#include <linux/watchdog.h>
#include <linux/magic.h>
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

enum { CONTINUE_STOCK = 1, RESET_REQUIRED = 2 };
enum { BCAB_OFFSET = 2048, B_RETRY = 18, MAX_RETRY = 2 };
enum { CARRIER_WAIT_SECONDS = 3, WATCHDOG_SECONDS = 31 };
#define MDMA_PHYSICAL "/sys/module/air6_mdma_footprint/parameters/physical"
#define WDP "/sys/module/air6_watchdog/parameters/"
#define RETIRE "/sys/module/air6_power_retire/parameters/"
#define RUN(...) command((const char *const[]){__VA_ARGS__, NULL})

static struct air6_storage disks;
static char root_uuid[37];
static char ram[] = "/tmp/air6-boot.XXXXXX";
/* Only modules attempted by this process may be removed on refusal. */
static const char *modules[5];
static size_t module_count;
static int misc_fd = -1;
static _Alignas(8) unsigned char board[FDT_LIMIT + 65536];

static int fail(const char *message)
{
	error(message);
	return -1;
}

static int text(const char *path, char *value, size_t capacity)
{
	ssize_t n = read_file(path, value, capacity - 1);
	if (n < 0)
		return -1;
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
	    text("/proc/sys/kernel/osrelease", value, sizeof(value)) || !stock_release(value) ||
	    text("/proc/cmdline", value, sizeof(value)))
		return -1;
	for (token = strtok_r(value, " \t\n", &save); token; token = strtok_r(NULL, " \t\n", &save)) {
		if (!strncmp(token, "root=", 5)) {
			if (strcmp(token, "root=/dev/mmcblk0p39"))
				return -1;
			roots++;
		}
		if (!strncmp(token, "bootslot=", 9)) {
			if (strcmp(token, "bootslot=b"))
				return -1;
			slots++;
		}
		if (!strncmp(token, "init=", 5)) {
			if (strcmp(token, "init=/etc/preinit"))
				return -1;
			inits++;
		}
		if (!strcmp(token, "--") || !strcmp(token, "air6_bypass=1") ||
		    !strncmp(token, "rdinit=", 7) || !strncmp(token, "initcall_blacklist=", 19) ||
		    !strncmp(token, "initcall-blacklist=", 19))
			return -1;
	}
	if (roots != 1 || slots != 1 || inits != 1)
		return -1;
	if (!text("/sys/bootinfo/powerup_reason", value, sizeof(value)) &&
	    (!strcmp(value, "kpanic") || !strcmp(value, "2sec_reboot_abnormal")))
		return -1;
	return 0;
}

static int partition(unsigned int number, const char *label, const char *start, const char *size)
{
	char name[160], value[4096], expected[96];
	struct stat s;
	snprintf(name, sizeof(name), "/dev/mmcblk0p%u", number);
	if (stat(name, &s) || !S_ISBLK(s.st_mode))
		return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/dev", number);
	snprintf(expected, sizeof(expected), "%u:%u", major(s.st_rdev), minor(s.st_rdev));
	if (equals(name, expected))
		return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/start", number);
	if (equals(name, start))
		return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/size", number);
	if (equals(name, size))
		return -1;
	snprintf(name, sizeof(name), "/sys/class/block/mmcblk0p%u/uevent", number);
	if (text(name, value + 1, sizeof(value) - 2))
		return -1;
	value[0] = '\n'; strcat(value, "\n");
	snprintf(expected, sizeof(expected), "\nPARTNAME=%s\n", label);
	return strstr(value, expected) ? 0 : -1;
}

static int boot_control(void)
{
	/* Match all bytes through B success except the bounded B retry byte. */
	unsigned char expected[] = {
		0, 0, 0, 0, 'B', 'C', 'A', 'B', 1, 2, 0, 0,
		14, 0, 1, 0, 0, 15, 0, 1
	};
	unsigned char control[sizeof(expected)];
	struct stat st;
	char dev[64], actual[64];
	if (misc_fd < 0 || fstat(misc_fd, &st) || !S_ISBLK(st.st_mode) ||
	    text("/sys/class/block/mmcblk0p1/dev", dev, sizeof(dev)))
		return -1;
	snprintf(actual, sizeof(actual), "%u:%u", major(st.st_rdev), minor(st.st_rdev));
	if (strcmp(dev, actual) || pread(misc_fd, control, sizeof(control), BCAB_OFFSET) != sizeof(control))
		return -1;
	expected[B_RETRY] = control[B_RETRY];
	if (memcmp(control, expected, sizeof(control)))
		return fail("unsupported Stock B boot control");
	if (control[B_RETRY] > MAX_RETRY)
		return fail("Stock B retry count indicates an unfinished boot; continuing stock startup");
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
	    text("/proc/self/mountinfo", mounts, sizeof(mounts)))
		return -1;
	snprintf(occupied[0], sizeof(occupied[0]), "%u:%u", major(disks.kernel.dev), minor(disks.kernel.dev));
	snprintf(occupied[1], sizeof(occupied[1]), "%u:%u", major(disks.root.dev), minor(disks.root.dev));
	int rootfd = air6_open(&disks.root);
	if (rootfd < 0)
		return -1;
	int invalid = air6_root_valid(rootfd, disks.root.sectors);
	close(rootfd);
	if (invalid)
		return -1;
	for (line = strtok_r(mounts, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		char dev[64], target[256], options[256];
		if (sscanf(line, "%*u %*u %63s %*s %255s %255s", dev, target, options) != 3)
			return -1;
		if (!strcmp(dev, root) && !strcmp(target, "/rom") && strstr(line, " - squashfs ") &&
		    (!strcmp(options, "ro") || !strncmp(options, "ro,", 3))) rom++;
		char *upper = strstr(line, "upperdir=/overlay/upper");
		if (!strcmp(target, "/") && strstr(line, " - overlay ") && upper &&
		    (!upper[sizeof("upperdir=/overlay/upper") - 1] ||
		     upper[sizeof("upperdir=/overlay/upper") - 1] == ',')) overlay++;
		if (!strcmp(target, "/data"))
			return -1;
		if (!strcmp(dev, occupied[0]) || !strcmp(dev, occupied[1]))
			return -1;
	}
	misc_fd = open("/dev/mmcblk0p1", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	return rom == 1 && overlay == 1 && !boot_control() ? 0 : -1;
}

static int prepare_board(void)
{
	int fd = air6_open(&disks.kernel);
	struct air6_fit fit;
	if (fd < 0)
		return -1;
	int invalid = air6_fit_read(fd, disks.kernel.sectors * 512, &fit);
	close(fd);
	if (invalid)
		return -1;
	invalid = air6_fit_extract(&fit, ram);
	air6_fit_free(&fit);
	if (invalid)
		return -1;
	char input[256], output_path[256];
	snprintf(input, sizeof(input), "%s/board.dtb", ram);
	snprintf(output_path, sizeof(output_path), "%s/prepared.dtb", ram);
	if (RUN(TOOLS "/prepare-air6-board", input, output_path))
		return -1;

	ssize_t size = read_file(output_path, board, sizeof(board));
	if (size < 0 || fdt_check_full(board, (size_t)size) || fdt_totalsize(board) != size ||
	    fdt_node_check_compatible(board, 0, "softbank,air-terminal-6") ||
	    fdt_path_offset(board, "/chosen") < 0 || fdt_path_offset(board, "/chosen@0") >= 0)
		return -1;
	return 0;
}

static int load_module(const char *name)
{
	char check[128], file[256];
	struct stat s;
	snprintf(check, sizeof(check), "/sys/module/%s", name);
	if (!lstat(check, &s) || errno != ENOENT || module_count == sizeof(modules) / sizeof(modules[0])) {
		fprintf(stderr, "Air6: cannot claim %s\n", name);
		return -1;
	}
	snprintf(file, sizeof(file), TOOLS "/%s.ko", name);
	/* Record the attempt first. If removal fails we must reset. */
	modules[module_count++] = name;
	if (RUN("insmod", file)) {
		fprintf(stderr, "Air6: cannot insert %s\n", name);
		return -1;
	}
	return 0;
}

static int unload_module(const char *name)
{
	for (size_t i = 0; i < module_count; i++) {
		if (strcmp(modules[i], name))
			continue;
		if (RUN("rmmod", name)) {
			fprintf(stderr, "Air6: cannot remove %s\n", name);
			return -1;
		}
		module_count--;
		memmove(modules + i, modules + i + 1, (module_count - i) * sizeof(*modules));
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
		if (strlen(existing) + strlen(preload) + 2 >= sizeof(preload))
			return -1;
		strcat(preload, ":");
		strcat(preload, existing);
	}
	int status;
	pid_t child = fork();
	if (child < 0)
		return -1;
	if (!child) {
		if (setenv("LD_PRELOAD", preload, 1)) _exit(127);
		if (!strcmp(operation, "-l")) {
			int n = snprintf(append, sizeof(append),
				"--append=console=ttyS0,115200 root=PARTUUID=%s rootfstype=squashfs rootwait ro "
				"bootslot=b watchdog.open_timeout=90 watchdog.stop_on_reboot=0 earlycon panic=3 "
				"air6_loader.version=" AIR6_LOADER_VERSION, root_uuid);
			if (n < 0 || (size_t)n >= sizeof(append)) _exit(127);
			snprintf(dtb, sizeof(dtb), "--dtb=%s/handoff.dtb", ram);
			snprintf(kernel, sizeof(kernel), "%s/Image", ram);
			execl(TOOLS "/kexec", "kexec", "-c", "-l", kernel, dtb, append, (char *)NULL);
		} else execl(TOOLS "/kexec", "kexec", "-c", operation, (char *)NULL);
		_exit(127);
	}
	while (waitpid(child, &status, 0) < 0)
		if (errno != EINTR)
			return -1;
	return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : -1;
}

static unsigned int kexec_major(const char *dev)
{
	char *end;

	if (!isdigit((unsigned char)*dev))
		return 0;
	unsigned long number = strtoul(dev, &end, 10);
	if (number > 4095 || strcmp(end, ":0"))
		return 0;
	return (unsigned int)number;
}

/* /proc/devices lists character and block majors in separate sections. */
static bool registered_kexec(const char *devices, unsigned int number)
{
	const char header[] = "Character devices:\n";
	char expected[32];

	if (strncmp(devices, header, sizeof(header) - 1))
		return false;
	snprintf(expected, sizeof(expected), "%u kexec\n", number);
	const char *line = devices + sizeof(header) - 1;
	while (*line && strncmp(line, "Block devices:", 14)) {
		line += strspn(line, " \t");
		if (!strncmp(line, expected, strlen(expected)))
			return true;
		line = strchr(line, '\n');
		if (!line)
			break;
		line++;
	}
	return false;
}

static int private_devices(void)
{
	char dev[64];

	if (equals("/sys/kernel/kexec_loaded", "0") ||
	    text("/sys/class/kexec/kexec/dev", dev, sizeof(dev)))
		return -1;
	unsigned int maj = kexec_major(dev);
	char devices[8192];
	ssize_t length = read_file("/proc/devices", devices, sizeof(devices) - 1);
	if (!maj || length < 0)
		return -1;
	devices[length] = 0;
	if (!registered_kexec(devices, maj))
		return -1;
	/* /dev is private to this mount namespace. */
	if (mount("tmpfs", "/dev", "tmpfs", MS_NOSUID | MS_NOEXEC, "mode=0755") ||
	    mknod("/dev/null", S_IFCHR | 0600, makedev(1, 3)) ||
	    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1)) ||
	    mknod("/dev/zero", S_IFCHR | 0600, makedev(1, 5)) ||
	    mknod("/dev/urandom", S_IFCHR | 0600, makedev(1, 9)) ||
	    mknod("/dev/kexec", S_IFCHR | 0600, makedev(maj, 0)))
		return -1;
	return 0;
}

static int stage_kexec(bool *load_attempted)
{
	struct air6_storage current;
	char uuid[37], first[8192], second[8192];

	if (air6_layout(&current) || memcmp(&current, &disks, sizeof(disks)) ||
	    air6_root_uuid(&current.root, uuid) || strcmp(uuid, root_uuid) ||
	    air6_unused(&current.kernel) || air6_unused(&current.root))
		return fail("storage changed while preparing handoff");

	if (load_module("air6_mdma_footprint"))
		return -1;
	if (text(MDMA_PHYSICAL, first, sizeof(first)) ||
	    reserve_fdt(board, sizeof(board), first))
		return fail("cannot reserve live MDMA pages");
	if (write_file(path("handoff.dtb"), board, fdt_totalsize(board), 1))
		return fail("cannot write handoff DTB");

	if (load_module("kexec_mod_arm64"))
		return -1;
	if (load_module("kexec_mod"))
		return -1;
	if (private_devices())
		return fail("cannot verify or create private kexec device");

	/* Even a failed load must be followed by a verified unload. */
	*load_attempted = true;
	if (kexec("-l") || equals("/sys/kernel/kexec_loaded", "1"))
		return fail("kernel load failed");
	if (text(MDMA_PHYSICAL, second, sizeof(second)) || strcmp(first, second))
		return fail("MDMA pages unavailable or changed after load");
	return unload_module("air6_mdma_footprint");
}

struct watchdog { unsigned int mode, length, seconds, major, minor, attempted; };
static int snapshot(struct watchdog *s)
{
	char value[512], dev[64]; int used = 0;
	if (text(WDP "snapshot", value, sizeof(value)) ||
	    sscanf(value, "A6WD1 mode=%8x length=%8x seconds=%u major=%u minor=%u control_attempted=%u handoff_ready=0%n",
	           &s->mode, &s->length, &s->seconds, &s->major, &s->minor, &s->attempted, &used) != 6 ||
	    !used || value[used] || s->mode == UINT32_MAX || s->length == UINT32_MAX ||
	    !s->major || s->major > 4095 || s->minor || s->attempted > 1)
		return -1;
	snprintf(dev, sizeof(dev), "%u:%u", s->major, s->minor);
	return equals("/sys/class/watchdog/watchdog0/dev", dev);
}

static int watchdog_rpc(int release)
{
	char response[512];
	const char *args[] = {"/bin/ubus", "-S", "-t", "2", "call", "system", "watchdog",
		release ? "{\"magicclose\":true,\"stop\":true}" : NULL, NULL};
	if (output(args, response, sizeof(response)))
		return -1;
	/* ubus emits a flat object with string, boolean and integer fields. */
	char *at = response;
	int status = 0, magic = 0;
	while (isspace((unsigned char)*at)) at++;
	if (*at++ != '{')
		return -1;
	for (;;) {
		while (isspace((unsigned char)*at)) at++;
		if (*at++ != '"')
			return -1;
		char *key = at;
		while (*at && *at != '"' && *at != '\\' && (unsigned char)*at >= 32) at++;
		if (*at != '"')
			return -1;
		*at++ = 0;
		while (isspace((unsigned char)*at)) at++;
		if (*at++ != ':')
			return -1;
		while (isspace((unsigned char)*at)) at++;
		int is_status = !strcmp(key, "status"), is_magic = !strcmp(key, "magicclose");
		if (is_status) {
			if (status++ || *at++ != '"')
				return -1;
			const char *expected = release ? "offline" : "running";
			size_t length = strlen(expected);
			if (strncmp(at, expected, length) || at[length] != '"')
				return -1;
			at += length + 1;
		} else if (is_magic) {
			if (magic++)
				return -1;
			if (!strncmp(at, "true", 4)) at += 4;
			else if (!release && !strncmp(at, "false", 5)) at += 5;
			else return -1;
		} else {
			if (*at == '-') at++;
			if (!isdigit((unsigned char)*at))
				return -1;
			if (*at == '0') at++;
			else while (isdigit((unsigned char)*at)) at++;
		}
		while (isspace((unsigned char)*at)) at++;
		if (*at == ',') { at++; continue; }
		if (*at++ != '}')
			return -1;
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
	if (load_module("air6_watchdog"))
		return -1;
	int result = snapshot(&s);
	if (unload_module("air6_watchdog") || result || !safe_watchdog(&s))
		return -1;
	*active = !!(s.mode & 1);
	return *active ? watchdog_rpc(0) : 0;
}

static int watchdog_arm(int active)
{
	struct watchdog before, after;
	if (load_module("air6_watchdog") || snapshot(&before) || !safe_watchdog(&before) ||
	    !!(before.mode & 1) != active)
		return -1;
	if (active && (watchdog_rpc(1) || snapshot(&after) || memcmp(&before, &after, sizeof(before))))
		return -1;
	if (mknod(path("watchdog0"), S_IFCHR | 0600, makedev(before.major, before.minor)))
		return -1;
	int fd = open(path("watchdog0"), O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0)
		return -1;
	struct stat s;
	struct watchdog_info info;
	const unsigned int required = WDIOF_SETTIMEOUT | WDIOF_KEEPALIVEPING;
	int seconds = WATCHDOG_SECONDS, ignored = 0;
	char value[32];

	if (fstat(fd, &s) || !S_ISCHR(s.st_mode) || s.st_uid ||
	    s.st_rdev != makedev(before.major, before.minor))
		goto failed;
	if (ioctl(fd, WDIOC_GETSUPPORT, &info) || memcmp(info.identity, "mtk-wdt\0", 8) ||
	    (info.options & required) != required)
		goto failed;

	/* Set reset routing before the timeout. Verify both driver and hardware. */
	snprintf(value, sizeof(value), "%d", fd);
	if (write_file(WDP "reset_fd", value, strlen(value), 0))
		goto failed;
	if (ioctl(fd, WDIOC_SETTIMEOUT, &seconds) ||
	    ioctl(fd, WDIOC_GETTIMEOUT, &seconds) || seconds != WATCHDOG_SECONDS)
		goto failed;
	if (snapshot(&after) || after.major != before.major || after.minor != before.minor ||
	    after.attempted != 1 || (after.mode & 0x4d) != 5 || after.seconds != WATCHDOG_SECONDS)
		goto failed;
	if (ioctl(fd, WDIOC_KEEPALIVE, &ignored))
		goto failed;
	fprintf(stderr, "AIR6_S00 watchdog_acquired timeout=%d\n", seconds);
	return fd;

failed:
	close(fd);
	return -1;
}

static int ethernet_up(void)
{
	char flags[64], *end;
	if (text("/sys/class/net/eth0/flags", flags, sizeof(flags)))
		return -1;
	errno = 0;
	unsigned long value = strtoul(flags, &end, 0);
	if (errno || *end)
		return -1;
	return !!(value & 1);
}

static int ethernet(int up)
{
	if (RUN("ifconfig", "eth0", up ? "up" : "down"))
		return -1;
	return ethernet_up() == up ? 0 : -1;
}

static int warm_up_lan(bool *started)
{
	int up = ethernet_up();
	if (up < 0)
		return -1;
	if (up)
		return 0;

	*started = true;
	if (ethernet(1))
		return -1;
	/* Allow link negotiation before loading. A cable is optional. */
	for (unsigned int i = 0; i < CARRIER_WAIT_SECONDS; i++) {
		if (!equals("/sys/class/net/eth0/carrier", "1"))
			break;
		sleep(1);
	}
	return 0;
}

static int unbind_usb(void)
{
	const char *drivers[] = {"xhci-mtk", "mtu3"};
	for (size_t i = 0; i < 2; i++) {
		char dir[128], target[512], unbind[256];
		snprintf(dir, sizeof(dir), "/sys/bus/platform/drivers/%s", drivers[i]);
		DIR *d = opendir(dir);
		if (!d) {
			if (errno == ENOENT)
				continue;
			return -1;
		}
		int result = 0;
		for (;;) {
			errno = 0;
			struct dirent *entry = readdir(d);
			if (!entry) {
				if (errno) result = -1;
				break;
			}
			struct stat s;
			snprintf(target, sizeof(target), "%s/%s", dir, entry->d_name);
			if (lstat(target, &s)) { result = -1; break; }
			if (!S_ISLNK(s.st_mode) || !strcmp(entry->d_name, "module")) continue;
			snprintf(unbind, sizeof(unbind), "%s/unbind", dir);
			if (write_file(unbind, entry->d_name, strlen(entry->d_name), 0) ||
			    !lstat(target, &s) || errno != ENOENT) { result = -1; break; }
		}
		closedir(d);
		if (result)
			return -1;
	}
	return 0;
}

static int quiesce(void)
{
	sync();
	if (RUN("mount", "-o", "remount,ro", "/") || RUN("mount", "-o", "remount,ro", "/overlay"))
		return -1;
	char value[32768], *save, *line; int root = 0, upper = 0;
	if (text("/proc/self/mounts", value, sizeof(value)))
		return -1;
	for (line = strtok_r(value, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		char at[256], type[64], options[512];
		if (sscanf(line, "%*s %255s %63s %511s", at, type, options) != 3)
			return -1;
		if (!strcmp(type, "ext4") || !strcmp(type, "overlay")) {
			if (strcmp(options, "ro") && strncmp(options, "ro,", 3))
				return -1;
			if (!strcmp(at, "/") && !strcmp(type, "overlay")) root++;
			if (!strcmp(at, "/overlay") && !strcmp(type, "ext4")) upper++;
		}
	}
	return root == 1 && upper == 1 ? 0 : -1;
}

static int retire_domains(void)
{
	char report[8192];

	if (write_file(RETIRE "retire", "1\n", 2, 0))
		return fail("power domain shutdown failed");
	if (text(RETIRE "report", report, sizeof(report)) ||
	    !strstr(report, "smc_wdt_disable=0\nsmc_rstn_set=0\n") ||
	    !strstr(report, "\nRESULT=RETIRED_OK "))
		return fail("power domain shutdown unconfirmed");
	return unload_module("air6_power_retire");
}

/* Keep the watchdog open until control passes to OpenWrt or reset is required. */
static void transfer(int active)
{
	int ignored = 0;

	if (quiesce()) {
		error("cannot confirm read-only stock mounts");
		return;
	}
	int fd = watchdog_arm(active);
	if (fd < 0) {
		error("watchdog takeover failed");
		return;
	}
	if (ethernet(0)) {
		error("cannot stop eth0");
		goto out;
	}
	if (unbind_usb()) {
		error("USB detach failed");
		goto out;
	}
	if (air6_prepare_wifi())
		goto out;
	if (retire_domains())
		goto out;
	if (ioctl(fd, WDIOC_KEEPALIVE, &ignored)) {
		error("final watchdog keepalive failed");
		goto out;
	}
	kexec("-e");
	error("kexec returned");
out:
	close(fd);
}

/* Stop at the first unverified reversal. The wrapper must reset in that case. */
static int cleanup(bool load_attempted, bool ethernet_started)
{
	if (load_attempted && (kexec("-u") || equals("/sys/kernel/kexec_loaded", "0")))
		return fail("kernel unload failed");
	while (module_count)
		if (unload_module(modules[module_count - 1]))
			return -1;
	if (ethernet_started && ethernet(0))
		return fail("cannot restore eth0");
	if (umount(ram))
		return fail("cannot unmount boot tmpfs");
	return rmdir(ram);
}

static int mount_workspace(void)
{
	if (unshare(CLONE_NEWNS) || mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL))
		return fail("cannot isolate boot mounts");
	if (!mkdtemp(ram))
		return fail("cannot create boot directory");
	if (mount("tmpfs", ram, "tmpfs", MS_NOSUID, "mode=0700")) {
		rmdir(ram);
		return fail("cannot mount boot tmpfs");
	}
	return 0;
}

int main(int argc, char **argv)
{
	struct air6_storage current;
	struct statfs fs;
	bool ethernet_started = false, load_attempted = false;
	int active;

	(void)argv;
	setenv("PATH", "/usr/sbin:/usr/bin:/sbin:/bin", 1);
	if (argc != 1 || boot_context()) {
		error("Stock B admission refused");
		return CONTINUE_STOCK;
	}
	if (storage()) {
		error("Stock B storage or boot control refused");
		return CONTINUE_STOCK;
	}
	if (mount_workspace())
		return CONTINUE_STOCK;

	/* Reversible preparation. Keep misc open for the last BCAB read. */
	if (statfs(ram, &fs) || fs.f_type != TMPFS_MAGIC ||
	    (fs.f_flags & (MS_NOEXEC | MS_NODEV))) {
		error("unsuitable boot tmpfs");
		goto refuse;
	}
	if (prepare_board()) {
		error("FIT extraction or board preparation failed");
		goto refuse;
	}
	if (warm_up_lan(&ethernet_started)) {
		error("LAN warm-up failed");
		goto refuse;
	}
	if (stage_kexec(&load_attempted))
		goto refuse;
	if (watchdog_check(&active)) {
		error("watchdog preflight failed");
		goto refuse;
	}
	/* Init only maps registers. Keep the retire write after Wi-Fi reset. */
	if (load_module("air6_power_retire"))
		goto refuse;
	if (air6_layout(&current) || memcmp(&current, &disks, sizeof(disks))) {
		error("storage changed before handoff");
		goto refuse;
	}
	if (boot_control())
		goto refuse;

	/* Remounts and hardware changes cannot be rolled back safely. */
	transfer(active);
	error("recovery required after handoff attempt");
	return RESET_REQUIRED;

refuse:
	if (cleanup(load_attempted, ethernet_started)) {
		error("cleanup incomplete, recovery required");
		return RESET_REQUIRED;
	}
	error("handoff refused; continuing Stock B");
	return CONTINUE_STOCK;
}
