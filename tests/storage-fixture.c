/* SPDX-License-Identifier: GPL-2.0-only */
/* VM-only path adapter. All devices are disposable loop disks. */
#define _GNU_SOURCE
#include "air6.h"
#include <dlfcn.h>
#include <dirent.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static const char *map(const char *name, char path[1024])
{
	const char *root = getenv("AIR6_STORAGE_FIXTURE"), *disk = getenv("AIR6_STORAGE_DISK");
	if (!root || !disk) abort();
	if (!strncmp(name, "/dev/mmcblk0", 12)) snprintf(path, 1024, "%s%s", disk, name + 12);
	else if (!strncmp(name, "/sys/", 5) || !strncmp(name, "/proc/", 6) || !strncmp(name, "/dev/sd", 7))
		snprintf(path, 1024, "%s%s", root, name);
	else return name;
	return path;
}

int open(const char *name, int flags, ...)
{
	mode_t mode = 0;
	if (flags & O_CREAT) { va_list ap; va_start(ap, flags); mode = va_arg(ap, unsigned int); va_end(ap); }
	int (*next)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
	char path[1024]; return next(map(name, path), flags, mode);
}

int stat(const char *name, struct stat *st)
{
	int (*next)(const char *, struct stat *) = dlsym(RTLD_NEXT, "stat");
	char path[1024]; return next(map(name, path), st);
}

int access(const char *name, int mode)
{
	int (*next)(const char *, int) = dlsym(RTLD_NEXT, "access");
	char path[1024]; return next(map(name, path), mode);
}

DIR *opendir(const char *name)
{
	DIR *(*next)(const char *) = dlsym(RTLD_NEXT, "opendir");
	char path[1024]; return next(map(name, path));
}

int execvp(const char *name, char *const args[])
{
	int (*next)(const char *, char *const[]) = dlsym(RTLD_NEXT, "execvp");
	if (strcmp(name, TOOLS "/partx")) return next(name, args);
	if (!args[5] || args[6] || strcmp(args[1], "--raw")) abort();
	char path[1024];
	char *copy[] = {args[0], args[1], args[2], args[3], args[4], (char *)map(args[5], path), NULL};
	return next(getenv("AIR6_STORAGE_PARTX"), copy);
}
