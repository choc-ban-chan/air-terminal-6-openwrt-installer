/* SPDX-License-Identifier: GPL-2.0-only */
/* VM-only hardware adapter. The production binaries are not rebuilt for tests. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <libfdt.h>
#include <linux/kexec.h>
#include <linux/watchdog.h>
#include <net/if.h>
#include <linux/sockios.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <unistd.h>

static int disk_fd = -1, kexec_fd = -1, watchdog_fd = -1, reset_fd = -1, unbind_fd = -1;
static char unbind_dir[512];
static int pcie_fd = -1, binding;
static const char *root(void) { const char *p = getenv("AIR6_FIXTURE_ROOT"); if (!p) abort(); return p; }
static const char *mapped(const char *name, char buffer[1024])
{
	if (!strcmp(name, "/sys/kernel/kexec_loaded")) {
		/* Stock has no built-in kexec; the external module owns this file. */
		struct stat s;
		int (*next)(const char *, struct stat *) = dlsym(RTLD_NEXT, "stat");
		snprintf(buffer, 1024, "%s/sys/module/kexec_mod", root());
		if (next(buffer, &s)) {
			snprintf(buffer, 1024, "%s/kexec-state-not-created", root());
			return buffer;
		}
		return name; /* Use the guest's real load/unload state after registration. */
	}
	if (!strncmp(name, "/dev/mmcblk0", 12)) {
		const char *disk = getenv("AIR6_FIXTURE_DISK");
		if (!disk) abort();
		snprintf(buffer, 1024, "%s%s", disk, name + 12);
		return buffer;
	}
	if (!strcmp(name, "/dev/kexec")) {
		snprintf(buffer, 1024, "%s/kexec-device", root()); return buffer;
	}
	if (!strncmp(name, "/proc/", 6) || !strncmp(name, "/sys/", 5) || !strcmp(name, "/etc/knos-config/INPUT_VERSION")) {
		snprintf(buffer, 1024, "%s%s", root(), name);
		int (*next)(const char *, struct stat *) = dlsym(RTLD_NEXT, "stat");
		struct stat s;
		if (!next(buffer, &s)) return buffer;
		/* An absent mutable partition is also synthetic. */
        if (!strncmp(name, "/sys/class/block/mmcblk0p46/", 28)) return buffer;
        /* Module presence is entirely synthetic. */
		if (!strncmp(name, "/sys/module/", 12) || !strncmp(name, "/sys/bus/platform/", 18) ||
		    !strncmp(name, "/sys/bus/pci/", 13) || !strncmp(name, "/sys/class/gpio/", 16)) return buffer;
	}
	return name;
}
static void note(const char *message)
{
	char file[1024]; snprintf(file, sizeof(file), "%s/events", root());
	int (*next_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
	ssize_t (*next_write)(int, const void *, size_t) = dlsym(RTLD_NEXT, "write");
	int fd = next_open(file, O_WRONLY | O_APPEND | O_CREAT, 0600);
	if (fd < 0 || next_write(fd, message, strlen(message)) < 0 || next_write(fd, "\n", 1) != 1) abort();
	close(fd);
}
static void put(const char *name, const char *value)
{
	char file[1024]; snprintf(file, sizeof(file), "%s%s", root(), name);
	int (*next_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
	ssize_t (*next_write)(int, const void *, size_t) = dlsym(RTLD_NEXT, "write");
	int fd = next_open(file, O_WRONLY | O_TRUNC | O_CREAT, 0600);
	if (fd < 0 || next_write(fd, value, strlen(value)) != (ssize_t)strlen(value)) abort();
	close(fd);
}
int open(const char *name, int flags, ...)
{
	mode_t mode = 0;
	if (flags & O_CREAT) { va_list args; va_start(args, flags); mode = va_arg(args, unsigned int); va_end(args); }
	int (*next)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
	char buffer[1024];
	int watchdog = strstr(name, "/watchdog0") && !strncmp(name, "/tmp/air6-boot.", 15);
	const char *target = mapped(name, buffer);
	if (watchdog) { snprintf(buffer, sizeof(buffer), "%s/watchdog-device", root()); target = buffer; }
	int fd = next(target, flags, mode);
	if (!strcmp(name, "/dev/mmcblk0")) disk_fd = fd;
	if (!strcmp(name, "/dev/kexec")) kexec_fd = fd;
	if (watchdog) watchdog_fd = fd;
	if (strstr(name, "/parameters/reset_fd")) reset_fd = fd;
	if (strstr(name, "/drivers/mtk-pcie/") && (strstr(name, "/unbind") || strstr(name, "/bind"))) {
		pcie_fd = fd;
		binding = strstr(name, "/bind") != NULL;
	} else if (strstr(name, "/drivers/") && strstr(name, "/unbind")) {
		unbind_fd = fd;
		if (strlen(target) >= sizeof(unbind_dir)) abort();
		strcpy(unbind_dir, target);
		*strrchr(unbind_dir, '/') = 0;
	}
	return fd;
}
int stat(const char *name, struct stat *s)
{
	int (*next)(const char *, struct stat *) = dlsym(RTLD_NEXT, "stat");
	char buffer[1024]; return next(mapped(name, buffer), s);
}
int lstat(const char *name, struct stat *s)
{
	int (*next)(const char *, struct stat *) = dlsym(RTLD_NEXT, "lstat");
	char buffer[1024]; return next(mapped(name, buffer), s);
}
int access(const char *name, int mode)
{
	int (*next)(const char *, int) = dlsym(RTLD_NEXT, "access");
	char buffer[1024]; return next(mapped(name, buffer), mode);
}
int fstat(int fd, struct stat *s)
{
	int (*next)(int, struct stat *) = dlsym(RTLD_NEXT, "fstat");
	int result = next(fd, s);
	if (!result && fd == watchdog_fd) { s->st_mode = S_IFCHR | 0600; s->st_rdev = makedev(10, 0); s->st_uid = 0; }
	return result;
}
ssize_t pread(int fd, void *data, size_t size, off_t offset)
{
	ssize_t (*next)(int, void *, size_t, off_t) = dlsym(RTLD_NEXT, "pread");
	if (fd == disk_fd && offset == (off_t)7667679 * 512) offset = (off_t)512 * 1024 * 1024 - 33 * 512;
	return next(fd, data, size, offset);
}
int mknod(const char *name, mode_t mode, dev_t dev)
{
	if (!strncmp(name, "/dev/", 5) || strstr(name, "/watchdog0")) return 0;
	int (*next)(const char *, mode_t, dev_t) = dlsym(RTLD_NEXT, "mknod");
	return next(name, mode, dev);
}
int mount(const char *source, const char *target, const char *type, unsigned long flags, const void *data)
{
	if (!strcmp(target, "/dev")) return 0;
	int (*next)(const char *, const char *, const char *, unsigned long, const void *) = dlsym(RTLD_NEXT, "mount");
	char buffer[1024];
	if (source && !strcmp(source, "/dev/mmcblk0p44")) {
		if (!(flags & MS_RDONLY) || !data || strcmp(data, "noload")) abort();
		note("p44-mounted-read-only");
		return next(mapped(source, buffer), target, type, flags, data);
	}
	return next(source, target, type, flags, data);
}
int umount(const char *target)
{
	int (*next)(const char *) = dlsym(RTLD_NEXT, "umount");
	int result = next(target);
	if (!result && strstr(target, "/volume")) note("p44-unmounted");
	return result;
}
DIR *opendir(const char *name)
{
	DIR *(*next)(const char *) = dlsym(RTLD_NEXT, "opendir");
	char buffer[1024]; return next(mapped(name, buffer));
}
ssize_t write(int fd, const void *data, size_t size)
{
	ssize_t (*next)(int, const void *, size_t) = dlsym(RTLD_NEXT, "write");
	if (fd == reset_fd) {
		note("watchdog-reset-route");
		put("/sys/module/air6_watchdog/parameters/snapshot", "A6WD1 mode=00000005 length=0000f800 seconds=31 major=10 minor=0 control_attempted=1 handoff_ready=0\n");
	}
	if (fd == pcie_fd) {
		char host[32], path[1024], endpoint[1024], after[1024], event[64];
		if (size >= sizeof(host)) abort();
		snprintf(host, sizeof(host), "%.*s", (int)size, (const char *)data);
		if (strcmp(host, "11280000.pcie") && strcmp(host, "11288000.pcie")) abort();
		snprintf(path, sizeof(path), "%s/sys/bus/platform/drivers/mtk-pcie/%s", root(), host);
		snprintf(endpoint, sizeof(endpoint), "%s/sys/bus/pci/devices/000%d:01:00.0",
			 root(), !strcmp(host, "11288000.pcie"));
		if (binding) {
			snprintf(after, sizeof(after), "%s/after/%s", root(), host);
			if (symlink(after, path) || symlink(path, endpoint)) abort();
		} else if (unlink(path) || unlink(endpoint)) abort();
		snprintf(event, sizeof(event), "%s-%s", binding ? "bind" : "unbind", host);
		note(event);
	}
	if (fd == unbind_fd) {
		char target[1024];
		if (size > 255) abort();
		snprintf(target, sizeof(target), "%s/%.*s", unbind_dir, (int)size, (const char *)data);
		if (unlink(target)) abort();
		note("usb-unbound");
	}
	return next(fd, data, size);
}
int close(int fd)
{
	int (*next)(int) = dlsym(RTLD_NEXT, "close");
	if (fd == reset_fd) reset_fd = -1;
	if (fd == pcie_fd) pcie_fd = -1;
	if (fd == unbind_fd) unbind_fd = -1;
	if (fd == disk_fd) disk_fd = -1;
	if (fd == kexec_fd) kexec_fd = -1;
	if (fd == watchdog_fd) watchdog_fd = -1;
	return next(fd);
}
int execvp(const char *name, char *const args[])
{
	const char *base = strrchr(name, '/'); base = base ? base + 1 : name;
	if (!strcmp(base, "partx")) {
		/* This hardware adapter translates the small synthetic disk to the
		 * production extents. The independent storage test uses real partx
		 * against full-size disk fixtures without this translation. */
		if (strcmp(args[1], "--raw") || strcmp(args[5], "/dev/mmcblk0") || args[6]) abort();
		char folder[1024]; snprintf(folder, sizeof(folder), "%s/sys/class/block", root());
		DIR *dir = opendir(folder); struct dirent *entry;
		if (!dir) abort();
		while ((entry = readdir(dir))) {
			if (strncmp(entry->d_name, "mmcblk0p", 8)) continue;
			char file[1400], start[64], size[64], event[1024], uuid[64] = "";
			const char *fields[] = {"start", "size", "uevent"};
			char *values[] = {start, size, event}; size_t limits[] = {sizeof(start), sizeof(size), sizeof(event)};
			for (size_t i = 0; i < 3; i++) {
				snprintf(file, sizeof(file), "%s/%s/%s", folder, entry->d_name, fields[i]);
				FILE *input = fopen(file, "r");
				if (!input) abort();
				size_t n = fread(values[i], 1, limits[i] - 1, input); values[i][n] = 0; fclose(input);
				if (n && values[i][n - 1] == '\n') values[i][n - 1] = 0;
			}
			char *id = strstr(event, "PARTUUID=");
			if (!id || sscanf(id + 9, "%63s", uuid) != 1) abort();
			printf("%s %s %s %s\n", entry->d_name + 8, start, size, uuid);
		}
		closedir(dir); fflush(stdout); _exit(0);
	}
	const char *fault = getenv("AIR6_FAIL_COMMAND");
	if (fault && !strcmp(fault, base))
		_exit(1);
	if (!strcmp(base, "insmod") || !strcmp(base, "rmmod")) {
		note(base);
		const char *module = strrchr(args[1], '/'); module = module ? module + 1 : args[1];
		char path[1024], simple[128]; snprintf(simple, sizeof(simple), "%s", module);
		char *dot = strstr(simple, ".ko"); if (dot) *dot = 0;
		snprintf(path, sizeof(path), "%s/sys/module/%s", root(), simple);
		/* Parameter fixtures live elsewhere and are symlinked on demand. */
		if (!strcmp(base, "insmod")) {
			char target[1024]; snprintf(target, sizeof(target), "../../parameters/%s", simple);
			if (symlink(target, path)) abort();
			if (fault && !strcmp(fault, simple))
				_exit(1);
		} else if (unlink(path)) abort();
		_exit(0);
	}
	if (!strcmp(base, "ifconfig")) {
		if (!strcmp(args[2], "up")) { put("/sys/class/net/eth0/flags", "0x1\n"); note("ethernet-up"); }
		else { put("/sys/class/net/eth0/flags", "0x0\n"); note("ethernet-down"); }
		_exit(0);
	}
	if (!strcmp(base, "ubus")) {
		note(args[7] ? "procd-watchdog-release" : "procd-watchdog-query");
		const char *failure = getenv("AIR6_RPC_FAILURE");
		if (failure && !strcmp(failure, "timeout")) { sleep(10); _exit(1); }
		if (failure && !strcmp(failure, "malformed")) { puts("{\"status\":\"running\",\"magicclose\":null}"); fflush(stdout); _exit(0); }
		puts(args[7] ? "{\"status\":\"offline\",\"magicclose\":true}" : "{\"status\":\"running\",\"magicclose\":false}");
		fflush(stdout); _exit(0);
	}
	if (!strcmp(base, "mount")) {
		note("stock-remounted-read-only");
		put("/proc/mounts", "overlay / overlay ro 0 0\n/dev/loop0 /overlay ext4 ro 0 0\n");
		_exit(0);
	}
	int (*next)(const char *, char *const[]) = dlsym(RTLD_NEXT, "execvp");
	return next(name, args);
}
int ioctl(int fd, int request, ...)
{
	va_list args; va_start(args, request); void *arg = va_arg(args, void *); va_end(args);
	/* kexec-tools itself lowers interfaces just before reboot(). */
	if (request == SIOCSIFFLAGS) { note("kexec-virtual-interface-quiesce"); return 0; }
	if (fd == watchdog_fd) {
		if ((unsigned int)request == (unsigned int)WDIOC_GETSUPPORT) {
			struct watchdog_info *info = arg; memset(info, 0, sizeof(*info));
			info->options = 0x8080; memcpy(info->identity, "mtk-wdt", 8);
		} else if ((unsigned int)request == (unsigned int)WDIOC_GETTIMEOUT ||
		           (unsigned int)request == (unsigned int)WDIOC_SETTIMEOUT) *(int *)arg = 31;
		else if ((unsigned int)request != (unsigned int)WDIOC_KEEPALIVE) abort();
		return 0;
	}
	if (fd == kexec_fd) {
		long (*next_syscall)(long, ...) = dlsym(RTLD_NEXT, "syscall");
		if (request == 0x45584542) {
			struct { long entry, count; struct kexec_segment *segments; long flags; } *load = arg;
			if (!load->count) {
				long result = next_syscall(SYS_kexec_load, load->entry, 0UL, load->segments, load->flags);
				if (!result) note("kexec-unloaded");
				return (int)result;
			}
			int observed = 0;
			for (long i = 0; i < load->count; i++) {
				const void *fdt = load->segments[i].buf;
				if (load->segments[i].bufsz < 40 || fdt_check_full(fdt, load->segments[i].bufsz)) continue;
				int length, chosen = fdt_path_offset(fdt, "/chosen");
				if (chosen < 0 || fdt_path_offset(fdt, "/chosen@0") != -FDT_ERR_NOTFOUND ||
				    fdt_getprop(fdt, chosen, "atag,devinfo", &length) || length != -FDT_ERR_NOTFOUND ||
				    fdt_getprop(fdt, chosen, "atag,chipid", &length) || length != -FDT_ERR_NOTFOUND)
					abort();
				const char *args = fdt_getprop(fdt, chosen, "bootargs", &length);
				/* kexec-tools pads the string property to a word boundary. */
				if (!args || length < 2 || length > 512 || !memchr(args, 0, length)) abort();
				size_t padding = (size_t)length - strlen(args);
				if (padding > 4 || memcmp(args + length - padding, (char[4]){0}, padding)) abort();
				note(args);
				const unsigned char *seed = fdt_getprop(fdt, chosen, "kaslr-seed", &length);
				if (!seed || length != 8 || !memcmp(seed, (unsigned char[8]){0}, 8)) abort();
				glob_t files;
				if (glob("/tmp/air6-boot.*/handoff.dtb", 0, NULL, &files) || files.gl_pathc != 1) abort();
				FILE *source = fopen(files.gl_pathv[0], "rb");
				static _Alignas(8) unsigned char staged[1024 * 1024 + 65536];
				if (!source) abort();
				size_t size = fread(staged, 1, sizeof(staged), source);
				if (fgetc(source) != EOF || !feof(source) || ferror(source)) abort();
				fclose(source); globfree(&files);
				if (fdt_check_full(staged, size)) abort();
				int staged_length;
				const void *staged_seed = fdt_getprop(staged, fdt_path_offset(staged, "/chosen"), "kaslr-seed", &staged_length);
				if (!staged_seed || staged_length != 8 || memcmp(staged_seed, seed, 8)) abort();
				seed = fdt_getprop(fdt, chosen, "rng-seed", &length);
				staged_seed = fdt_getprop(staged, fdt_path_offset(staged, "/chosen"), "rng-seed", &staged_length);
				if (!seed || !staged_seed || length != 32 || staged_length != 32 ||
				    memcmp(staged_seed, seed, 32)) abort();
				const void *mdma = fdt_getprop(fdt, chosen, "openwrt,air6-mdma-reservations", &length);
				if (!mdma || length != 16 || fdt_num_mem_rsv(fdt) != 1) abort();
				observed++;
			}
			if (observed != 1) abort();
			note("nonzero-kaslr-seed-in-kexec-load");
			long result = next_syscall(SYS_kexec_load, load->entry, (unsigned long)load->count, load->segments, load->flags);
			if (!result) note("real-kexec-load-succeeded");
			if (!result && getenv("AIR6_CHANGE_MDMA"))
				put("/sys/module/air6_mdma_footprint/parameters/physical", "changed\n");
			return (int)result;
		}
		if (request == 0x45584543) {
			note("unattended-transfer-reached");
			/* Never execute an Air6 kernel on generic VM hardware. */
			errno = EIO; return -1;
		}
		abort();
	}
	int (*next)(int, int, ...) = dlsym(RTLD_NEXT, "ioctl");
	return next(fd, request, arg);
}

long syscall(long number, ...)
{
	if (number == SYS_getrandom) { errno = EAGAIN; return -1; }
	abort();
}

ssize_t pwrite(int fd, const void *data, size_t size, off_t offset)
{
	ssize_t (*next)(int, const void *, size_t, off_t) = dlsym(RTLD_NEXT, "pwrite");
	ssize_t result = next(fd, data, size, offset);
	if (result > 0) note("unexpected-loader-persistent-write");
	return result;
}
