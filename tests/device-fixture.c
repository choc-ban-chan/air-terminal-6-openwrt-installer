/* SPDX-License-Identifier: GPL-2.0-only */
/* VM-only path adapter. The production agent and filesystem tools are unchanged. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <unistd.h>
static const char *mapped(const char *path, char out[1024])
{
	const char *root = getenv("AIR6_FIXTURE_ROOT"), *disk = getenv("AIR6_FIXTURE_DISK");
	if (!root || !disk) abort();
	if (!strncmp(path, "/dev/mmcblk0", 12)) {
		snprintf(out, 1024, "%s%s", disk, path + 12); return out;
	}
	if (!strncmp(path, "/sys/class/block/mmcblk0", 24)) {
		const char *name = strrchr(disk, '/');
		if (!strncmp(path + 24, "boot", 4)) {
			const char *boot = getenv(path[28] == '0' ? "AIR6_BOOT0" : "AIR6_BOOT1");
			if (!boot) abort();
			name = strrchr(boot, '/');
			path += 5;
		}
		if (!name) abort();
		snprintf(out, 1024, "/sys/class/block/%s%s", name + 1, path + 24); return out;
	}
	if (!strcmp(path, "/etc/knos-config/INPUT_VERSION") || !strcmp(path, "/proc/cmdline") ||
	    !strcmp(path, "/proc/1/comm") || !strcmp(path, "/proc/sys/kernel/osrelease") ||
	    !strcmp(path, "/proc/self/mountinfo")) {
		snprintf(out, 1024, "%s%s", root, path); return out;
	}
	/* Agent diagnostics may read the real loop partition sysfs data. */
	if (!strncmp(path, "/sys/dev/block/", 15)) return path;
	return path;
}
int open(const char *path, int flags, ...)
{
	mode_t mode = 0;
	if (flags & O_CREAT) { va_list args; va_start(args, flags); mode = va_arg(args, unsigned int); va_end(args); }
	int (*next)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
	char out[1024]; return next(mapped(path, out), flags, mode);
}
int stat(const char *path, struct stat *info)
{
	int (*next)(const char *, struct stat *) = dlsym(RTLD_NEXT, "stat");
	char out[1024]; return next(mapped(path, out), info);
}
int mount(const char *source, const char *target, const char *type, unsigned long flags, const void *data)
{
	int (*next)(const char *, const char *, const char *, unsigned long, const void *) = dlsym(RTLD_NEXT, "mount");
	char out[1024]; return next(source ? mapped(source, out) : NULL, target, type, flags, data);
}
int execv(const char *name, char *const args[])
{
	int (*next)(const char *, char *const[]) = dlsym(RTLD_NEXT, "execv");
	char *changed[32], out[32][1024]; size_t n;
	for (n = 0; args[n] && n < 31; n++) changed[n] = (char *)mapped(args[n], out[n]);
	if (args[n]) abort();
	changed[n] = NULL;
	return next(name, changed);
}
static void record_write(int fd, off_t offset, size_t size)
{
	const char *trace = getenv("AIR6_FIXTURE_EVENTS"), *disk = getenv("AIR6_FIXTURE_DISK");
	if (!trace || !disk) return;
	struct stat st;
	int (*next_stat)(const char *, struct stat *) = dlsym(RTLD_NEXT, "stat");
	if (fstat(fd, &st) || !S_ISBLK(st.st_mode)) return;
	unsigned int parts[] = {1, 25, 26, 38, 39, 43, 44, 45};
	for (size_t i = 0; i < sizeof(parts) / sizeof(parts[0]); i++) {
		char name[128]; struct stat other;
		snprintf(name, sizeof(name), "%sp%u", disk, parts[i]);
		if (next_stat(name, &other) || st.st_rdev != other.st_rdev) continue;
		char line[128]; int n = snprintf(line, sizeof(line), "%u %lld %zu\n", parts[i], (long long)offset, size);
		int (*next_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
		ssize_t (*next_write)(int, const void *, size_t) = dlsym(RTLD_NEXT, "write");
		int output = next_open(trace, O_WRONLY | O_CREAT | O_APPEND, 0600);
		if (output < 0 || next_write(output, line, (size_t)n) != n) abort();
		close(output);
	}
}
ssize_t write(int fd, const void *data, size_t size)
{
	ssize_t (*next)(int, const void *, size_t) = dlsym(RTLD_NEXT, "write");
	record_write(fd, lseek(fd, 0, SEEK_CUR), size);
	return next(fd, data, size);
}
ssize_t pwrite(int fd, const void *data, size_t size, off_t offset)
{
    struct stat st;
    if (getenv("AIR6_FOTA_WRITE_FAIL") && size == 1 && !fstat(fd, &st) && S_ISREG(st.st_mode)) {
        errno = EIO; return -1;
    }
	ssize_t (*next)(int, const void *, size_t, off_t) = dlsym(RTLD_NEXT, "pwrite");
	record_write(fd, offset, size);
	return next(fd, data, size, offset);
}

/* Fail the first sync of the staged directory, then allow cleanup. */
int syncfs(int fd)
{
	static int failed;
	if (!failed && getenv("AIR6_STAGE_SYNC_FAIL")) {
		failed = 1;
		errno = EIO;
		return -1;
	}
	int (*next)(int) = dlsym(RTLD_NEXT, "syncfs");
	return next(fd);
}
