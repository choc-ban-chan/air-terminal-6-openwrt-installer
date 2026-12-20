/* SPDX-License-Identifier: GPL-2.0-only */
#include "air6.h"
#include "stock-slot.h"
#include <dirent.h>
#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <sys/ioctl.h>
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

/* Only the former stock user_data extent is available to OpenWrt. */
#define FIRST 1464384ULL
#define LAST 7667648ULL
#define DISK_SECTORS 7667712ULL

static int fail(const char *why) { error(why); return -1; }

/* Reject truncated sysfs values and embedded NULs before parsing numbers. */
static int value(const char *path, char *out, size_t size)
{
	ssize_t n = read_file(path, out, size - 1);
	if (n <= 0 || (size_t)n == size - 1 || memchr(out, 0, n)) return -1;
	out[n] = 0;
	if (out[n - 1] == '\n') out[n - 1] = 0;
	return 0;
}

static int decimal(const char *s, uint64_t *out)
{
	if (!*s) return -1;
	*out = 0;
	for (; *s; s++) {
		if (*s < '0' || *s > '9' || *out > (UINT64_MAX - (*s - '0')) / 10) return -1;
		*out = *out * 10 + *s - '0';
	}
	return 0;
}

static int number(const char *path, uint64_t *out)
{
	char s[64];
	return value(path, s, sizeof(s)) || decimal(s, out) ? -1 : 0;
}

static int part(const char *name, struct air6_partition *p)
{
	char path[256], event[4096], dev[64], *save, *line;
	unsigned int maj, min; int used = 0, labels = 0;
	memset(p, 0, sizeof(*p));
	if (strlen(name) >= sizeof(p->name)) return -1;
	strcpy(p->name, name);
	snprintf(path, sizeof(path), "/sys/block/mmcblk0/%s/partition", name);
	uint64_t n;
	if (number(path, &n) || !n) return -1;
	snprintf(path, sizeof(path), "/sys/class/block/%s/dev", name);
	if (value(path, dev, sizeof(dev)) || sscanf(dev, "%u:%u%n", &maj, &min, &used) != 2 || dev[used]) return -1;
	p->dev = makedev(maj, min);
	snprintf(path, sizeof(path), "/sys/class/block/%s/start", name);
	if (number(path, &p->start)) return -1;
	snprintf(path, sizeof(path), "/sys/class/block/%s/size", name);
	if (number(path, &p->sectors) || !p->sectors || p->start >= DISK_SECTORS ||
	    p->sectors > DISK_SECTORS - p->start) return -1;
	snprintf(path, sizeof(path), "/sys/class/block/%s/uevent", name);
	if (value(path, event, sizeof(event))) return -1;
	for (line = strtok_r(event, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		if (strncmp(line, "PARTNAME=", 9)) continue;
		if (++labels != 1 || strlen(line + 9) >= sizeof(p->label)) return -1;
		strcpy(p->label, line + 9);
	}
	return 0;
}

static int child(const char *name)
{
	if (strncmp(name, "mmcblk0p", 8) || !name[8]) return 0;
	for (const char *s = name + 8; *s; s++) if (*s < '0' || *s > '9') return 0;
	return 1;
}

static int overlaps(const struct air6_partition *a, const struct air6_partition *b)
{
	return a->start < b->start + b->sectors && b->start < a->start + a->sectors;
}

int air6_layout(struct air6_storage *s, const struct stock_slot *slot)
{
	uint64_t n;
	if (number("/sys/class/block/mmcblk0/size", &n) || n != DISK_SECTORS ||
	    number("/sys/class/block/mmcblk0/queue/logical_block_size", &n) || n != 512)
		return fail("unsupported internal eMMC geometry");
	DIR *dir = opendir("/sys/class/block");
	if (!dir) return -1;
	struct dirent *d;
	int kernels = 0, roots = 0, misc = 0, stock = 0, result = -1;
	memset(s, 0, sizeof(*s));
	while ((d = readdir(dir))) {
		if (!child(d->d_name)) continue;
		struct air6_partition p;
		if (part(d->d_name, &p)) { fail("invalid eMMC partition extent or identity"); goto done; }
		if (!strcmp(p.name, slot->name)) {
			s->stock = p; stock++;
			if (!stock_extent(slot, p.label, p.start, p.sectors)) {
				fail("Stock root must retain its stock identity and extent"); goto done;
			}
		}
		if (!strcmp(p.label, "openwrt_kernel")) { s->kernel = p; kernels++; }
		if (!strcmp(p.label, "openwrt_rootfs")) { s->root = p; roots++; }
		if (!strcmp(p.label, "misc")) {
			s->misc = p; misc++;
			if (strcmp(p.name, "mmcblk0p1") || p.start != 64 || p.sectors != 1024) {
				fail("misc must retain its stock identity and extent"); goto done;
			}
		}
	}
	if (kernels != 1 || roots != 1 || misc != 1 || stock != 1) { fail("required boot partitions must each occur exactly once"); goto done; }
	const struct air6_partition *targets[] = {&s->kernel, &s->root};
	for (size_t i = 0; i < 2; i++) {
		const struct air6_partition *p = targets[i];
		if (p->start < FIRST || p->start >= LAST || p->sectors > LAST - p->start ||
		    p->start % 8 || p->sectors % 8) { fail("OpenWrt extent enters protected storage or is not 4 KiB aligned"); goto done; }
	}
	if (s->kernel.sectors * 512 < 40) { fail("openwrt_kernel is too small for FIT"); goto done; }
	rewinddir(dir);
	while ((d = readdir(dir))) {
		if (!child(d->d_name)) continue;
		struct air6_partition p;
		if (part(d->d_name, &p)) goto done;
		for (size_t i = 0; i < 2; i++)
			if (strcmp(p.name, targets[i]->name) && overlaps(&p, targets[i])) {
				fail("OpenWrt extent overlaps another current partition"); goto done;
			}
	}
	result = 0;
done:
	closedir(dir);
	return result;
}

int air6_identity(int fd, const struct air6_partition *p)
{
	struct stat st;
	struct air6_partition current;
	return fstat(fd, &st) || !S_ISBLK(st.st_mode) || st.st_rdev != p->dev ||
		part(p->name, &current) || memcmp(&current, p, sizeof(current)) ?
		fail("partition identity or extent changed") : 0;
}

int air6_open(const struct air6_partition *p)
{
	char path[128];
	snprintf(path, sizeof(path), "/dev/%s", p->name);
	int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd >= 0 && air6_identity(fd, p)) {
		close(fd);
		return -1;
	}
	return fd;
}

int air6_unused(const struct air6_partition *p)
{
	char path[256], mounts[32768], swaps[8192], *save, *line;
	snprintf(path, sizeof(path), "/sys/class/block/%s/holders", p->name);
	DIR *dir = opendir(path);
	if (!dir) return -1;
	struct dirent *d; int busy = 0;
	while ((d = readdir(dir))) if (*d->d_name != '.') busy++;
	closedir(dir);
	if (busy) return fail("OpenWrt partition has an active holder");
	if (value("/proc/self/mountinfo", mounts, sizeof(mounts)) || value("/proc/swaps", swaps, sizeof(swaps))) return -1;
	for (line = strtok_r(mounts, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		unsigned int maj, min;
		if (sscanf(line, "%*u %*u %u:%u", &maj, &min) != 2) return -1;
		if (makedev(maj, min) == p->dev) return fail("OpenWrt partition is mounted");
	}
	for (line = strtok_r(swaps, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		if (*line != '/') continue;
		char name[256]; struct stat st;
		if (sscanf(line, "%255s", name) != 1 || stat(name, &st)) return -1;
		if (S_ISBLK(st.st_mode) && st.st_rdev == p->dev) return fail("OpenWrt partition is active swap");
	}
	return 0;
}

int air6_root_valid(int fd, uint64_t sectors)
{
	unsigned char h[96]; uint64_t used;
	if (pread(fd, h, sizeof(h), 0) != sizeof(h) || memcmp(h, "hsqs", 4) || h[28] != 4 || h[29] || h[30] || h[31])
		return fail("rootfs must contain supported SquashFS version 4");
	memcpy(&used, h + 40, sizeof(used)); used = le64toh(used);
	/* fstools aligns rootfs_data to 64 KiB and selects F2FS above 100 MiB.
	 * This device image includes mkfs.f2fs, not mkfs.ext4. */
	if (sectors > UINT64_MAX / 512 || used < sizeof(h) || used > sectors * 512 ||
	    used > UINT64_MAX - 65535 || ((used + 65535) & ~65535ULL) > sectors * 512 ||
	    sectors * 512 - ((used + 65535) & ~65535ULL) <= 100 * 1024 * 1024)
		return fail("rootfs needs more than 100 MiB of aligned F2FS overlay space");
	return 0;
}

static int uuid_valid(const char *s)
{
	if (strlen(s) != 36) return 0;
	for (size_t i = 0; i < 36; i++) {
		if (i == 8 || i == 13 || i == 18 || i == 23) { if (s[i] != '-') return 0; }
		else if (!((s[i] >= '0' && s[i] <= '9') || (s[i] >= 'a' && s[i] <= 'f'))) return 0;
	}
	return strcmp(s, "00000000-0000-0000-0000-000000000000") != 0;
}

/* Stock 5.4 omits PARTUUID from sysfs. Use util-linux's partition reader;
 * compare its current disk extents with the kernel's view before using a UUID.
 * --raw selects read-only display: never request --add, --update or --delete. */
static int table(const char *disk, const struct air6_partition *root, char uuid[37], int *matches)
{
	char dev[128], rows[32768], sysfs[128], identity[64], expected[64], *save, *line;
	snprintf(dev, sizeof(dev), "/dev/%s", disk);
	struct stat st;
	int fd = open(dev, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0) return -1;
	int invalid = fstat(fd, &st) || !S_ISBLK(st.st_mode);
	close(fd);
	if (invalid) return -1;
	snprintf(sysfs, sizeof(sysfs), "/sys/class/block/%s/dev", disk);
	snprintf(expected, sizeof(expected), "%u:%u", major(st.st_rdev), minor(st.st_rdev));
	if (value(sysfs, identity, sizeof(identity)) || strcmp(identity, expected)) return fail("disk node identity differs from sysfs");
	const char *args[] = {TOOLS "/partx", "--raw", "--noheadings", "--output", "NR,START,SECTORS,UUID", dev, NULL};
	if (output(args, rows, sizeof(rows))) return fail("cannot read current partition UUIDs with partx");
	for (line = strtok_r(rows, "\n", &save); line; line = strtok_r(NULL, "\n", &save)) {
		char nr[24], start[24], size[24], id[37] = "", extra, name[128];
		uint64_t n, a, b;
		int fields = sscanf(line, "%23s %23s %23s %36s %c", nr, start, size, id, &extra);
		if ((fields != 3 && fields != 4) ||
		    decimal(nr, &n) || decimal(start, &a) || decimal(size, &b) || !n || !b) return -1;
		snprintf(name, sizeof(name), "%sp%s", disk, nr);
		if (root && !strcmp(name, root->name)) {
			if (a != root->start || b != root->sectors || !uuid_valid(id) || *uuid)
				return fail("rootfs UUID or disk/kernel extent differs");
			strcpy(uuid, id);
		} else if (!root && !strcasecmp(id, uuid)) (*matches)++;
	}
	return 0;
}

int air6_root_uuid(const struct air6_partition *root, char uuid[37])
{
	uuid[0] = 0;
	int matches = 0;
	if (table("mmcblk0", root, uuid, &matches) || !*uuid) return -1;
	DIR *all = opendir("/sys/class/block");
	if (!all) return -1;
	struct dirent *d; int result = -1;
	while ((d = readdir(all))) {
		if (*d->d_name == '.' || strlen(d->d_name) > 48) continue;
		char path[256];
		snprintf(path, sizeof(path), "/sys/class/block/%.48s/partition", d->d_name);
		if (!access(path, F_OK)) continue;
		snprintf(path, sizeof(path), "/sys/class/block/%.48s", d->d_name);
		DIR *disk = opendir(path);
		if (!disk) goto done;
		struct dirent *p; int children = 0;
		while ((p = readdir(disk))) {
			char attr[1024];
			snprintf(attr, sizeof(attr), "%s/%s/partition", path, p->d_name);
			if (*p->d_name != '.' && !access(attr, F_OK)) children++;
		}
		closedir(disk);
		if (children && table(d->d_name, NULL, uuid, &matches)) goto done;
	}
	if (matches != 1) fail("rootfs PARTUUID is not unique among current disks");
	else result = 0;
done:
	closedir(all);
	return result;
}
